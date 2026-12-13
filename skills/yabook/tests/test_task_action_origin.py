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

TASKS = "python skills/yabook/scripts/yabook_tasks.py "


class TaskActionOriginTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"),
                         YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue"))
        env.start(); self.addCleanup(env.stop)

    def origins(self):
        path = self.home / "hook-stats.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        return [(row["acao"], row["origem"]) for row in rows if row["event"] == "TarefaAcao"]

    def test_asks_are_read_from_the_turn_message(self):
        self.assertEqual(hook.task_asks("Anexe o print e crie uma anotação com o resumo"), ["anexo", "anotacao"])
        self.assertEqual(hook.task_asks("vincule a memória do hook a esta tarefa"), ["memoria"])
        self.assertEqual(hook.task_asks("reestime o Size da #12"), ["reestimativa"])
        self.assertEqual(hook.task_asks("como está o projeto?"), [])

    def test_requested_and_spontaneous_attachment_get_different_origins(self):
        state = dict(pedidos_tasks=hook.task_asks("anexa o log na tarefa"))
        hook.track_task_origin(TASKS + "anexar @12 log.txt", state)
        state = dict(pedidos_tasks=hook.task_asks("segue com a implementação"))
        hook.track_task_origin(TASKS + "anexar @12 print.png", state)
        hook.track_task_origin(TASKS + "anotacao @12 criar --titulo Plano --texto x", state)
        hook.track_task_origin(TASKS + "edit @12 --size 3 --ref github:https://x", state)
        hook.track_task_origin(TASKS + "memorias vincular @12 --memoria kn-x", state)
        hook.track_task_origin("git status", state)
        self.assertEqual(self.origins(), [("anexo", "pedida"), ("anexo", "espontanea"), ("anotacao", "espontanea"),
                                          ("link", "espontanea"), ("reestimativa", "espontanea"),
                                          ("memoria", "espontanea")])

    def test_card_registration_action_is_forwarded_without_content(self):
        for command in ("anotacao @12 criar --titulo Decisão --texto segredo",
                        "edit @12 --append 'Decisão registrada'"):
            with patch.object(hook, "tasks_capture", return_value=True) as capture_call:
                self.assertTrue(hook.track_task_registration(TASKS + command, "sessao"))
            capture_call.assert_called_once_with("mark_registration", "sessao", "@12")
        with patch.object(hook, "tasks_capture") as capture_call:
            self.assertFalse(hook.track_task_registration("git status", "sessao"))
        capture_call.assert_not_called()

    def test_unregistered_signal_increments_local_count_only(self):
        with patch.object(hook, "tasks_capture", return_value=True) as capture_call, \
                patch.object(hook, "record_stats") as stats:
            self.assertTrue(hook.track_pending_task_registration("sessao"))
        capture_call.assert_called_once_with("finish_registration", "sessao")
        stats.assert_called_once_with("RegistroPendente", 0, quantidade=1)

    def test_system_notification_keeps_the_turn_request(self):
        self.assertTrue(hook.SYSTEM_TURN.match("<task-notification>\n<task-id>x</task-id>"))
        self.assertFalse(hook.SYSTEM_TURN.match("anexa o log"))

    def test_summary_counts_actions_by_origin(self):
        stats = [dict(ts="2026-12-11T10:00:00", event="TarefaAcao", acao="anexo", origem="pedida"),
                 dict(ts="2026-12-11T10:01:00", event="TarefaAcao", acao="anexo", origem="espontanea"),
                 dict(ts="2026-12-11T10:02:00", event="TarefaAcao", acao="anexo", origem="espontanea")]
        summary = metrics.summarize(self.home / "dados", "casa", "2026-12-11", stats)
        self.assertEqual(summary["hook"]["acoes_tasks"], {"anexo": {"pedida": 1, "espontanea": 2}})


if __name__ == "__main__":
    unittest.main()
