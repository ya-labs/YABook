"""Aviso de espera do CI com sleep e de entrega do PR à mão (#1018)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import aviso_entrega as aviso
import yabook_hook as hook


class DetectionTest(unittest.TestCase):
    def test_sleep_waiting_for_ci_or_in_a_loop(self):
        for command in ("sleep 60; gh pr checks 12", "Start-Sleep -Seconds 30; gh run list -L 1",
                        "while ! gh pr checks 12; do sleep 20; done", "do { Start-Sleep 15 } until ($ok)",
                        "for i in $(seq 10); do sleep 30; done"):
            self.assertTrue(aviso.waits_with_sleep(command), command)

    def test_short_sleep_and_quoted_text_are_not_waits(self):
        for command in ("sleep 2 && cat saida.log", "git commit -m 'sleep enquanto gh pr checks'",
                        'python -c "import time; time.sleep(3)"', "gh pr checks 12 --watch --fail-fast",
                        "cat > x <<'EOF'\nwhile true; do sleep 1; done\nEOF"):
            self.assertFalse(aviso.waits_with_sleep(command), command)

    def test_delivery_needs_push_then_pr_then_checks_or_merge(self):
        seen = []
        self.assertEqual(aviso.manual_delivery("git push -u origin x", seen), "")
        self.assertEqual(aviso.manual_delivery('gh pr create --base dev --body "depois gh pr merge"', seen), "")
        self.assertEqual(aviso.manual_delivery("gh pr checks 12 --watch", seen), "checks")
        self.assertEqual(aviso.manual_delivery("gh pr merge 12 --squash", []), "")  # sem push e PR antes
        self.assertEqual(aviso.manual_delivery("git push && gh pr create -f && gh pr merge 1", []), "merge")

    def test_configuration_turns_it_off(self):
        self.assertFalse(aviso.enabled({"entregar": {"avisos": False}}))
        self.assertFalse(aviso.enabled({"entregar": {"ligado": False}}))
        self.assertTrue(aviso.enabled({}))


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"), YABOOK_STATE=str(self.home / "sessions"),
                         YABOOK_QUEUE=str(self.home / "queue"))
        env.start(); self.addCleanup(env.stop)
        hook.write_json(hook.config_path(), {})

    def shell(self, command, session="s1"):
        event = dict(hook_event_name="PostToolUse", session_id=session, cwd=self.tmp.name, tool_name="Bash",
                     tool_input=dict(command=command), tool_response={})
        with patch.object(hook, "git", return_value=""), patch.object(hook, "tasks_capture", return_value=None):
            return hook.run(event).get("hookSpecificOutput", {}).get("additionalContext", "")

    def rows(self):
        path = self.home / "hook-stats.jsonl"
        found = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        return [row for row in found if row["event"] == "AvisoEntrega"]

    def test_wait_notice_once_per_conversation(self):
        self.assertIn("gh pr checks <n> --watch", self.shell("sleep 60; gh pr checks 12"))
        self.assertNotIn("sem `sleep`", self.shell("sleep 60; gh pr checks 12"))
        self.assertIn("sem `sleep`", self.shell("sleep 60; gh pr checks 12", session="s2"))
        self.assertEqual([(row["tipo"], row["verbo"]) for row in self.rows()], [("espera", "sleep")] * 2)
        self.assertNotIn("checks 12", json.dumps(self.rows()))  # só o verbo, nunca o comando

    def test_manual_delivery_notice_once(self):
        self.assertNotIn("yabook_entregar", self.shell("git push -u origin x"))  # push sozinho não avisa
        self.assertNotIn("yabook_entregar", self.shell("gh pr create --base dev -f"))
        self.assertIn("yabook_entregar.py\" --integrar", self.shell("gh pr checks 12 --watch"))
        self.assertNotIn("yabook_entregar", self.shell("gh pr merge 12 --squash"))
        self.assertEqual([(row["tipo"], row["verbo"]) for row in self.rows()], [("entrega", "checks")])

    def test_short_sleep_and_disabled_config_say_nothing(self):
        self.assertNotIn("YABook: espere", self.shell("sleep 2 && cat x"))
        hook.write_json(hook.config_path(), {"entregar": {"avisos": False}})
        self.assertNotIn("YABook: espere", self.shell("sleep 60; gh pr checks 12"))
        self.assertEqual(self.rows(), [])


if __name__ == "__main__":
    unittest.main()
