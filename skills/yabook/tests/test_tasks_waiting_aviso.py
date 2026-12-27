"""Quem o aviso do sistema acorda e como a espera é gravada com a base ocupada (#995)."""
import datetime
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "scripts"), str(Path(__file__).resolve().parent)]

from tasks_runtime import agents, decision_alert, fronts, waiting  # noqa: E402
import test_tasks_decisions as base  # noqa: E402
import test_tasks_waiting_hook as hooked  # noqa: E402

A, B = base.CHAT % 1, base.CHAT % 2
QUESTION = "Pronto.\n\n**Espera você:** aprovar a cor azul."
OLD = datetime.datetime.now().astimezone() - datetime.timedelta(minutes=11)


class AlertTest(unittest.TestCase):
    setUp = base.DecisionsTest.setUp
    found = base.DecisionsTest.found
    chat = base.DecisionsTest.chat
    app = base.DecisionsTest.app

    def warned(self, record):
        task = self.tasks.add("tarefa", "Loja")["id"]
        owner = agents.create(self.store, "claude", "casa", A, task)
        fronts.define(self.store, "+Loja", agent=agents.reference(owner))
        agents.create(self.store, "claude", "casa", B, task)  # desenvolvedor do card da frente
        fronts.include(self.store, "+Loja", task)
        notices = []
        watch = decision_alert.Watch(self.store, self.cfg, "http://127.0.0.1/")
        with patch.object(decision_alert.accounts, "notify", lambda *args: notices.append(args)):
            watch.tick()
            record()
            for _ in range(3):
                watch.tick()
        return notices, self.found()

    def test_a_question_from_a_chat_with_a_coordinator_shows_the_name_and_does_not_notify(self):
        notices, items = self.warned(lambda: waiting.stopped(self.store, "s", "claude", B, QUESTION, when=OLD))
        self.assertEqual(notices, [])
        self.assertIn("Loja", items[0]["coordenador"])

    def test_the_same_question_read_from_the_conversation_does_not_notify_either(self):
        notices, items = self.warned(lambda: (self.app(2), self.chat(2, "P: faça", QUESTION)))
        self.assertEqual(notices, [])
        self.assertIn("Loja", items[0]["coordenador"])

    def test_a_question_from_a_chat_without_coordinator_notifies(self):
        notices, _ = self.warned(lambda: waiting.stopped(self.store, "s", "claude", base.CHAT % 3, QUESTION, when=OLD))
        self.assertEqual(len(notices), 1)

    def test_permission_notifies_even_with_a_coordinator(self):
        notices, _ = self.warned(lambda: waiting.halted(self.store, "s", "claude", B, "permissao", "Bash", when=OLD))
        self.assertEqual(len(notices), 1)

    def test_interruption_notifies_even_with_a_coordinator(self):
        with patch.object(waiting, "young", return_value=False):  # os 10 minutos são provados em test_tasks_waiting
            notices, _ = self.warned(lambda: (self.app(2), self.chat(2, "P: faça", "P: [Request interrupted by user]")))
        self.assertEqual(len(notices), 1)


class BusyStoreTest(unittest.TestCase):
    setUp = base.DecisionsTest.setUp
    event = hooked.WaitingHookTest.event

    def written_within(self, seconds, name, **extra):
        holding, release = threading.Event(), threading.Event()

        def hold():
            with self.store.lock():
                holding.set()
                release.wait(30)

        holder = threading.Thread(target=hold, daemon=True)
        holder.start()
        holding.wait(5)
        runner = threading.Thread(target=self.event, args=(name,), kwargs=extra, daemon=True)
        started = time.monotonic()
        runner.start()
        while A not in waiting.records(self.store) and time.monotonic() - started < seconds + 3:
            time.sleep(0.02)
        took = time.monotonic() - started
        release.set()
        holder.join(10)
        runner.join(60)
        return A in waiting.records(self.store) and took < seconds

    def test_permission_is_written_with_the_cards_locked(self):
        self.assertTrue(self.written_within(1, "Notification", notification_type="permission_prompt", message="x"))

    def test_the_end_of_the_answer_is_written_with_the_cards_locked(self):
        self.assertTrue(self.written_within(1, "Stop", last_assistant_message=QUESTION))

    def test_cleaning_an_old_wait_keeps_the_new_one(self):
        waiting.stopped(self.store, "s", "claude", A, QUESTION, when=OLD)
        seen = waiting.records(self.store)[A]["pergunta"]["desde"]
        waiting.stopped(self.store, "s", "claude", A, "**Espera você:** escolher o nome.")
        waiting.clear(self.store, A, ("pergunta",), since=dict(pergunta=seen))
        self.assertIn("escolher o nome", waiting.records(self.store)[A]["pergunta"]["texto"].lower())


if __name__ == "__main__":
    unittest.main()
