"""Chat parado esperando a pessoa (#995): o que o hook registra."""
import datetime
import json
import os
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


A, B = base.CHAT % 1, base.CHAT % 2


class WaitingHookTest(unittest.TestCase):
    def setUp(self):
        base.DecisionsTest.setUp(self)
        isolated = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"), YABOOK_STATE=str(self.home / "sessoes"),
                              YABOOK_QUEUE=str(self.home / "fila"))
        isolated.start()
        self.addCleanup(isolated.stop)

    def event(self, name, chat=A, **extra):
        payload = dict(session_id=chat, cwd=str(self.home), hook_event_name=name, **extra)
        with patch.object(hook, "config", return_value=dict(tasks=dict(self.cfg, root=str(self.store.root)))), patch.object(hook, "host", return_value="claude"):
            return hook.run(payload)

    def kinds(self):
        return sorted((conversation, kind) for conversation, _, kind, _ in waiting.pending(self.store))

    def said(self, kind, content, chat=A, seconds=60, **extra):
        when = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=seconds)).isoformat()
        folder = self.home / ".claude" / "projects" / "p"
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / (chat + ".jsonl"), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(type=kind, timestamp=when, message=dict(content=content), **extra),
                                    separators=(",", ":")) + "\n")

    def test_question_stays_through_automatic_messages_and_leaves_when_the_person_writes(self):
        self.event("Stop", last_assistant_message=QUESTION)
        self.assertEqual(self.kinds(), [(A, "pergunta")])
        self.assertIn("aprovar a cor azul", next(waiting.pending(self.store))[3]["texto"].lower())
        self.said("user", '<cross-session-message from="x">oi</cross-session-message>', origin=dict(kind="peer"))
        self.said("assistant", [dict(type="text", text="Recado anotado.")])
        waiting.settle(self.store)
        self.assertEqual(self.kinds(), [(A, "pergunta")])
        self.said("user", "pode ser azul", origin=dict(kind="human"))
        waiting.settle(self.store)
        self.assertEqual(self.kinds(), [])

    def test_nothing_is_not_a_wait_and_a_subagent_records_none(self):
        self.event("Stop", last_assistant_message="Feito.\n\n**Espera você:** nada.")
        self.event("Stop", last_assistant_message=QUESTION, agent_id="a1")
        self.event("Notification", notification_type="permission_prompt", message="x", agent_id="a1")
        self.assertEqual(self.kinds(), [])

    def test_permission_leaves_when_the_chat_works_again(self):
        self.event("Notification", notification_type="permission_prompt", message="Claude needs your permission to use Bash")
        self.event("Notification", chat=B, notification_type="permission_prompt", message="")
        self.event("Notification", chat=base.CHAT % 4, notification_type="idle_prompt", message="")
        self.assertEqual(self.kinds(), [(A, "permissao"), (B, "permissao")])
        self.assertIn("Bash", waiting.text("permissao", waiting.records(self.store)[A]["parada"]))
        self.assertEqual(waiting.text("permissao", waiting.records(self.store)[B]["parada"]), "Pedido de permissão")
        self.said("assistant", [dict(type="tool_use", name="Bash")], seconds=-60)  # anterior ao pedido
        self.said("user", [dict(type="tool_result", content="x")], isSidechain=True)
        waiting.settle(self.store)
        self.assertEqual(len(self.kinds()), 2)
        self.said("user", [dict(type="tool_result", content="x")])
        waiting.settle(self.store)
        self.assertEqual(self.kinds(), [(B, "permissao")])


if __name__ == "__main__":
    unittest.main()
