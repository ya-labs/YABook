"""Geração do rascunho revisável de plan retro."""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_plan_retro as retro


class PlanRetroTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "revisoes"
        self.folder.mkdir()

    def test_previous_marker_uses_latest_review_or_readme_initial_marker(self):
        self.assertEqual(retro.previous_marker(self.folder), retro.INITIAL_MARKER)
        (self.folder / "2026-12-12-retro.json").write_text(json.dumps({
            "cobertura": {"ate_pr": 560, "ate": "2026-12-12"}
        }), encoding="utf-8")
        (self.folder / "2026-12-13-retro.json").write_text("{}", encoding="utf-8")
        self.assertEqual(retro.previous_marker(self.folder), (560, "2026-12-12"))

    def test_origin_list_is_ready_to_mark_and_hides_cards_from_elsewhere(self):
        found = [dict(numero=1, titulo="Regra da fila", issue=["ya-labs/YABook#9"], origem="prioridade", posicao=2),
                 dict(numero=2, titulo="Assunto particular", issue=["outra/privada#3"], origem="pedido", posicao=None)]
        text = "\n".join(retro._choice_lines("ya-labs/YABook", found))
        self.assertIn("| Prioridade | 2 | [Regra da fila](https://github.com/ya-labs/YABook/issues/9) | |", text)
        self.assertIn("Prioridade: 1; Pedido da pessoa: 1; Outra: 0", text)
        self.assertNotIn("particular", text)
        self.assertNotIn("privada", text)

    def test_generates_reviewable_draft_without_claiming_evaluation(self):
        (self.folder / "2026-12-12-retro.json").write_text(json.dumps({
            "cobertura": {"ate_pr": 560, "ate": "2026-12-12"}
        }), encoding="utf-8")
        responses = iter([
            '{"mergedAt": "2026-12-12T20:27:30Z"}',
            json.dumps([{
                "number": 680, "title": "Lembrar registro no card", "mergedAt": "2026-12-12T21:00:00Z",
                "url": "https://github.com/ya-labs/YABook/pull/680",
                "closingIssuesReferences": [{"number": 679, "repository": {"name": "YABook", "owner": {"login": "ya-labs"}}}],
            }, {"number": 560, "mergedAt": "2026-12-12T20:27:30Z"}]),
            json.dumps({
                "dias": 1, "de": "2026-12-13", "ate": "2026-12-13", "maquinas": {"casa": 1},
                "tarefas": {"horas": 0.5, "rodadas": 2},
                "plugin": {"eventos": 8, "atritos": [{"nome": "correção", "total": 2}],
                           "bloqueios": [{"nome": "Size ausente", "total": 1}],
                           "liberados": [{"nome": "Size ausente", "total": 1}]},
                "memoria": {"usados": 1, "injetados": 3},
                "tokens": {"turnos": 2, "entrada": 100, "cache_leitura": 20, "cache_escrita": 3, "saida": 50},
            }),
        ])

        def runner(args):
            return next(responses)

        output = retro.generate("ya-labs/YABook", self.folder, today=date(2026, 12, 14), runner=runner)
        text = output.read_text(encoding="utf-8")
        self.assertEqual(output.name, "2026-12-14-retro-rascunho.md")
        self.assertIn("PR #560 (2026-12-12) até PR #680 (2026-12-12)", text)
        self.assertNotIn("PR [#560]", text)
        self.assertIn("ya-labs/YABook#679", text)
        self.assertIn("Issue fechada pelo último PR listado: ya-labs/YABook#679", text)
        self.assertIn("hipótese a validar", text)
        self.assertIn("Size ausente", text)
        self.assertIn("sem dados` até revisão humana", text)
        self.assertIn("Tokens estimados no rascunho", text)
        self.assertNotIn("#681", text)

    def test_coverage_uses_the_same_day_as_the_daily_records(self):
        merged = "2026-12-14T01:30:00Z"  # 22h30 do dia 13 em São Paulo
        responses = iter(['{"mergedAt": "2026-12-03T12:00:00Z"}',
                          json.dumps([{"number": 700, "title": "T", "mergedAt": merged}]), "{}"])
        text = retro.generate("ya-labs/YABook", self.folder, today=date(2026, 12, 14), save=False,
                              runner=lambda args: next(responses))
        self.assertEqual(retro.merge_day(dict(mergedAt=merged)), "2026-12-13")
        self.assertIn("até PR #700 (2026-12-13)", text)
        self.assertNotIn("2026-12-14)", text)

    def test_missing_metrics_are_reported_and_existing_draft_is_preserved(self):
        inputs = ['{"mergedAt": "2026-12-03T12:00:00Z"}', "[]", "not json"]
        responses = iter(inputs)
        output = retro.generate("ya-labs/YABook", self.folder, today=date(2026, 12, 14),
                                runner=lambda args: next(responses))
        self.assertIn("sem resumo disponível", output.read_text(encoding="utf-8"))
        with self.assertRaises(FileExistsError):
            responses = iter(inputs)
            retro.generate("ya-labs/YABook", self.folder, today=date(2026, 12, 14),
                           runner=lambda args: next(responses))


if __name__ == "__main__":
    unittest.main()
