import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from memory_runtime import authority
from memory_runtime.core import Vault
from memory_runtime.retrieval import retrieve
from memory_runtime.search import search

EVIDENCE = [dict(type="code", ref="fixture", level="static")]


class AuthorityFactorTest(unittest.TestCase):
    """#599: multiplicador limitado por estado, tipo e uso; peso 0 é neutro."""

    def test_neutral_weight_and_bounds(self):
        hypothesis = dict(id="h", state="hypothesis", kind="knowledge")
        preference = dict(id="p", state="confirmed", kind="preference")
        self.assertEqual(authority.factor(hypothesis, 0), 1.0)
        self.assertEqual(authority.factor(hypothesis, 1), 0.8)
        self.assertEqual(authority.factor(preference, 1, {"p": 3}), round(1.1 * 1.18, 4))
        self.assertEqual(authority.factor(preference, 1, {"p": 50}), round(1.1 * 1.3, 4))  # uso com teto de 5 dias
        self.assertEqual(authority.factor(preference, 10, {"p": 5}), authority.HIGH)
        self.assertEqual(authority.factor(hypothesis, 10), authority.LOW)

    def test_usage_counts_distinct_days(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hook-stats.jsonl"
            rows = [dict(ts="2026-12-10T10:00:00", event="MemoriaUso", usados=["a", "b"]),
                    dict(ts="2026-12-10T11:00:00", event="MemoriaUso", usados=["a"]),
                    dict(ts="2026-12-11T09:00:00", event="MemoriaUso", usados=["a"]),
                    dict(ts="2026-12-11T09:00:00", event="UserPromptSubmit", ids=["c"])]
            path.write_text("\n".join(json.dumps(r) for r in rows) + "\nnão é json\n", encoding="utf-8")
            self.assertEqual(authority.usage_days(path), {"a": 2, "b": 1})
            self.assertEqual(authority.usage_days(Path(tmp) / "ausente.jsonl"), {})


class AuthorityRankingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.v = Vault(Path(self.tmp.name) / "v")
        self.v.bootstrap("demo")
        changes = []
        # A hipótese casa melhor (título e gatilho): sem autoridade, ela lidera; com peso, a confirmada passa.
        for identifier, state, title in (("H", "hypothesis", "Envio do checklist do supervisor"),
                                         ("C", "confirmed", "Checklist do supervisor")):
            changes.append(dict(collection="records", id=identifier, value=dict(
                title=title, scope=["Org"], kind="knowledge", state=state,
                content="Checklist do supervisor não chega quando o envio falha.", application="Investigar envio",
                evidence=EVIDENCE)))
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        proposal = self.v.prepare(changes, assessment, "test")
        self.v.apply(proposal["id"], proposal["approval_hash"])

    def test_neutral_weight_keeps_ranking_and_weight_promotes_authority(self):
        query = "envio do checklist do supervisor"
        plain = [hit["id"] for hit in search(self.v, query)["results"]]
        self.assertEqual(plain[0], "H")
        self.assertEqual([hit["id"] for hit in search(self.v, query, authority=0.0)["results"]], plain)
        self.assertEqual([hit["id"] for hit in search(self.v, query, authority=1.0)["results"]][0], "C")
        before = [item["id"] for item in retrieve(self.v, query, [["Org"]])["knowledge"]]
        self.assertEqual(before[0], "H")
        self.assertEqual([item["id"] for item in retrieve(self.v, query, [["Org"]], authority=0.0)["knowledge"]], before)
        self.assertEqual([item["id"] for item in retrieve(self.v, query, [["Org"]], authority=1.0)["knowledge"]][0], "C")

    def test_explain_shows_positions_fusion_and_multiplier(self):
        hits = search(self.v, "envio do checklist do supervisor", explain=True, authority=1.0)["results"]
        explanation = {hit["id"]: hit["explanation"] for hit in hits}
        self.assertEqual(explanation["H"]["autoridade"], 0.8)
        self.assertEqual(explanation["C"]["autoridade"], 1.0)
        self.assertIn("textual", explanation["H"]["posicoes"])
        self.assertGreater(explanation["H"]["fusao"], 0)


if __name__ == "__main__":
    unittest.main()
