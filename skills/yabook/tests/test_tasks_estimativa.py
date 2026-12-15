import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import calibration, capture, estimate, issueflow, sheet
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold


class EstimateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root)
        self.tasks = Tasks(self.store, dict(machine="trabalho"))

    def tearDown(self):
        self.tmp.cleanup()

    def windows(self, task, count, day="2026-11-10"):
        lines = [json.dumps(dict(tipo="janela", data=day, janela="%02d:%02d" % (8 + i // 4, 15 * (i % 4)), tarefa=task))
                 for i in range(count)]
        with (self.root / "horas" / "2026-11-trabalho.jsonl").open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")

    def test_start_records_factors_and_closing_requires_coverage_evidence(self):
        task = self.tasks.add("tarefa", "Entrega", projeto="123", size=2)["id"]
        self.tasks.start(task, self.root / "local" / "ativa.json",
                         factors=["integracao"], reason="Validar o fluxo completo")
        self.assertEqual(self.store.get(task)["data"]["estimativa"]["fatores"], ["integracao"])
        self.tasks.edit(task, dict(coluna="concluido", cobertura_estimativa="completa"))
        closed = self.store.get(task)
        self.assertNotIn("cobertura_estimativa", closed["data"])
        self.assertIn("Sem horas elegíveis", closed["body"])
        self.windows(task, 4)
        self.tasks.edit(task, dict(cobertura_estimativa="completa"))
        self.assertTrue(estimate.compare(self.store)["amostra"][0]["comparavel"])

    def test_issue_flow_records_factors_and_does_not_assume_coverage(self):
        ref = "org/repo#41"
        task = self.tasks.add("issue", "Entrega da issue", issue=[ref], size=1)["id"]
        issueflow.advance(self.store, self.tasks.cfg, ref, "inicio",
                          factors=["escopo-claro"], reason="Correção localizada")
        self.assertEqual(self.store.get(task)["data"]["estimativa"]["fatores"], ["escopo-claro"])
        self.windows(task, 2)
        issueflow.advance(self.store, self.tasks.cfg, ref, "integrado")
        closed = self.store.get(task)
        self.assertNotIn("cobertura_estimativa", closed["data"])
        self.assertIn("falta conferir", closed["body"])
        issueflow.advance(self.store, self.tasks.cfg, ref, "integrado", coverage="parcial")
        self.assertEqual(self.store.get(task)["data"]["cobertura_estimativa"], "parcial")

    def test_groups_concluded_tasks_and_points_outliers(self):
        self.tasks.add("tarefa", "Rápida", coluna="concluido", size=1)
        self.tasks.add("tarefa", "Subestimada", coluna="concluido", size=1)
        self.tasks.add("tarefa", "Aberta", coluna="andamento", size=1)
        self.tasks.add("tarefa", "Épico", coluna="concluido", size=5, nivel="epico")
        self.windows("tarefa-rapida", 4)  # 1 h
        self.windows("tarefa-subestimada", 12, "2026-11-11")  # 3 h -> size 2
        self.windows("tarefa-aberta", 40)
        self.windows("tarefa-epico", 40)
        result = estimate.compare(self.store)
        self.assertEqual(result["tarefas"], 2)
        one = result["por_size"][0]
        self.assertEqual((one["quantidade"], one["minimo"], one["maximo"]), (2, 0.33, 3.0))
        self.assertEqual([(r["id"], r["size_pelas_horas"]) for r in result["fora_da_faixa"]], [("tarefa-subestimada", 2)])

    def test_non_delivery_is_excluded_and_reopening_clears_the_reason(self):
        handed = self.tasks.add("tarefa", "Análise repassada", size=2)["id"]
        canceled = self.tasks.add("tarefa", "Trabalho cancelado", size=2)["id"]
        self.windows(handed, 2)
        self.windows(canceled, 2)
        with self.assertRaisesRegex(ValueError, "--repassada-para"):
            self.tasks.edit(handed, dict(coluna="concluido", motivo_conclusao="repassada"))
        self.tasks.edit(handed, dict(coluna="concluido", motivo_conclusao="repassada", repassada_para="Colega"))
        self.tasks.edit(canceled, dict(coluna="concluido", motivo_conclusao="cancelada"))
        self.assertEqual(estimate.compare(self.store)["amostra"], [])
        self.assertEqual(self.store.get(handed)["data"]["repassada_para"], "Colega")
        self.tasks.edit(handed, dict(coluna="andamento"))
        self.assertNotIn("motivo_conclusao", self.store.get(handed)["data"])
        self.assertNotIn("repassada_para", self.store.get(handed)["data"])
        self.tasks.edit(handed, dict(coluna="concluido"))
        self.assertEqual(self.store.get(handed)["data"]["motivo_conclusao"], "entregue")
        self.assertEqual(len(estimate.compare(self.store)["amostra"]), 1)

    def test_story_sums_its_tasks(self):
        self.tasks.add("tarefa", "História", coluna="concluido", size=3, nivel="historia")
        self.tasks.add("tarefa", "Filha", coluna="concluido", pai="tarefa-historia")
        self.windows("tarefa-historia", 8)
        self.windows("tarefa-filha", 16, "2026-11-12")
        row = estimate.compare(self.store)["por_size"][2]
        self.assertEqual((row["quantidade"], row["mediana"]), (1, 6.0))
        self.assertEqual(estimate.size_for(30.5), 5)

    def test_observation_promotes_only_with_delegation_and_rolls_back(self):
        scope, factors = "projeto:123", ["escopo-claro", "validacao-direta"]
        for i in range(10):
            identifier = self.tasks.add("tarefa", f"Correção {i}", projeto="123", size=2,
                                        fatores_estimativa=factors)["id"]
            snapshot = self.store.get(identifier)["data"]["estimativa"]
            self.assertEqual(snapshot.get("sugerido"), None if i < 5 else 1)
            self.windows(identifier, 2, f"2026-11-{i + 10:02}")
            self.tasks.edit(identifier, dict(coluna="concluido", cobertura_estimativa="completa"))
        self.assertEqual(estimate.compare(self.store)["observacao"]["melhorou"], 5)
        self.assertIsNone(calibration.suggest(self.store, scope, factors, activate=True)["em_uso"])
        calibration.update_rule(self.store, "delegar", scope, factors)
        self.assertEqual(calibration.suggest(self.store, scope, factors, activate=True)["em_uso"], 1)
        calibration.update_rule(self.store, "definir", scope, factors, size=2, reason="Validação adicional")
        self.assertEqual(calibration.suggest(self.store, scope, factors, activate=True)["em_uso"], 2)
        calibration.update_rule(self.store, "reverter", scope, factors)
        self.assertEqual(calibration.suggest(self.store, scope, factors)["em_uso"], 1)
        calibration.update_rule(self.store, "desativar", scope, factors)
        self.assertIsNone(calibration.suggest(self.store, scope, factors)["em_uso"])

    def test_excluded_and_reestimated_tasks_are_not_learning_evidence(self):
        home = Tasks(self.store, dict(machine="casa"))
        home.add("tarefa", "Em casa", coluna="concluido", size=2)
        self.windows("tarefa-em-casa", 4)
        task = self.tasks.add("tarefa", "Mudou de escopo", size=2, projeto="123",
                              fatores_estimativa=["escopo-claro"])["id"]
        self.tasks.edit(task, dict(size=3, coluna="concluido", cobertura_estimativa="completa"))
        self.windows(task, 4, "2026-11-12")
        result = estimate.compare(self.store)
        self.assertEqual(result["por_size"][1]["excluidas"], 1)
        self.assertEqual(result["amostra"][0]["size"], 2)
        self.assertFalse(result["amostra"][0]["comparavel"])

    def test_work_on_multiple_issues_in_one_turn_shares_a_window(self):
        cfg = dict(tasks=dict(root=str(self.root), machine="trabalho"))
        first = self.tasks.add("tarefa", "Primeira", coluna="andamento", size=1)["id"]
        second = self.tasks.add("tarefa", "Segunda", coluna="andamento", size=1)["id"]
        now = datetime.datetime.fromisoformat("2026-11-10T09:01:00-03:00")
        capture.set_active(self.store, "turno", first, cfg["tasks"], when=now)
        capture.prompt(cfg, "turno", when=now, text="Desenvolva as duas issues")
        capture.set_active(self.store, "turno", second, cfg["tasks"], when=now)
        self.assertFalse(capture.work(cfg, "outro-turno", when=now))
        self.assertTrue(capture.work(cfg, "turno", when=now + datetime.timedelta(minutes=5)))
        self.assertFalse(capture.work(cfg, "turno", when=now + datetime.timedelta(minutes=6)))
        capture.end_turn(cfg, "turno")
        self.assertFalse(capture.work(cfg, "turno", when=now + datetime.timedelta(minutes=35)))
        totals = sheet.recorded_hours_by_task(self.root)
        self.assertEqual({k: v["capturado"] for k, v in totals.items()}, {first: 0.25, second: 0.25})


if __name__ == "__main__":
    unittest.main()
