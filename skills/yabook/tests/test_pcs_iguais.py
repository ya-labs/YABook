"""PCs iguais (#1012): dois computadores fictícios e um remoto local para cada repositório, sem rede e sem agendador real."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import docs_guard
import scheduler
import yabook_pcs as pcs
import yabook_tasks
from memory_runtime.core import Vault
from memory_runtime.file_lock import file_lock
from memory_runtime.gitstore import apply_and_publish, publish, reconcile
from tasks_runtime import precommit_hook, processes
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV

REPOS = ("tasks", "memoria", "docs")
TOKEN = "glpat-" + "a1B2c3D4e5F6g7H8i9J0k1"  # montado aqui para o filtro não achar uma chave neste arquivo
# Guarda cada chamada; `consulta` diz o que responder à leitura do que já existe.
FAKE = """import json, pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
if "/XML" in args:
    args.append(pathlib.Path(args[args.index("/XML") + 1]).read_text(encoding="utf-16"))
text = sys.stdin.read() if args == ["-"] else None
with open(here / "chamadas.jsonl", "a", encoding="utf-8") as stream:
    stream.write(json.dumps([args, text]) + "\\n")
answer = here / "consulta.json"
if args and args[0] in ("/Query", "-l") and answer.exists():
    code, out, err = json.loads(answer.read_text(encoding="utf-8"))
    sys.stdout.write(out); sys.stderr.write(err); sys.exit(code)
