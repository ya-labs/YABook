"""Chat parado esperando a pessoa (#995): o que o hook registra."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path[:0] = [str(SCRIPTS), str(Path(__file__).resolve().parent)]

import yabook_hook as hook  # noqa: E402
from tasks_runtime import waiting  # noqa: E402
import test_tasks_decisions as base  # noqa: E402

QUESTION = "Pronto.\n\n**Você decide:** nada.\n\n**Espera você:** aprovar a cor azul."


class WaitingHookTest(unittest.TestCase):
    setUp = base.DecisionsTest.setUp

    def kinds(self):
        return sorted((conversation, kind) for conversation, _, kind, _ in waiting.pending(self.store))

    def event(self, name, chat="chat-a", **extra):
        payload = dict(session_id=chat, cwd=str(self.home), hook_event_name=name, **extra)
        with patch.object(hook, "config", return_value=dict(tasks=dict(self.cfg, root=str(self.store.root)))), patch.object(hook, "host", return_value="claude"):
            return hook.run(payload)

    def kinds(self):
        return sorted((conversation, kind) for conversation, _, kind, _ in waiting.pending(self.store))

    def test_question_stays_through_automatic_messages_and_leaves_when_the_person_writes(self):
        self.event("Stop", last_assistant_message=QUESTION)
        self.assertEqual(self.kinds(), [("chat-a", "pergunta")])
        self.assertIn("aprovar a cor azul", next(waiting.pending(self.store))[3]["texto"].lower())
        self.event("UserPromptSubmit", prompt="<cross-session-message from=\"x\">oi</cross-session-message>")
        self.event("PostToolUse", tool_name="Read", tool_input={}, tool_response={})
        self.event("Stop", last_assistant_message="Recado anotado.")
        self.assertEqual(self.kinds(), [("chat-a", "pergunta")])
        self.event("UserPromptSubmit", prompt="pode ser azul")
        self.assertEqual(self.kinds(), [])

    def test_nothing_is_not_a_wait_and_a_subagent_records_none(self):
        self.event("Stop", last_assistant_message="Feito.\n\n**Espera você:** nada.")
        self.event("Stop", last_assistant_message=QUESTION, agent_id="a1")
        self.event("Notification", notification_type="permission_prompt", message="x", agent_id="a1")
        self.assertEqual(self.kinds(), [])

    def test_permission_leaves_when_the_chat_works_again(self):
        self.event("Notification", notification_type="permission_prompt", message="Claude needs your permission to use Bash")
        self.event("Notification", chat="chat-b", notification_type="permission_prompt", message="")
        self.event("Notification", chat="chat-d", notification_type="idle_prompt", message="")
        self.assertEqual(self.kinds(), [("chat-a", "permissao"), ("chat-b", "permissao")])
        self.assertIn("`Bash`", waiting.text("permissao", waiting.records(self.store)["chat-a"]["parada"]))
        self.event("PostToolUse", tool_name="Bash", tool_input={}, tool_response={}, agent_id="a1")
        self.assertEqual(len(self.kinds()), 2)
        self.event("PostToolUse", tool_name="Bash", tool_input={}, tool_response={})
        self.assertEqual(self.kinds(), [("chat-b", "permissao")])


if __name__ == "__main__":
    unittest.main()
