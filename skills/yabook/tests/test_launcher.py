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
        self.assertEqual({item["texto"] for item in self.parts().values()}, {"Não configurado neste PC"})

    def test_each_situation(self):
        self.write(memory_root=self.folder("memoria", remote=False), tasks=dict(root=self.folder("tasks")), plano=dict(docs=self.folder("docs")))
        self.assertEqual([item["estado"] for item in self.parts().values()], ["so_neste_pc", "nunca", "nunca"])
        self.state(tasks=(["parado"], ["sem acesso à rede"]), docs=(["sem_termos"], ["baixou 2 commit(s)"]),
                   since={"tasks:parado": (self.now - timedelta(hours=2)).isoformat()})
        found = self.parts()
        self.assertEqual(found["tasks"]["estado"], "aviso")
        self.assertIn("Tasks sem enviar nem receber há 2 h", found["tasks"]["texto"])
        self.assertIn("Sem acesso à rede", found["tasks"]["texto"])
        self.assertEqual(found["docs"]["estado"], "em_dia")
        self.assertIn("Baixou 2 commits", found["docs"]["texto"])
        self.assertEqual(found["docs"]["resumo"], "Baixou 2 commits, sem lista de termos restritos")
        self.assertIn("lista de termos", found["docs"]["nota"])

    def test_short_wait_is_not_an_error(self):
        self.write(tasks=dict(root=self.folder("tasks")), plano=dict(docs=self.folder("docs")))
        self.state(docs=(["ocupado"], []), tasks=(["conflito"], []))
        found = self.parts()
        self.assertEqual((found["docs"]["estado"], found["tasks"]["estado"]), ("espera", "aviso"))

    def test_part_left_out_and_missing_folder(self):
        self.write(memory_root=str(self.base / "sumiu"), tasks=dict(root=self.folder("tasks")), pcs_iguais=dict(repositorios=["memoria"]))
        found = self.parts()
        self.assertEqual((found["tasks"]["estado"], found["tasks"]["texto"]), ("desligada", "Fora da sincronização neste PC"))
        self.assertEqual(found["memoria"]["estado"], "aviso")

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

    def test_part_that_did_not_run_is_not_up_to_date(self):
        self.write(tasks=dict(root=self.folder("tasks")))
        launcher.sync(self.config)
        found = self.parts()["tasks"]
        self.assertEqual((found["estado"], found["texto"]), ("espera", "Não sincronizou: falta dizer na configuração para qual repositório enviar"))

    def test_git_failure_is_not_shown_as_a_choice(self):
        docs = Path(self.folder("docs"))
        (docs / ".git/HEAD").unlink()
        self.write(plano=dict(docs=str(docs)))
        self.assertEqual(self.parts()["docs"]["estado"], "aviso")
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