"""


def git(folder, *args, check=True):
    result = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, encoding="utf-8")
    if check and result.returncode:
        raise AssertionError(result.stderr)
    return result.stdout.strip()


def tree(folder):
    return {path.relative_to(folder).as_posix(): (path.stat().st_mtime_ns, path.read_bytes())
            for path in sorted(Path(folder).rglob("*")) if path.is_file()}


class PcsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Monta os repositórios uma vez; cada teste usa uma cópia, com os remotos em caminho relativo."""
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(temporary.cleanup)
        environment = patch.dict(os.environ, GIT_ENV)
        environment.start()
        cls.addClassCleanup(environment.stop)
        cls.model = Path(temporary.name).resolve() / "modelo"
        home = cls.model / "casa"
        scaffold(home / "tasks")
        Tasks(TaskStore(home / "tasks"), dict(machine="casa")).add("tarefa", "Agenda", size=1)
        Vault(home / "memoria").bootstrap("demo")
        for name in ("docs/README.md", "docs/plano.md"):
            (home / name).parent.mkdir(parents=True, exist_ok=True)
            (home / name).write_text("original\n", encoding="utf-8", newline="\n")
        for name in REPOS:
            (cls.model / "remoto").mkdir(exist_ok=True)
            git(cls.model / "remoto", "init", "-q", "--template=", "--bare", "-b", "main", name + ".git")
            git(home / name, "init", "-q", "--template=", "-b", "main")
            git(home / name, "remote", "add", "origin", "../../remoto/%s.git" % name)
            git(home / name, "add", "-A")
            git(home / name, "commit", "-qm", "inicio")
            git(home / name, "push", "-q", "-u", "origin", "main")
        shutil.copytree(home, cls.model / "trabalho")

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve() / "base"
        self.home, self.work = self.base / "casa", self.base / "trabalho"
        self.agents = self.base / "agentes"
        settings = dict(HOME=str(self.agents), USERPROFILE=str(self.agents), CODEX_HOME=str(self.agents / ".codex"),
                        CLAUDE_CONFIG_DIR=str(self.agents / ".claude"), YABOOK_CONFIG=str(self.base / "config.json"))
        for item in (patch.dict(os.environ, settings),
                     patch("tasks_runtime.remote.url", side_effect=lambda name: "../../remoto/%s.git" % name.split("/")[1]),
                     patch.object(pcs, "_slug", return_value="org/docs"), patch.object(pcs, "QUIET", 0, create=True),
                     patch("tasks_runtime.remote.info", side_effect=lambda name: self.answer)):
            item.start()
            self.addCleanup(item.stop)
        self.now, self.answer = datetime.now().astimezone(), dict(private=True)

    def use(self, *names):
        """Copia só os repositórios do teste e aponta a configuração dos dois PCs para eles."""
        self.names = names
        self.base.mkdir()
        (self.base / "lista.txt").write_text("empresa-ficticia\n", encoding="utf-8")
        for name in names:
            for machine in (self.home, self.work):
                shutil.copytree(self.model / machine.name / name, machine / name)
            shutil.copytree(self.model / "remoto" / (name + ".git"), self.base / "remoto" / (name + ".git"))
        for machine in (self.home, self.work):
            self.configure(machine)

    def config(self, machine):
        return machine / "config" / "config.json"

    def configure(self, machine, **options):
        path = self.config(machine)
        path.parent.mkdir(exist_ok=True)
        terms = options.pop("terms", self.base / "lista.txt")
        value = dict(pcs_iguais=dict(dict(ligado=True), **options), plano=dict(docs=str(machine / "docs")))
        if "tasks" in self.names:
            value["tasks"] = dict(root=str(machine / "tasks"), machine=machine.name, repository="org/tasks")
        if "memoria" in self.names:
            value["memory_root"] = str(machine / "memoria")
        value.setdefault("tasks", dict(machine=machine.name))["terms"] = str(terms)
        path.write_text(json.dumps(value), encoding="utf-8")

    def round(self, machine, minutes=0, **options):
        return pcs.round_once(self.config(machine), now=self.now + timedelta(minutes=minutes), **options)

    def situation(self, machine, minutes=0):
        return pcs.situation(machine / "tasks", self.now + timedelta(minutes=minutes))

    def commit(self, folder, name="plano.md", text="novo\n"):
        (folder / name).write_text(text, encoding="utf-8", newline="\n")
        git(folder, "add", "-A")
        git(folder, "commit", "-qm", "docs: " + name)
        return git(folder, "rev-parse", "HEAD")

    def news(self, repository, **options):
        """Novidade enviada pelo trabalho, à espera de casa."""
        head = self.commit(self.work / repository, **options)
        git(self.work / repository, "push", "-q")
        return head

    def head(self, machine, name):
        return git(machine / name, "rev-parse", "HEAD")

    def learn(self, machine, identifier, content="c"):
        vault = Vault(machine / "memoria")
        entry = dict(id=identifier, title="Registro", scope=["Demo"], content=content, application="Investigar", state="hypothesis")
        assessment = dict(verdict="add", reason="r", utility="u", application="a", evidence_status="e",
                          learning=dict(execution="automatic"))
        proposal = vault.prepare([dict(collection="records", id=identifier, value=entry)], assessment, "teste")
        apply_and_publish(vault, proposal["id"], proposal["approval_hash"], automatic=True, publish_now=False)

    # Dados
    def test_news_of_one_machine_reach_the_other_in_the_three_repositories(self):
        self.use("tasks", "memoria", "docs")
        Tasks(TaskStore(self.work / "tasks"), dict(machine="trabalho")).add("tarefa", "Do trabalho", size=1)
        self.learn(self.work, "R1")
        head = self.commit(self.work / "docs")
        self.assertEqual(self.round(self.work), ["Memória: atualizada", "Docs: enviou 1 commit(s)", "Tasks: atualizado"])
        self.assertEqual(self.round(self.home), ["Memória: atualizada", "Docs: baixou 1 commit(s)", "Tasks: atualizado"])
        self.assertIn("Do trabalho", [item["data"]["titulo"] for item in TaskStore(self.home / "tasks").list()])
        self.assertTrue((self.home / "memoria/records/R1.json").is_file())
        self.assertEqual(self.head(self.home, "docs"), head)
        self.round(self.work, minutes=5)
        line = "Casa em dia às {0} · Trabalho em dia às {0}".format(self.now.strftime("%Hh%M"))
        self.assertEqual(self.situation(self.work), [line])  # sem avançar o relógio: perto da meia-noite viraria "de ontem"
        self.assertEqual(self.round(self.home, minutes=10), [])  # sem novidade, nada é feito nem gravado

    def test_both_machines_write_memory_and_situation_without_conflict(self):
        self.use("tasks", "memoria")
        self.learn(self.work, "R1")
        self.learn(self.home, "R2")
        self.round(self.work)
        self.round(self.home)
        self.round(self.work, minutes=5)
        for machine in (self.home, self.work):
            self.assertEqual({path.stem for path in (machine / "memoria/records").glob("R*.json")}, {"R1", "R2"})
            self.assertEqual({path.stem for path in (machine / "tasks/situacao").glob("*.json")}, {"casa", "trabalho"})

    def test_conflict_stops_only_that_repository_and_is_shown(self):
        self.use("tasks", "memoria", "docs")
        card = next((self.home / "tasks/tarefas").glob("*.md")).stem
        for machine, text in ((self.work, "Publicar"), (self.home, "Testar")):
            Tasks(TaskStore(machine / "tasks"), dict(machine=machine.name)).edit(card, dict(proximo_passo=text))
            self.learn(machine, "R1", text)
        self.round(self.work)
        head = self.news("docs")
        lines = self.round(self.home)
        self.assertIn("Tasks com conflito para resolver", lines)
        self.assertIn("Memória com conflito para resolver", lines)
        self.assertEqual(self.head(self.home, "docs"), head)
        self.assertEqual(TaskStore(self.home / "tasks").get(card)["data"]["proximo_passo"], "Testar")
        self.assertIn("Testar", (self.home / "memoria/records/R1.json").read_text(encoding="utf-8"))
        self.assertIn("Casa: Memória com conflito para resolver; Tasks com conflito para resolver", self.situation(self.home)[0])

    def test_docs_changed_on_both_sides_waits_without_a_commit(self):
        self.use("docs")
        self.news("docs")
        head = self.commit(self.home / "docs", "README.md")
        self.assertIn("Docs mudou nos dois PCs e falta juntar", self.round(self.home))
        self.assertEqual((self.head(self.home, "docs"), git(self.home / "docs", "status", "--porcelain")), (head, ""))

    def test_uncommitted_docs_are_never_committed_and_warn_after_half_an_hour(self):
        self.use("docs")
        git(self.home / "docs", "config", "merge.autoStash", "true")
        self.news("docs")
        page = self.home / "docs/plano.md"
        page.write_text("aberto em casa\n", encoding="utf-8")
        head = self.head(self.home, "docs")
        self.assertEqual(self.round(self.home), [])
        self.assertEqual(self.round(self.home, minutes=40), ["Docs parado há 40 min: alteração sem commit"])
        self.assertEqual((self.head(self.home, "docs"), page.read_text(encoding="utf-8")), (head, "aberto em casa\n"))
        self.assertEqual(git(self.home / "docs", "stash", "list"), "")
        git(self.home / "docs", "checkout", "-q", "--", "plano.md")
        self.assertEqual(self.round(self.home, minutes=45), ["Docs: baixou 1 commit(s)"])

    def test_uncommitted_page_that_did_not_change_elsewhere_does_not_block(self):
        self.use("docs")
        head = self.news("docs")
        (self.home / "docs/README.md").write_text("aberto\n", encoding="utf-8")
        self.assertEqual(self.round(self.home), ["Docs: baixou 1 commit(s)"])
        self.assertEqual((self.head(self.home, "docs"), git(self.home / "docs", "status", "--porcelain")), (head, "M README.md"))

    def test_docs_in_use_wait_before_receiving(self):
        self.use("docs")
        head, folder = self.news("docs"), self.home / "docs"
        page, index, before = folder / "README.md", folder / ".git/index", self.head(self.home, "docs")
        page.write_text("aberto agora", encoding="utf-8")
        old = datetime.now().timestamp() - 600
        with patch.object(pcs, "QUIET", 180):
            os.utime(index, (old, old))
            self.assertEqual((self.round(self.home), self.head(self.home, "docs")), ([], before))  # página gravada há pouco
            os.utime(page, (old, old))
            index.touch()
            self.assertEqual((self.round(self.home), self.head(self.home, "docs")), ([], before))  # commit feito há pouco
            self.assertEqual(self.round(self.home, minutes=31), ["Docs sem baixar há 31 min: a pasta está em uso"])
            os.utime(index, (old, old))
            with open(folder / ".git/yabook.lock", "a+") as stream, file_lock(stream):
                self.assertEqual((self.round(self.home), self.head(self.home, "docs")), ([], before))  # o quadro está gravando
            self.assertEqual((self.round(self.home), self.head(self.home, "docs")), (["Docs: baixou 1 commit(s)"], head))

    def test_receiving_stopped_by_a_direct_commit_is_completed_later(self):
        self.use("docs")
        head, folder = self.news("docs"), self.home / "docs"
        lock = folder / ".git/refs/heads/main.lock"  # o `git commit` de outro chat, que não conhece a nossa trava
        lock.touch()
        self.round(self.home)
        self.assertEqual((folder / "plano.md").read_text(encoding="utf-8"), "novo\n")  # arquivos já trocados, sem o commit
        lock.unlink()
        self.assertEqual(self.round(self.home), ["Docs: baixou 1 commit(s)"])
        self.assertEqual((self.head(self.home, "docs"), git(folder, "status", "--porcelain")), (head, ""))

    def test_without_network_nothing_is_lost_and_the_warning_waits_an_hour(self):
        self.use(*REPOS)
        head = self.commit(self.home / "docs")
        self.learn(self.home, "R1")
        away = (self.base / "remoto").rename(self.base / "fora")
        lines = self.round(self.home)
        self.assertFalse([line for line in lines if "sem enviar" in line])
        self.assertEqual(self.situation(self.home), ["Casa ainda não completou uma rodada"])
        late = self.round(self.home, minutes=61)
        for name in ("Tasks", "Memória", "Docs"):
            self.assertIn(name + " sem enviar nem receber há 1 h 01", late)
        away.rename(self.base / "remoto")
        back = self.round(self.home, minutes=66)
        self.assertEqual(git(self.base / "remoto/docs.git", "rev-parse", "main"), head)
        self.assertIn("records/R1.json", git(self.base / "remoto/memoria.git", "ls-tree", "-r", "--name-only", "main"))
        self.assertIn("Casa em dia", self.situation(self.home, 66)[0], back)

    def test_operation_left_in_the_middle_is_not_touched(self):
        self.use(*REPOS)
        for name in REPOS:
            self.news(name, name="outro.md")
            (self.home / name / ".git/rebase-merge").mkdir()
        before = {name: self.head(self.home, name) for name in REPOS}
        lines = self.round(self.home)
        for name in ("Tasks", "Memória", "Docs"):
            self.assertIn(name + " com uma operação do Git pela metade", lines)
        self.assertEqual({name: self.head(self.home, name) for name in REPOS}, before)
        self.assertTrue((self.home / "docs/.git/rebase-merge").is_dir())

    def test_file_ignored_by_git_is_not_overwritten(self):
        self.use("docs")
        folder = self.home / "docs"
        (folder / ".git/info").mkdir(exist_ok=True)
        (folder / ".git/info/exclude").write_text("rascunho.md\n", encoding="utf-8")
        (folder / "rascunho.md").write_text("meu", encoding="utf-8")
        self.news("docs", name="rascunho.md", text="do outro PC")
        head = self.head(self.home, "docs")
        lines = self.round(self.home)
        self.assertEqual((folder / "rascunho.md").read_text(encoding="utf-8"), "meu")
        self.assertEqual(self.head(self.home, "docs"), head)
        self.assertEqual(lines, ["Docs: não baixou, porque trocaria arquivo ignorado deste PC: rascunho.md",  # só no registro local
                                 "Docs sem baixar: trocaria um arquivo que o Git ignora neste PC"])

    def test_manual_commit_of_the_memory_is_never_sent(self):
        self.use("memoria")
        head = self.news("memoria", name="outra.md")
        own = self.commit(self.home / "memoria", "nota.md")
        for _ in range(2):  # a segunda rodada mostra que a primeira não deixou recibo de envio
            self.assertEqual(self.round(self.home), ["Memória com commit manual à espera de envio"])
        self.learn(self.home, "R1")
        self.round(self.home)
        self.assertEqual(git(self.base / "remoto/memoria.git", "rev-parse", "main"), head)
        self.assertEqual(self.head(self.home, "memoria"), own)

    def test_automatic_commits_rebuilt_without_network_are_still_sent(self):
        self.use("memoria")
        self.learn(self.work, "R1")
        self.round(self.work)
        self.learn(self.home, "R2")
        vault, away = Vault(self.home / "memoria"), (self.base / "remoto").rename(self.base / "fora")
        self.assertEqual(publish(vault)["status"], "pending_push")
        away.rename(self.base / "remoto")
        self.assertEqual(reconcile(vault)["status"], "rebased")  # refeito, mas ainda sem envio
        self.assertEqual(self.round(self.home), ["Memória: atualizada"])
        self.assertIn("records/R2.json", git(self.base / "remoto/memoria.git", "ls-tree", "-r", "--name-only", "main"))

    def test_memory_only_on_this_computer_is_not_a_problem(self):
        self.use("memoria")
        git(self.home / "memoria", "remote", "remove", "origin")
        self.learn(self.home, "R1")
        self.assertEqual(self.round(self.home), [])

    def test_batches_accumulated_without_network_are_all_ours(self):
        self.use("memoria")
        vault, away = Vault(self.home / "memoria"), (self.base / "remoto").rename(self.base / "fora")
        for identifier in ("R1", "R2", "R3"):  # três commits à espera do mesmo envio
            self.learn(self.home, identifier)
            self.assertEqual(publish(vault)["status"], "pending_push")
        away.rename(self.base / "remoto")
        self.assertEqual(self.round(self.home), ["Memória: atualizada"])
        self.assertEqual(self.head(self.home, "memoria"), git(self.base / "remoto/memoria.git", "rev-parse", "main"))

    def test_docs_with_a_secret_are_not_sent(self):
        self.use("docs")
        folder = self.home / "docs"
        before = git(self.base / "remoto/docs.git", "rev-parse", "main")
        self.commit(folder, text="chave %s\n" % TOKEN)
        bad = git(folder, "rev-parse", "--short=10", "HEAD")
        self.commit(folder, text="limpo\n")  # o texto final não tem a chave, mas o histórico tem
        lines = self.round(self.home)
        self.assertEqual(lines, ["Docs: não enviou: possível senha ou chave no commit " + bad,
                                 "Docs com commit sem enviar: possível senha, chave ou termo restrito"])
        self.assertNotIn(TOKEN, "\n".join(lines))
        self.assertEqual(git(self.base / "remoto/docs.git", "rev-parse", "main"), before)

    def test_every_part_of_a_new_commit_is_checked(self):
        self.use("docs")
        folder = self.home / "docs"

        def leak(terms=(), since="main"):
            return pcs._leak(pcs._git(folder), since + "..HEAD", list(terms))

        def start(name):
            git(folder, "switch", "-q", "-c", name, "main")

        start("mensagem")
        git(folder, "commit", "-q", "--allow-empty", "-m", "chave " + TOKEN)
        self.assertIn("possível senha ou chave", leak())
        start("nome")
        self.commit(folder, TOKEN + ".md")
        self.assertIn("possível senha ou chave", leak())
        start("senha")
        self.commit(folder, "a.md", "um\nsenha do banco: tigre2026\ntres\n")
        self.assertIn("possível senha ou chave", leak())
        public = git(folder, "rev-parse", "HEAD")
        self.commit(folder, "a.md", "mudou\nsenha do banco: tigre2026\ntres\n")
        self.assertEqual(leak(since=public), "")  # a linha vizinha já estava no remoto
        self.commit(folder, "a.md", "mudou\ntres\n")
        self.assertIn("possível senha ou chave", leak(since=public))  # linha retirada
        start("codigo")
        self.commit(folder, "a.md", "token\n%s\n" % ("0a1b2c3d" * 5))
        self.assertIn("possível senha ou chave", leak())
        start("juncao")
        self.commit(folder, "b.md")
        start("lado")
        self.commit(folder, "c.md")
        git(folder, "merge", "-q", "--no-commit", "juncao")
        (folder / "b.md").write_text(TOKEN, encoding="utf-8")  # a chave entra só na junção
        git(folder, "add", "-A")
        git(folder, "commit", "-qm", "junta")
        self.assertIn("possível senha ou chave", leak())
        start("termos")
        self.commit(folder, "empresa-x.md", "texto\n")
        self.assertIn("termo restrito", leak(["empresa-x"]))
        self.commit(folder, "d.md", "feito para a Empresa Y\n")
        self.assertIn("termo restrito", leak(["empresa y"]))
        self.assertEqual(leak(["outra"]), "")
        start("limpa")
        (folder / "tela.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 40)
        self.commit(folder, "2026-12-26-plano-de-sincronizacao-entre-os-pcs.md", "Texto comum, do commit %s.\n" % ("0a1b2c3d" * 5))
        self.assertEqual(leak(), "")

    def test_checked_commits_are_remembered_and_one_can_be_released(self):
        self.use("docs")
        folder = self.home / "docs"
        self.commit(folder, text="senha: exemplo123\n")
        kept = git(folder, "rev-parse", "--short=10", "HEAD")
        self.assertIn("Docs: não enviou: possível senha ou chave no commit " + kept, self.round(self.home)[0])
        with patch.object(docs_guard, "_secret", side_effect=AssertionError("conferiu de novo")):
            self.assertIn(kept, self.round(self.home)[0])
        with self.assertRaisesRegex(ValueError, "não está retido"):
            pcs.release(self.config(self.home), "HEAD~1")
        self.assertIn(kept, pcs.release(self.config(self.home), kept))
        self.commit(folder, text="senha: outra456\n")  # a liberação vale só para aquele commit
        other = git(folder, "rev-parse", "--short=10", "HEAD")
        self.assertIn("no commit " + other, self.round(self.home)[0])
        pcs.release(self.config(self.home), other)
        self.assertEqual(self.round(self.home), ["Docs: enviou 2 commit(s)"])

    def test_restricted_terms_are_found_in_every_form(self):
        self.use("docs")
        folder, terms = self.home / "docs", ["fictex", "Aço União", "nor"]

        def check(raw, name="a.md"):
            git(folder, "switch", "-q", "-C", "prova", "main")
            (folder / name).write_bytes(raw if isinstance(raw, bytes) else raw.encode("utf-8"))
            git(folder, "add", "-A")
            git(folder, "commit", "-qm", "docs: prova")
            return pcs._leak(pcs._git(folder), "main..HEAD", terms)

        package = io.BytesIO()
        with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as stream:
            stream.writestr("word/document.xml", "<w:document><w:p><w:t>Feito para a Fic</w:t><w:t>tex</w:t></w:p></w:document>")
        for raw, name in (("fictex_faturamento", "a.md"), ("class FictexClient:", "a.md"), ("meuFictex", "a.md"), ("FICTEX2", "a.md"),
                          ("fulano@fictexsa.example", "a.md"), ("texto", "relatorio_fictex.md"), ("AÇO UNIÃO", "a.md"), ("aco-uniao", "a.md"),
                          ("acoUniao", "a.md"), ("nota do Aço União".encode("cp1252"), "a.md"), ("nota do Aço União".encode("utf-16"), "a.md"),
                          ("projeto_nor", "a.md"), ("NorClient", "a.md"), (package.getvalue(), "nota.docx")):
            with self.subTest(raw=raw[:30], name=name):
                self.assertIn("termo restrito", check(raw, name))
        for text in ("normal e norte", "menor", "uma nota de ficção"):
            with self.subTest(text):
                self.assertEqual(check(text), "")
        self.assertIn("não deu para abrir", check(b"PK\x03\x04 pela metade", "nota.docx"))
        with patch.dict(os.environ, GIT_AUTHOR_EMAIL="pessoa@fictex.example"):
            self.assertIn("termo restrito no autor", check("texto"))

    def test_docs_without_a_list_of_terms_warn(self):
        self.use("docs")
        cfg = json.loads(self.config(self.home).read_text(encoding="utf-8"))
        del cfg["tasks"]
        self.config(self.home).write_text(json.dumps(cfg), encoding="utf-8")
        self.commit(self.home / "docs")
        self.assertEqual(self.round(self.home), ["Docs: enviou 1 commit(s)", "Docs sem lista de termos restritos neste PC: nome de "
                                                 "empresa ou cliente não é conferido"])

    def test_docs_go_only_to_a_private_repository(self):
        self.use("docs")
        self.commit(self.home / "docs")
        before = git(self.base / "remoto/docs.git", "rev-parse", "main")
        for self.answer in (dict(private=False), None, {}):
            self.assertEqual(self.round(self.home), ["Docs: não enviou: não deu para confirmar que o destino é privado",
                                                     "Docs com commit sem enviar: falta confirmar que o destino é privado"])
        with patch("tasks_runtime.remote.info", side_effect=ValueError("sem rede")):
            self.assertEqual(self.round(self.home), ["Docs: sem rede"])  # sem resposta conta como rede: tenta de novo
        self.configure(self.home, terms=self.base / "termos.txt")  # lista citada, mas o arquivo não existe
        self.answer = dict(private=True)
        self.assertIn("Docs: não enviou: falta a lista de termos restritos neste PC", self.round(self.home))
        self.assertEqual(git(self.base / "remoto/docs.git", "rev-parse", "main"), before)

    def rebase_past_the_deadline(self, meanwhile):
        """Rodada em que o prazo acaba com o rebase parado; `meanwhile` é o que outra pessoa faz antes disso."""
        self.use("tasks")
        Tasks(TaskStore(self.work / "tasks"), dict(machine="trabalho")).add("tarefa", "Novidade", size=1)
        self.round(self.work)
        Tasks(TaskStore(self.home / "tasks"), dict(machine="casa")).add("tarefa", "Daqui", size=1)
        real = processes.run

        def killed(command, **options):
            if "rebase" in command and "--abort" not in command:
                real([*command, "--exec", "false"], **options)
                self.assertTrue((self.home / "tasks/.git/rebase-merge").is_dir())
                meanwhile()
                raise subprocess.TimeoutExpired(command, 60)
            return real(command, **options)

        with patch.object(processes, "run", killed):
            return self.round(self.home)

    def test_tasks_go_on_after_a_rebase_stopped_by_the_deadline(self):
        self.assertIn("Tasks: Tempo esgotado em git; verificar rede e repetir", self.rebase_past_the_deadline(lambda: None))
        self.assertEqual(self.round(self.home, minutes=5), ["Tasks: atualizado"])
        self.assertIn("Daqui", git(self.base / "remoto/tasks.git", "log", "-p", "--format=", "main"))

    def test_page_edited_before_the_deadline_is_kept(self):
        page = self.home / "tasks/quadro.yml"
        lines = self.rebase_past_the_deadline(lambda: page.write_text("editado no meio", encoding="utf-8"))
        self.assertEqual(page.read_text(encoding="utf-8"), "editado no meio")
        self.assertIn("nada foi desfeito", lines[0])

    def test_scheduled_call_makes_a_whole_round(self):
        self.use("docs")
        head = self.news("docs")
        old = time.time() - 600  # a rodada é outro processo e espera a pasta parada de verdade
        for path in (self.home / "docs").rglob("*"):
            if path.is_file() and "objects" not in path.parts:
                os.utime(path, (old, old))
        self.assertEqual(pcs.main(["--config", str(self.config(self.home)), "agendado"]), 0)
        self.assertEqual(self.head(self.home, "docs"), head)
        self.assertIn("Docs: baixou 1 commit(s)", (self.home / "config/pcs-iguais/registro.log").read_text(encoding="utf-8"))

    # Rodada
    def test_off_by_default_and_only_the_chosen_repositories(self):
        self.use("tasks", "docs")
        head = self.commit(self.home / "docs")
        self.configure(self.home, ligado=False)
        self.assertEqual(self.round(self.home), ["Desligado neste PC."])
        self.assertNotEqual(git(self.base / "remoto/docs.git", "rev-parse", "main"), head)
        self.configure(self.home, repositorios=["docs"])
        with patch.object(pcs.commands, "sync") as sync:
            self.assertEqual(self.round(self.home), ["Docs: enviou 1 commit(s)"])
        sync.assert_not_called()

    def test_round_asked_by_the_person_works_with_the_schedule_off_or_only_looking(self):
        self.use("docs", "memoria")
        for options in (dict(ligado=False), dict(olhar=True)):
            head = self.news("docs", text=json.dumps(options))
            self.configure(self.home, **options)
            self.assertEqual(self.round(self.home, asked=[]), ["Docs: baixou 1 commit(s)"])
            self.assertEqual(self.head(self.home, "docs"), head)
            saved = json.loads(self.config(self.home).read_text(encoding="utf-8"))["pcs_iguais"]
            self.assertEqual({key: saved[key] for key in options}, options)  # o pedido não liga a rodada agendada

    def test_part_that_leaves_without_syncing_is_recorded_as_skipped(self):
        self.use("memoria", "tasks")
        git(self.home / "memoria", "branch", "--unset-upstream")
        config = self.config(self.home)
        value = json.loads(config.read_text(encoding="utf-8"))
        value["tasks"]["sync_automatico"] = False
        config.write_text(json.dumps(value), encoding="utf-8")
        parts = lambda: json.loads((self.home / "config/pcs-iguais/estado.json").read_text(encoding="utf-8"))["partes"]
        self.assertEqual(self.round(self.home), [])
        self.assertIn("primeiro envio", parts()["memoria"]["pulou"])
        self.assertIn("desligado", parts()["tasks"]["pulou"])
        Tasks(TaskStore(self.home / "tasks"), dict(machine="casa")).add("tarefa", "De casa", size=1)
        self.assertEqual(self.round(self.home, asked=["tasks"]), ["Tasks: atualizado"])  # o pedido à mão vale
        self.assertIsNone(parts()["tasks"]["pulou"])
        with patch("yabook_pcs.commands.sync", side_effect=pcs.commands.SyncConflict("conflito de teste", "conflito")):
            self.round(self.home, minutes=5, asked=["tasks"])
        seen = parts()["tasks"]
        self.assertEqual(self.round(self.home, minutes=10), [])  # a agendada pula o Tasks e mantém o que a pessoa viu
        self.assertEqual((parts()["tasks"], seen["codigos"]), (seen, ["conflito"]))
        state = json.loads((self.home / "config/pcs-iguais/estado.json").read_text(encoding="utf-8"))
        self.assertIn("tasks:conflito", state["desde"])

    def test_round_asked_with_the_schedule_off_does_not_announce_this_pc(self):
        self.use("tasks")
        for options in (dict(ligado=False), dict(olhar=True)):
            self.configure(self.home, **options)
            self.round(self.home, asked=[])
            self.assertFalse((self.home / "tasks/situacao/casa.json").exists(), options)
        self.configure(self.home)
        self.round(self.home, asked=[])
        self.assertTrue((self.home / "tasks/situacao/casa.json").exists())

    def test_asking_for_one_part_keeps_the_warning_of_the_others(self):
        self.use("docs", "memoria")
        self.configure(self.home, repositorios=["docs"])
        (self.home / "docs/.git/MERGE_HEAD").write_text(self.head(self.home, "docs") + "\n", encoding="utf-8")
        self.round(self.home, asked=[])
        state = lambda: json.loads((self.home / "config/pcs-iguais/estado.json").read_text(encoding="utf-8"))
        self.assertEqual(state()["partes"]["docs"]["codigos"], ["interrompido"])
        self.assertNotIn("memoria", state()["partes"])  # fora das escolhidas pela pessoa
        self.configure(self.home)
        self.round(self.home, minutes=5, asked=["memoria"])
        self.assertEqual(state()["partes"]["memoria"]["codigos"], [])
        self.assertIn("docs:interrompido", state()["desde"])
        self.assertNotIn("em_dia", state())

    def test_second_round_at_the_same_time_gives_up(self):
        self.use("docs")
        head = self.commit(self.home / "docs")
        folder = self.config(self.home).parent / "pcs-iguais"
        folder.mkdir()
        with (folder / "trava").open("a+") as stream, file_lock(stream):
            self.assertEqual(self.round(self.home), ["Outra rodada está em andamento."])
        self.assertNotEqual(git(self.base / "remoto/docs.git", "rev-parse", "main"), head)

    def test_failure_of_one_does_not_stop_the_others(self):
        self.use("memoria", "docs")
        head = self.commit(self.home / "docs")
        with patch.dict(pcs.STEPS, memoria=lambda *args: 1 / 0):
            self.assertIn("Memória: division by zero", self.round(self.home))
        self.assertEqual(git(self.base / "remoto/docs.git", "rev-parse", "main"), head)

    def test_only_looking_changes_nothing(self):
        self.use(*REPOS)
        self.news("docs")
        self.learn(self.home, "R1")
        Tasks(TaskStore(self.home / "tasks"), dict(machine="casa")).add("tarefa", "Nova", size=1)
        before = tree(self.base)
        self.assertEqual(self.round(self.home, only_look=True), [
            "Memória: enviaria a gravação pendente", "Docs: baixaria novidades",
            "Tasks: gravaria e enviaria 2 arquivo(s) alterado(s)"])
        self.assertEqual(tree(self.base), before)
        self.configure(self.home, olhar=True)
        self.round(self.home)
        after = tree(self.base)
        self.assertEqual({name for name in after if after[name] != before.get(name)}, {"casa/config/config.json"})

    # Situação
    def test_situation_is_written_on_change_or_every_half_hour(self):
        self.use("tasks")
        path = self.home / "tasks/situacao/casa.json"
        path.parent.mkdir()
        path.write_text('{"agentes": {"vivo": true}}', encoding="utf-8")
        self.round(self.home)
        first = path.read_bytes()
        self.round(self.home, minutes=25)
        self.assertEqual(path.read_bytes(), first)
        self.round(self.home, minutes=31)
        self.assertNotEqual(path.read_bytes(), first)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["agentes"], dict(vivo=True))  # parte de outro programa

    def test_clock_ahead_does_not_hide_the_situation(self):
        self.use("tasks")
        path = self.home / "tasks/situacao/casa.json"
        self.round(self.home, minutes=600)  # relógio adiantado 10 horas
        self.assertEqual(pcs.situation(self.home / "tasks", self.now)[1:],
                         ["Casa com horário adiantado: confira o relógio dos PCs"])
        self.assertEqual(pcs.situation(self.home / "tasks", self.now + timedelta(minutes=598))[1:], [])  # diferença comum
        self.round(self.home)
        written = json.loads(path.read_text(encoding="utf-8"))["sincronizacao"]
        self.assertEqual({written["em"], written["em_dia"]}, {self.now.isoformat(timespec="seconds")})
        state = dict(desde={"docs:parado": (self.now + timedelta(hours=10)).isoformat()})
        pcs._notices(state, dict(docs=dict(parado=1)), self.now)
        self.assertEqual(state["desde"], {"docs:parado": self.now.isoformat(timespec="seconds")})

    def test_old_situation_becomes_a_warning(self):
        self.use("tasks")
        now = datetime(2026, 12, 26, 10, 39).astimezone()

        def write(name, moment, notices=()):
            stamp = moment.isoformat()
            (self.home / "tasks/situacao").mkdir(exist_ok=True)
            (self.home / "tasks/situacao" / (name + ".json")).write_text(json.dumps(dict(sincronizacao=dict(
                em=stamp, em_dia=stamp, avisos=list(notices)))), encoding="utf-8")

        self.assertEqual(pcs.situation(self.home / "tasks", now), ["Nenhum PC gravou a situação ainda"])
        write("casa", now)
        write("trabalho", datetime(2026, 12, 25, 18, 2).astimezone())
        self.assertEqual(pcs.situation(self.home / "tasks", now), [
            "Casa em dia às 10h39 · Trabalho em dia às 18h02 de ontem", "Trabalho sem notícia há 16 h 37"])
        write("casa", now, [dict(repositorio="docs", codigo="divergiu", desde=now.isoformat(), quantidade=1)])
        self.assertTrue(pcs.situation(self.home / "tasks", now)[0].startswith("Casa: Docs mudou nos dois PCs e falta juntar · "))

    def test_tasks_accepts_the_file_and_a_restricted_term_is_not_written(self):
        self.use("tasks")
        self.round(self.home)
        args = yabook_tasks.build_parser().parse_args(["--config", str(self.config(self.home)), "validate"])
        self.assertTrue(yabook_tasks.run(args)["ok"])
        folder = self.home / "tasks"
        self.assertIn("situacao/casa.json", git(folder, "ls-files"))
        git(folder, "rm", "-q", "--cached", "situacao/casa.json")
        git(folder, "commit", "-qm", "tira")
        git(folder, "add", "-A")
        self.assertEqual(precommit_hook.staged_hits(["empresa-ficticia"], lambda *args: git(folder, *args)), [])
        store = TaskStore(folder)
        store.terms = ["casa"]
        with self.assertRaisesRegex(ValueError, "termo restrito"):
            pcs.publish(store, "casa", [dict(codigo="x")], None, self.now)


