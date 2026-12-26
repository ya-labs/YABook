"""Busca com o caminho repetido chega agrupada ao agente, sem perder linha e sem trocar o comando."""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import saida_curta
import yabook_hook as hook

FOLDER = "skills/yabook/scripts/tasks_runtime/"
SEARCH = "\n".join(f"{FOLDER}{name}.py:{number}:    valor = {number}" for name in ("a", "b") for number in range(1, 31))


def ungroup(text):
    """Refaz a saída original a partir da agrupada."""
    rows, path = [], None
    for line in text.split("\n"):
        if path and re.match(r"  \d+:", line):
            rows.append(path + line[2:])
        elif line.endswith(":") and "/" in line:
            path = line
        else:
            path = None
            rows.append(line)
    return "\n".join(rows)


class ShortOutputTest(unittest.TestCase):
    def event(self, stdout, tool="Bash", **response):
        return dict(tool_name=tool, tool_response=dict(dict(stdout=stdout, stderr="", interrupted=False, isImage=False), **response))

    def test_repeated_path_appears_once_and_every_line_can_be_rebuilt(self):
        grouped = saida_curta.group_paths(SEARCH)
        self.assertEqual(grouped.count(FOLDER), 2)
        self.assertLess(len(grouped), len(SEARCH) * 0.6)
        self.assertEqual(ungroup(grouped), SEARCH)

    def test_windows_path_and_line_ending_are_kept(self):
        text = "\n".join(f"C:\\app\\x.js:{number}:  linha\r" for number in range(3))
        self.assertEqual(saida_curta.group_paths(text), "C:\\app\\x.js:\n  0:  linha\r\n  1:  linha\r\n  2:  linha\r")

    def test_errors_warnings_and_test_failures_stay_identical(self):
        other = "\n".join(["FAILED tests/test_a.py::test_b - AssertionError", "warning: chave exposta", "", "Traceback:",
                           '  File "a.py", line 3', "12:30:01 inicio", "12:30:02 meio", "12:30:03 fim"])
        self.assertEqual(saida_curta.group_paths(other), other)
        self.assertTrue(saida_curta.group_paths(SEARCH + "\n" + other).endswith("\n" + other))

    def test_output_without_worthwhile_gain_is_not_replaced(self):
        for event in (self.event("a.py:1:x\na.py:2:y"), self.event("texto " * 2000), self.event(SEARCH, tool="Read"),
                      self.event(SEARCH, interrupted=True), self.event(SEARCH, isImage=True),
                      self.event(SEARCH, persistedOutputPath="/tmp/saida.txt"), dict(tool_name="Bash", tool_response=SEARCH)):
            self.assertIsNone(saida_curta.shorter(event))

    def test_other_response_fields_are_kept(self):
        result = saida_curta.shorter(self.event(SEARCH, stderr="grep: x: Permission denied", campo_novo=1))
        self.assertEqual((result["stderr"], result["campo_novo"], result["interrupted"]), ("grep: x: Permission denied", 1, False))


class ShortOutputHookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        home = Path(self.tmp.name)
        env = patch.dict(os.environ, dict(YABOOK_CONFIG=str(home / "config.json"), YABOOK_STATE=str(home / "sessions"),
                                          YABOOK_QUEUE=str(home / "queue")))
        env.start(); self.addCleanup(env.stop)
        self.event = dict(session_id="s", cwd=str(home), hook_event_name="PostToolUse", tool_name="Bash",
                          tool_input=dict(command="grep -rn valor skills"),
                          tool_response=dict(stdout=SEARCH, stderr="", interrupted=False, isImage=False))

    def test_claude_receives_the_grouped_output_and_the_command_is_untouched(self):
        specific = hook.run(dict(self.event, agent="claude"))["hookSpecificOutput"]
        self.assertEqual(ungroup(specific["updatedToolOutput"]["stdout"]), SEARCH)
        self.assertNotIn("updatedInput", specific)
        self.assertNotIn("permissionDecision", specific)

    def test_other_agents_keep_the_original_output(self):
        for agent in ("codex", "kilo", "unknown"):
            self.assertNotIn("updatedToolOutput", hook.run(dict(self.event, agent=agent)).get("hookSpecificOutput", {}))

    def test_notice_and_grouped_output_go_together(self):
        with patch.object(hook, "file_clue", return_value="aviso"), patch.object(hook, "commit_clue", return_value="aviso"):
            specific = hook.run(dict(self.event, agent="claude"))["hookSpecificOutput"]
        self.assertEqual(specific["additionalContext"], "aviso")
        self.assertIn("updatedToolOutput", specific)

    def test_failure_keeps_the_notices_and_the_original_output(self):
        with patch.object(hook, "commit_clue", return_value="aviso"), \
                patch.object(saida_curta, "shorter", side_effect=ValueError("quebrou")):
            specific = hook.run(dict(self.event, agent="claude"))["hookSpecificOutput"]
        self.assertEqual(specific, dict(hookEventName="PostToolUse", additionalContext="aviso"))


if __name__ == "__main__":
    unittest.main()
