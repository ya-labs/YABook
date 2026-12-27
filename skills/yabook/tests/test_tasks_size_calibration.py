"""Calibração automática por Size a partir das horas reais (#565)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import calibration
from tasks_runtime.commands import Tasks
from tasks_runtime.description import description_model
from tasks_runtime.estimate import size_for
from tasks_runtime.store import TaskStore, scaffold


def rows(size, hours):
    return [dict(id=f"t{size}-{index}", size=size, horas=value, size_pelas_horas=size_for(value))
            for index, value in enumerate(hours)]


class SizeCalibrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        scaffold(self.tmp.name)
        self.store = TaskStore(self.tmp.name)
        calibration._SIZE_RULES.clear()

    def test_rule_needs_ten_results_and_a_majority_outside_in_one_direction(self):
        self.assertEqual(calibration.by_size(rows(2, [0.5] * 9)), {})  # amostra pequena
        self.assertEqual(calibration.by_size(rows(2, [0.5] * 5 + [2.0] * 5)), {})  # metade dentro
        rule = calibration.by_size(rows(2, [0.5] * 8 + [2.0] * 2) + rows(1, [0.3] * 12))
        self.assertEqual(rule, {"2": dict(sugerido=1, mediana_min=30, amostra=10, dentro=2)})

    def test_rules_are_versioned_only_when_they_change(self):
        sample = rows(3, [0.4] * 10)
        calibration.size_rules(self.store, rows=sample)
        calibration.size_rules(self.store, rows=sample)
        calibration.size_rules(self.store, rows=rows(3, [5.0] * 10))
        saved = json.loads((self.store.root / "calibracao/por-size/regras.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["regras"], {})
        self.assertEqual([entry["regras"] for entry in saved["historico"]],
                         [{"3": dict(sugerido=1, mediana_min=24, amostra=10, dentro=0)}, {}])
        self.assertEqual(calibration.rules(self.store), [])  # regras por escopo continuam separadas

    def test_new_estimate_records_hint_and_start_warns(self):
        hint = dict(sugerido=1, mediana_min=30, amostra=25, dentro=4)
        tasks = Tasks(self.store, {})
        with patch.object(calibration, "size_rules", return_value={"2": hint}):
            created = tasks.add("tarefa", "Ajustar relatório", descricao=description_model(), size=2)
            kept = tasks.add("tarefa", "Ajustar outro relatório", descricao=description_model(), size=1)
        task = self.store.get(created["id"])["data"]
        self.assertEqual(task["estimativa"]["calibracao_size"], hint)
        self.assertIn("Size 2 levaram mediana de 0,5 h em 25 concluídas (faixa do Size 1)", calibration.start_notice(task))
        self.assertNotIn("calibracao_size", self.store.get(kept["id"])["data"]["estimativa"])

    def test_factor_recorded_on_a_card_without_issue_or_project_counts(self):
        tasks = Tasks(self.store, {})
        with_factor = tasks.add("tarefa", "Ajustar aviso", descricao=description_model(), size=1)["id"]
        state = self.store.root / "local" / "ativa.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        started = tasks.start(with_factor, state, factors=["escopo-claro"], reason="Uma função só")
        self.assertNotIn("Faltam fatores", started.get("aviso_estimativa", ""))
        without = tasks.add("tarefa", "Ajustar texto", descricao=description_model(), size=1)["id"]
        notice = tasks.start(without, state)["aviso_estimativa"]
        for part in ("fatores_estimativa", "task edit", "--fator-size", "--motivo-size"):
            self.assertIn(part, notice)


if __name__ == "__main__":
    unittest.main()
