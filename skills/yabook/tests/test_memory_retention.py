import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from memory_runtime import importance, maintenance, retention
from memory_runtime.core import Vault
from tasks_runtime import panel

TODAY = date(2026, 12, 13)
EVIDENCE = [dict(type="code", ref="fixture", level="static")]


def record(identifier, kind="knowledge", day="2026-09-01", scope=("Pessoa",), state="confirmed", collection="records"):
    return dict(id=identifier, collection=collection, kind=kind, state=state, scope=list(scope),
                last_verified=day, evidence=[dict(type="code", ref="x", level="static", date=day)])


class RetentionTest(unittest.TestCase):
    """#601: nota de retenção por tipo, só para a faxina."""

    def test_only_knowledge_and_experiences_decay(self):
        self.assertIsNone(retention.score(record("p", "preference"), today=TODAY))
        self.assertIsNone(retention.score(record("r", "procedure"), today=TODAY))
        self.assertIsNone(retention.score(record("a", state="archived"), today=TODAY))
        self.assertIsNone(retention.score(dict(record("s"), last_verified=None, evidence=[]), today=TODAY))
        value, reason = retention.score(record("k"), today=TODAY)  # 103 dias, sem uso
        self.assertLess(value, retention.FLOOR)
        self.assertIn("103 dias", reason)
        self.assertIsNotNone(retention.score(record("e", None, collection="episodes"), today=TODAY))

    def test_recent_use_keeps_an_old_record_warm(self):
        cold, _ = retention.score(record("k"), today=TODAY)
        warm, reason = retention.score(record("k"), dict(usos=3, ultimo_uso="2026-12-10"), today=TODAY)
        self.assertGreater(warm, retention.FLOOR)
        self.assertGreater(warm, cold)
        self.assertIn("último uso há 3 dias", reason)

    def test_cold_lists_person_and_local_projects_only(self):
        entries = [record("pessoa"), record("aqui", scope=("YA LABS", "YABook", "x")),
                   record("trabalho", scope=("Agrosys", "Promotor")), record("pref", "preference"),
                   record("recente", day="2026-12-01")]
        rows = retention.cold(entries, today=TODAY, scopes={("YA LABS", "YABook")})
        self.assertEqual([row["id"] for row in rows], ["aqui", "pessoa"])
        self.assertTrue(all(row["nota"] < retention.FLOOR and row["motivo"] for row in rows))
        self.assertEqual([row["id"] for row in retention.cold(entries, today=TODAY)], ["pessoa"])

    def test_session_scopes_come_from_the_hook_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            stats = Path(tmp) / "hook-stats.jsonl"
            rows = [dict(event="UserPromptSubmit", escopo="YA LABS/YABook"), dict(event="UserPromptSubmit"),
                    dict(event="SessionStart", escopo="Outro/Projeto")]
            stats.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            self.assertEqual(importance.project_scopes(stats), {("YA LABS", "YABook")})


class CleanupOutcomeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = Vault(Path(self.tmp.name) / "v")
        self.vault.bootstrap("demo")
        changes = [dict(collection="records", id=i, value=dict(
            title="Registro " + i, scope=["Pessoa"], kind="knowledge", state=state, content="Conteúdo " + i,
            application="Teste", evidence=EVIDENCE)) for i, state in (("arquivado", "archived"), ("mantido", "confirmed"))]
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        proposal = self.vault.prepare(changes, assessment, "test")
        self.vault.apply(proposal["id"], proposal["approval_hash"])

    def test_outcome_counts_archived_and_refused(self):
        outcome = maintenance._cold_outcome(self.vault.snapshot(read_only=True), ["arquivado", "mantido"])
        self.assertEqual(outcome, dict(sugeridos=2, arquivados=1, recusados=1, arquivados_ids=["arquivado"]))

    def test_panel_sums_cleanups(self):
        rows = [dict(dia="2026-12-12", maquina="casa", memoria=dict(faxina=dict(sugeridos=4, arquivados=3, recusados=1, restaurados=1))),
                dict(dia="2026-12-13", maquina="casa", memoria=dict())]
        data = panel.build(rows)
        self.assertEqual(data["memoria"]["faxina"], dict(sugeridos=4, arquivados=3, recusados=1, restaurados=1, taxa_aceite=0.75))
        self.assertIn("4 frios sugeridos para arquivar, 3 arquivados, 1 recusados, 1 restaurados", panel.render(data))


if __name__ == "__main__":
    unittest.main()
