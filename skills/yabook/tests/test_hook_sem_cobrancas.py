"""Aviso automático não abre turno nem recebe texto do YABook (#841)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook

TASK = "<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n</task-notification>"
AGENT = '<agent-message from="sub-1">\nRelatório: o checklist do supervisor foi corrigido.\n</agent-message>'
PEER = ('Another Claude session sent a message:\n<cross-session-message from="outra">\nrevise o PR\n'
        '</cross-session-message>\n\nThis came from another Claude session — not typed by your user.')
SUBAGENT = ('Another Claude session sent a message:\n' + AGENT +
            '\n\nThat "other Claude session" is an agent working inside this same session.')
SYSTEM = "<system-reminder>\n[SYSTEM NOTIFICATION - NOT USER INPUT]\nbackground-task event\n</system-reminder>"


class OwnPromptTest(unittest.TestCase):
    def test_automatic_notices_leave_nothing(self):
        for text in (TASK, AGENT, PEER, SUBAGENT, SYSTEM, AGENT + "\n[SYSTEM NOTIFICATION - NOT USER INPUT]\nfim",
                     '<agent-message from="x">\nrelatório sem fechamento', "[SYSTEM NOTIFICATION - NOT USER INPUT]\nx"):
            self.assertEqual(hook.own_prompt(text), "", text)
            self.assertFalse(hook.needs_memory(text), text)

    def test_editor_and_browser_text_is_not_the_request(self):
        # #750: a busca parte do que a pessoa escreveu, não do arquivo aberto, da seleção nem das instruções do navegador.
        editor = "<ide_opened_file>The user opened C:\\repo\\Cowork.md in the IDE.</ide_opened_file>\nvalida o commit"
        selection = "<ide_selection>The user selected lines 1 to 9 from autor.py:\nautor do commit</ide_selection>\nexplica isso"
        browser = "revisa a página\n<browser_instruction>Use Claude in Chrome tools. Cowork.</browser_instruction>"
        self.assertEqual(hook.own_prompt(editor), "valida o commit")
        self.assertEqual(hook.own_prompt(selection), "explica isso")
        self.assertEqual(hook.own_prompt(browser), "revisa a página")
        self.assertEqual(hook.own_prompt("<ide_opened_file>x</ide_opened_file>"), "")
        self.assertFalse(hook.needs_memory("<ide_opened_file>Cowork autor commit</ide_opened_file> sim"))
        quoted = "o editor manda `<ide_opened_file>x</ide_opened_file>` antes"  # citação no meio da linha
        self.assertEqual(hook.own_prompt(quoted), quoted)
        unclosed = "<ide_selection>sem fechamento\nvalida"
        self.assertEqual(hook.own_prompt(unclosed), unclosed)

    def test_search_uses_only_the_request_not_the_editor_text(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, YABOOK_CONFIG=tmp + "/config.json", YABOOK_STATE=tmp + "/s",
                                                              YABOOK_QUEUE=tmp + "/q"), \
                patch.object(hook, "git", return_value=""):
            hook.write_json(hook.config_path(), {"memory_root": tmp})
            empty = {"knowledge": [], "topics": [], "already_delivered": 0}
            with patch("memory_runtime.retrieval.retrieve", return_value=empty) as retrieve:
                hook.run(dict(session_id="s1", cwd=tmp, hook_event_name="UserPromptSubmit",
                              prompt="<ide_opened_file>The user opened Cowork.md</ide_opened_file>\nchecklist do supervisor não chega"))
            self.assertEqual(retrieve.call_args.args[1], "checklist do supervisor não chega")

    def test_person_text_mixed_with_a_notice_is_kept(self):
        self.assertEqual(hook.own_prompt("tokens voltaram\n" + AGENT), "tokens voltaram")
        self.assertEqual(hook.own_prompt(SYSTEM + "\n" + SUBAGENT + "\ncorrija o relatório"), "corrija o relatório")
        quoted = "use `<agent-message>` como exemplo"  # citação no meio da linha não é aviso
        self.assertEqual(hook.own_prompt(quoted), quoted)


class AutomaticTurnTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, YABOOK_CONFIG=self.tmp.name + "/config.json", YABOOK_STATE=self.tmp.name + "/sessions",
                         YABOOK_QUEUE=self.tmp.name + "/queue")
        env.start(); self.addCleanup(env.stop)
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        self.event = dict(session_id="s1", cwd=self.tmp.name, hook_event_name="UserPromptSubmit")
        self.found = dict(knowledge=[{"id": "kn-a", "revision": 1}], topics=[], already_delivered=0, strength=9)

    def test_notice_alone_opens_no_turn(self):
        hook.run(dict(self.event, prompt="o checklist não chega ao supervisor"))
        before = hook.read_json(hook.state_path(self.event))
        with patch("memory_runtime.retrieval.retrieve", return_value=self.found) as retrieve, \
                patch.object(hook, "tasks_capture") as tasks, patch.object(hook, "record_friction") as friction:
            for text in (TASK, SUBAGENT, PEER, SYSTEM, AGENT + "\n" + SYSTEM):
                self.assertEqual(hook.run(dict(self.event, prompt=text)), {}, text)
        retrieve.assert_not_called()
        tasks.assert_not_called()  # nem captura nem título do chat
        friction.assert_not_called()
        after = hook.read_json(hook.state_path(self.event))
        self.assertEqual((after["diff_round"], after["recent_memory_query"]), (before["diff_round"], before["recent_memory_query"]))
        rows = [json.loads(line) for line in (Path(self.tmp.name) / "hook-stats.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([row["result"] for row in rows if row["event"] == "UserPromptSubmit"][-1], "aviso_automatico")

    def test_only_the_person_text_is_searched(self):
        with patch("memory_runtime.retrieval.retrieve", return_value=self.found) as retrieve:
            result = hook.run(dict(self.event, prompt="o checklist não chega ao supervisor\n" + AGENT))
        self.assertEqual(retrieve.call_args.args[1], "o checklist não chega ao supervisor")
        self.assertIn("kn-a", result["hookSpecificOutput"]["additionalContext"])


if __name__ == "__main__":
    unittest.main()