class WindowTest(Base):
    """A janela de verdade, sem rede e sem aparecer; sem Tk ou sem tela, não roda."""
    def open(self, scale=None):
        try:
            import yabook_janela
            window = yabook_janela.Window(self.config, check=False, scale=scale)
        except Exception as error:
            # no CI, um passo próprio abre uma tela e exige a janela; erro de código nunca vira teste pulado
            if os.environ.get("YABOOK_TESTE_JANELA") or type(error).__name__ not in ("TclError", "ModuleNotFoundError"):
                raise
            self.skipTest("sem janela aqui: %s" % error)
        self.addCleanup(gc.collect)  # roda depois de fechar: o Tk precisa ser solto por quem o abriu
        self.addCleanup(window.close)
        window.root.withdraw()
        self.wait(window, lambda: window.ready)
        return window

    def wait(self, window, ready):
        limit = datetime.now() + timedelta(seconds=20)
        while not ready() and datetime.now() < limit:
            window.root.update()
        self.assertTrue(ready())

    def texts(self, canvas):
        return [canvas.itemcget(item, "text") for item in canvas.find_all() if canvas.type(item) == "text"]

    def labels(self, window):
        return [key for _, key, _ in window.buttons]

    def news(self, window, found):
        window.done.put(("versao", found, None))
        self.wait(window, lambda: window.found)

    def test_only_the_part_that_failed_offers_to_try_again(self):
        self.write(tasks=dict(root=self.folder("tasks")), plano=dict(docs=self.folder("docs")))
        self.state(tasks=(["conflito"], ["sem rede"]), docs=([], []))
        window, asked = self.open(), []
        self.assertEqual(self.labels(window), ["tentar:tasks", "sincronizar"])
        self.assertIn("O Tasks não sincronizou", self.texts(window.canvas))
        with patch.object(launcher, "sync", side_effect=lambda config, chosen: asked.append(chosen) or []):
            window.walk(1)
            window.press()
            self.assertEqual(self.labels(window), [])  # um segundo clique no meio não abre outra rodada
            window.start()
            self.wait(window, lambda: not window.busy)
        self.assertEqual(asked, [["tasks"]])

    def test_situation_that_cannot_be_read_is_told(self):
        self.write(pcs_iguais=dict(repositorios=["outra"]))
        text = " ".join(self.texts(self.open().canvas))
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
        window = self.open()
        for answer, text in ((ValueError("quebrou"), "quebrou"), ([[launcher.BUSY]], "Já há uma sincronização")):
            with patch.object(launcher, "sync", side_effect=answer):
                window.start()
                self.wait(window, lambda: not window.busy)
            self.assertIn(text, " ".join(self.texts(window.canvas)))

    def test_list_of_changes_opens_scrolls_and_closes(self):
        window = self.open()
        self.news(window, [("0.%d.0" % number, ["Mudança %d" % number]) for number in range(30, 0, -1)])
        self.assertEqual(self.labels(window), ["mudancas", "sincronizar"])
        window.go("mudancas")
        self.assertIn("São 30 versões desde a sua.", self.texts(window.canvas))
        self.assertIn("Mudança 1", self.texts(window.list))
        before = window.list.yview()[0]
        window.scroll(unittest.mock.Mock(num=5, delta=0, keysym="??"))
        self.assertGreater(window.list.yview()[0], before)
        window.go("inicio")
        self.assertEqual((window.list, self.labels(window)), (None, ["mudancas", "sincronizar"]))

    def test_nothing_is_drawn_outside_the_window(self):
        """Erro comprido em todas as partes, mais linhas do que as de hoje e tela ampliada."""
        for scale in (1, 1.25, 1.5, 2):
            window = self.open(scale)
            window.items = [dict(id=key, nome=name, estado="aviso", resumo="Falhou às 22h40", texto="C:/caminho/" + "muito-longo/" * 12 + " e o motivo. " * 9)
                            for key, name in launcher.NAMES.items()] + [dict(id="nova", nome="Parte nova", estado=state, texto="Texto " * 40) for state in ("em_dia", "espera")]
            screen_height = patch.object(window.root, "winfo_screenheight", return_value=int(860 * scale))
            screen_height.start()
            self.addCleanup(screen_height.stop)
            self.news(window, [("0.2.0", ["Título comprido " * 20])])
            for screen in ("mudancas", "inicio"):
                window.go(screen)
                width, height = window.size
                left, top, right, bottom = window.canvas.bbox("all")
                room = 2 * scale + 1  # o Tk conta a ponta da linha do rodapé
                self.assertTrue(left >= -room and top >= 0 and right <= width + room and bottom <= height and height <= 750 * scale, (scale, screen, window.canvas.bbox("all"), width, height))

    def failing(self, window, *names):
        """A mesma situação chegando de novo, como depois de uma leitura."""
        parts = [dict(id=key, nome=name, estado="aviso" if key in names else "em_dia", resumo="Nada novo", texto="sem rede") for key, name in launcher.NAMES.items()]
        window.items = []
        window.done.put(("situacao", dict(partes=parts, ultima=None), None))
        self.wait(window, lambda: window.items)

    def test_keyboard_stays_on_the_same_part_when_the_screen_changes(self):
        window, asked = self.open(), []
        self.failing(window, "tasks", "docs")
        window.walk(1)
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
                patch.object(window, "show", side_effect=lambda: (show(), seen.append(self.texts(window.canvas)[0]))):
            window.start()
            self.wait(window, lambda: not window.busy)
        self.assertEqual((set(seen[:-1]), seen[-1]), ({"Sincronizando"}, "Tudo em dia"))

    def test_reason_of_the_wait_is_read_in_full(self):
        window, reason = self.open(), "Não sincronizou: falta dizer na configuração para qual repositório enviar"
        window.items = [dict(id="tasks", nome="Tasks", estado="espera", texto=reason)]
        window.show()
        self.assertIn(reason, " ".join(self.texts(window.canvas)))
        for item in (dict(resumo="em uso", texto=""), dict(texto="")):  # sem texto, a linha não encolhe
            self.assertEqual(window.plan([dict(id="tasks", nome="Tasks", estado="espera", **item)], 6)[0][1], 68)

    def test_list_keeps_its_place_and_shows_the_bar_at_once(self):
        window = self.open()
        self.news(window, [("0.%d.0" % number, ["Mudança"]) for number in range(30, 0, -1)])
        window.go("mudancas")
        _, top, _, bottom = window.list.coords("barra")
        self.assertGreater(bottom - top, 10)
        for _ in range(5):
            window.scroll(unittest.mock.Mock(num=5, delta=0, keysym="??"))
        before = window.list.yview()[0]
        window.show()
        self.assertAlmostEqual(window.list.yview()[0], before, places=3)
        window.glide(unittest.mock.Mock(delta=(-60 & 0xFFFF)))
        self.assertGreater(window.list.yview()[0], before)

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

    def test_click_released_outside_the_button_does_nothing(self):
        window = self.open()
        tag = window.buttons[-1][0]
        left, top, right, bottom = window.canvas.bbox(tag)
        self.assertTrue(window.inside(tag, unittest.mock.Mock(x=left + 5, y=top + 5)))
        self.assertFalse(window.inside(tag, unittest.mock.Mock(x=left - 40, y=top + 5)))

    def test_headline_puts_the_failure_before_the_new_version(self):
        self.open()  # sem Tk, o módulo da tela não abre
        from yabook_janela import headline
        fine, bad, new = dict(nome="Docs", estado="em_dia"), dict(nome="Tasks", estado="aviso"), dict(estado="novidade")
        self.assertEqual(headline(new, [fine, bad], (), True), ("O Tasks não sincronizou", "Docs está em dia."))
        self.assertEqual(headline(new, [fine, dict(fine, nome="Memória")], (), True), ("Há uma versão nova do Plugin", "Docs e Memória estão em dia."))
        self.assertEqual(headline(dict(estado="em_dia"), [fine], (), True)[0], "Tudo em dia")
        self.assertEqual(headline(new, [bad, bad], (), True)[0], "2 partes precisam de atenção")
        for state, text in (("so_neste_pc", "Nada para sincronizar neste PC."), ("espera", "Nenhuma parte está em dia agora."), ("nunca", "Nenhuma parte sincronizou ainda.")):
            self.assertEqual(headline(dict(estado="em_dia"), [dict(nome="Docs", estado=state)], (), True)[1], text)


if __name__ == "__main__":
    unittest.main()
