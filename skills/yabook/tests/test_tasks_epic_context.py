import datetime
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import commands
from tasks_runtime.store import TaskStore, scaffold


class EpicContextTest(unittest.TestCase):
    def test_review_and_summary(self):
        with tempfile.TemporaryDirectory() as root:
            scaffold(root)
            store = TaskStore(root)
            tasks = commands.Tasks(store, {"contexto_epico_dias": 5})
            epic = tasks.add("projeto", "Épico", projeto="123", nivel="epico")["id"]
            first = tasks.add("tarefa", "Primeira", pai=epic, coluna="andamento")["id"]
            day = datetime.date(2026, 12, 3)
            with patch.object(commands, "today", return_value=day):
                self.assertEqual(tasks.review()["contexto_epicos"], [])
                tasks.add("tarefa", "Segunda", pai=epic)
                self.assertEqual(tasks.review()["contexto_epicos"][0]["estado"], "ausente")
                anexo = dict(id="a" * 64, nome="contexto-projeto-123.md", local=True, tamanho=100)
                tasks.edit(epic, {"anexos": [anexo]})
                self.assertEqual(tasks.review()["contexto_epicos"][0]["estado"], "sem_data")
                updated = dict(anexo, alterado_em="2026-11-28T15:00:00-03:00")
                tasks.edit(epic, {"anexos": [updated]})
                self.assertEqual(tasks.review()["contexto_epicos"], [])
                updated["alterado_em"] = "2026-11-27T15:00:00-03:00"
                tasks.edit(epic, {"anexos": [updated]})
                finding = tasks.review()["contexto_epicos"][0]
                self.assertEqual((finding["estado"], finding["dias"]), ("desatualizado", 6))
                self.assertEqual(tasks.summary({"id": first})["contexto_epico"]["anexo"], updated)
                tasks.edit(first, {"coluna": "backlog"})
                self.assertEqual(tasks.review()["contexto_epicos"], [])

    def test_daily_metrics_count_eligible_epics_by_state(self):
        with tempfile.TemporaryDirectory() as root:
            scaffold(root)
            tasks = commands.Tasks(TaskStore(root))
            missing = tasks.add("issue", "Épico sem contexto", nivel="epico")["id"]
            ok = tasks.add("issue", "Épico com contexto", nivel="epico")["id"]
            tasks.add("issue", "Épico com uma filha", nivel="epico")  # não elegível
            for parent in (missing, ok):
                for title in ("Primeira", "Segunda"):
                    tasks.add("issue", title + " " + parent, pai=parent)
            number = TaskStore(root).get(ok)["data"]["numero"]
            tasks.edit(ok, {"anexos": [dict(id="c" * 64, nome="contexto-%s.md" % number, local=True, tamanho=10,
                                            alterado_em="2026-12-11T10:00:00-03:00")]})
            from tasks_runtime import metrics
            with patch.object(metrics, "date", wraps=datetime.date) as fake:
                fake.today.return_value = datetime.date(2026, 12, 12)
                summary = metrics._tasks(Path(root), "casa", "2026-12-12")["epicos_contexto"]
                self.assertIsNone(metrics._tasks(Path(root), "casa", "2026-12-11")["epicos_contexto"])
            self.assertEqual((summary["elegiveis"], summary["em_dia"], summary["ausente"]), (2, 1, 1))

    def test_attachment_named_by_card_number(self):
        with tempfile.TemporaryDirectory() as root:
            scaffold(root)
            tasks = commands.Tasks(TaskStore(root))
            epic = tasks.add("issue", "Épico", nivel="epico")["id"]
            for title in ("Primeira", "Segunda"):
                tasks.add("issue", title, pai=epic)
            self.assertEqual(tasks.review()["contexto_epicos"][0]["estado"], "ausente")
            number = TaskStore(root).get(epic)["data"]["numero"]
            anexo = dict(id="b" * 64, nome="contexto-%s.md" % number, local=True, tamanho=10,
                         alterado_em="2026-12-11T10:00:00-03:00")
            tasks.edit(epic, {"anexos": [anexo]})
            self.assertEqual(tasks.review()["contexto_epicos"], [])
            tasks.edit(epic, {"anexos": [dict(anexo, nome="contexto-epico-ia.md")]})
            finding = tasks.review()["contexto_epicos"][0]
            self.assertEqual((finding["estado"], finding["nome_padrao"]), ("fora_do_padrao", "contexto-%s.md" % number))

    def test_epic_with_decision_without_children(self):
        with tempfile.TemporaryDirectory() as root:
            scaffold(root)
            tasks = commands.Tasks(TaskStore(root))
            epic = tasks.add("projeto", "Épico", projeto="123", nivel="epico",
                             contexto_epico_decisao=True)["id"]
            self.assertEqual(tasks.review()["contexto_epicos"][0]["id"], epic)
