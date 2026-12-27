"""Chat parado esperando a pessoa (#995): o que o hook registra, com os eventos simulados."""
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "scripts"), str(Path(__file__).resolve().parent)]

import yabook_hook as hook  # noqa: E402
from tasks_runtime import waiting  # noqa: E402
import test_tasks_decisions as base  # noqa: E402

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

    def permission(self, message="Claude needs your permission to use Bash", kind="permission_prompt", **extra):
        self.event("Notification", notification_type=kind, message=message, **extra)

    def test_only_the_permission_prompt_of_the_chat_is_recorded(self):
        self.event("Stop", last_assistant_message="Pronto.\n\n**Espera você:** aprovar a cor.")
        self.permission(agent_id="a1")
        self.permission(kind="idle_prompt", chat=base.CHAT % 4)
        self.assertEqual(waiting.records(self.store), {})
        self.permission()
        self.permission(message="", chat=B)
        self.assertEqual({chat: item["ferramenta"] for chat, item in waiting.records(self.store).items()}, {A: "Bash", B: ""})
        self.assertEqual(waiting.text("Bash"), "Pedido de permissão para Bash")

    def test_permission_is_written_with_the_cards_locked(self):
        holding, release = threading.Event(), threading.Event()

        def hold():
            with self.store.lock():
                holding.set()
                release.wait(30)

        holder = threading.Thread(target=hold, daemon=True)
        holder.start()
        holding.wait(5)
        runner = threading.Thread(target=self.permission, daemon=True)
        started = time.monotonic()
        runner.start()
        while A not in waiting.records(self.store) and time.monotonic() - started < 4:
            time.sleep(0.02)
        took = time.monotonic() - started
        release.set()
        holder.join(10)
        runner.join(60)
        self.assertIn(A, waiting.records(self.store))
        self.assertLess(took, 1)

    def test_cleaning_an_old_request_keeps_the_new_one(self):
        self.permission()
        seen = waiting.records(self.store)[A]["desde"]
        self.permission()
        waiting.clear(self.store, A, seen)
        self.assertNotEqual(waiting.records(self.store)[A]["desde"], seen)


if __name__ == "__main__":
    unittest.main()
