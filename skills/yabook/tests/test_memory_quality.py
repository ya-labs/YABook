"""Uso real e qualidade do aprendizado da memória (#596)."""
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from memory_runtime import usage
from tasks_runtime import metrics, panel

ITEMS = [dict(id="proc-edita", title="Âncora com espaços no fim da linha",
              terms=usage._distinctive("Use edita.py com --dry-run antes de aplicar no fonte wpadco.p")),
         dict(id="kn-sync", title="Sincronização do Tasks espera o pull", terms=[]),
         dict(id="kn-outro", title="Assunto sem relação", terms=["relatorio.p", "wgv024c1"])]


class UsageSignalsTest(unittest.TestCase):
    def test_injected_memory_keeps_its_revision(self):
        result = usage.injected(dict(knowledge=[dict(id="proc-x", revision=7, title="X", content="term")], topics=[]))
        self.assertEqual(result[0]["revision"], 7)

    def test_terms_are_technical_names_of_the_content(self):
        self.assertEqual(ITEMS[0]["terms"], ["edita.py", "wpadco.p"])

    def test_each_signal_counts_once_from_strongest(self):
        state = dict(memory_injected=ITEMS)
        usage.action_terms(state, "python edita.py wpadco.p --dry-run", None, None)
        usage.action_terms(state, "python yabook_memory.py retrieve --id kn-sync", None, None)
        found = usage.used_by_signal("A sincronização do Tasks espera o pull; ajustei.", ITEMS,
                                     state["turno_acoes"], state["turno_memoria"])
        self.assertEqual(found, {"proc-edita": "acao", "kn-sync": "citado"})
        found = usage.used_by_signal("Pronto.", ITEMS, state["turno_acoes"], state["turno_memoria"])
        self.assertEqual(found, {"proc-edita": "acao", "kn-sync": "consulta"})
        self.assertEqual(usage.used("Pronto.", ITEMS), [])

    def test_actions_are_ignored_without_injected_memory(self):
        state = {}
        usage.action_terms(state, "python edita.py")
        self.assertNotIn("turno_acoes", state)


class LearningQualityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "history").mkdir()
        usage._RECEIPTS.clear()
        self.today = date(2026, 12, 26)
        self.cohort = self.today - timedelta(days=14)

    def receipt(self, name, day, changes, machine="casa"):
        stamp = "%sT15:00:00+00:00" % day.isoformat()
        (self.root / "history" / ("P-%s.json" % name)).write_text(json.dumps(
            dict(created_at=stamp, machine=machine, changes=changes)), encoding="utf-8")

    def test_cohort_counts_reuse_corrections_and_removals(self):
        new = lambda item: dict(collection="records", id=item, before=None, after=dict(title=item))
        self.receipt("a", self.cohort, [new("r1"), new("r2"), new("r3"), new("r4")])
        self.receipt("b", self.cohort, [new("r9")], machine="trabalho")
        self.receipt("c", self.cohort + timedelta(days=3), [dict(collection="records", id="r2", before={}, after={})])
        self.receipt("d", self.cohort + timedelta(days=5), [dict(collection="records", id="r3", delete=True, before={})])
        stats = [dict(ts=(self.cohort + timedelta(days=1)).isoformat() + "T10:00:00", event="UserPromptSubmit", ids=["r1", "r4"]),
                 dict(ts=(self.cohort + timedelta(days=2)).isoformat() + "T10:00:00", event="MemoriaUso", usados=["r1"]),
                 dict(ts=(self.today + timedelta(days=1)).isoformat() + "T10:00:00", event="MemoriaUso", usados=["r4"])]
        result = usage.quality(self.root, stats, self.today.isoformat(), machine="casa")
        self.assertEqual(result, dict(dia_coorte=self.cohort.isoformat(), criados=4, injetados=2, usados=1,
                                      corrigidos=1, removidos=1))
        self.assertEqual(usage.quality(self.root, stats, (self.today + timedelta(days=1)).isoformat())["criados"], 0)

    def test_archived_record_counts_as_removed(self):
        self.receipt("a", self.cohort, [dict(collection="records", id="r1", before=None, after=dict(state="confirmed"))])
        self.receipt("b", self.cohort + timedelta(days=2), [dict(collection="records", id="r1", before=dict(state="confirmed"),
                                                                after=dict(state="archived"))])
        result = usage.quality(self.root, [], self.today.isoformat())
        self.assertEqual((result["corrigidos"], result["removidos"]), (0, 1))

    def test_summary_and_panel_show_quality_and_signals(self):
        self.receipt("a", self.cohort, [dict(collection="records", id="r1", before=None, after={})])
        day = self.today.isoformat()
        stats = [dict(ts=day + "T10:00:00", event="UserPromptSubmit", ids=["r1"]),
                 dict(ts=day + "T10:01:00", event="MemoriaUso", usados=["r1"], sinais=dict(acao=1))]
        summary = metrics.summarize(self.root / "dados", "casa", day, stats, memory_root=self.root)
        self.assertEqual(summary["memoria"]["uso_acao"], 1)
        self.assertEqual(summary["memoria"]["qualidade"]["usados"], 1)
        text = panel.render(panel.build([summary]))
        self.assertIn("0 citados, 0 consultados, 1 pelas ações", text)
        self.assertIn("Aprendido há 14 dias: 1 registros, 1 usados depois (100%)", text)


if __name__ == "__main__":
    unittest.main()
