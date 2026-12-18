import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_worktree as worktree
from tasks_runtime import rounds
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV


class WorktreeTest(unittest.TestCase):
    """Repositórios Git reais; só a consulta de PRs é simulada."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(os.path.realpath(self.tmp.name))
        env = patch.dict(os.environ, dict(GIT_ENV, YABOOK_CONFIG=str(self.base / "sem-config.json")))
        env.start(); self.addCleanup(env.stop)
        self.repo, self.folder = self.base / "app", self.base / "app-12"
        self.git(self.base, "init", "-q", "-b", "main", str(self.repo))
        self.git(self.repo, "remote", "add", "origin", "https://github.com/org/app.git")
        self.commit(self.repo, "base.txt", "base", "base")
        (self.repo / ".gitignore").write_text("__pycache__/\n*.env\n", encoding="utf-8")
        self.git(self.repo, "add", "."); self.git(self.repo, "commit", "-qm", "ignorados")
        self.git(self.repo, "worktree", "add", "-q", "-b", "12-entrega", str(self.folder))
        self.head = self.commit(self.folder, "novo.txt", "entrega", "feat: entrega")
        self.prs = [dict(number=20, state="MERGED", headRefOid=self.head, isCrossRepository=False)]
        original = worktree.run

        def run(*args, **options):
            if args[0] != "gh":
                return original(*args, **options)
            if self.prs is None:
                return subprocess.CompletedProcess(args, 1, "", "sem rede")
            return subprocess.CompletedProcess(args, 0, json.dumps(self.prs), "")
        fake = patch.object(worktree, "run", side_effect=run)
        fake.start(); self.addCleanup(fake.stop)

    def git(self, folder, *args):
        return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, folder, name, text, message):
        (folder / name).write_text(text, encoding="utf-8")
        self.git(folder, "add", name); self.git(folder, "commit", "-qm", message)
        return self.git(folder, "rev-parse", "HEAD")

    def squash(self):
        """Squash com a base já adiantada: a branch continua diferente da main."""
        self.commit(self.repo, "outra.txt", "outra entrega", "outra")
        self.git(self.repo, "merge", "-q", "--squash", "12-entrega"); self.git(self.repo, "commit", "-qm", "Entrega (#20)")

    def clean(self, *args, **options):
        return worktree.clean(str(self.repo), *(args or (str(self.folder),)), **dict(dict(apply=True), **options))

    def kept(self, reason, **options):
        result = self.clean(**options)
        self.assertFalse(result["removida"])
        self.assertIn(reason, "; ".join(result["motivos"]))
        self.assertTrue(self.folder.is_dir())
        self.assertEqual(self.git(self.repo, "branch", "--list", "12-entrega")[-10:], "12-entrega")
        return result

    def test_squashed_delivery_is_recognized_and_removed(self):
        self.squash()
        self.assertTrue(self.git(self.repo, "diff", "--name-only", "main", "12-entrega"))
        preview = self.clean(apply=False)
        self.assertEqual((preview["entregue"], preview["pr"], preview["pode_remover"], preview["removida"]), (True, 20, True, False))
        self.assertTrue(self.folder.is_dir())
        (self.folder / "__pycache__").mkdir()
        (self.folder / "__pycache__/a.pyc").write_text("cache", encoding="utf-8")
        self.assertTrue(self.clean()["removida"])
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.git(self.repo, "branch", "--list", "12-entrega"), "")
        self.assertEqual(len(worktree.worktrees(str(self.repo))), 1)

    def test_pending_work_keeps_the_folder(self):
        self.squash()
        (self.folder / "novo.txt").write_text("mudou", encoding="utf-8")
        self.kept("arquivos alterados ou novos: novo.txt")
        self.git(self.folder, "checkout", "-q", "novo.txt")
        (self.folder / "rascunho.txt").write_text("novo", encoding="utf-8")
        self.kept("rascunho.txt")
        (self.folder / "rascunho.txt").unlink()
        (self.folder / "local.env").write_text("CHAVE=1", encoding="utf-8")
        self.kept("ignorados pelo Git a conferir: local.env")
        self.assertTrue(self.clean(reviewed=True)["removida"])

    def test_commit_outside_the_merged_pr_keeps_the_folder(self):
        self.squash()
        self.commit(self.folder, "extra.txt", "extra", "feat: depois do PR")
        self.assertIs(self.kept("commit local fora do PR integrado #20")["entregue"], False)

    def test_same_commits_redone_by_rebase_are_delivered_but_a_local_merge_is_not(self):
        self.commit(self.repo, "outra.txt", "outra", "outra")
        self.git(self.repo, "checkout", "-q", "-b", "refeita")
        self.git(self.repo, "cherry-pick", self.head)
        self.prs[0]["headRefOid"] = self.git(self.repo, "rev-parse", "HEAD")
        self.git(self.repo, "checkout", "-q", "main")
        self.assertTrue(self.clean(apply=False)["pode_remover"])
        self.git(self.folder, "merge", "-q", "--no-ff", "-m", "merge local", "main")
        self.kept("commit local fora do PR")

    def test_open_missing_or_unknown_pr_keeps_the_folder(self):
        self.prs.append(dict(number=21, state="OPEN", headRefOid=self.head, isCrossRepository=False))
        self.kept("PR #21 ainda está aberto")
        self.prs = [dict(number=9, state="MERGED", headRefOid=self.head, isCrossRepository=True)]
        self.kept("não tem PR integrado")
        self.prs = None
        self.assertIsNone(self.kept("não foi possível consultar")["entregue"])
        self.git(self.repo, "remote", "set-url", "origin", "https://git.exemplo/org/app.git")
        self.assertIsNone(self.kept("o remoto não é do GitHub")["entregue"])

    def test_folder_in_use_locked_or_main_is_kept(self):
        with patch.object(worktree, "users", return_value=["bash (10)"]):
            self.assertEqual(self.kept("programas usando a pasta: bash (10)")["uso"], "em_uso")
        with patch.object(worktree, "users", return_value=None):
            self.assertEqual(self.clean(apply=False)["uso"], "nao_verificado")
        self.git(self.repo, "worktree", "lock", str(self.folder))
        self.kept("travada")
        self.assertIn("é o checkout principal", self.clean(str(self.repo))["motivos"])

    @unittest.skipUnless(Path("/proc/self/cwd").exists(), "exige /proc")
    def test_users_finds_a_program_inside_the_folder(self):
        program = subprocess.Popen([sys.executable, "-c", "input()"], cwd=self.folder, stdin=subprocess.PIPE)
        try:
            self.assertTrue(any("(%d)" % program.pid in item for item in worktree.users(str(self.folder))))
        finally:
            program.communicate(b"\n")
        self.assertEqual(worktree.users(str(self.folder)), [])

    def test_interrupted_cleanup_finishes_by_the_branch_name(self):
        self.git(self.repo, "worktree", "remove", str(self.folder))
        self.assertTrue(self.clean("12-entrega")["removida"])
        with self.assertRaisesRegex(ValueError, "Nenhuma worktree ou branch"):
            self.clean("12-entrega")

    def test_another_conversation_working_on_the_issue_keeps_the_folder(self):
        work = dict(situacao="em_andamento", conversas=[dict(conversa="outra", estado="trabalhando")])
        with patch.object(worktree, "issue_work", return_value=work):
            self.kept("outra conversa está trabalhando na issue")


class IssueStatusTest(unittest.TestCase):
    REF = "org/app#12"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        scaffold(Path(self.tmp.name)); self.store = TaskStore(Path(self.tmp.name))
        self.task = Tasks(self.store, dict(machine="casa")).add(
            "issue", "Entrega", issue=[self.REF], coluna="andamento")["id"]
        self.now = datetime.datetime.now().astimezone()

    def chat(self, conversation, state="terminou", machine="casa", task=None):
        return dict(agente="claude", conversa=conversation, maquina=machine, titulo_chat="Chat", estado=state,
                    ts=self.now.isoformat(), tarefa=task or self.task)

    def status(self, *chats, ref=REF):
        with patch.object(rounds, "chats", return_value=list(chats)):
            return rounds.issue_status(self.store, ref, machine="casa", own="minha")["situacao"]

    def test_card_in_progress_alone_does_not_mean_another_conversation(self):
        self.assertEqual(self.status(), "sem_conversa")
        self.assertEqual(self.status(self.chat("minha", "trabalhando")), "sem_conversa")
        self.assertEqual(self.status(self.chat("outra", "trabalhando", task="outra-tarefa")), "sem_conversa")

    def test_open_turn_idle_chat_and_unknown_are_distinct(self):
        self.assertEqual(self.status(self.chat("outra", "trabalhando")), "em_andamento")
        self.assertEqual(self.status(self.chat("outra")), "parada")
        self.assertEqual(self.status(self.chat("outra", machine="trabalho")), "nao_verificado")
        self.assertEqual(self.status(ref="org/app#99"), "nao_verificado")


if __name__ == "__main__":
    unittest.main()
