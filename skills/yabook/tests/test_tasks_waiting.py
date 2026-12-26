"""Chat parado esperando a pessoa (#995), com os eventos simulados."""
import datetime
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path[:0] = [str(SCRIPTS), str(Path(__file__).resolve().parent)]

from tasks_runtime import decision_alert, decisions, waiting  # noqa: E402
import test_tasks_decisions as base  # noqa: E402

QUESTION = "Pronto.\n\n**Você decide:** nada.\n\n**Espera você:** aprovar a cor azul."


class WaitingTest(unittest.TestCase):
    setUp = base.DecisionsTest.setUp
    found = base.DecisionsTest.found
    chat = base.DecisionsTest.chat
    app = base.DecisionsTest.app

    def kinds(self):
        return sorted((conversation, kind) for conversation, _, kind, _ in waiting.pending(self.store))

    def test_each_wait_is_listed_at_once_and_warned_only_once_after_ten_minutes(self):
        watch, warned = decision_alert.Watch(self.store, self.cfg, "http://127.0.0.1/"), []
        now = datetime.datetime.now().astimezone()
        with patch.object(decision_alert.accounts, "notify", lambda *args: warned.append(args)):
            watch.tick()
            waiting.halted(self.store, "s", "claude", "chat-a", "permissao", "Bash", when=now - datetime.timedelta(minutes=2))
            self.assertEqual([item["espera"] for item in self.found()], ["permissao"])
            watch.tick()
            watch.tick()
            self.assertEqual(warned, [])
            waiting.clear(self.store, "chat-a")
            for chat in ("chat-a", "chat-b"):
                waiting.halted(self.store, "s", "claude", chat, "permissao", "Bash", when=now - datetime.timedelta(minutes=11))
            for _ in range(3):
                watch.tick()
        self.assertEqual(len(warned), 1)
        self.assertEqual(len(self.found()), 2)

    def test_both_fields_filled_show_both(self):
        left = decisions.decision("**Você decide:** a cor.\n\n**Espera você:** o ok do merge.")
        self.assertIn("a cor", left["texto"].lower())
        self.assertIn("ok do merge", left["texto"])


    def test_an_interrupted_chat_is_listed_until_someone_writes_again(self):
        self.chat(1, "P: faça", "P: [Request interrupted by user for tool use]")
        self.app(1)
        self.assertEqual([item["espera"] for item in self.found()], ["interrompido"])
        self.chat(1, "P: faça", "P: [Request interrupted by user]", "P: siga", "Feito.")
        self.assertEqual(self.found(), [])


if __name__ == "__main__":
    unittest.main()
