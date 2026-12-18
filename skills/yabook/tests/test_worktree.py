import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_worktree as worktree
from tasks_runtime import rounds
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV


class WorktreeTest(unittest.TestCase):
    """Repositórios Git reais, com remoto temporário; só a consulta de PRs é simulada."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(os.path.realpath(self.tmp.name))
        env = patch.dict(os.environ, dict(GIT_ENV, YABOOK_CONFIG=str(self.base / "sem-config.json")))
        env.start(); self.addCleanup(env.stop)
        self.repo, self.folder = self.base / "app", self.base / "app-12"
        self.git(self.base, "init", "-q", "-b", "main", str(self.repo))
        # O caminho termina como um endereço do GitHub, para o comando aceitar o remoto local.
        self.origin = self.base / "github.com/org/app.git"
        self.git(self.base, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.git(self.repo, "remote", "add", "origin", self.origin.as_posix())
        self.commit(self.repo, "base.txt", "base", "base")
        (self.repo / ".gitignore").write_text("__pycache__/\n*.env\n", encoding="utf-8")
        self.git(self.repo, "add", "."); self.git(self.repo, "commit", "-qm", "ignorados")
        self.git(self.repo, "worktree", "add", "-q", "-b", "12-entrega", str(self.folder))
        self.head = self.commit(self.folder, "novo.txt", "entrega", "feat: entrega")
        self.git(self.repo, "push", "-q", "origin", "main", "12-entrega")
        self.prs = [self.pr(20, "12-entrega", self.head)]
        original = worktree.run

        def run(*args, **options):
            if args[0] != "gh":
                return original(*args, **options)
            if self.prs is None:
                return subprocess.CompletedProcess(args, 1, "", "sem rede")
            chosen = [pr for pr in self.prs if ("--head" not in args or pr["headRefName"] == args[args.index("--head") + 1])
                      and ("--base" not in args or (pr["baseRefName"], pr["state"]) == (args[args.index("--base") + 1], "OPEN"))]
            return subprocess.CompletedProcess(args, 0, json.dumps(chosen), "")
        fake = patch.object(worktree, "run", side_effect=run)
        fake.start(); self.addCleanup(fake.stop)

    def pr(self, number, branch, commit, state="MERGED", base="main", cross=False):
        return dict(number=number, state=state, headRefName=branch, headRefOid=commit, baseRefName=base, isCrossRepository=cross)

    def remote(self, branch="12-entrega"):
        return self.git(self.origin, "for-each-ref", "--format=%(objectname)", "refs/heads/" + branch)

    def branch(self, name, merged=None, push=True):
        """Branch com um commit próprio, publicada e, com `merged`, integrada pelo PR desse número."""
        self.git(self.repo, "switch", "-q", "-c", name, "main")
        commit = self.commit(self.repo, name + ".txt", name, name)
        self.git(self.repo, "switch", "-q", "main")
        if push:
            self.git(self.repo, "push", "-q", "origin", name)
        if merged:
            self.prs.append(self.pr(merged, name, commit))
        return commit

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
        self.assertTrue(self.remote())
        return result

    def test_squashed_delivery_is_recognized_and_removed(self):
        self.squash()
        self.assertTrue(self.git(self.repo, "diff", "--name-only", "main", "12-entrega"))
        preview = self.clean(apply=False)
        self.assertEqual((preview["entregue"], preview["pr"], preview["pode_remover"], preview["removida"]), (True, 20, True, False))
        self.assertTrue(self.folder.is_dir())
        self.assertEqual(self.remote(), self.head)
        (self.folder / "__pycache__").mkdir()
        (self.folder / "__pycache__/a.pyc").write_text("cache", encoding="utf-8")
        self.assertTrue(self.clean()["removida"])
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.git(self.repo, "branch", "--list", "12-entrega"), "")
        self.assertEqual(len(worktree.worktrees(str(self.repo))), 1)
        self.assertEqual((self.remote(), self.git(self.repo, "branch", "-r", "--list", "*/12-entrega")), ("", ""))
        self.assertEqual([(item["branch"], item["local"], item["remota"], item["pr"]) for item in self.erased()],
                         [("12-entrega", self.head, self.head, 20)])

    def erased(self):
        return [json.loads(line) for line in
                (self.repo / ".git/yabook/branches-apagadas.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_remote_that_moved_after_the_merge_keeps_everything(self):
        self.squash()
        other = self.base / "outra-maquina"
        self.git(self.base, "clone", "-q", "-b", "12-entrega", str(self.origin), str(other))
        commit = self.commit(other, "depois.txt", "depois", "feat: depois do merge")
        self.git(other, "push", "-q", "origin", "12-entrega")
        self.kept("branch remota: há commit fora do PR integrado #20")
        self.assertEqual(self.remote(), commit)

    def test_remote_that_moves_during_the_cleanup_is_refused_by_the_lease(self):
        item = dict(branch="12-entrega", local=self.head, remota=self.git(self.repo, "rev-parse", "main"), pr=20)
        self.assertIn("remota não foi apagada", worktree.erase(str(self.repo), [item])["12-entrega"])
        self.assertEqual(self.remote(), self.head)
        self.assertTrue(self.git(self.repo, "branch", "--list", "12-entrega"))

    def test_remote_already_deleted_by_github_is_fine_and_unreachable_is_not(self):
        self.git(self.origin, "update-ref", "-d", "refs/heads/12-entrega")
        self.assertTrue(self.clean(apply=False)["pode_remover"])
        self.git(self.repo, "remote", "set-url", "origin", (self.base / "fora/github.com/org/app.git").as_posix())
        self.assertIn("não foi possível consultar a branch remota", self.clean()["motivos"])
        self.assertTrue(self.folder.is_dir())

    def test_delivery_made_in_the_main_checkout_returns_to_the_updated_default_branch(self):
        head = self.branch("13-principal", merged=30)
        self.git(self.repo, "merge", "-q", "--squash", "13-principal"); self.git(self.repo, "commit", "-qm", "Principal (#30)")
        self.git(self.repo, "push", "-q", "origin", "main")
        landed = self.git(self.repo, "rev-parse", "main")
        self.git(self.repo, "reset", "-q", "--hard", "HEAD~1"); self.git(self.repo, "switch", "-q", "13-principal")
        (self.repo / "local.env").write_text("CHAVE=1", encoding="utf-8")
        (self.repo / "base.txt").write_text("mudou", encoding="utf-8")
        self.assertIn("arquivos alterados ou novos: base.txt", self.clean("13-principal")["motivos"])
        self.git(self.repo, "checkout", "-q", "base.txt")
        self.assertTrue(self.clean("13-principal")["removida"])
        self.assertEqual((self.git(self.repo, "branch", "--show-current"), self.git(self.repo, "rev-parse", "HEAD")), ("main", landed))
        self.assertEqual((self.remote("13-principal"), self.git(self.repo, "branch", "--list", "13-*")), ("", ""))
        self.assertTrue((self.repo / "local.env").exists())
        self.assertEqual(self.erased()[0]["local"], head)

    def test_pr_merged_outside_the_default_branch_is_not_a_delivery(self):
        self.prs[0]["baseRefName"] = "11-outra"
        self.kept("integrado em 11-outra, não na principal")

    def test_branch_used_as_base_by_an_open_pr_is_kept(self):
        self.prs.append(self.pr(21, "14-empilhada", "0" * 40, state="OPEN", base="12-entrega"))
        self.kept("o PR #21, aberto, tem a branch como base")

    def sweep(self, apply=False):
        return worktree.sweep(str(self.repo), apply)

    def test_sweep_lists_first_and_erases_only_what_was_listed(self):
        done = self.branch("1-entregue", merged=31)
        self.branch("2-so-remota", merged=32); self.git(self.repo, "branch", "-qD", "2-so-remota")
        self.branch("3-so-local", merged=33, push=False)
        self.branch("4-aberta"); self.prs.append(self.pr(34, "4-aberta", self.git(self.repo, "rev-parse", "4-aberta"), "OPEN"))
        self.branch("5-sem-pr")
        self.branch("6-com-extra", merged=36)
        self.git(self.repo, "switch", "-q", "6-com-extra"); self.commit(self.repo, "extra.txt", "x", "extra")
        self.git(self.repo, "switch", "-q", "main")
        self.branch("plugins", merged=37)
        with self.assertRaisesRegex(ValueError, "prévia antes"):
            self.sweep(True)
        preview = self.sweep()
        self.assertEqual([item["branch"] for item in preview["apagar"]], ["1-entregue", "2-so-remota", "3-so-local"])
        self.assertEqual((preview["locais"], preview["remotas"], preview["apagar"][0]["remota"]), (2, 2, done))
        reasons = {item["branch"]: item["motivo"] for item in preview["manter"]}
        for name, reason in {"12-entrega": "use limpar", "4-aberta": "PR #34 ainda está aberto", "5-sem-pr": "não tem PR integrado",
                             "6-com-extra": "commit fora do PR", "plugins": "permanente", "main": "permanente"}.items():
            self.assertIn(reason, reasons[name])
        self.assertTrue(self.remote("1-entregue"))
        self.branch("7-depois-da-previa", merged=38)
        result = self.sweep(True)
        self.assertEqual((result["locais"], result["remotas"], result["falhas"]), (2, 2, {}))
        self.assertEqual(result["fora_da_previa"], ["7-depois-da-previa"])
        self.assertEqual([self.remote(name) for name in ("1-entregue", "2-so-remota")], ["", ""])
        self.assertTrue(self.remote("7-depois-da-previa") and self.remote("4-aberta") and self.remote("plugins"))
        self.assertEqual([item["branch"] for item in self.erased()], ["1-entregue", "2-so-remota", "3-so-local"])

    def test_sweep_keeps_the_branch_of_a_working_conversation(self):
        self.branch("8-em-uso", merged=39)
        store = SimpleNamespace(list=lambda: [dict(data=dict(id="t8", issue=["Org/app#8"]))])
        for state, expected in (("trabalhando", []), ("terminou", ["8-em-uso"])):
            with patch.object(worktree, "open_tasks", return_value=(store, {})), \
                    patch.object(rounds, "chats", return_value=[dict(tarefa="t8", estado=state)]):
                self.assertEqual([item["branch"] for item in self.sweep()["apagar"]], expected)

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
        self.assertIs(self.kept("branch local: há commit fora do PR integrado #20")["entregue"], False)

    def test_same_commits_redone_by_rebase_are_delivered_but_a_local_merge_is_not(self):
        self.commit(self.repo, "outra.txt", "outra", "outra")
        self.git(self.repo, "checkout", "-q", "-b", "refeita")
        self.git(self.repo, "cherry-pick", self.head)
        self.prs[0]["headRefOid"] = self.git(self.repo, "rev-parse", "HEAD")
        self.git(self.repo, "checkout", "-q", "main")
        self.assertTrue(self.clean(apply=False)["pode_remover"])
        self.git(self.folder, "merge", "-q", "--no-ff", "-m", "merge local", "main")
        self.kept("há commit fora do PR")

    def test_open_missing_or_unknown_pr_keeps_the_folder(self):
        self.prs.append(self.pr(21, "12-entrega", self.head, "OPEN"))
        self.kept("PR #21 ainda está aberto")
        self.prs = [self.pr(9, "12-entrega", self.head, cross=True)]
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
        self.assertIn("é uma branch permanente", self.clean(str(self.repo))["motivos"])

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
