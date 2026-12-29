"""Memória versionada só neste PC (#976): sem conta, sem `gh`, sem rede e sem autor do Git configurado."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
# Mata o comando de verdade no meio da gravação: o registro já mudou e o histórico ficou pela metade.
KILL = """import os, tempfile
real = tempfile.mkstemp
def mkstemp(*args, **kwargs):
    result = real(*args, **kwargs)
    if os.path.basename(str(kwargs.get("dir") or "")) == "history":
        os._exit(9)
    return result
if os.environ.get("MATAR"):
    tempfile.mkstemp = mkstemp
if os.environ.get("MATAR_INICIO"):  # morre logo depois de gravar o arquivo indicado, no início da base
    replace = os.replace
    def killed(source, target, *args, **kwargs):
        replace(source, target, *args, **kwargs)
        if os.path.basename(str(target)) == os.environ["MATAR_INICIO"]:
            os._exit(9)
    os.replace = killed
if any(os.environ.get(name) for name in ("MATAR_NO_GIT", "EDITAR_NO_GIT", "TROCAR", "SEM_ENVIO")):
    import subprocess
    class Popen(subprocess.Popen):
        def __init__(self, args, *rest, **kwargs):
            words = args if isinstance(args, (list, tuple)) else ()
            if os.environ.get("MATAR_NO_GIT") in words:  # morre logo antes desse comando do Git
                os._exit(9)
            if os.environ.get("SEM_ENVIO") and "publish-background" in words:
                raise OSError("sem processo de envio neste teste")
            if os.environ.get("EDITAR_NO_GIT") and "--diff-filter=U" in words:  # alguém edita com o rebase parado
                with open(os.environ.pop("EDITAR_NO_GIT"), "a", encoding="utf-8") as stream:
                    stream.write("\\n\\n")
            if os.environ.get("TROCAR") and "push" in words:  # o remoto troca entre a conferência e o envio
                old, new = os.environ.pop("TROCAR").split("|")
                os.rename(old, old + "-antigo")
                os.rename(new, old)
            super().__init__(args, *rest, **kwargs)
    subprocess.Popen = Popen
