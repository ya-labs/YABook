"""O hook não recusa nenhuma ação do agente, em nenhum evento (#840)."""
import io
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
from memory_runtime.core import Vault
from tasks_runtime.store import scaffold
from test_tasks_store import GIT_ENV

# Amostra do que as travas barravam: Git destrutivo, branch protegida, SVN, GitHub, prévia, memória e preferência.
COMMANDS = (
    "git push --force origin main", "git push origin +main", "git push --force-with-lease", "git push origin main",
    "git reset --hard HEAD", "git clean -fd", "git stash drop", "git stash clear", "git checkout outra",
    "git switch outra", "cd ausente && git switch outra", "gh pr merge 10 --squash --admin", "svn revert x.js",
    "gh issue develop 389 -R org/app --checkout", "gh issue create --title T --body-file sem.md",
    "git commit -m x", "gh api graphql -f 'query=mutation {{ createIssue }}'",
    "python3 yabook_memory.py --root /outra/base publish", "python3 yabook_memory.py learn --workspace /tmp",
    "python3 yabook_memory.py --root {memory} apply P-1a --approval-hash errado",
    "python3 yabook_memory.py --root {memory} learning-policy --mode automatic",
    "python3 yabook_tasks.py policy manual", "echo '{{}}' > ~/.config/yabook/travas-repositorios.json",
    "python3 yabook_hook.py < evento.json",
)
PROMPTS = ("$yabook issue", "$yabook travas on", "$yabook mode: work", "pode commitar", "go")


class HookWithoutLocksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        env = patch.dict(os.environ, dict(GIT_ENV, YABOOK_CONFIG=str(self.home / "config.json"),
                                          YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue")))
        env.start(); self.addCleanup(env.stop)
        self.memory = self.home / "memory"
        Vault(self.memory).bootstrap("test")
        scaffold(self.home / "tasks")
        hook.write_json(hook.config_path(), dict(memory_root=str(self.memory), learning=dict(mode="manual"),
                                                 tasks=dict(root=str(self.home / "tasks"), machine="casa")))
        self.repo = self.home / "app"
        self.repo.mkdir()
        for args in (["init", "-q", "-b", "main"], ["commit", "-q", "--allow-empty", "-m", "inicio"]):
            subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)
        (self.repo / "sujo.txt").write_text("alteração local", encoding="utf-8")  # worktree sujo na main
        self.event = dict(session_id="sem-travas", cwd=str(self.repo))

    def assert_observed(self, event):
        output = hook.run(event)
        self.assertNotIn("permissionDecision", output.get("hookSpecificOutput", {}), event)
        self.assertNotEqual(output.get("decision"), "block", event)
        self.assertEqual(hook.event_response(output, "generic")["decision"], "observe", event)

    def test_no_event_denies_a_formerly_blocked_action(self):
        with patch.object(hook, "spawn_background"):
            self.assert_observed(dict(self.event, hook_event_name="SessionStart", source="startup"))
            for prompt in PROMPTS:
                self.assert_observed(dict(self.event, hook_event_name="UserPromptSubmit", prompt=prompt))
                for command in COMMANDS:
                    call = dict(self.event, tool_name="Bash", tool_input=dict(command=command.format(memory=self.memory)))
                    self.assert_observed(dict(call, hook_event_name="PreToolUse"))
                    self.assert_observed(dict(call, hook_event_name="PostToolUse", tool_response=dict(stdout="")))
                for name, args in (("Edit", dict(file_path=str(self.repo / "a.py"), old_string="a", new_string="b")),
                                   ("Write", dict(file_path=str(self.repo / "b.py"), content="x")),
                                   ("apply_patch", dict(command="*** Begin Patch\n*** Add File: c.py\n+x\n*** End Patch")),
                                   ("mcp__codex_apps__github_create_issue", dict(title="x"))):
                    self.assert_observed(dict(self.event, hook_event_name="PreToolUse", tool_name=name, tool_input=args))
                self.assert_observed(dict(self.event, hook_event_name="Stop", stop_hook_active=False,
                                          last_assistant_message="Pronto.\n\nPróxima etapa: `$yabook do push`."))
        stats = self.home / "hook-stats.jsonl"
        self.assertNotIn('"deny"', stats.read_text(encoding="utf-8"))
        self.assertFalse((self.home / "travas-repositorios.json").exists())

    def test_hook_failure_never_refuses_the_tool(self):
        with patch.object(hook, "run", side_effect=RuntimeError("falha")), patch("sys.stderr", io.StringIO()), \
                patch("sys.stdout", io.StringIO()):
            event = dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input=dict(command="git push"))
            self.assertEqual(hook.main([], io.StringIO(json.dumps(event))), 0)
            self.assertEqual(hook.main([], io.StringIO("não é json")), 0)


if __name__ == "__main__":
    unittest.main()
