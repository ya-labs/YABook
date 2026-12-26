"""PCs iguais (#925): dois computadores fictícios e um remoto local para cada repositório, sem rede e sem agendador real."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import scheduler
import yabook_pcs as pcs
import yabook_tasks
from memory_runtime.core import Vault
from memory_runtime.file_lock import file_lock
from memory_runtime.gitstore import apply_and_publish
from tasks_runtime import precommit_hook
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV

REPOS = ("tasks", "memoria", "docs", "codigo")
PRIVATE = "org/copia"
TOKEN = "glpat-" + "a1B2c3D4e5F6g7H8i9J0k1"  # montado aqui para o filtro não achar uma chave neste arquivo
CHAT = "11111111-2222-3333-4444-555555555555"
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
        for name in ("docs/README.md", "docs/plano.md", "codigo/skills/yabook/SKILL.md"):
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
        git(cls.model / "remoto", "init", "-q", "--template=", "--bare", "-b", "main", "copia.git")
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
                     patch("tasks_runtime.remote.info", side_effect=lambda name: self.answer)):
            item.start()
            self.addCleanup(item.stop)
        self.now, self.answer = datetime.now().astimezone(), dict(private=True)

    def use(self, *names):
        """Copia só os repositórios do teste e aponta a configuração dos dois PCs para eles."""
        self.names = names
        for name in names:
            for machine in (self.home, self.work):
                shutil.copytree(self.model / machine.name / name, machine / name)
            shutil.copytree(self.model / "remoto" / (name + ".git"), self.base / "remoto" / (name + ".git"))
        for machine in (self.home, self.work):
            self.configure(machine)
            if "codigo" in names:
                self.age(machine / "codigo")

    def config(self, machine):
        return machine / "config" / "config.json"

    def configure(self, machine, **options):
        path = self.config(machine)
        path.parent.mkdir(exist_ok=True)
        terms = options.pop("terms", None)
        value = dict(pcs_iguais=dict(dict(ligado=True), **options), plano=dict(docs=str(machine / "docs")))
        if "tasks" in self.names:
            value["tasks"] = dict(root=str(machine / "tasks"), machine=machine.name, repository="org/tasks")
        if "memoria" in self.names:
            value["memory_root"] = str(machine / "memoria")
        if "codigo" in self.names:
            value["pcs_iguais"].setdefault("codigo", str(machine / "codigo"))
        if terms:
            value.setdefault("tasks", dict(machine=machine.name))["terms"] = str(terms)
        path.write_text(json.dumps(value), encoding="utf-8")

    @staticmethod
    def age(folder, seconds=3600):
        stamp = time.time() - seconds
        for path in folder.rglob("*"):
            os.utime(path, (stamp, stamp))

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

    def chat(self, folder, hours=0):
        path = self.agents / ".claude/projects/p" / (CHAT + ".jsonl")
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(type="user", cwd=str(folder)), separators=(",", ":")) + "\n", encoding="utf-8")
        os.utime(path, (time.time() - hours * 3600,) * 2)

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
        self.assertEqual(self.situation(self.work, 5), [line])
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

    def test_without_network_nothing_is_lost_and_the_warning_waits_an_hour(self):
        self.use(*REPOS)
        head = self.commit(self.home / "docs")
        self.learn(self.home, "R1")
        away = (self.base / "remoto").rename(self.base / "fora")
        lines = self.round(self.home)
        self.assertFalse([line for line in lines if "sem enviar" in line])
        self.assertEqual(self.situation(self.home), ["Casa ainda não completou uma rodada"])
        late = self.round(self.home, minutes=61)
        for name in ("Tasks", "Memória", "Docs", "YABook"):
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
        for name in ("Tasks", "Memória", "Docs", "YABook"):
            self.assertIn(name + " com uma operação do Git pela metade", lines)
        self.assertEqual({name: self.head(self.home, name) for name in REPOS}, before)
        self.assertTrue((self.home / "docs/.git/rebase-merge").is_dir())

    # Código
    def test_free_code_folder_moves_forward(self):
        self.use("codigo")
        head = self.news("codigo")
        self.assertIn("YABook: main atualizada", self.round(self.home))
        self.assertEqual(self.head(self.home, "codigo"), head)

    def test_code_folder_in_use_is_only_fetched(self):
        self.use("codigo")
        head, folder = self.news("codigo"), self.home / "codigo"
        before = self.head(self.home, "codigo")

        def waits(reason):
            self.assertIn("YABook: main não foi atualizada: " + reason, self.round(self.home))
            self.assertEqual(self.head(self.home, "codigo"), before)
            self.assertEqual(git(folder, "rev-parse", "origin/main"), head)

        (folder / "rascunho.txt").write_text("x", encoding="utf-8")
        waits("alteração sem commit")
        (folder / "rascunho.txt").unlink()
        os.utime(folder / "skills/yabook/SKILL.md")
        waits("arquivo mudado há pouco")
        self.age(folder)
        self.chat(folder / "skills")
        waits("conversa aberta na pasta")
        with patch.object(pcs.conversations, "_files", side_effect=OSError("sem acesso")):
            waits("não deu para conferir (sem acesso)")
        shutil.rmtree(self.agents)
        self.chat(folder, hours=pcs.conversations.HOURS + 1)
        self.assertIn("YABook: main atualizada", self.round(self.home))

    def test_main_that_is_not_open_moves_and_a_diverged_one_does_not(self):
        self.use("codigo")
        folder = self.home / "codigo"
        git(folder, "switch", "-q", "-c", "outra")
        head = self.news("codigo")
        self.round(self.home)
        self.assertEqual((git(folder, "rev-parse", "main"), git(folder, "branch", "--show-current")), (head, "outra"))
        git(folder, "switch", "-q", "main")
        own = self.commit(folder, "local.md")
        self.news("codigo", text="mais\n")
        self.age(folder)
        self.assertIn("falta guardar 1 branch", self.round(self.home))
        self.assertEqual(self.head(self.home, "codigo"), own)

    def test_forgotten_work_and_branches_only_here_are_warned(self):
        self.use("codigo")
        folder, other = self.home / "codigo", self.home / "outra-pasta"
        git(folder, "worktree", "add", "-q", "-b", "sozinha", str(other))
        self.commit(other, "a.md")
        (other / "b.md").write_text("x", encoding="utf-8")
        self.age(other, 25 * 3600)
        lines = self.round(self.home)
        self.assertEqual(lines[-2:], ["trabalho sem commit há mais de um dia em 1 pasta", "falta guardar 1 branch"])
        self.assertEqual(git(self.base / "remoto/codigo.git", "branch", "--format=%(refname:short)"), "main")

    # Cópia privada
    def copies(self):
        return dict(line.split() for line in git(self.base / "remoto/copia.git", "for-each-ref", "refs/heads",
                                                 "--format=%(refname:lstrip=2) %(objectname)").splitlines())

    def copy(self, **options):
        self.use("codigo")
        shutil.copytree(self.model / "remoto/copia.git", self.base / "remoto/copia.git")
        self.configure(self.home, copia=PRIVATE, **options)
        git(self.home / "codigo", "switch", "-q", "-c", "nova")
        return self.home / "codigo"

    def test_branch_only_here_is_kept_and_a_rewritten_one_gets_the_date(self):
        folder = self.copy()
        first = self.commit(folder, "a.md")
        self.assertEqual(self.round(self.home), ["YABook: guardou 1 branch na cópia privada"])
        self.assertEqual(self.copies(), {"local/nova": first})
        self.assertEqual(self.round(self.home), [])  # já guardada
        second = self.commit(folder, "b.md")
        self.round(self.home)
        self.assertEqual(self.copies(), {"local/nova": second})
        git(folder, "commit", "-q", "--amend", "-m", "docs: reescrita")
        third = git(folder, "rev-parse", "HEAD")
        self.round(self.home)
        dated = "local/nova-" + datetime.now().strftime("%Y-%m-%d")
        self.assertEqual(self.copies(), {"local/nova": second, dated: third})
        last = self.commit(folder, "c.md")
        self.round(self.home)
        self.assertEqual(self.copies(), {"local/nova": second, dated: last})
        self.assertEqual(git(self.base / "remoto/codigo.git", "branch", "--format=%(refname:short)"), "main")

    def test_secret_in_any_commit_holds_only_that_branch(self):
        folder = self.copy()
        self.commit(folder, "a.md", "chave %s\n" % TOKEN)
        bad = git(folder, "rev-parse", "--short=10", "HEAD")
        self.commit(folder, "a.md", "limpo\n")  # o resultado final não tem a chave, mas o histórico tem
        git(folder, "switch", "-q", "-c", "boa", "main")
        good = self.commit(folder, "b.md")
        lines = self.round(self.home)
        self.assertEqual(lines, ["YABook: nova não foi guardada: possível senha ou chave no commit " + bad,
                                 "YABook: guardou 1 branch na cópia privada",
                                 "1 branch sem guardar: possível senha ou termo restrito"])
        self.assertNotIn(TOKEN, "\n".join(lines))
        self.assertEqual(self.copies(), {"local/boa": good})
        with patch.object(pcs, "_verdicts") as verdicts:
            self.assertIn("1 branch sem guardar: possível senha ou termo restrito", self.round(self.home))
        verdicts.assert_not_called()  # a retida só é lida de novo se mudar

    def test_message_and_merge_are_checked_and_context_is_not(self):
        folder = self.copy()
        git(folder, "switch", "-q", "main")
        self.commit(folder, "a.md", "linha\nchave %s\nfim\n" % TOKEN)
        git(folder, "push", "-q")  # já é público: não segura quem só passa perto
        git(folder, "switch", "-q", "nova")
        git(folder, "merge", "-q", "main")
        self.commit(folder, "a.md", "outra\nchave %s\nfim\n" % TOKEN)
        tip = git(folder, "rev-parse", "HEAD")
        self.round(self.home)
        self.assertEqual(self.copies(), {"local/nova": tip})
        git(folder, "commit", "-q", "--allow-empty", "-m", "chave " + TOKEN)
        self.assertIn("1 branch sem guardar: possível senha ou termo restrito", self.round(self.home))
        git(folder, "reset", "-q", "--hard", tip)
        git(folder, "switch", "-q", "-c", "lado", "HEAD~1")
        self.commit(folder, "b.md")
        git(folder, "merge", "-q", "--no-commit", "nova")
        (folder / "c.md").write_text(TOKEN, encoding="utf-8")  # a chave entra só na junção
        git(folder, "add", "-A")
        git(folder, "commit", "-qm", "junta")
        self.round(self.home)
        self.assertEqual(self.copies(), {"local/nova": tip})

    def test_nothing_is_sent_when_the_destination_is_not_surely_private(self):
        folder = self.copy()
        self.commit(folder, "a.md")
        for answer in (dict(private=False), None, {}):
            self.answer = answer
            self.assertEqual(self.round(self.home), [
                "YABook: nada foi guardado: não deu para confirmar que o repositório é privado",
                "cópia privada precisa de conferência", "falta guardar 1 branch"])
        with patch("tasks_runtime.remote.info", side_effect=ValueError("sem rede")):
            self.assertIn("cópia privada precisa de conferência", self.round(self.home))
        self.assertEqual(self.copies(), {})

    def test_restricted_terms_hold_the_code(self):
        terms = self.base / "termos.txt"
        folder = self.copy(exige_termos=True)
        self.commit(folder, "a.md", "feito para a Empresa Fictícia\n")
        self.assertIn("YABook: nada foi guardado: falta a lista de termos restritos neste PC", self.round(self.home))
        self.configure(self.home, copia=PRIVATE, terms=terms)  # lista citada, mas o arquivo não existe
        self.assertIn("YABook: nada foi guardado: falta a lista de termos restritos neste PC", self.round(self.home))
        terms.write_text("empresa fictícia\n", encoding="utf-8")
        self.assertIn("1 branch sem guardar: possível senha ou termo restrito", self.round(self.home))
        self.assertEqual(self.copies(), {})
        git(folder, "switch", "-q", "-c", "outra", "main")
        head = self.commit(folder, "b.md")
        self.round(self.home)
        self.assertEqual(self.copies(), {"casa/outra": head})

    def test_only_looking_does_not_keep_the_branches(self):
        self.commit(self.copy(), "a.md")
        before = tree(self.base)
        self.assertEqual(self.round(self.home, only_look=True), [
            "YABook: guardaria 1 branch na cópia privada", "falta guardar 1 branch"])
        self.assertEqual(tree(self.base), before)

    # Rodada
    def test_other_folder_is_refused_as_the_code(self):
        self.use("docs", "codigo")
        self.configure(self.home, codigo=str(self.home / "docs"))
        self.assertIn("YABook: a pasta de `pcs_iguais.codigo` não é a do YABook", self.round(self.home))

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
        self.news("codigo")
        self.learn(self.home, "R1")
        Tasks(TaskStore(self.home / "tasks"), dict(machine="casa")).add("tarefa", "Nova", size=1)
        before = tree(self.base)
        self.assertEqual(self.round(self.home, only_look=True), [
            "Memória: enviaria a gravação pendente", "Docs: baixaria novidades",
            "YABook: atualizaria main, se for avanço simples", "Tasks: gravaria e enviaria 2 arquivo(s) alterado(s)"])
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
        write("casa", now, [dict(repositorio="codigo", codigo="so_aqui", desde=now.isoformat(), quantidade=3)])
        self.assertTrue(pcs.situation(self.home / "tasks", now)[0].startswith("Casa: falta guardar 3 branches · "))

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


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "falso.py").write_text(FAKE, encoding="utf-8")
        fake = [sys.executable, str(self.root / "falso.py")]
        self.config = self.root / "config.json"
        self.config.write_text(json.dumps(dict(memory_root=str(self.root), outro=1)), encoding="utf-8")
        for item in (patch.multiple(scheduler, SCHTASKS=fake, SYSTEMCTL=fake, CRONTAB=fake),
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

    def test_windows(self):
        self.use("windows")
        pcs.turn_on(self.config, chosen=["memoria"])
        (args, _), = self.calls()
        self.assertEqual((args[:3], args[-2]), (["/Create", "/TN", scheduler.NAME], "/F"))
        for part in ("<Interval>PT5M</Interval>", "iniciar.py", "agendado", "<DisallowStartIfOnBatteries>false<"):
            self.assertIn(part, args[-1])
        if os.name == "nt":
            self.assertIn("pythonw.exe</Command>", args[-1])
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
        launcher.write_text(pcs.LAUNCHER % str(self.root / "plugin/1.9.0/skills/yabook/scripts/yabook_pcs.py"), encoding="utf-8")
        shown = subprocess.run([sys.executable, str(launcher)], capture_output=True, text=True, check=True)
        self.assertEqual(shown.stdout.strip(), "1.10.0")

    def test_scheduled_call_logs_what_the_round_said(self):
        self.assertEqual(pcs.main(["--config", str(self.config), "agendado"]), 0)
        self.assertIn("Desligado neste PC.", (self.root / "pcs-iguais/registro.log").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