"""


class LocalOnlyTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.base, self.config = self.home / "base", self.home / "config/config.json"
        self.project = self.home / "app"
        self.project.mkdir()
        tools = self.home / "bin"
        tools.mkdir()
        found = shutil.which("git")
        # No Windows, o envio a um remoto em pasta precisa do sh que vem com o Git; o `gh` não mora em nenhuma delas.
        shell = next((folder / "usr/bin" for folder in Path(found).parents if (folder / "usr/bin/sh.exe").exists()), tools)
        path = os.pathsep.join(map(str, (Path(found).parent, shell))) if os.name == "nt" else str(tools)
        if os.name != "nt":
            (tools / "git").symlink_to(found)
        self.assertIsNone(shutil.which("gh", path=path))
        (self.home / "site").mkdir()
        (self.home / "site/sitecustomize.py").write_text(KILL, encoding="utf-8")
        keep = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "YABOOK", "GH_", "GITHUB_"))}
        self.env = dict(keep, PATH=path, HOME=str(self.home), USERPROFILE=str(self.home), YABOOK_CONFIG=str(self.config),
                        YABOOK_QUEUE=str(self.home / "fila"), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=str(self.home / "gitconfig"),
                        PYTHONPATH=str(self.home / "site"), PYTHONUTF8="1")

    def git(self, *args, root=None):
        return subprocess.run(["git", "-C", str(root or self.base), *args], env=self.env, capture_output=True, text=True,
                              encoding="utf-8").stdout.strip()

    def cli(self, *args, code=0, folder=None, **env):
        done = subprocess.run([sys.executable, str(SCRIPTS / "yabook_memory.py"), "--root", str(self.base), *args],
                              env=dict(self.env, **env), capture_output=True, text=True, encoding="utf-8", cwd=folder or self.project)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return json.loads(done.stdout or done.stderr) if done.stdout or done.stderr else {}

    def learn(self, name, code=0, content=None, **env):
        words = ["%s%d" % (name, i) for i in range(5)]
        batch = self.home / ("lote-%s.json" % name)
        batch.write_text(json.dumps(dict(
            learning=dict(source="user_statement", conflicts=[]),
            assessment=dict(verdict="add", reason="r", utility="u", application="a", evidence_status="e"),
            changes=[dict(collection="records", id="pref-" + name, value=dict(
                title=" ".join(words), kind="preference", authority="explicit", scope=["Pessoa"], content=content or "Conteúdo " + name,
                application="Sempre.", state="confirmed", triggers=words,
                evidence=[dict(type="conversation", ref="pessoa", level="statement")]))])), encoding="utf-8")
        return self.cli("learn", "--input", str(batch), "--actor", "teste", code=code, **env)

    def remote(self, name="remoto.git", files=None, link=True):
        """Remoto em pasta; com files, já tem um commit que não é desta base."""
        path = self.home / name
        self.git("init", "-q", "--bare", "-b", "main", str(path), root=self.home)
        if files:
            work = self.home / (name + "-autor")
            work.mkdir()
            self.git("init", "-q", "-b", "main", root=work)
            for file, text in files.items():
                (work / file).write_text(text, encoding="utf-8")
            self.git("add", "-A", root=work)
            self.git("-c", "user.name=Outra", "-c", "user.email=o@x.invalid", "commit", "-q", "-m", "alheio", root=work)
            self.git("push", "-q", str(path), "main", root=work)
            self.assertTrue(self.git("rev-parse", "main", root=path))
        if link:
            self.git("remote", "add", "origin", str(path))
        return path

    def mode(self, value):
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        cfg["learning"]["mode"] = value
        self.config.write_text(json.dumps(cfg), encoding="utf-8")

    def settled(self):
        """Espera o processo de envio aberto pelo learn terminar."""
        limit = time.monotonic() + 45
        while time.monotonic() < limit:
            try:
                if json.loads((self.base / ".yabook-local/publish-resultado.json").read_text(encoding="utf-8"))["pedido"] == (
                        self.base / ".yabook-local/publish-pedido").read_text(encoding="utf-8"):
                    return
            except (OSError, ValueError):
                pass
            time.sleep(0.2)
        self.fail("envio não terminou")

    def records(self):
        return sorted(p.stem for p in (self.base / "records").glob("*.json"))

    def pending(self):
        return (self.base / ".yabook-local/publication.json").exists()

    def test_from_zero_with_a_killed_write(self):
        self.assertIn("bootstrap --configurar", self.cli("bootstrap")["proximo"])
        started = self.cli("bootstrap", "--configurar")  # repetir não refaz nada
        self.assertTrue(started["versionada"])
        self.assertEqual(self.git("ls-tree", "-r", "--name-only", "HEAD").split(), [".gitignore", "memory.json"])
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "1")
        for name in ("alfa", "beta", "gama"):
            publication = self.learn(name)["publication"]
            self.assertEqual(publication["status"], "local_only")
            self.assertIn("Salvo neste PC", publication["situacao"])
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "4")
        self.assertEqual([item["id"] for item in self.cli("search", "beta1 beta2")["results"]], ["pref-beta"])
        self.assertIn("Nada a recuperar", self.cli("recover")["mensagem"])
        self.learn("delta", code=9, MATAR="1")
        self.assertIn("Rode `recover`", self.learn("epsilon", code=1)["error"])
        self.assertEqual(self.cli("recover")["publication"]["status"], "local_only")
        self.assertEqual(self.learn("epsilon")["publication"]["status"], "local_only")
        self.assertEqual(self.records(), ["pref-" + n for n in ("alfa", "beta", "delta", "epsilon", "gama")])
        self.assertEqual((self.git("status", "--porcelain", "-uall"), self.pending()), ("", False))
        self.assertFalse((self.base / ".yabook-local/publish-pedido").exists())  # nenhum processo de envio

    def handmade(self, git=True):
        """Base criada antes: só os arquivos do bootstrap, com `git init` feito à mão ou sem Git."""
        code = "import sys; sys.path.insert(0, sys.argv[1]); from memory_runtime.core import Vault; Vault(sys.argv[2]).bootstrap('demo')"
        subprocess.run([sys.executable, "-c", code, str(SCRIPTS), str(self.base)], check=True, env=self.env)
        self.config.parent.mkdir()
        self.config.write_text(json.dumps(dict(memory_root=str(self.base), learning=dict(mode="automatic"))), encoding="utf-8")
        if git:
            self.git("init", "-q", "-b", "main")

    def test_old_base_without_git_keeps_working(self):
        self.handmade(git=False)
        self.assertIn("sem histórico de versões", self.learn("alfa")["publication"]["situacao"])
        self.assertEqual(self.learn("beta")["publication"]["status"], "local_only")
        self.assertFalse((self.base / ".git").exists())

    def test_git_without_remote_then_linked_later(self):
        self.handmade()
        for name in ("alfa", "beta"):  # caso do diário: a primeira e a segunda gravação eram recusadas
            self.assertEqual(self.learn(name)["publication"]["status"], "local_only")
        remote = self.home / "remoto.git"
        self.git("init", "-q", "--bare", "-b", "main", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.schedule()
        self.assertEqual(self.git("rev-parse", "main", root=remote), self.git("rev-parse", "HEAD"))
        self.assertFalse(self.pending())

    def schedule(self):
        """O que os hooks de início e de fim fazem, esperando o envio no próprio processo."""
        code = ("import sys; sys.path.insert(0, sys.argv[1])\nfrom memory_runtime import publish_worker as w\n"
                "w.launch = lambda *a, **k: w.work(sys.argv[2])\nw.RETRY_DELAYS = ()\nprint(w.schedule(sys.argv[2]))")
        return subprocess.run([sys.executable, "-c", code, str(SCRIPTS), str(self.base)], env=self.env, check=True,
                              capture_output=True, text=True, encoding="utf-8").stdout.strip()

    def test_remote_down_accumulates_and_everything_arrives_when_it_returns(self):
        self.cli("bootstrap", "--configurar")
        remote, away = self.home / "remoto.git", self.home / "fora.git"
        self.git("init", "-q", "--bare", "-b", "main", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.schedule()
        remote.rename(away)
        for name in ("alfa", "beta", "gama"):
            self.assertEqual(self.learn(name)["publication"]["status"], "scheduled")
        self.assertTrue(self.pending())
        away.rename(remote)
        self.schedule()
        limit = time.monotonic() + 45  # o processo de envio aberto pelo learn pode estar entre duas tentativas
        while self.pending() and time.monotonic() < limit:
            time.sleep(0.2)
        self.assertEqual(self.git("rev-parse", "main", root=remote), self.git("rev-parse", "HEAD"))
        self.assertEqual(self.git("rev-list", "--count", "main", root=remote), "4")  # base e três lotes, sem repetir
        self.assertFalse(self.pending())

    def test_foreign_files_never_enter_a_commit(self):
        self.base.mkdir()
        (self.base / "nota.txt").write_text("alheio", encoding="utf-8")
        self.assertIn("pasta nova ou vazia", self.cli("bootstrap", code=1)["error"])
        self.assertFalse((self.base / ".git").exists())
        (self.base / "nota.txt").unlink()
        self.cli("bootstrap", "--configurar")
        (self.base / "nota.txt").write_text("alheio", encoding="utf-8")
        error = self.learn("alfa", code=1)["error"]
        self.assertIn("nota.txt", error)
        self.assertNotIn("nota.txt", self.git("ls-files"))

    def refused_everywhere(self, files, expected):
        """Hook, learn, publish e sync diante de um remoto com outro histórico: nenhum dos dois lados muda."""
        self.cli("bootstrap", "--configurar")
        self.learn("alfa")
        remote = self.remote(files=files)
        theirs, mine = self.git("rev-parse", "main", root=remote), self.git("rev-parse", "HEAD")
        self.schedule()
        self.assertEqual((self.git("rev-parse", "main", root=remote), self.git("rev-parse", "HEAD")), (theirs, mine))
        answer = self.cli("publish", code=1)
        self.assertEqual(answer["status"], "refused")
        for text in (expected, "Nada foi enviado", "git remote set-url origin"):
            self.assertIn(text, answer["motivo"])
        answer = self.cli("sync")
        self.assertIn(expected, json.dumps(answer, ensure_ascii=False))
        self.assertNotIn("mesmos registros", json.dumps(answer, ensure_ascii=False))
        self.assertEqual((self.git("rev-parse", "main", root=remote), self.git("rev-parse", "HEAD")), (theirs, mine))
        self.assertIn(expected, self.learn("beta")["publication"]["aviso"])  # a gravação não trava, e o motivo aparece
        self.assertEqual(self.git("rev-parse", "main", root=remote), theirs)
        self.assertEqual(self.git("rev-parse", "HEAD~1"), mine)  # só o lote novo por cima; nada do outro lado entrou
        self.assertEqual(self.records(), ["pref-alfa", "pref-beta"])

    def test_remote_with_only_a_readme_is_refused(self):
        self.refused_everywhere({"README.md": "projeto"}, "outro conteúdo")

    def test_remote_with_another_memory_base_is_refused(self):
        other = dict(schema_version=2, vault_id="00000000-0000-4000-8000-000000000001", owner="outra", created_at="2026-01-01")
        self.refused_everywhere({"memory.json": json.dumps(other)}, "outra base de memória, de outra")

    def test_losing_the_remote_is_noticed_and_does_not_block(self):
        self.cli("bootstrap", "--configurar")
        self.remote()
        self.schedule()
        self.assertEqual(self.learn("alfa")["publication"]["status"], "scheduled")
        self.settled()
        self.git("remote", "remove", "origin")
        publication = self.learn("beta")["publication"]
        self.assertEqual(publication["status"], "local_only")
        self.assertIn("deixou de ser enviada", publication["situacao"])
        self.cli("publish", "--so-neste-pc")
        self.assertNotIn("deixou de ser", self.learn("gama")["publication"]["situacao"])
        self.assertEqual(self.records(), ["pref-alfa", "pref-beta", "pref-gama"])

    def test_three_simultaneous_writes(self):
        self.cli("bootstrap", "--configurar")
        with ThreadPoolExecutor(3) as pool:
            results = list(pool.map(self.learn, ("alfa", "beta", "gama")))
        self.assertEqual([r["status"] for r in results], ["memory_updated"] * 3)
        self.assertEqual(self.records(), ["pref-alfa", "pref-beta", "pref-gama"])
        self.assertEqual((self.git("status", "--porcelain", "-uall"), self.git("rev-list", "--count", "HEAD")), ("", "4"))

    def test_messages_never_ask_to_remove_records(self):
        self.cli("bootstrap", "--configurar")
        self.learn("alfa")
        (self.base / "records/.writing-abc").write_text("{", encoding="utf-8")
        self.assertEqual(self.learn("beta")["status"], "memory_updated")  # sobra de outra gravação não trava nem é citada
        with (self.base / "records/pref-alfa.json").open("a", encoding="utf-8") as stream:
            stream.write("\n")  # registro mexido por fora, ainda válido
        error = self.learn("gama", code=1)["error"]
        self.assertIn("Repita o comando", error)
        for text in (".writing-", "Tire", "apague"):
            self.assertNotIn(text, error)

    def test_orphan_git_lock_is_named(self):
        self.cli("bootstrap", "--configurar")
        lock = self.base / ".git/index.lock"
        lock.write_text("", encoding="utf-8")
        self.assertIn("index.lock", self.cli("publish", code=1)["mensagem"])  # também sem nada pendente
        self.assertIn("index.lock", self.learn("alfa")["publication"]["reason"])
        recovered = self.cli("recover", code=1)
        self.assertIn("index.lock", recovered["mensagem"])
        self.assertNotIn("Nada a recuperar", recovered["mensagem"])
        self.assertIn("index.lock", self.cli("publish", code=1)["reason"])
        self.assertTrue(lock.exists())  # quem apaga é a pessoa
        lock.unlink()
        self.assertEqual(self.cli("publish")["status"], "local_only")
        self.assertEqual(self.git("status", "--porcelain", "-uall"), "")

    def test_manual_mode_never_makes_the_first_send(self):
        self.cli("bootstrap", "--configurar")
        self.learn("alfa")
        self.mode("manual")
        remote = self.remote()
        self.schedule()
        self.assertEqual(self.git("branch", "--list", root=remote), "")
        self.assertEqual(self.cli("publish")["status"], "published")
        self.assertEqual(self.git("rev-parse", "main", root=remote), self.git("rev-parse", "HEAD"))

    def gh(self, answer):
        """`gh` de mentira, só para responder se o repositório é privado."""
        folder = self.home / "gh"
        first = not folder.exists()
        folder.mkdir(exist_ok=True)
        if os.name == "nt":
            (folder / "gh.cmd").write_text("@echo " + answer + "\n", encoding="utf-8")
        else:
            (folder / "gh").write_text("#!/bin/sh\necho '" + answer + "'\n", encoding="utf-8")
            (folder / "gh").chmod(0o755)
        if first:
            self.env["PATH"] += os.pathsep + str(folder)

    def github(self):
        """Endereço do GitHub que o Git desta máquina de teste resolve para uma pasta: nada sai para a rede."""
        self.cli("bootstrap", "--configurar")
        remote = self.remote(link=False)
        self.git("config", "--global", "url.%s.insteadOf" % remote.as_posix(), "https://github.com/demo/memoria.git")
        self.git("remote", "add", "origin", "https://github.com/demo/memoria.git")
        return remote

    def test_public_github_repository_is_refused(self):
        remote = self.github()
        self.gh('{"private": false}')
        self.schedule()
        answer = self.cli("publish", code=1)
        self.assertIn("é público", answer["motivo"])
        self.assertEqual(self.git("branch", "--list", root=remote), "")

    def sent_while_private(self):
        """Um envio aceito com o repositório privado e um commit novo à espera."""
        remote = self.github()
        self.gh('{"private": true}')
        self.assertEqual(self.cli("publish")["status"], "published")
        self.learn("alfa", SEM_ENVIO="1")
        return remote, self.git("rev-parse", "main", root=remote)

    def test_repository_made_public_later_stops_receiving(self):
        remote, before = self.sent_while_private()
        self.gh('{"private": false}')
        answer = self.cli("publish", code=1)
        self.assertEqual(answer["status"], "refused")
        self.assertIn("é público", answer["motivo"])
        self.assertEqual(self.git("rev-parse", "main", root=remote), before)
        self.gh('{"private": true}')  # voltou a ser privado: o que esperava vai junto
        self.assertEqual(self.cli("publish")["status"], "published")
        self.assertEqual(self.git("rev-parse", "main", root=remote), self.git("rev-parse", "HEAD"))

    def test_private_repository_that_cannot_be_checked_waits(self):
        remote, before = self.sent_while_private()
        self.gh("sem resposta")
        answer = self.cli("publish", code=1)
        self.assertEqual(answer["status"], "pending_push")
        self.assertIn("a última resposta foi que ele era privado", answer["motivo"])
        self.assertEqual(self.git("rev-parse", "main", root=remote), before)

    def test_unknown_destination_that_becomes_public_is_refused(self):
        remote = self.github()
        self.cli("publish")
        before = self.git("rev-parse", "main", root=remote)
        self.learn("alfa", SEM_ENVIO="1")
        self.gh('{"private": false}')
        self.assertEqual(self.cli("publish", code=1)["status"], "refused")
        self.assertEqual(self.git("rev-parse", "main", root=remote), before)

    def test_public_answer_still_counts_when_the_next_check_fails(self):
        remote = self.github()
        self.gh('{"private": false}')
        self.assertEqual(self.cli("publish", code=1)["status"], "refused")  # destino novo
        self.gh("sem resposta")
        answer = self.cli("publish", code=1)
        self.assertEqual(answer["status"], "pending_push")
        self.assertIn("era público", answer["motivo"])
        self.assertEqual(self.git("branch", "--list", root=remote), "")

    def test_public_answer_counts_for_a_destination_already_in_use(self):
        remote = self.github()
        self.cli("publish")  # sem `gh`: enviado sem conferência
        before = self.git("rev-parse", "main", root=remote)
        self.learn("alfa", SEM_ENVIO="1")
        self.gh('{"private": false}')
        self.assertEqual(self.cli("publish", code=1)["status"], "refused")
        self.gh("sem resposta")
        self.assertEqual(self.cli("publish", code=1)["status"], "pending_push")
        self.assertEqual(self.git("rev-parse", "main", root=remote), before)

    def test_same_repository_written_another_way_keeps_the_answer(self):
        remote, before = self.sent_while_private()
        self.gh("sem resposta")
        self.git("config", "--global", "--add", "url.%s.insteadOf" % remote.as_posix(), "https://github.com/Demo/memoria")
        self.git("remote", "set-url", "origin", "https://github.com/Demo/memoria")
        self.assertEqual(self.cli("publish", code=1)["status"], "pending_push")
        self.assertEqual(self.git("rev-parse", "main", root=remote), before)

    def test_background_send_returns_when_the_repository_is_private_again(self):
        remote, before = self.sent_while_private()
        self.gh('{"private": false}')
        self.schedule()
        self.assertEqual(self.git("rev-parse", "main", root=remote), before)
        self.gh('{"private": true}')
        self.schedule()
        self.assertEqual(self.git("rev-parse", "main", root=remote), self.git("rev-parse", "HEAD"))

    def test_unknown_privacy_is_said(self):
        remote = self.github()
        self.assertIn("Não consegui conferir se https://github.com/demo/memoria.git é privado", self.cli("publish")["aviso"])
        self.assertEqual(self.git("rev-parse", "main", root=remote), self.git("rev-parse", "HEAD"))

    def test_fetch_before_the_first_send_does_not_hide_it(self):
        self.cli("bootstrap", "--configurar")
        remote = self.remote()
        self.git("push", "-q", "origin", "main")
        self.learn("alfa", YABOOK_CONFIG=str(self.config))
        self.settled()
        self.git("commit", "-q", "--allow-empty", "-m", "por fora")
        self.git("fetch", "-q", "origin")
        self.assertEqual(self.cli("publish")["status"], "published")
        self.assertEqual(self.git("rev-parse", "main", root=remote), self.git("rev-parse", "HEAD"))
        self.assertEqual(self.cli("publish")["status"], "unchanged")

    def test_losing_the_remote_again_is_noticed_again(self):
        self.cli("bootstrap", "--configurar")
        remote = self.remote()
        self.cli("publish")
        self.git("remote", "remove", "origin")
        self.cli("publish", "--so-neste-pc")
        self.git("remote", "add", "origin", str(remote))  # o mesmo endereço volta a ser usado
        self.schedule()
        self.git("remote", "remove", "origin")
        self.assertIn("deixou de ser enviada", self.learn("alfa")["publication"]["situacao"])

    def swapped(self, branch):
        """O remoto já usado vira outro projeto entre a conferência e o envio."""
        self.cli("bootstrap", "--configurar")
        remote = self.remote()
        self.cli("publish")
        self.git("commit", "-q", "--allow-empty", "-m", "mais um")
        other = self.remote("outro.git", files={"README.md": "projeto"}, link=False)
        if branch != "main":
            self.git("branch", "-m", "main", branch, root=other)
        theirs, mine = self.git("rev-parse", branch, root=other), self.git("rev-parse", "HEAD")
        answer = self.cli("publish", code=1, TROCAR="%s|%s" % (remote, other))
        self.assertEqual(answer["status"], "refused")
        self.assertIn("outro conteúdo", answer["motivo"])
        self.assertEqual(self.git("for-each-ref", "--format=%(refname:short) %(objectname)", root=remote), branch + " " + theirs)
        self.assertEqual(self.git("rev-parse", "HEAD"), mine)

    def test_remote_swapped_before_the_push(self):
        self.swapped("main")

    def test_remote_swapped_for_a_project_with_another_branch(self):
        self.swapped("trunk")

    def second_machine(self, name):
        """Outra máquina com a mesma base publica um registro antes; os dois lados mexem nas mesmas visões."""
        self.cli("bootstrap", "--configurar")
        self.learn("alfa")
        self.remote()
        self.cli("publish")
        here, self.base = self.base, self.home / "outra"
        self.git("clone", "-q", str(self.home / "remoto.git"), str(self.base), root=self.home)
        config = self.home / "outra.json"
        config.write_text(json.dumps(dict(memory_root=str(self.base), learning=dict(mode="automatic"))), encoding="utf-8")
        self.learn("beta", YABOOK_CONFIG=str(config), SEM_ENVIO="1")
        self.cli("publish", YABOOK_CONFIG=str(config))
        self.base = here
        self.learn(name, content="Conteúdo deste PC", SEM_ENVIO="1")

    def interrupted_join(self, command):
        self.second_machine("gama")
        mine = self.git("rev-parse", "HEAD")
        self.cli("publish", code=9, MATAR_NO_GIT=command)
        for args in (("publish",), ("sync",)):
            error = self.cli(*args, code=1)["error"]
            self.assertIn("rode `recover`", error)
            self.assertNotIn("git push", error)
        self.assertIn("rode `recover`", self.learn("delta", code=1)["error"])
        self.git("cat-file", "-e", mine)
        self.assertEqual(self.cli("recover")["status"], "recovered")
        self.assertEqual(self.git("branch", "--show-current"), "main")
        self.assertEqual(self.learn("delta", SEM_ENVIO="1")["status"], "memory_updated")
        self.cli("publish", code=0)
        self.assertEqual(self.records(), ["pref-alfa", "pref-beta", "pref-delta", "pref-gama"])
        self.assertEqual(self.git("status", "--porcelain", "-uall"), "")
        self.assertEqual(self.git("rev-parse", "main", root=self.home / "remoto.git"), self.git("rev-parse", "HEAD"))

    def test_killed_in_the_middle_of_the_rebase(self):
        self.interrupted_join("--diff-filter=U")

    def test_killed_after_the_rebase_before_recording_it(self):
        self.interrupted_join("docs: regenera visões após sincronizar memória")

    def recovered(self, name):
        """Conteúdo do arquivo na cópia feita antes de desfazer."""
        return [path.read_text(encoding="utf-8") for path in (self.base / ".yabook-local/recuperado").glob("*/" + name)]

    def test_edit_after_the_stop_is_copied_before_undoing(self):
        self.second_machine("gama")
        self.cli("publish", code=9, MATAR_NO_GIT="--diff-filter=U")
        record = self.base / "records/pref-alfa.json"
        edited = record.read_text(encoding="utf-8") + "\n"
        record.write_text(edited, encoding="utf-8")
        answer = self.cli("recover")["mensagem"]
        self.assertEqual(self.recovered("records/pref-alfa.json"), [edited])
        self.assertIn("recuperado", answer)
        self.assertNotIn("nenhuma gravação se perdeu", answer)

    def stopped_join(self, name="gama"):
        self.second_machine(name)
        before = self.git("rev-parse", "HEAD")
        self.cli("publish", code=9, MATAR_NO_GIT="--diff-filter=U")
        return before

    def test_commit_skipped_by_the_person_is_kept_in_a_reference(self):
        before = self.stopped_join()
        self.git("rebase", "--skip")
        self.assertNotIn("pref-gama", self.records())
        answer = self.cli("recover")["mensagem"]
        self.assertEqual(self.git("for-each-ref", "--format=%(objectname)", "refs/yabook/recuperado"), before)
        self.assertIn("refs/yabook/recuperado", answer)
        self.assertNotIn("nenhuma gravação se perdeu", answer)
        self.assertTrue(self.git("show", before + ":records/pref-gama.json"))

    def test_commit_already_in_the_remote_is_not_a_loss(self):
        self.second_machine("gama")
        other = self.home / "outra"  # a outra máquina já publicou o mesmo lote, e depois mexeu de novo nele
        self.git("fetch", "-q", str(self.base), "main", root=other)
        self.git("checkout", "FETCH_HEAD", "--", "records/pref-gama.json", "history", root=other)
        self.git("commit", "-q", "-m", "mesmo lote", root=other)
        record = other / "records/pref-gama.json"
        record.write_text(record.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.git("commit", "-q", "-am", "mexe de novo", root=other)
        self.git("push", "-q", "origin", "main", root=other)
        self.cli("publish", code=9, MATAR_NO_GIT="--diff-filter=U")
        self.git("rebase", "--skip")
        answer = self.cli("recover")
        self.assertIn("nenhuma gravação se perdeu", answer["mensagem"])
        self.assertEqual(self.git("for-each-ref", "refs/yabook/recuperado"), "")
        self.assertIn("pref-gama", self.records())

    def test_place_of_the_copy_is_said_even_when_the_publication_fails(self):
        self.stopped_join()
        record = self.base / "records/pref-alfa.json"
        record.write_text(record.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        (self.base / "records/nota.txt").write_text("da pessoa", encoding="utf-8")
        answer = self.cli("recover", code=1)
        self.assertIn("recuperado", answer["mensagem"])
        self.assertIn("nota.txt", answer["publication"]["error"])
        self.assertEqual(len(self.recovered("records/pref-alfa.json")), 1)

    def test_change_of_history_is_said_even_when_the_publication_fails(self):
        self.stopped_join()
        self.git("checkout", "--theirs", "--", "views")
        self.git("add", "-A", "--", "views")
        self.git("-c", "core.editor=:", "rebase", "--continue")
        self.git("commit", "-q", "--allow-empty", "-m", "próprio")
        answer = self.cli("recover", code=1)
        self.assertIn("O histórico mudou por fora", answer["mensagem"])
        self.assertTrue(answer["publication"]["error"])

    def test_end_of_the_turn_does_not_wait_for_another_write(self):
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(sys.path.remove, str(SCRIPTS))
        from memory_runtime.core import Vault
        self.cli("bootstrap", "--configurar")
        self.git("remote", "add", "origin", str(self.home / "fora"))
        self.learn("alfa", SEM_ENVIO="1")
        self.git("remote", "remove", "origin")
        code = "import sys; sys.path.insert(0, sys.argv[1])\nfrom memory_runtime.publish_worker import schedule\nschedule(sys.argv[2])"
        with Vault(self.base).writing():  # outra gravação em curso
            subprocess.run([sys.executable, "-c", code, str(SCRIPTS), str(self.base)], env=self.env, check=True, timeout=14)
        self.assertTrue(self.pending())
        self.schedule()
        self.assertFalse(self.pending())

    def test_file_deleted_after_the_stop_comes_back_and_is_named(self):
        self.stopped_join()
        (self.base / "records/pref-alfa.json").unlink()
        answer = self.cli("recover")["mensagem"]
        self.assertIn("records/pref-alfa.json", answer)
        self.assertNotIn("arquivos copiados", answer)
        self.assertFalse((self.base / ".yabook-local/recuperado").exists())
        self.assertIn("pref-alfa", self.records())

    def test_file_in_the_way_of_undoing_is_named(self):
        self.stopped_join()
        self.git("rm", "-q", "--cached", "records/pref-gama.json")  # sai do Git e fica na pasta: o Git não passa por cima dele
        answer = self.cli("recover", code=1)
        self.assertEqual(answer["status"], "blocked")
        self.assertIn("records/pref-gama.json", answer["mensagem"])
        self.assertTrue((self.base / "records/pref-gama.json").exists())

    def test_edit_stays_when_the_copy_fails(self):
        self.second_machine("gama")
        self.cli("publish", code=9, MATAR_NO_GIT="--diff-filter=U")
        record = self.base / "records/pref-alfa.json"
        edited = record.read_text(encoding="utf-8") + "\n"
        record.write_text(edited, encoding="utf-8")
        (self.base / ".yabook-local/recuperado").write_text("no lugar da pasta", encoding="utf-8")
        self.assertEqual(self.cli("recover", code=1)["status"], "blocked")
        self.assertEqual(record.read_text(encoding="utf-8"), edited)
        self.assertTrue((self.base / ".git/rebase-merge").exists())

    def test_commit_after_the_stop_is_kept_in_a_reference(self):
        self.second_machine("gama")
        self.cli("publish", code=9, MATAR_NO_GIT="--diff-filter=U")
        self.git("checkout", "--theirs", "--", "views")
        self.git("add", "-A", "--", "views")
        self.git("-c", "core.editor=:", "commit", "-q", "-m", "resolvido pela pessoa")
        self.git("commit", "-q", "--allow-empty", "-m", "próprio")
        made = self.git("rev-parse", "HEAD")
        answer = self.cli("recover")["mensagem"]
        self.assertEqual(self.git("for-each-ref", "--format=%(objectname)", "refs/yabook/recuperado"), made)
        self.assertIn("refs/yabook/recuperado", answer)
        self.assertNotIn("nenhuma gravação se perdeu", answer)

    def test_resolution_continued_by_the_person_is_kept(self):
        self.second_machine("beta")  # o mesmo registro nos dois lados
        self.cli("publish", code=9, MATAR_NO_GIT="--diff-filter=U")
        record = self.base / "records/pref-beta.json"
        self.git("checkout", "--theirs", "--", ".")
        resolved = json.dumps(dict(json.loads(record.read_text(encoding="utf-8")), content="Resolvido à mão"), ensure_ascii=False)
        record.write_text(resolved, encoding="utf-8")
        self.git("add", "-A")
        todo = self.base / ".git/rebase-merge/git-rebase-todo"
        todo.write_text("break\n" + todo.read_text(encoding="utf-8"), encoding="utf-8")  # há outro passo depois deste
        self.git("-c", "core.editor=:", "rebase", "--continue")
        self.assertTrue((self.base / ".git/rebase-merge").exists())
        self.assertNotIn("nenhuma gravação se perdeu", self.cli("recover")["mensagem"])
        saved = self.git("for-each-ref", "--format=%(objectname)", "refs/yabook/recuperado")
        self.assertIn("Resolvido à mão", self.git("show", saved + ":records/pref-beta.json"))

    def test_rebase_of_the_person_is_not_taken_as_ours(self):
        self.second_machine("beta")
        self.cli("publish", code=9, MATAR_NO_GIT="rebase")  # a marca foi gravada e o nosso rebase nem começou
        self.git("rebase", "origin/main")
        record = self.base / "records/pref-beta.json"
        record.write_text("resolvido pela pessoa", encoding="utf-8")
        self.assertIn("não foi iniciado pela memória", self.cli("recover", code=1)["mensagem"])
        self.assertEqual(record.read_text(encoding="utf-8"), "resolvido pela pessoa")

    def test_edit_during_a_record_conflict_is_copied_before_undoing(self):
        self.second_machine("beta")
        answer = self.cli("publish", code=1, EDITAR_NO_GIT=str(self.base / "records/pref-alfa.json"))
        self.assertEqual(answer["reconcile"]["status"], "conflict")
        self.assertIn("recuperado", answer["reconcile"]["copia"])
        self.assertTrue(self.recovered("records/pref-alfa.json")[0].endswith("\n\n"))

    def test_rebase_opened_by_the_person_is_only_explained(self):
        self.second_machine("gama")
        self.git("fetch", "-q", "origin")
        self.git("commit", "-q", "--allow-empty", "-m", "por fora")
        self.git("-c", "core.editor=:", "rebase", "--exec", "exit 1", "HEAD~1")
        folder = self.base / ".git/rebase-merge"
        self.assertTrue(folder.exists())
        for args in (("recover",), ("publish",), ("sync",)):
            answer = json.dumps(self.cli(*args, code=1), ensure_ascii=False)
            self.assertIn("não foi iniciado pela memória", answer)
        self.assertTrue(folder.exists())

    def test_push_address_is_the_one_checked(self):
        self.cli("bootstrap", "--configurar")
        self.remote()
        foreign = self.remote("alheio.git", files={"README.md": "projeto"}, link=False)
        self.git("branch", "-m", "main", "trunk", root=foreign)
        theirs = self.git("for-each-ref", root=foreign)
        self.git("remote", "set-url", "--push", "origin", str(foreign))
        answer = self.cli("publish", code=1)
        self.assertEqual(answer["status"], "refused")
        self.assertIn("alheio.git", answer["motivo"])
        self.assertEqual(self.git("for-each-ref", root=foreign), theirs)

    def test_public_push_address_is_refused(self):
        remote = self.github()
        self.gh('{"private": false}')
        self.git("remote", "set-url", "origin", str(remote))
        self.git("remote", "set-url", "--push", "origin", "https://github.com/demo/memoria.git")
        self.assertIn("é público", self.cli("publish", code=1)["motivo"])
        self.assertEqual(self.git("branch", "--list", root=remote), "")

    def test_waiting_for_another_write_ends_before_the_terminal_does(self):
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(sys.path.remove, str(SCRIPTS))
        from memory_runtime import core
        self.assertLessEqual(core.WRITE_WAIT, 75)  # o terminal do agente corta em 120 s; sobra tempo para gravar
        self.cli("bootstrap", "--configurar")
        with core.Vault(self.base).writing():
            with self.assertRaisesRegex(ValueError, "repita o comando"):
                with core.Vault(self.base).writing(timeout=0.2):
                    self.fail("duas gravações ao mesmo tempo")

    def test_commit_made_by_the_person_waits_for_publish(self):
        self.cli("bootstrap", "--configurar")
        remote = self.remote()
        self.schedule()
        sent = self.git("rev-parse", "HEAD")
        self.git("commit", "-q", "--allow-empty", "-m", "da pessoa")
        self.schedule()
        self.assertEqual(self.git("rev-parse", "main", root=remote), sent)
        self.assertEqual(self.cli("publish")["status"], "published")
        self.assertEqual(self.git("rev-parse", "main", root=remote), self.git("rev-parse", "HEAD"))

    def test_base_without_git_gets_versions(self):
        self.handmade(git=False)
        self.assertIn("`bootstrap`", self.learn("alfa")["publication"]["situacao"])
        (self.base / "nota.txt").write_text("alheio", encoding="utf-8")
        self.assertIn("nota.txt", self.cli("bootstrap", code=1)["error"])
        (self.base / "nota.txt").unlink()
        self.assertTrue(self.cli("bootstrap")["versionada"])
        self.assertIn("records/pref-alfa.json", self.git("ls-files").split())
        self.learn("beta")
        self.assertEqual((self.git("status", "--porcelain", "-uall"), self.git("rev-list", "--count", "HEAD")), ("", "2"))

    def test_interrupted_bootstrap_is_completed_by_repeating(self):
        self.cli("bootstrap", code=9, MATAR_INICIO="memory.json")
        self.assertFalse((self.base / ".gitignore").exists())
        self.assertTrue(self.cli("bootstrap", "--configurar")["versionada"])
        self.assertEqual(self.git("ls-files").split(), [".gitignore", "memory.json"])
        self.assertEqual(self.learn("alfa")["publication"]["status"], "local_only")

    def test_leftover_from_before_the_base_file_is_ours(self):
        self.base.mkdir()
        (self.base / ".writing-abc").write_text("{", encoding="utf-8")
        self.assertTrue(self.cli("bootstrap")["versionada"])

    def test_other_owner_says_what_to_inform(self):
        self.cli("bootstrap", "--owner", "ana")
        self.assertIn("--owner ana", self.cli("bootstrap", "--owner", "bia", code=1)["error"])
        self.assertEqual(self.cli("bootstrap")["owner"], "ana")  # sem --owner, vale o dono da base

    def test_project_knowledge_on_a_new_installation(self):
        self.cli("bootstrap", "--configurar")
        batch = self.home / "conhecimento.json"
        batch.write_text(json.dumps(dict(
            learning=dict(source="development", conflicts=[]),
            assessment=dict(verdict="add", reason="r", utility="u", application="a", evidence_status="e"),
            changes=[dict(collection="records", id="fato", value=dict(
                title="Fila do pedido espera a trava", kind="knowledge", scope=["Demo", "App"], content="A fila espera a trava.",
                application="Ao mexer na fila.", state="confirmed", triggers=["fila travada", "pedido parado", "espera da trava"],
                evidence=[dict(type="test", ref="teste", level="automated")]))])), encoding="utf-8")
        blocked = self.cli("learn", "--input", str(batch), "--actor", "teste")
        self.assertEqual(blocked["status"], "pending_review")
        self.assertIn('bootstrap --projeto "Demo/App"', blocked["proximo"])
        self.cli("discard", blocked["proposal"])
        self.assertEqual(self.cli("bootstrap", "--projeto", "Demo/App", "--pasta", str(self.project))["projeto"]["escopo"], ["Demo", "App"])
        self.assertEqual(self.cli("learn", "--input", str(batch), "--actor", "teste")["status"], "memory_updated")
        self.assertIn("já é o projeto Demo/App", self.cli("bootstrap", "--projeto", "Demo/Outro", code=1)["error"])


if __name__ == "__main__":
    unittest.main()
