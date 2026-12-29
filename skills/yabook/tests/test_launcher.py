"""Janela do YABook (#1115): situação das partes, sincronizar a pedido e mudanças da versão nova, sem rede."""
import gc
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import yabook_launcher as launcher

RELEASES = [
    dict(tag_name="v0.9.0", body="* Antiga by @a in https://x/1"),
    dict(tag_name="v0.10.0", body="## What's Changed\n* Memória mais rápida by @a in https://x/2\n* Outra by @b in https://x/3\n\n**Full Changelog**: https://x"),
    dict(tag_name="v0.9.1", body=None), dict(tag_name="vscode-v0.22.1", body="* Extensão by @a in https://x/4"),
    dict(tag_name="v0.11.0", body="* Rascunho by @a in https://x/5", draft=True)]


class Base(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.config = self.base / "config/config.json"
        self.config.parent.mkdir()
        home = patch.dict(os.environ, HOME=str(self.base), USERPROFILE=str(self.base), YABOOK_CONFIG=str(self.config))
        home.start()
        self.addCleanup(home.stop)
        self.now = datetime.now().astimezone()

    def write(self, **options):
        self.config.write_text(json.dumps(options), encoding="utf-8")

    def folder(self, name, remote=True):
        path = self.base / name
        subprocess.run(["git", "init", "-q", "--template=", str(path)], check=True)
        if remote:
            subprocess.run(["git", "-C", str(path), "remote", "add", "origin", "../nada.git"], check=True)
        return str(path)

    def state(self, since=None, **parts):
        folder = self.config.parent / "pcs-iguais"
        folder.mkdir(exist_ok=True)
        done = {name: dict(em=self.now.isoformat(), codigos=codes, linhas=lines) for name, (codes, lines) in parts.items()}
        (folder / "estado.json").write_text(json.dumps(dict(partes=done, desde=since or {})), encoding="utf-8")

    def parts(self):
        return {item["id"]: item for item in launcher.parts(self.config)}


class DataTest(Base):
    def test_without_configuration_every_part_says_so(self):
        self.assertEqual({item["texto"] for item in self.parts().values()}, {"Não configurada neste PC", "Não configurado neste PC"})

    def test_each_situation(self):
        self.write(memory_root=self.folder("memoria", remote=False), tasks=dict(root=self.folder("tasks")), plano=dict(docs=self.folder("docs")))
        self.assertEqual([item["estado"] for item in self.parts().values()], ["so_neste_pc", "nunca", "nunca"])
        self.state(tasks=(["conflito"], []), docs=(["sem_termos"], ["baixou 2 commit(s)"]))
        found = self.parts()
        self.assertEqual((found["tasks"]["estado"], found["tasks"]["botao"]), ("erro", ""))
        self.assertRegex(found["tasks"]["rotulo"], r"^Conflito desde \d\dh\d\d$")
        self.assertEqual((found["docs"]["estado"], found["docs"]["texto"]), ("em_dia", "Baixou 2 commits"))
        self.assertIn("lista de termos", found["docs"]["dica"])

    def test_the_next_round_is_the_next_even_hour(self):
        for hour, minute, text in ((14, 5, "às 16h00"), (16, 0, "às 18h00"), (23, 59, "às 00h00")):
            self.assertEqual(launcher.next_round(2, self.now.replace(hour=hour, minute=minute)), text)

    def test_short_wait_is_not_an_error(self):
        self.write(tasks=dict(root=self.folder("tasks")), plano=dict(docs=self.folder("docs")))
        self.state(docs=(["ocupado"], []), tasks=(["conflito"], []))
        found = self.parts()
        self.assertEqual((found["docs"]["estado"], found["tasks"]["estado"]), ("espera", "erro"))
        self.assertIn("Use Sincronizar agora", found["docs"]["texto"])  # sem a rodada automática, ninguém tenta sozinho
        self.now -= timedelta(hours=1)  # rodada de uma hora atrás, e ninguém olhou a pasta desde então
        self.state(docs=(["ocupado"], []))
        self.assertEqual(self.parts()["docs"]["estado"], "espera")
        self.state(docs=(["ocupado"], []), since={"docs:ocupado": (self.now - timedelta(hours=2)).isoformat()})
        self.assertEqual(self.parts()["docs"]["rotulo"], "Pasta em uso")

    def test_docs_outside_the_automatic_round_does_not_promise_to_try_again(self):
        folders = dict(tasks=dict(root=self.folder("tasks")), plano=dict(docs=self.folder("docs")))
        self.write(**folders, pcs_iguais=dict(janela=dict(partes=["tasks"], agendador="cron")))
        self.state(docs=(["sem_commit"], []), tasks=(["ocupado"], []))
        found = self.parts()
        self.assertEqual((found["docs"]["rotulo"], found["docs"]["botao"], found["docs"]["sozinha"]), ("Falta gravar", "pasta", False))
        self.assertEqual((found["tasks"]["estado"], found["tasks"]["sozinha"]), ("espera", True))
        self.write(**folders, pcs_iguais=dict(ligado=True))  # aqui a rodada volta a olhar
        self.assertEqual(self.parts()["docs"]["estado"], "espera")

    @unittest.skipIf(os.name == "nt", "no Windows, o tema vem do registro")
    def test_dark_theme_is_known_by_its_name_when_nothing_was_chosen(self):
        try:
            import yabook_janela
        except ImportError:
            self.skipTest("sem o Tk")
        for scheme, name, expected in (("'default'", "'Adapta-Nokto'", "escuro"), ("'default'", "'Mint-Y-Dark-Aqua'", "escuro"), ("'default'", "'Yaru'", "claro"), ("'default'", "'HighContrastInverse'", "escuro"),
                                       ("'default'", "'Arc-Darker'", "claro"), ("'prefer-light'", "'Adapta-Nokto'", "claro"),
                                       ("'prefer-dark'", "'Yaru'", "escuro"), ("", "'Yaru'", "claro"), ("", "", "escuro")):
            answers = {"color-scheme": scheme, "gtk-theme": name}
            with patch.object(yabook_janela.subprocess, "run", side_effect=lambda command, **options: unittest.mock.Mock(stdout=answers[command[-1]] + "\n")):
                self.assertEqual(yabook_janela.system_theme(), expected, (scheme, name))

    def test_failure_tells_the_real_reason(self):
        folders = dict(tasks=dict(root=self.folder("tasks")), plano=dict(docs=self.folder("docs")))
        self.write(**folders)
        self.state(tasks=(["parado"], ["fatal: unable to access 'https://x/'"]), docs=(["parado"], ["o disco está cheio"]))
        found = self.parts()
        self.assertTrue(found["tasks"]["texto"].startswith("O GitHub não respondeu"))
        self.assertEqual((found["docs"]["texto"], found["docs"]["estado"]), ("O disco está cheio", "erro"))
        for reason in ("[Errno 13] Permission denied: 'C:/x/tasks.json'", "error: unable to unlink old 'a.md': Permission denied"):
            self.state(docs=(["parado"], [reason]), tasks=(["parado"], ["git@github.com: Permission denied (publickey)."]))
            found = self.parts()
            self.assertIn("Permission denied", found["docs"]["texto"])  # arquivo preso neste PC não é a internet
            self.assertTrue(found["tasks"]["texto"].startswith("O GitHub não respondeu"))
        self.write(**folders, pcs_iguais=dict(ligado=True))  # a rodada automática tenta de novo antes de incomodar
        self.assertEqual((self.parts()["docs"]["estado"], self.parts()["docs"]["texto"]), ("espera", "Não consegui sincronizar. Tento de novo sozinho."))

    def test_every_problem_of_the_round_has_its_own_advice(self):
        from tasks_runtime.pc_situation import describe
        old = (self.now - timedelta(days=1)).isoformat()
        for code in ("conflito", "divergiu", "interrompido", "sem_commit", "falta_termos", "ocupado", "retido", "destino", "manual", "ignorado"):
            self.assertNotIn("precisa de conferência", describe(dict(repositorio="docs", codigo=code, desde=old), self.now), code)
            found = launcher._advice(code, True, True, "", old, self.now)
            self.assertIn(found["estado"], ("aviso", "erro"), code)
            self.assertNotEqual(found["texto"], launcher._advice("codigo novo", True, True, "", old, self.now)["texto"], code)

    def test_first_send_of_the_memory_is_not_a_wait(self):
        import yabook_pcs
        self.write(memory_root=self.folder("memoria"), pcs_iguais=dict(ligado=True))
        for reason, expected in ((yabook_pcs.FIRST_SEND, "aviso"), (yabook_pcs.SENDING, "espera"), (yabook_pcs.ONLY_HERE, "so_neste_pc")):
            folder = self.config.parent / "pcs-iguais"
            folder.mkdir(exist_ok=True)
            (folder / "estado.json").write_text(json.dumps(dict(partes=dict(memoria=dict(em=self.now.isoformat(), codigos=[], linhas=[], pulou=reason)))), encoding="utf-8")
            self.assertEqual(self.parts()["memoria"]["estado"], expected, reason)

    def test_round_tells_which_parts_left_without_syncing(self):
        import yabook_pcs
        seen, steps = [], dict(tasks=lambda *args: "motivo", docs=lambda *args: None, memoria=lambda *args: None)
        self.write(tasks=dict(root=self.folder("tasks")), plano=dict(docs=self.folder("docs")), memory_root=self.folder("memoria"))
        write = lambda path, text: seen.append(json.loads(text)) if path.name == "andamento.json" else None
        with patch.dict(yabook_pcs.STEPS, steps), patch.object(yabook_pcs, "atomic_write", side_effect=write), \
                patch.object(yabook_pcs, "STEPS", dict(tasks=steps["tasks"], docs=steps["docs"], memoria=steps["memoria"])):
            yabook_pcs.round_once(self.config, asked=[])
        self.assertEqual([(item["agora"], item["feitas"]) for item in seen],
                         [("tasks", {}), ("docs", dict(tasks=["pulou"])), ("memoria", dict(tasks=["pulou"], docs=[]))])

    def test_without_tk_the_situation_comes_in_text(self):
        self.write(tasks=dict(root=self.folder("tasks")))
        block = "import sys; sys.modules['tkinter'] = None; sys.path.insert(0, %r); import yabook_launcher as y; y.python_with_tk = lambda: None; sys.exit(y.main(['janela']))"
        result = subprocess.run([sys.executable, "-X", "utf8", "-c", block % str(Path(launcher.__file__).parent)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 1)
        self.assertIn("python3-tk", result.stderr)
        self.assertIn("Tasks: Ainda não foi sincronizado", result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual([path.name for path in self.config.parent.iterdir()], ["config.json"])  # nada gravado

    def test_docs_without_the_list_of_terms_is_never_sent_by_hand(self):
        remote = self.base / "docs.git"
        subprocess.run(["git", "init", "-q", "--template=", "--bare", "-b", "main", str(remote)], check=True)
        docs = self.folder("docs", remote=False)
        git = lambda *args: subprocess.run(["git", "-C", docs, *args], check=True, capture_output=True, text=True).stdout
        for args in (("checkout", "-q", "-b", "main"), ("config", "user.name", "t"), ("config", "user.email", "t@example.invalid"),
                     ("commit", "-q", "--allow-empty", "-m", "inicio"), ("remote", "add", "origin", str(remote)), ("push", "-q", "-u", "origin", "main"),
                     ("commit", "-q", "--allow-empty", "-m", "novo")):
            git(*args)
        self.write(plano=dict(docs=docs))
        launcher.sync(self.config)
        self.assertEqual(git("rev-list", "--count", "origin/main..HEAD").strip(), "1")
        self.assertEqual((self.parts()["docs"]["estado"], self.parts()["docs"]["rotulo"]), ("aviso", "Envio parado"))

    def test_progress_ignores_what_an_old_round_left(self):
        folder = self.config.parent / "pcs-iguais"
        folder.mkdir()
        self.assertEqual(launcher.progress(self.config, self.now), ({}, None))
        for moment, expected in ((self.now - timedelta(minutes=5), ({}, None)), (self.now, (dict(memoria=[]), "docs"))):
            (folder / "andamento.json").write_text(json.dumps(dict(em=moment.isoformat(), feitas=dict(memoria=[]), agora="docs")), encoding="utf-8")
            self.assertEqual(launcher.progress(self.config, self.now), expected)

    def test_folder_opens_with_the_program_of_the_system(self):
        with patch.object(launcher.os, "startfile", create=True) as windows, patch.object(launcher.subprocess, "Popen") as linux:
            launcher.open_folder("pasta")
        self.assertEqual((windows.call_count, linux.call_count), (1, 0) if os.name == "nt" else (0, 1))

    def test_part_left_out_and_missing_folder(self):
        self.write(memory_root=str(self.base / "sumiu"), tasks=dict(root=self.folder("tasks")), pcs_iguais=dict(repositorios=["memoria"]))
        found = self.parts()
        self.assertEqual((found["tasks"]["estado"], found["tasks"]["texto"]), ("desligada", "Fora da sincronização desta janela"))
        self.assertEqual(found["memoria"]["rotulo"], "Pasta não encontrada")

    def test_choosing_the_parts_changes_only_the_list(self):
        import yabook_automatic as automatic
        read = lambda: json.loads(self.config.read_text(encoding="utf-8")).get("pcs_iguais")
        folders = dict(memory_root=self.folder("memoria"), tasks=dict(root=self.folder("tasks")))
        self.write(**folders)
        self.assertIn("fora", launcher.choose(self.config, "tasks", False))  # pelo programa de verdade
        self.assertEqual(read(), dict(repositorios=["memoria", "docs"]))
        self.assertEqual([item["id"] for item in launcher.parts(self.config) if item.get("fora")], ["tasks"])
        automatic.choose(self.config, "tasks", True)
        self.assertIsNone(read())  # como antes de mexer
        with self.assertRaisesRegex(ValueError, "Docs não está na configuração"):
            automatic.choose(self.config, "docs", False)
        window = dict(partes=["memoria"], agendador="cron")
        self.write(**folders, pcs_iguais=dict(exigir_termos=True, repositorios=["memoria"], janela=window))
        automatic.choose(self.config, "memoria", False)
        self.assertEqual(read(), dict(exigir_termos=True, repositorios=[], janela=window))
        state = automatic.state(self.config)
        self.assertEqual((state["ligada"], state["pode"]), (True, True))  # sem parte nenhuma, ainda dá para desligar
        self.assertTrue(state["manual"])  # e a janela não promete a próxima
        automatic.choose(self.config, "tasks", True)
        self.assertEqual((read()["repositorios"], read()["janela"]["partes"]), (["tasks"], ["memoria", "tasks"]))
        other = dict(ligado=True, repositorios=["memoria"])
        self.write(**folders, pcs_iguais=other)
        with self.assertRaisesRegex(ValueError, "outro jeito"):
            automatic.choose(self.config, "tasks", True)
        self.assertEqual((read(), automatic.state(self.config)["outra"]), (other, True))
        self.write(**folders, pcs_iguais=dict(repositorios=["outra"]))
        with self.assertRaisesRegex(ValueError, "pcs_iguais.repositorios aceita"):
            automatic.choose(self.config, "tasks", False)
        self.assertEqual(read(), dict(repositorios=["outra"]))

    def test_state_from_an_older_program_counts_as_never(self):
        self.write(tasks=dict(root=self.folder("tasks")))
        folder = self.config.parent / "pcs-iguais"
        folder.mkdir()
        (folder / "estado.json").write_text(json.dumps(dict(em_dia=self.now.isoformat())), encoding="utf-8")
        self.assertEqual(self.parts()["tasks"]["estado"], "nunca")

    def test_sync_runs_the_real_round_and_records_it(self):
        remote = self.base / "docs.git"
        subprocess.run(["git", "init", "-q", "--template=", "--bare", "-b", "main", str(remote)], check=True)
        docs = Path(self.folder("docs", remote=False))
        for args in (("checkout", "-q", "-b", "main"), ("config", "user.name", "t"), ("config", "user.email", "t@example.invalid"),
                     ("commit", "-q", "--allow-empty", "-m", "inicio"), ("remote", "add", "origin", str(remote)), ("push", "-q", "-u", "origin", "main")):
            subprocess.run(["git", "-C", str(docs), *args], check=True, capture_output=True)
        self.write(plano=dict(docs=str(docs)))
        launcher.sync(self.config, ["docs"])
        self.assertEqual(self.parts()["docs"]["estado"], "em_dia")
        self.assertFalse((self.config.parent / "pcs-iguais/andamento.json").exists())

    def test_part_that_did_not_run_is_not_up_to_date(self):
        self.write(tasks=dict(root=self.folder("tasks")))
        launcher.sync(self.config)
        found = self.parts()["tasks"]
        self.assertEqual((found["estado"], found["texto"]), ("aviso", "Falta dizer na configuração para qual repositório enviar."))

    def test_git_failure_is_not_shown_as_a_choice(self):
        docs = Path(self.folder("docs"))
        (docs / ".git/HEAD").unlink()
        self.write(plano=dict(docs=str(docs)))
        self.assertEqual(self.parts()["docs"]["rotulo"], "Repositório mal configurado")
        self.assertIn("O Git não abriu a pasta", self.parts()["docs"]["texto"])
        plain = self.base / "solta"
        plain.mkdir()
        self.write(plano=dict(docs=str(plain)))
        self.assertEqual(self.parts()["docs"]["estado"], "so_neste_pc")
        launcher.sync(self.config)  # a rodada falha nela, e o motivo aparece
        self.assertNotEqual(self.parts()["docs"]["estado"], "so_neste_pc")

    def test_versions_that_cannot_be_read_have_a_clear_reason(self):
        for failure, text in ((FileNotFoundError(2, "gh"), "falta instalar o programa gh"),
                              (subprocess.TimeoutExpired("gh", 60), "Não deu para consultar")):
            with patch.object(launcher.processes, "run", side_effect=failure), self.assertRaisesRegex(ValueError, text):
                launcher.news("0.1.0")

    def test_last_round_ignores_the_part_that_did_not_run(self):
        self.assertIsNone(launcher.last_round(self.config))
        folder = self.config.parent / "pcs-iguais"
        folder.mkdir()
        early, late = (self.now - timedelta(hours=3)).isoformat(), self.now.isoformat()
        (folder / "estado.json").write_text(json.dumps(dict(partes=dict(docs=dict(em=early), tasks=dict(em=late, pulou="desligado")))), encoding="utf-8")
        self.assertEqual(launcher.last_round(self.config), early)

    def test_failure_of_the_program_is_told(self):
        self.write(pcs_iguais=dict(repositorios=["outra"]))
        with self.assertRaisesRegex(ValueError, "pcs_iguais.repositorios aceita"):
            launcher.sync(self.config)

    def test_changes_are_only_the_newer_versions_of_the_plugin(self):
        self.assertEqual(launcher.changes(RELEASES, "0.9.0"), [("0.10.0", ["Memória mais rápida", "Outra"]), ("0.9.1", [])])
        self.assertEqual(launcher.changes(RELEASES, "0.10.0"), [])
        self.assertEqual(launcher.changes(RELEASES, ""), [])

    def test_time_is_short(self):
        now = datetime(2026, 12, 28, 20, 0).astimezone()
        self.assertEqual(launcher.when(now.replace(hour=14, minute=5).isoformat(), now), "às 14h05")
        self.assertEqual(launcher.when((now - timedelta(days=1)).isoformat(), now), "ontem às 20h00")
        self.assertEqual(launcher.when((now - timedelta(days=9)).isoformat(), now), "em 19/12 às 20h00")

    def test_update_gives_the_command_of_the_new_window_or_the_reason(self):
        answer = lambda **report: patch.object(launcher, "_program", return_value=json.dumps(dict(components=dict(codex=dict(status="synchronized"), claude=report))))
        with answer(status="updated", registration="updated") as program:
            command = launcher.update(self.config)
        program.assert_called_once_with("yabook_remote_update.py", None, "--apply")
        self.assertEqual(command[-3:], ["--config", str(self.config), "janela"])
        compile(command[2], "abrir", "exec")
        for report, reason in ((dict(status="blocked", reason="alterado à mão"), "Falta o Claude: alterado à mão"), (dict(status="updated", registration="pending: falta o Claude"), "falta o Claude"),
                               (dict(status="outro"), "não terminou")):
            with answer(**report), self.assertRaisesRegex(ValueError, reason):
                launcher.update(self.config)

    def test_window_leaves_the_folder_it_was_opened_from(self):
        before, opened = Path.cwd(), []
        self.addCleanup(os.chdir, before)
        os.chdir(self.config.parent)
        window = lambda config, check: opened.append((config, Path.cwd())) or unittest.mock.Mock()
        with patch.dict(sys.modules, yabook_janela=unittest.mock.Mock(Window=window)):
            launcher.main(["--config", self.config.name, "janela", "--sem-rede"])
        self.assertEqual(opened, [(self.config.resolve(), Path.home())])

    def test_headline_puts_what_needs_the_person_first(self):
        try:
            from yabook_janela import headline
        except ImportError:
            self.skipTest("sem o Tk")
        part = lambda key, state, alone: dict(id=key, nome=launcher.NAMES[key], estado=state, sozinha=alone)
        same, new = dict(estado="em_dia"), dict(estado="novidade")
        for plugin, states, automatic, expected in (
                (same, ("em_dia", "erro", "em_dia"), False, ("O Tasks não sincronizou", "O resto segue: Plugin, Memória e Docs.")),
                (new, ("erro", "erro", "aviso"), False, ("Duas partes não sincronizaram", "O motivo está abaixo.")),
                (same, ("aviso", "em_dia", "em_dia"), False, ("A Memória precisa de você", "O resto está em dia.")),
                (same, ("aviso", "em_dia", "nunca"), False, ("A Memória precisa de você", "O que fazer está abaixo.")),
                (new, ("aviso", "em_dia", "em_dia"), False, ("A Memória precisa de você", "O que fazer está abaixo.")),
                (same, ("em_dia", "em_dia", "espera"), True, ("O Docs vai tentar de novo", "Você não precisa fazer nada.")),
                (same, ("em_dia", "em_dia", "espera"), False, ("O Docs ainda não sincronizou", "Use Sincronizar agora.")),
                (same, ("nunca", "nunca", "nunca"), False, ("Ainda não sincronizou", "Use Sincronizar agora para começar.")),
                (same, ("em_dia", "nunca", "nunca"), False, ("Duas partes ainda não sincronizaram", "Use Sincronizar agora para começar.")),
                (new, ("em_dia", "em_dia", "em_dia"), False, ("Há uma versão nova do Plugin", "Memória, Tasks e Docs estão em dia.")),
                (same, ("so_neste_pc", "em_dia", "desligada"), False, ("Tudo em dia", "O que está ligado está sincronizado.")),
                (same, ("em_dia", "em_dia", "em_dia"), False, ("Tudo em dia", "Nada para fazer por aqui.")),
                (dict(estado="sem_consulta"), ("em_dia", "em_dia", "em_dia"), False, ("Tudo em dia", "Só não deu para ver se há versão nova do Plugin.")),
                (same, ("desligada", "desligada", "so_neste_pc"), False, ("YABook neste PC", "Nada para sincronizar neste PC."))):
            self.assertEqual(headline(plugin, [part(key, state, automatic) for key, state in zip(launcher.NAMES, states)], (), [], True), expected)


@unittest.skipUnless(os.environ.get("YABOOK_TESTE_JANELA"), "abre janela na tela: roda no CI, com tela virtual")
class WindowTest(Base):
    """A janela de verdade, sem rede. Nunca roda sozinha no PC de alguém: apareceria na frente do que a pessoa faz."""
    def open(self, scale=None):
        import yabook_janela
        window = yabook_janela.Window(self.config, check=False, scale=scale, theme="escuro")
        self.addCleanup(gc.collect)  # roda depois de fechar: o Tk precisa ser solto por quem o abriu
        self.addCleanup(window.close)
        window.root.withdraw()
        window.version = "0.1.0"  # a do repositório é a de desenvolvimento, que não compara versões
        self.wait(window, lambda: window.ready)
        return window

    def wait(self, window, ready):
        limit = datetime.now() + timedelta(seconds=20)
        while not ready() and datetime.now() < limit:
            window.root.update()
        self.assertTrue(ready())

    def texts(self, window):
        return [canvas.itemcget(item, "text") for canvas in (window.canvas, window.body) for item in canvas.find_all() if canvas.type(item) == "text"]

    def labels(self, window):
        return [key for _, key, *_ in window.buttons if key != "configurar"]  # está sempre lá, no canto de cima

    def news(self, window, found):
        window.done.put(("versao", found, None))
        self.wait(window, lambda: window.found)

    def test_only_the_part_that_failed_offers_to_try_again(self):
        self.write(tasks=dict(root=self.folder("tasks")), plano=dict(docs=self.folder("docs")))
        self.state(tasks=(["parado"], ["sem rede"]), docs=([], []))
        window, asked = self.open(), []
        self.assertEqual(self.labels(window), ["tentar:tasks", "sincronizar"])
        self.assertIn("O Tasks não sincronizou", self.texts(window))
        with patch.object(launcher, "sync", side_effect=lambda config, chosen: asked.append(chosen) or []):
            window.keep("tentar:tasks")
            window.press()
            self.assertEqual(self.labels(window), [])  # um segundo clique no meio não abre outra rodada
            window.start()
            self.wait(window, lambda: not window.busy)
        self.assertEqual(asked, [["tasks"]])

    @unittest.skipIf(os.name == "nt", "a automática é do Linux")
    def test_the_automatic_round_is_turned_on_and_off_in_the_settings(self):
        self.write(memory_root=self.folder("memoria"))
        window, asked = self.open(), []
        window.go("sincronizacao")
        self.assertIn("Só manual", self.texts(window))
        said = lambda: " ".join(self.texts(window))
        self.assertIn("Memória, a cada 2 horas e quando o PC liga.", said())
        with patch.object(launcher, "switch", side_effect=lambda config, wanted: asked.append(wanted)):
            window.switch(False)  # já é o que vale
            window.switch(True)
            window.switch(True)  # um segundo clique no meio não pede de novo
            self.assertIn("Um instante.", self.texts(window))
            self.wait(window, lambda: not window.turning)
            window.alone = dict(window.alone, ligada=True, manual=False)
            window.show()
            self.assertRegex(said(), r"Próxima às \d\dh00\.")
            window.switch(False)
            self.wait(window, lambda: not window.turning)
        self.assertEqual(asked, [True, False])
        with patch.object(launcher, "switch", side_effect=ValueError("sem agendador")):
            window.switch(True)
            self.wait(window, lambda: window.refused and not window.turning)
        self.assertIn("Não consegui ligar. sem agendador", said())
        window.go("inicio")
        window.go("sincronizacao")
        self.assertNotIn("Não consegui", said())

    def test_a_part_is_turned_off_in_the_settings_and_leaves_the_round(self):
        self.write(memory_root=self.folder("memoria"), tasks=dict(root=self.folder("tasks")))
        window = self.open()
        window.go("partes")
        keys = [button[1] for button in window.buttons]
        self.assertEqual(keys, ["voltar", *("aba:" + tab for tab in ("partes", "sincronizacao", "atualizacao", "cargos")), "parte:memoria", "parte:tasks", "sincronizar"])
        self.assertIn("não configurado", self.texts(window))  # o Docs
        window.keep("parte:tasks")
        window.press()
        window.press()  # um segundo clique no meio não desfaz
        with patch.object(window, "work") as work:
            window.switch(True)  # nem a sincronização sozinha grava ao mesmo tempo
        work.assert_not_called()
        self.wait(window, lambda: not window.saving)
        self.assertEqual(json.loads(self.config.read_text(encoding="utf-8"))["pcs_iguais"], dict(repositorios=["memoria", "docs"]))
        self.assertEqual((window.active(), window.buttons[window.focus][1]), (("memoria",), "parte:tasks"))
        with patch.object(launcher, "choose", side_effect=ValueError("o disco está cheio")):
            window.press()
            window.tab("cargos")  # quem saiu da aba vê o motivo quando volta
            self.wait(window, lambda: window.unsaved[0] and not window.saving)
        window.tab("partes")
        self.assertIn("Não consegui salvar. o disco está cheio", " ".join(self.texts(window)))
        window.keep("parte:tasks")
        window.press()
        self.wait(window, lambda: not window.saving)
        self.assertEqual((window.active(), window.unsaved[0]), (("memoria", "tasks"), ""))

    def test_parts_of_the_other_round_are_only_shown(self):
        self.write(memory_root=self.folder("memoria"), tasks=dict(root=self.folder("tasks")), pcs_iguais=dict(ligado=True, repositorios=["memoria"]))
        window = self.open()
        window.go("partes")
        self.assertFalse([button for button in window.buttons if button[1].startswith("parte:")])
        self.assertTrue({"ligada", "desligado"} <= set(self.texts(window)))
        self.assertIn("Quem escolhe as partes é ela.", " ".join(self.texts(window)))

    def test_settings_fit_and_open_and_close_with_the_keyboard(self):
        from yabook_janela_config import TABS
        self.write(memory_root=self.folder("memoria"), tasks=dict(root=self.folder("tasks")), plano=dict(docs=self.folder("docs")))
        for scale in (1, 1.5):
            window = self.open(scale)
            window.keep("configurar")
            window.press()
            self.assertEqual(window.screen, "partes")
            for size in ((560, 532), (480, 380)):
                window.size = width, height = tuple(int(value * scale) for value in size)
                for tab in TABS:
                    window.tab(tab)
                    window.unsaved, window.refused = ("tasks", "motivo comprido " * 9), "motivo comprido " * 9
                    window.show()
                    room, where = 2 * scale + 1, (scale, size, tab)
                    self.assertEqual((window.screen, window.chosen), (tab, "aba:" + tab))
                    left, top, right, bottom = window.canvas.bbox("all")
                    self.assertTrue(left >= -room and top >= 0 and right <= width + room and bottom <= height + room, (where, window.canvas.bbox("all")))
                    left, top, right, bottom = window.body.bbox("all")
                    self.assertTrue(left >= 0 and top >= -room and right <= width and bottom <= window.span[1] + room, (where, window.body.bbox("all"), window.span))
                    self.assertGreater(window.span[0], 150 * scale, where)
            window.keep("voltar")
            window.press()
            self.assertEqual(window.screen, "inicio")

    def test_situation_that_cannot_be_read_is_told(self):
        self.write(pcs_iguais=dict(repositorios=["outra"]))
        text = " ".join(self.texts(self.open()))
        self.assertIn("Não deu para ler a situação: pcs_iguais.repositorios", text)
        self.assertNotIn("line ", text)  # o motivo, sem o caminho do código

    def test_background_work_does_not_hold_the_window(self):
        window, seen = self.open(), []
        import yabook_janela
        with patch.object(yabook_janela.threading, "Thread", side_effect=lambda target, args, daemon: seen.append((target, *args)) or unittest.mock.Mock()):
            window.read()
            window.start()
        for item in (value for call in seen for value in call):
            self.assertFalse(isinstance(getattr(item, "__self__", None), yabook_janela.Window) or getattr(item, "__closure__", None), item)

    def test_failure_and_round_in_progress_are_shown(self):
        self.write(tasks=dict(root=self.folder("tasks")))
        window = self.open()
        for answer, text in ((ValueError("quebrou"), "quebrou"), ([[launcher.BUSY]], "Já há uma sincronização")):
            with patch.object(launcher, "sync", side_effect=answer):
                window.start()
                self.wait(window, lambda: not window.busy)
            self.assertIn(text, " ".join(self.texts(window)))

    def test_list_of_changes_opens_scrolls_and_closes(self):
        self.write(tasks=dict(root=self.folder("tasks")))
        window = self.open()
        self.news(window, [("0.%d.0" % number, ["Mudança %d" % number]) for number in range(30, 0, -1)])
        self.assertEqual(self.labels(window), ["mudancas", "sincronizar"])
        window.go("mudancas")
        self.assertIn("São 30 versões desde a sua.", self.texts(window))
        self.assertIn("Mudança 1", self.texts(window))
        window.scroll(unittest.mock.Mock(num=5, delta=0, keysym="??"))
        self.assertGreater(window.at, 0)
        window.go("inicio")
        self.assertEqual((window.at, self.labels(window)), (0, ["mudancas", "sincronizar"]))

    def test_the_plugin_is_updated_from_the_list_of_changes(self):
        self.write(tasks=dict(root=self.folder("tasks")))
        window, opened = self.open(), []
        self.news(window, [("0.2.0", ["Mudança"])])
        window.go("mudancas")
        self.assertEqual(self.labels(window), ["fechar", "atualizar", "sincronizar"])
        with patch.object(launcher, "update", side_effect=ModuleNotFoundError("sem rede")):  # nem um erro inesperado prende a janela
            window.keep("atualizar")
            window.press()
            self.assertEqual(self.labels(window), [])  # nada mais começa enquanto a pasta do programa é trocada
            window.go("inicio")
            window.start()
            window.update()
            self.assertEqual((window.screen, window.busy), ("mudancas", ()))
            self.assertIn("Atualizando o Plugin", self.texts(window))
            self.wait(window, lambda: not window.updating)
        self.assertIn("Não consegui atualizar. sem rede", " ".join(self.texts(window)))
        self.assertIn("Tentar de novo", self.texts(window))
        with patch.object(launcher, "update", return_value=["comando"]), patch.object(launcher, "reopen", side_effect=lambda *given: opened.append(given)), \
                patch.object(window, "close") as close:
            window.update()
            self.wait(window, lambda: opened)
        self.assertEqual((opened, close.call_count), ([(["comando"], "0.2.0")], 1))

    def test_the_new_window_tells_it_was_updated(self):
        for version, told in (("0.2.0", True), ("0.3.0", False)):  # reabriu em outra cópia do plugin: não diz que atualizou
            with patch.dict(os.environ, YABOOK_ATUALIZADA=version), patch.object(launcher, "installed_version", return_value="0.2.0"):
                self.assertEqual("Atualizado agora. Vale para conversas novas, não para as abertas." in " ".join(self.texts(self.open())), told)
                self.assertNotIn("YABOOK_ATUALIZADA", os.environ)

    def test_nothing_is_drawn_outside_the_window(self):
        """Texto comprido em todas as partes, janela no mínimo e tela ampliada: o meio rola, o topo e o rodapé cabem."""
        long = "C:/caminho/" + "muito-longo/" * 12 + " e o motivo. " * 9
        for scale in (1, 1.25, 1.5, 2):
            window = self.open(scale)
            window.items = [dict(id=key, nome=name, estado=state, rotulo="Falhou às 22h40 " * 6, botao="pasta", pasta="x", texto=long)
                            for (key, name), state in zip(launcher.NAMES.items(), ("erro", "aviso", "erro"))]
            window.items += [dict(id="nova", nome="Parte nova", estado=state, texto=long, dica=long) for state in ("em_dia", "espera", "desligada")]
            self.news(window, [("0.2.0", ["Título comprido " * 20])])
            for size in ((560, 532), (480, 380), (1100, 900)):
                window.size = width, height = tuple(int(value * scale) for value in size)
                for note in ("", "Não deu certo porque " + "o motivo é comprido " * 6):
                    window.note = note
                    for screen in ("mudancas", "inicio"):
                        window.go(screen)
                        window.failed = note
                        window.show()
                        room, where = 2 * scale + 1, (scale, size, screen)  # o Tk conta a ponta das linhas
                        left, top, right, bottom = window.canvas.bbox("all")
                        self.assertTrue(left >= -room and top >= 0 and right <= width + room and bottom <= height + room, (where, window.canvas.bbox("all")))
                        left, top, right, bottom = window.body.bbox("all")
                        self.assertTrue(left >= 0 and top >= -room and right <= width and bottom <= window.span[1] + room, (where, window.body.bbox("all"), window.span))
                        self.assertGreater(window.span[0], 150 * scale, where)

    def test_resizing_redraws_once_and_keeps_the_place(self):
        window = self.open()
        window.size = 500, 400
        self.failing(window, "memoria", "tasks", "docs")
        window.move(30)
        self.assertEqual(window.at, 30)
        with patch.object(window, "show", side_effect=window.show) as show:
            for width in (500, 510, 520):
                window.resized(unittest.mock.Mock(width=width, height=400))
            self.wait(window, lambda: not window.redraw)
        self.assertEqual((show.call_count, window.size, window.at), (1, (520, 400), 30))
        self.assertEqual(window.root.minsize(), (window.px(480), window.px(380)))

    def test_focus_brings_a_hidden_button_into_view(self):
        window = self.open()
        window.size = window.px(480), window.px(380)
        self.failing(window, "memoria", "tasks", "docs")
        for _ in range(4):
            window.walk(1)
        self.assertEqual(window.chosen, "tentar:docs")
        y = window.buttons[window.focus][4]
        self.assertTrue(window.at <= window.px(y) and window.px(y + 32) <= window.at + window.span[0], (window.at, y, window.span))
        window.walk(-1), window.walk(-1)
        self.assertLessEqual(window.at, window.px(window.buttons[window.focus][4]))

    def test_theme_of_the_system_changes_the_open_window(self):
        window = self.open()
        self.assertEqual(window.canvas.cget("bg"), "#131520")
        window.done.put(("tema", "claro", None))
        self.wait(window, lambda: window.theme == "claro")
        self.assertEqual((window.canvas.cget("bg"), window.body.cget("bg")), ("#f2f4fb", "#f2f4fb"))
        self.assertTrue(all(key.endswith("-claro") for key in window.images if isinstance(key, str)))

    def test_round_shows_each_part_as_it_goes(self):
        window = self.open()
        self.failing(window, "tasks")
        window.items[-1].update(estado="desligada")  # o pedido à mão sincroniza o Docs mesmo com o envio automático desligado
        with patch.object(window, "work"), patch.object(launcher, "progress", return_value=(dict(memoria=["parado"], docs=["sem_termos"]), "tasks")):
            window.start()
            self.assertIn("Sincronizando: 0 de 3", self.texts(window))
            self.wait(window, lambda: window.steps[1])
        text = self.texts(window)
        for piece in ("Sincronizando: 2 de 3", "Já terminaram: Memória e Docs.", "Terminou com aviso", "Já terminou", "sincronizando"):
            self.assertIn(piece, text)
        self.assertEqual(self.labels(window), [])

    def test_nothing_to_sync_stops_the_button(self):
        window = self.open()  # nada configurado
        self.assertEqual(self.labels(window), [])
        window.start()
        self.assertEqual(window.busy, ())

    def test_filled_button_goes_to_the_first_part_that_has_one(self):
        window = self.open()
        self.failing(window, "memoria", "tasks")
        window.items[0].update(botao="")
        with patch.object(window, "button", side_effect=window.button) as drawn:
            window.show()
        self.assertEqual([call.args[3] for call in drawn.call_args_list if call.args[6] == "principal"], ["tentar:tasks"])

    def test_folder_that_does_not_open_is_told(self):
        window = self.open()
        window.items = [dict(id="docs", nome="Docs", estado="aviso", rotulo="Falta enviar", botao="pasta", pasta="p", texto="Abra a pasta.")]
        window.show()
        with patch.object(launcher, "open_folder", side_effect=OSError("sumiu")) as opened:
            window.keep("pasta:docs")
            window.press()
        opened.assert_called_once_with("p")
        self.assertIn("Não deu para abrir a pasta: sumiu", " ".join(self.texts(window)))

    def failing(self, window, *names):
        """A mesma situação chegando de novo, como depois de uma leitura."""
        parts = [dict(id=key, nome=name, estado="erro" if key in names else "em_dia", rotulo="Falhou às 22h40", botao="tentar", texto="sem rede", roda=True) for key, name in launcher.NAMES.items()]
        window.items = []
        window.done.put(("situacao", dict(partes=parts, ultima=None), None))
        self.wait(window, lambda: window.items)

    def test_one_warning_fits_without_scrolling(self):
        self.write(memory_root=self.folder("memoria"), tasks=dict(root=self.folder("tasks")), plano=dict(docs=self.folder("docs")))
        self.state(memoria=([], []), tasks=([], []), docs=(["sem_commit"], []))
        window = self.open(1)
        window.size = window.px(560), window.px(532)
        window.show()
        self.assertIn("Falta gravar", self.texts(window))
        self.assertFalse(window.body.find_withtag("barra"))

    def test_keyboard_stays_on_the_same_part_when_the_screen_changes(self):
        window, asked = self.open(), []
        self.failing(window, "tasks", "docs")
        window.keep("tentar:tasks")
        self.assertEqual(window.buttons[window.focus][1], "tentar:tasks")
        self.failing(window, "memoria", "tasks", "docs")
        self.assertEqual(window.buttons[window.focus][1], "tentar:tasks")
        answer = dict(partes=list(window.items), ultima=None)
        with patch.object(launcher, "sync", side_effect=lambda config, chosen: asked.append(chosen) or []), \
                patch.object(launcher, "situation", return_value=answer):
            window.press()
            self.assertIsNone(window.focus)  # parado durante a rodada
            self.wait(window, lambda: not window.busy)
        self.assertEqual((asked, window.buttons[window.focus][1]), ([["tasks"]], "tentar:tasks"))

    def test_old_failure_does_not_come_back_after_a_good_round(self):
        window, seen = self.open(), []
        self.failing(window, "tasks")
        fine = dict(partes=[dict(item, estado="em_dia") for item in window.items], ultima=None)
        show = window.show
        with patch.object(launcher, "sync", return_value=[]), patch.object(launcher, "situation", return_value=fine), \
                patch.object(window, "show", side_effect=lambda: (show(), seen.append(self.texts(window)[0]))):
            window.start()
            self.wait(window, lambda: not window.busy)
        self.assertEqual((set(seen[:-1]), seen[-1]), ({"Sincronizando"}, "Tudo em dia"))

    def test_reason_of_the_wait_is_read_in_full(self):
        window, reason = self.open(), "Falta o primeiro envio, que é feito pela própria memória, e só depois dele a janela sincroniza."
        window.items = [dict(id="memoria", nome="Memória", estado="espera", texto=reason)]
        window.show()
        self.assertIn(reason, " ".join(self.texts(window)))
        self.assertEqual(window.part(dict(window.items[0], texto=""), 0, "", draw=False), 68)  # sem texto, a linha não encolhe

    def test_list_keeps_its_place_and_shows_the_bar_at_once(self):
        window = self.open()
        self.news(window, [("0.%d.0" % number, ["Mudança"]) for number in range(30, 0, -1)])
        window.glide(unittest.mock.Mock(delta=(-600 & 0xFFFF)))
        window.go("mudancas")
        self.assertEqual(window.at, 0)
        _, top, _, bottom = window.body.coords("barra")
        self.assertGreater(bottom - top, 10)
        for _ in range(5):
            window.scroll(unittest.mock.Mock(num=5, delta=0, keysym="??"))
        before = window.at
        window.show()
        self.assertEqual(window.at, before)
        window.glide(unittest.mock.Mock(delta=(-60 & 0xFFFF)))
        self.assertEqual(window.at, before + 60)
        window.move(10 ** 6)
        self.assertAlmostEqual(window.body.coords("barra")[3], window.span[1], delta=2)

    def test_images_of_other_screens_are_released(self):
        window = self.open()
        self.news(window, [("0.2.0", ["Mudança"])])
        window.show()
        start = len(window.images)
        for names in (("tasks",), ("docs", "tasks"), ("memoria",), ()):
            self.failing(window, *names)
            window.go("mudancas")
            window.go("inicio")
        window.items = []
        window.show()
        self.assertLessEqual(len(window.images), start + 3)
        gc.collect()
        known, bound = len(window.root.tk.splitlist(window.root.tk.call("image", "names"))), len(window.body._tclCommands or ())
        for _ in range(20):
            window.show()
        gc.collect()
        self.assertLessEqual(len(window.root.tk.splitlist(window.root.tk.call("image", "names"))), known)
        self.assertEqual(len(window.body._tclCommands or ()), bound)

    def test_wheel_of_the_touchpad_adds_up(self):
        window = self.open()
        self.news(window, [("0.%d.0" % number, ["Mudança"]) for number in range(30, 0, -1)])
        window.go("mudancas")
        for _ in range(12):
            window.scroll(unittest.mock.Mock(num="??", delta=-10, keysym="??"))
        self.assertAlmostEqual(window.at, window.px(44), delta=1)

    def test_development_copy_never_offers_a_version(self):
        window = self.open()
        window.version = "0.0.0"
        window.done.put(("versao", [("0.2.0", ["Mudança"])], None))
        self.wait(window, lambda: window.done.empty())
        self.assertEqual((window.found, window.plugin["estado"]), (None, "lendo"))

    def test_click_released_outside_the_button_does_nothing(self):
        self.write(tasks=dict(root=self.folder("tasks")))
        window = self.open()
        tag = window.buttons[-1][0]
        left, top, right, bottom = window.canvas.bbox(tag)
        self.assertTrue(window.inside(window.canvas, tag, unittest.mock.Mock(x=left + 5, y=top + 5)))
        self.assertFalse(window.inside(window.canvas, tag, unittest.mock.Mock(x=left - 40, y=top + 5)))


if __name__ == "__main__":
    unittest.main()
