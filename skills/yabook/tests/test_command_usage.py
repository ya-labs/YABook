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


class CommandUsageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.root = self.home / "projeto"; self.root.mkdir()
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"),
                         YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue"))
        env.start(); self.addCleanup(env.stop)
        git = patch.object(hook, "git", side_effect=lambda cwd, *args: "feature" if args == ("branch", "--show-current") else "")
        git.start(); self.addCleanup(git.stop)
        hook.write_json(hook.config_path(), {})

    def stats(self, event):
        path = self.home / "hook-stats.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        return [json.loads(line) for line in lines if json.loads(line)["event"] == event]

    def test_command_name_keeps_modifier_command_and_subcommand_only(self):
        cases = {
            "do dev ship": "do dev ship", "do entregar": "do texto livre", "plan isso que fizemos": "plan",
            "do plan roadmap": "do plan roadmap", "mode: auto. desenvolva tudo": "mode auto",
            "bypass editar o README": "bypass", "do memory P-1a2b": "do memory", "task metricas --dias 3": "task metricas",
            "issue package Pacote": "issue package", "desenvolva todas essas issues": "texto livre",
            "do faça algo secreto": "do texto livre", "": "help",
        }
        for command, expected in cases.items():
            with self.subTest(command=command):
                self.assertEqual(hook.command_name(command), expected)

    def test_prompt_records_commands_without_arguments(self):
        hook.run(dict(session_id="s1", cwd=str(self.root), hook_event_name="UserPromptSubmit",
                      prompt="$yabook plan métricas sigilosas & do issue package Pacote X"))
        hook.run(dict(session_id="s1", cwd=str(self.root), hook_event_name="UserPromptSubmit", prompt="como está o projeto?"))
        hook.run(dict(session_id="s1", cwd=str(self.root), hook_event_name="UserPromptSubmit",
                      prompt="<command-name>/yabook:yabook</command-name>\n<command-args>do dev ship</command-args>"))
        recorded = [entry["comandos"] for entry in self.stats("Comando")]
        self.assertEqual(recorded, [["plan", "do issue package"], ["do dev ship"]])
        self.assertNotIn("sigilosas", (self.home / "hook-stats.jsonl").read_text(encoding="utf-8"))

    def test_daily_summary_counts_commands(self):
        stats = [dict(ts="2026-12-11T10:00:00", event="Comando", comandos=["plan", "do dev ship"]),
                 dict(ts="2026-12-11T11:00:00", event="Comando", comandos=["plan"])]
        summary = metrics.summarize(self.home / "dados", "casa", "2026-12-11", stats)
        self.assertEqual(summary["hook"]["comandos"], {"plan": 2, "do dev ship": 1})


if __name__ == "__main__":
    unittest.main()
