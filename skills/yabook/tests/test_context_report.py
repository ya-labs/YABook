import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_context_report as context_report
import yabook_hook as hook


class ContextReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.stats = Path(self.tmp.name) / "hook-stats.jsonl"

    def test_context_records_components_session_and_total_without_changing_text(self):
        config = Path(self.tmp.name) / "config.json"
        hook.SESSION["id"] = "abc123"
        with patch.object(hook, "config_path", return_value=config):
            output = hook.context("UserPromptSubmit", "x" * 400, parts=dict(regras=200, memoria=160, tarefa=40, vazio=0))
        self.assertEqual(output["hookSpecificOutput"]["additionalContext"], "x" * 400)
        entry = json.loads((Path(self.tmp.name) / "hook-stats.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(entry["componentes"], dict(regras=50, memoria=40, tarefa=10))
        self.assertEqual((entry["sessao"], entry["tokens_total"]), ("abc123", 100))

    def test_report_totals_by_component_and_ranks_sessions(self):
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        rows = [dict(ts=now, sessao="s1", componentes=dict(regras=100, memoria=40)),
                dict(ts=now, sessao="s1", componentes=dict(git=10)),
                dict(ts=now, sessao="s2", componentes=dict(regras=500)),
                dict(ts=now, event="Stop", chars=0),
                dict(ts="2000-01-01T00:00:00", sessao="s3", componentes=dict(regras=9999))]
        self.stats.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        result = context_report.report(self.stats, 7, top=1)
        self.assertEqual(result["por_componente"], dict(regras=600, memoria=40, git=10))
        self.assertEqual((result["injecoes"], result["sessoes"], result["tokens_estimados"]), (3, 2, 650))
        self.assertEqual(result["maiores_sessoes"][0]["sessao"], "s2")


if __name__ == "__main__":
    unittest.main()