class SlugTest(unittest.TestCase):
    def test_only_a_github_address_is_recognized(self):
        for address in ("https://github.com/dono/nome.git", "https://github.com/dono/nome", "git@github.com:dono/nome.git",
                        "ssh://git@github.com/dono/nome.git"):
            self.assertEqual(pcs._slug(address), "dono/nome")
        for address in ("https://github.com.exemplo.net/dono/nome", "../../remoto/docs.git", "https://exemplo.net/github.com/dono/nome",
                        "https://github.com/dono/nome/../outro"):
            self.assertEqual(pcs._slug(address), "")


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "falso.py").write_text(FAKE, encoding="utf-8")
        fake = [sys.executable, str(self.root / "falso.py")]
        self.config = self.root / "config.json"
        self.config.write_text(json.dumps(dict(memory_root=str(self.root), outro=1)), encoding="utf-8")
        installed = self.root / "plugin/1.0.0/skills/yabook/scripts/yabook_pcs.py"  # os testes rodam numa worktree
        for item in (patch.object(pcs, "SCRIPT", installed), patch.multiple(scheduler, SCHTASKS=fake, SYSTEMCTL=fake, CRONTAB=fake),
                     patch.dict(os.environ, XDG_CONFIG_HOME=str(self.root / "xdg"), YABOOK_CONFIG=str(self.config))):
            item.start()
            self.addCleanup(item.stop)

    def answer(self, *values):
        (self.root / "consulta.json").write_text(json.dumps(values), encoding="utf-8")

    def calls(self):
        path = self.root / "chamadas.jsonl"
        found = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        path.unlink(missing_ok=True)
        return found

    def settings(self):
        return json.loads(self.config.read_text(encoding="utf-8"))

    def use(self, system):
        kind = patch.object(scheduler, "kind", return_value=system)
        kind.start()
        self.addCleanup(kind.stop)

    def check_task(self, text):
        """Lê o XML de volta: cada campo no lugar e com o valor que o Windows espera."""
        root, space = ElementTree.fromstring(text.encode("utf-16")), "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
        self.assertEqual([item.tag.removeprefix(space) for item in root], ["Triggers", "Principals", "Settings", "Actions"])
        value = lambda path: root.findtext(path.replace("/", "/" + space).join((space, "")))
        self.assertEqual({path: value(path) for path in (
            "Triggers/TimeTrigger/Repetition/Interval", "Principals/Principal/LogonType", "Principals/Principal/RunLevel",
            "Settings/MultipleInstancesPolicy", "Settings/DisallowStartIfOnBatteries", "Settings/StopIfGoingOnBatteries",
            "Settings/StartWhenAvailable", "Settings/ExecutionTimeLimit")}, {
            "Triggers/TimeTrigger/Repetition/Interval": "PT5M", "Principals/Principal/LogonType": "InteractiveToken",
            "Principals/Principal/RunLevel": "LeastPrivilege", "Settings/MultipleInstancesPolicy": "IgnoreNew",
            "Settings/DisallowStartIfOnBatteries": "false", "Settings/StopIfGoingOnBatteries": "false",
            "Settings/StartWhenAvailable": "true", "Settings/ExecutionTimeLimit": "PT20M"})
        datetime.fromisoformat(value("Triggers/TimeTrigger/StartBoundary"))
        self.assertEqual(root.find(space + "Actions").get("Context"), root.find(".//%sPrincipal" % space).get("id"))
        expected = [str(self.root / "pcs-iguais/iniciar.py"), "--config", str(self.config), "agendado"]
        self.assertEqual(value("Actions/Exec/Arguments"), subprocess.list2cmdline(expected))
        if os.name == "nt":
            self.assertEqual(Path(value("Actions/Exec/Command")), Path(sys.executable).with_name("pythonw.exe"))
            self.check_in_windows(text, value("Actions/Exec/Arguments"))

    def check_in_windows(self, text, arguments):
        """O próprio Agendador lê o XML, sem registrar a tarefa."""
        path = self.root / "tarefa.xml"
        path.write_text(text, encoding="utf-8")
        script = ("$s = New-Object -ComObject Schedule.Service; $s.Connect(); $t = $s.NewTask(0); "
                  "$t.XmlText = [IO.File]::ReadAllText($env:TAREFA); $a = $t.Actions.Item(1); "
                  "[Console]::OutputEncoding = [Text.Encoding]::UTF8; ConvertTo-Json -Compress @("
                  "$t.Triggers.Item(1).Repetition.Interval, $t.Settings.ExecutionTimeLimit, $t.Settings.MultipleInstances, $a.Arguments)")
        shown = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True,
                               encoding="utf-8", env=dict(os.environ, TAREFA=str(path)), timeout=120)
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertEqual(json.loads(shown.stdout), ["PT5M", "PT20M", 2, arguments])  # 2: não abre outra por cima

    def test_a_worktree_is_refused(self):
        self.use("windows")
        script = self.root / "copia/skills/yabook/scripts/yabook_pcs.py"
        (self.root / "copia").mkdir()
        (self.root / "copia/.git").write_text("gitdir: fora", encoding="utf-8")
        with patch.object(pcs, "SCRIPT", script), self.assertRaisesRegex(ValueError, "worktree"):
            pcs.turn_on(self.config, chosen=["memoria"])
        self.assertEqual((self.calls(), "pcs_iguais" in self.settings()), ([], False))
        self.assertFalse((self.root / "pcs-iguais").exists())

    def test_windows(self):
        self.use("windows")
        pcs.turn_on(self.config, chosen=["memoria"])
        (args, _), = self.calls()
        self.assertEqual((args[:3], args[-2]), (["/Create", "/TN", scheduler.NAME], "/F"))
        self.check_task(args[-1])
        self.assertEqual(self.settings()["pcs_iguais"], dict(ligado=True, olhar=False, repositorios=["memoria"]))
        pcs.turn_off(self.config)
        self.assertEqual([args[0] for args, _ in self.calls()], ["/Query", "/Delete"])
        self.assertEqual((self.settings()["pcs_iguais"]["ligado"], self.settings()["outro"]), (False, 1))
        self.answer(1, "", "não existe")
        pcs.turn_off(self.config)
        self.assertEqual([args[0] for args, _ in self.calls()], ["/Query"])

    def test_systemd(self):
        self.use("systemd")
        scheduler.on(["/usr/bin/python3", "/casa/100% meu/iniciar.py"])
        folder = self.root / "xdg/systemd/user"
        self.assertIn('ExecStart="/usr/bin/python3" "/casa/100%% meu/iniciar.py"\n',
                      (folder / (scheduler.NAME + ".service")).read_text(encoding="utf-8"))
        self.assertIn("OnCalendar=*:0/5\n", (folder / (scheduler.NAME + ".timer")).read_text(encoding="utf-8"))
        self.assertEqual([args for args, _ in self.calls()], [["daemon-reload"], ["enable", "--now", scheduler.NAME + ".timer"]])
        scheduler.off()
        self.assertEqual(self.calls()[0][0], ["disable", "--now", scheduler.NAME + ".timer"])
        self.assertEqual(list(folder.iterdir()), [])

    def test_cron_keeps_the_other_lines(self):
        self.use("cron")
        self.answer(1, "", "no crontab for t")
        scheduler.on(["/usr/bin/python3", "/casa/meu 100%.py"])
        line = "*/5 * * * * /usr/bin/python3 '/casa/meu 100\\%%.py' # %s\n" % scheduler.NAME
        self.assertEqual(self.calls()[-1], [["-"], line])
        self.answer(0, "0 1 * * * outro\n" + line, "")
        scheduler.off()
        self.assertEqual(self.calls()[-1], [["-"], "0 1 * * * outro\n"])
        self.answer(1, "", "permission denied")
        with self.assertRaises(ValueError):
            scheduler.on(["x"])
        self.assertEqual([args for args, _ in self.calls()], [["-l"]])  # sem ler a tabela, não grava

    def test_cron_every_two_hours_and_when_the_pc_starts(self):
        self.use("cron")
        self.answer(1, "", "no crontab for t")
        scheduler.on(["/usr/bin/python3", "/casa/iniciar.py"], 120)
        text = "%%s/usr/bin/python3 /casa/iniciar.py # %s\n" % scheduler.NAME
        self.assertEqual(self.calls()[-1], [["-"], text % "0 */2 * * * " + text % "@reboot sleep 120; "])
        with self.assertRaises(ValueError):
            scheduler.on(["x"], 90)

    def test_refused_schedule_leaves_it_off(self):
        with patch.object(scheduler, "on", side_effect=ValueError("recusou")), self.assertRaises(ValueError):
            pcs.turn_on(self.config)
        self.assertNotIn("pcs_iguais", self.settings())

    def test_launcher_follows_the_newest_installed_version(self):
        for version in ("1.9.0", "1.10.0"):
            script = self.root / "plugin" / version / "skills/yabook/scripts/yabook_pcs.py"
            script.parent.mkdir(parents=True)
            script.write_text("print(%r)" % version, encoding="utf-8")
        launcher = self.root / "iniciar.py"
        launcher.write_text(pcs.LAUNCHER % ("", str(self.root / "plugin/1.9.0/skills/yabook/scripts/yabook_pcs.py")), encoding="utf-8")
        shown = subprocess.run([sys.executable, str(launcher)], capture_output=True, text=True, check=True)
        self.assertEqual(shown.stdout.strip(), "1.10.0")

    def launch(self, missing):
        """O que o programa gerado chama quando a pasta de onde foi ligado não existe mais."""
        launcher = self.root / "iniciar.py"
        launcher.write_text(pcs.LAUNCHER % ("", str(self.root / missing / "skills/yabook/scripts/yabook_pcs.py")), encoding="utf-8")
        return subprocess.run([sys.executable, str(launcher)], capture_output=True, text=True, check=True,
                              env=dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root))).stdout.strip()

    def package(self, folder):
        script = self.root / folder / "skills/yabook/scripts/yabook_pcs.py"
        script.parent.mkdir(parents=True)
        script.write_text("print(%r)" % folder.rpartition("/")[2], encoding="utf-8")

    def test_launcher_uses_the_active_package_when_its_folder_is_gone(self):
        for name in ("ativo", "guardado"):  # o guardado é o mais recente
            self.package(".local/share/yabook/plugins/" + name)
        (self.root / ".agents/plugins").mkdir(parents=True)
        (self.root / ".agents/plugins/marketplace.json").write_text(json.dumps(dict(plugins=[
            dict(name="yabook", source=dict(source="local", path="./.local/share/yabook/plugins/ativo"))])), encoding="utf-8")
        self.assertEqual(self.launch("sumiu"), "ativo")
        self.package("cache/0.82.0")  # voltou da 0.83.0: vale a versão instalada ao lado
        self.assertEqual(self.launch("cache/0.83.0"), "0.82.0")
        self.package(".local/share/yabook/claude-marketplace/plugins/yabook")
        self.assertEqual(self.launch("sumiu"), "yabook")

    def test_scheduled_call_logs_what_the_round_said(self):
        self.assertEqual(pcs.main(["--config", str(self.config), "agendado"]), 0)
        self.assertIn("Desligado neste PC.", (self.root / "pcs-iguais/registro.log").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
