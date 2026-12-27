"""Regra do commit entregue antes da mensagem (#939)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from memory_runtime import commit_clue as clue


class CommitClueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.root = base / "memoria"; (self.root / "records").mkdir(parents=True)
        self.config = base / "config"; self.config.mkdir()
        self.repo = base / "repo"; self.repo.mkdir()
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.config / "config.json"), YABOOK_STATE=self.tmp.name + "/sessions",
                         YABOOK_QUEUE=self.tmp.name + "/queue")
        env.start(); self.addCleanup(env.stop)
        hook.write_json(hook.config_path(), {"memory_root": str(self.root)})
        self.record(content="Commit de issue leva só o assunto.")

    def record(self, **fields):
        value = {**dict(kind="preference", scope=["Pessoa"], state="confirmed", revision=1, title="Commit só com assunto"), **fields}
        (self.root / "records" / (clue.RULE + ".json")).write_text(json.dumps(value), encoding="utf-8")

    def shell(self, command, session="s1", cwd=None):
        event = dict(hook_event_name="PostToolUse", session_id=session, cwd=str(cwd or self.repo), tool_name="Bash",
                     tool_input=dict(command=command), tool_response={})
        return hook.run(event).get("hookSpecificOutput", {}).get("additionalContext", "")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)

    def commit(self, *messages, branch="12-tarefa"):
        if not (self.repo / ".git").exists():
            self.git("init", "-q")
        self.git("checkout", "-q", "-B", branch)
        self.git("commit", "-q", "--allow-empty", *[part for text in messages for part in ("-m", text)])

    def rows(self, name="CommitCorpo"):
        path = self.config / "hook-stats.jsonl"
        found = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        return [row for row in found if row["event"] == name]

    def test_first_signal_delivers_once_per_conversation(self):
        for number, command in enumerate(("git add -A", "git diff --stat", "cd x && rtk git status -sb", 'git -C "a b" -c a=b diff')):
            with self.subTest(command=command):
                self.assertIn("só o assunto", self.shell(command, session=f"p{number}"))
                self.assertEqual(self.shell("git status", session=f"p{number}"), "")

    def test_other_commands_and_quoted_text_add_nothing(self):
        for command in ("git log -3", "ls", 'echo "rode git status"', "cat > x <<'EOF'\ngit status\nEOF", "echo $((1 << n)); cat > x <<'EOF'\ngit status\nEOF",
                        "git commit -m 'x'", "git diff-tree HEAD"):
            self.assertEqual(self.shell(command), "", command)

    def test_compaction_allows_a_new_delivery(self):
        self.assertTrue(self.shell("git status"))
        hook.run(dict(hook_event_name="SessionStart", session_id="s1", cwd=str(self.repo), source="compact"))
        self.assertTrue(self.shell("git status"))

    def test_rule_already_delivered_by_the_search_is_not_repeated(self):
        hook.write_json(hook.state_path(dict(session_id="s3")), {"project": hook.project(str(self.repo)),
                                                                 "delivered": {"own:%s@1" % clue.RULE: ["knowledge"]}})
        self.assertEqual(self.shell("git status", session="s3"), "")

    def test_text_follows_the_record_and_stays_within_the_limit(self):
        self.record(content="x" * 2000)
        self.assertEqual(len(self.shell("git status", session="a")), clue.LIMIT)
        self.record(content="Regra antiga.", state="superseded")
        self.assertEqual(self.shell("git status", session="b"), "")
        (self.root / "records" / (clue.RULE + ".json")).unlink()
        self.assertEqual(self.shell("git status", session="c"), "")

    def test_failure_never_blocks(self):
        with patch.object(clue, "rule", side_effect=OSError("disco")):
            self.assertEqual(self.shell("git status"), "")
        self.assertEqual(self.rows("MemoriaCommit")[0]["result"], "erro")

    def test_commit_is_logged_without_its_text(self):
        self.commit("feat: um", "Motivo secreto.")
        self.shell("git commit -m 'feat: um'")
        self.shell("git status")
        self.commit("feat: dois", "Co-Authored-By: A <a@a>")
        self.shell("cd / && git -C %s commit -m 'feat: dois'" % self.repo.as_posix())
        self.shell("git commit --dry-run")  # HEAD repetido não conta de novo
        self.commit("chore: tres", "Exceção via bypass.", branch="main")
        self.shell("git add . && git commit -m x")
        self.assertEqual([(r["corpo"], r["regra"], r["tipo"], r["issue"]) for r in self.rows()],
                         [(True, False, "issue", 12), (False, True, "issue", 12), (True, True, "bypass", None)])
        self.assertNotIn("secreto", (self.config / "hook-stats.jsonl").read_text(encoding="utf-8"))

    def test_rule_delivered_with_the_commit_does_not_count_for_it(self):
        self.commit("feat: um", "Corpo.")
        self.assertTrue(self.shell("git add -A && git commit -m 'feat: um'"))
        self.assertFalse(self.rows()[0]["regra"])

    def test_old_head_is_not_this_commit(self):
        self.assertIsNone(clue.describe("abc\n100\nHEAD -> 1-a\nfeat: x", now=5000))

    def test_merge_message_written_by_git_is_not_measured(self):
        self.assertIsNone(clue.describe("abc\n100\nHEAD -> 1-a\nMerge branch 'main' into 1-a", now=100))
        self.assertIsNotNone(clue.describe("abc\n100\nHEAD -> 1-a\nfeat: x", now=100))

    def test_summary_separates_commits_that_may_have_body(self):
        row = lambda n, **f: dict(dict(event="CommitCorpo", commit=str(n), corpo=True, regra=False, tipo="issue", issue=1, sessao="a"), **f)
        self.assertEqual(clue.summary([row(1), row(1), row(2, regra=True, corpo=False), row(3, issue=9), row(4, tipo="bypass")], {9}),
                         dict(medida="commits", conversas=1, sem_regra=dict(commits=1, com_corpo=1), com_regra=dict(commits=1, com_corpo=0),
                              permitido_pacote=dict(commits=1, com_corpo=1), permitido_bypass=dict(commits=1, com_corpo=1)))


if __name__ == "__main__":
    unittest.main()
