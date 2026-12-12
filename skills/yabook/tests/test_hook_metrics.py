import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from tasks_runtime import metrics

DENY = {"hookSpecificOutput": {"permissionDecision": "deny",
                               "permissionDecisionReason": "YABook: merge exige pedido explícito da pessoa."}}


class HookMetricsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"),
                         YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue"))
        env.start(); self.addCleanup(env.stop)

    def stats(self, event):
        path = self.home / "hook-stats.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        return [row for row in rows if row["event"] == event]

    def test_same_call_released_after_denial_is_recorded_once(self):
        state = {}
        merge = dict(tool_name="Bash", tool_input=dict(command="gh pr merge 12"))
        hook.track_denial(merge, state, DENY)
        hook.track_denial(dict(tool_name="Bash", tool_input=dict(command="git status")), state, {})
        self.assertEqual(self.stats("BloqueioLiberado"), [])
        hook.track_denial(merge, state, {})
        hook.track_denial(merge, state, {})
        released = self.stats("BloqueioLiberado")
        self.assertEqual(len(released), 1)
        self.assertIn("merge exige pedido", released[0]["reason"])
        self.assertEqual(state["negados"], {})

    def test_old_denial_expires(self):
        state = {}
        merge = dict(tool_name="Bash", tool_input=dict(command="gh pr merge 12"))
        hook.track_denial(merge, state, DENY)
        for entry in state["negados"].values():
            entry["em"] -= hook.DENIAL_WINDOW + 1
        hook.track_denial(merge, state, {})
        self.assertEqual(self.stats("BloqueioLiberado"), [])

    def test_main_records_latency_per_hook(self):
        hook.write_json(hook.config_path(), {})
        event = dict(hook_event_name="SessionStart", session_id="s1", cwd=str(self.home), source="startup")
        with patch.object(hook, "git", return_value=""), patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(hook.main([], io.StringIO(json.dumps(event))), 0)
        latency = self.stats("Latencia")
        self.assertEqual([row["evento"] for row in latency], ["SessionStart"])
        self.assertIsInstance(latency[0]["ms"], float)

    def test_summary_groups_latency_by_hook_and_counts_releases(self):
        stats = [dict(ts="2026-12-11T10:00:00", event="Latencia", evento="PreToolUse", ms=10.0),
                 dict(ts="2026-12-11T10:00:01", event="Latencia", evento="PreToolUse", ms=30.0),
                 dict(ts="2026-12-11T10:00:02", event="BloqueioLiberado", reason="YABook: Size ausente; informe."),
                 dict(ts="2026-12-11T10:00:03", event="PreToolUse", result="deny", reason="YABook: Size ausente; x")]
        hook_summary = metrics.summarize(self.home / "dados", "casa", "2026-12-11", stats)["hook"]
        self.assertEqual(hook_summary["latencia_ms"]["PreToolUse"]["n"], 2)
        self.assertNotIn("Latencia", hook_summary["latencia_ms"])
        self.assertEqual(hook_summary["liberados"], {"Size ausente": 1})
        self.assertEqual(hook_summary["bloqueios"], {"Size ausente": 1})


if __name__ == "__main__":
    unittest.main()
