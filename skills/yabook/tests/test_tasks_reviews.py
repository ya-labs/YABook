"""Revisões do YABook guardadas no Tasks (#645)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import reviews
from tasks_runtime.store import TaskStore, scaffold

ROOT = Path(__file__).resolve().parents[3]


class ReviewsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        scaffold(self.base / "dados")
        self.store = TaskStore(self.base / "dados")

    def write(self, name, meta, text="# Revisão\n"):
        (self.base / (name + ".json")).write_text(json.dumps(meta), encoding="utf-8")
        (self.base / (name + ".md")).write_text(text, encoding="utf-8")
        return self.base / (name + ".md"), self.base / (name + ".json")

    def test_saves_lists_newest_first_and_replaces_same_date(self):
        for day in ("2026-12-12", "2026-12-20"):
            reviews.save(self.store, *self.write(day, dict(data=day, cobertura=dict(de_pr=1, ate_pr=2))))
        reviews.save(self.store, *self.write("x", dict(data="2026-12-12", cobertura=dict(de_pr=1, ate_pr=3)), "# Nova\n"))
        rows = reviews.listing(self.store)["revisoes"]
        self.assertEqual([(row["nome"], row["cobertura"]["ate_pr"]) for row in rows],
                         [("2026-12-20-retro", 2), ("2026-12-12-retro", 3)])
        self.assertEqual(reviews.detail(self.store, "2026-12-12-retro")["documento"], "# Nova\n")

    def test_trigger_counts_prs_after_coverage_and_days_since_review(self):
        from datetime import date
        self.assertIsNone(reviews.trigger(self.store))
        reviews.save(self.store, *self.write("r", dict(data="2026-12-12", cobertura=dict(de_pr=390, ate_pr=560))),
                     lookup=lambda ref: [])
        prs = [dict(numero=n, mergeado="2026-12-13") for n in range(550, 620)]
        (self.base / "dados" / "metricas").mkdir(exist_ok=True)
        (self.base / "dados" / "metricas" / "fluxo.json").write_text(json.dumps(dict(repos={
            "ya-labs/YABook": dict(consultado="2026-12-13", prs=prs), "outra/app": dict(prs=prs)})), encoding="utf-8")
        state = reviews.trigger(self.store, today=date(2026, 12, 14))
        self.assertEqual((state["entregas"], state["dias"], state["pronta"]), (59, 2, False))
        self.assertTrue(reviews.trigger(self.store, today=date(2026, 12, 15))["pronta"])
        self.assertFalse(reviews.trigger(self.store, dict(retro=dict(entregas=60)), today=date(2026, 12, 15))["pronta"])
        self.assertEqual(reviews.trigger_line(state), "59 entregas e 2 dias desde a retro 2026-12-12 (gatilho: 50 entregas e 3 dias).")

    def test_rejects_incomplete_record(self):
        bad = [dict(cobertura=dict(de_pr=1, ate_pr=2)), dict(data="2026-12-12", cobertura=dict(de_pr=1)),
               dict(data="2026-12-12", cobertura=dict(de_pr=1, ate_pr=2), avaliadas=[dict(entrega="x", avaliacao="ótimo")]),
               dict(data="2026-12-12", cobertura=dict(de_pr=1, ate_pr=2), avaliadas=[dict(entrega="x", avaliacao="parcial", issues=["#1"])])]
        for meta in bad:
            with self.subTest(meta=meta), self.assertRaises(ValueError):
                reviews.save(self.store, *self.write("r", meta))
        self.assertEqual(reviews.listing(self.store)["revisoes"], [])

    def test_save_swaps_prs_for_closing_issues_and_warns_without_card(self):
        from tasks_runtime.commands import Tasks
        Tasks(self.store, dict(machine="casa")).add("issue", "Fatores do Size", issue=["org/app#411"])
        meta = dict(data="2026-12-12", cobertura=dict(de_pr=1, ate_pr=2),
                    avaliadas=[dict(entrega="#412 fatores", avaliacao="parcial", issues=["org/app#412", "org/app#9"])])
        lookup = lambda ref: ["org/app#411"] if ref == "org/app#412" else None
        result = reviews.save(self.store, *self.write("r", meta), lookup=lookup)
        self.assertEqual(result["prs_trocados"], ["org/app#412 → org/app#411"])
        self.assertIn("org/app#9", result["aviso"])
        issues = reviews.detail(self.store, "2026-12-12-retro")["registro"]["avaliadas"][0]["issues"]
        self.assertEqual([(i["issue"], bool(i["tarefa"])) for i in issues], [("org/app#411", True), ("org/app#9", False)])

    def test_handbook_reviews_have_a_valid_record(self):
        folder = ROOT / "produto" / "revisoes"
        for document in folder.glob("*-retro.md"):
            with self.subTest(review=document.stem):
                meta = reviews.validate(json.loads(document.with_suffix(".json").read_text(encoding="utf-8")))
                self.assertEqual(meta["data"] + "-retro", document.stem)


if __name__ == "__main__":
    unittest.main()
