"""Plano do dia e limite semanal de uso (#927)."""
import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import plan, server
from tasks_runtime.commands import Tasks, today
from tasks_runtime.store import TaskStore, scaffold


class PlanTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "dados"
        self.codex = Path(tmp.name) / "codex"
        scaffold(self.root)
        self.store = TaskStore(self.root, terms=["Segredo"])
        tasks = Tasks(self.store, {})
        for number in range(1, 5):
            tasks.add("tarefa", "Tarefa %d" % number, size=1, descricao="Teste")
        env = mock.patch.dict(os.environ, {"CODEX_HOME": str(self.codex)})
        env.start()
        self.addCleanup(env.stop)
        self.now = datetime.datetime.now().astimezone()

    def provider(self, name, now=None):
        return next(item for item in plan.usage(self.store, now) if item["provedor"] == name)

    def codex_session(self, number, read, used, renews, limit="codex"):
        folder = self.codex / "sessions"
        folder.mkdir(parents=True, exist_ok=True)
        limits = dict(limit_id=limit, primary=dict(used_percent=99, window_minutes=300, resets_at=int(renews.timestamp())),
                      secondary=dict(used_percent=used, window_minutes=10080, resets_at=int(renews.timestamp())))
        event = dict(timestamp=read.isoformat(), type="event_msg", payload=dict(type="token_count", rate_limits=limits))
        name = "rollout-x-%08d-0000-0000-0000-000000000000.jsonl" % number
        (folder / name).write_text(json.dumps(event) + "\n", encoding="utf-8")

    def test_day_plan_reaches_the_board_and_the_other_machine(self):
        board = server.Board(self.store)
        before, date = board.fingerprint(), today().isoformat()
        self.assertIsNone(board.plan()["dia"])
        plan.set_day(self.store, "casa", date, ["@1", "@2"], "PR aberto")
        self.assertNotEqual(board.fingerprint(), before)  # o site é avisado
        plan.set_day(self.store, "trabalho", date, stop="18h")  # mantém os itens da outra máquina
        shown = board.plan()["dia"]
        self.assertEqual([item["numero"] for item in shown["itens"]], [1, 2])
        self.assertEqual(shown["parada"], "18h")
        self.assertEqual(sorted(p.name for p in (self.root / "plano").iterdir()), ["casa.jsonl", "trabalho.jsonl"])
        plan.set_day(self.store, "casa", date, clear=True)
        self.assertIsNone(board.plan()["dia"])

    def test_day_refuses_a_fourth_item_unknown_card_and_confidential_text(self):
        date = today().isoformat()
        for items, stop in ((["@1", "@2", "@3", "@4"], None), (["@99"], None), (None, "entregar Segredo")):
            with self.assertRaises((ValueError, KeyError)):
                plan.set_day(self.store, "casa", date, items, stop)
        self.assertFalse((self.root / "plano").exists())

    def test_without_source_there_is_no_percentage(self):
        self.assertEqual(plan.usage(self.store), [dict(provedor="claude", estado="sem_dados"),
                                                  dict(provedor="codex", estado="sem_dados")])

    def test_percentage_disappears_after_renewal(self):
        renews = self.now + datetime.timedelta(days=2)
        plan.record_usage(self.store, "casa", "claude", 57, renews.strftime("%Y-%m-%d %H:%M"))
        self.assertEqual(self.provider("claude")["resta"], 43)
        after = self.provider("claude", renews + datetime.timedelta(minutes=1))
        self.assertEqual(after["estado"], "renovado")
        self.assertNotIn("usado", after)
        self.assertNotIn("resta", after)

    def test_usage_refuses_invalid_reading(self):
        valid = (self.now + datetime.timedelta(days=2)).isoformat()
        past = (self.now - datetime.timedelta(hours=1)).isoformat()
        for used, renews in ((None, valid), (101, valid), (10, past), (10, "quarta"), (10, None)):
            with self.assertRaises(ValueError):
                plan.record_usage(self.store, "casa", "claude", used, renews)

    def test_codex_uses_the_latest_weekly_window_and_ignores_other_limits(self):
        renews = self.now + datetime.timedelta(days=3)
        self.codex_session(1, self.now - datetime.timedelta(hours=1), 20, renews)
        self.codex_session(2, self.now - datetime.timedelta(hours=5), 12, renews)
        self.codex_session(3, self.now, 80, renews, limit="outro-modelo")
        self.assertEqual(self.provider("codex")["usado"], 20)
        self.assertEqual(self.provider("codex", renews)["estado"], "renovado")


if __name__ == "__main__":
    unittest.main()
