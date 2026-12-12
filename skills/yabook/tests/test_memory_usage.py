import json
import sys
import tempfile
import time
import os
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from memory_runtime import usage
from memory_runtime.core import Vault
from memory_runtime.retrieval import retrieve

EVIDENCE = [dict(type="code", ref="fixture", level="static")]
RECORDS = {
    "R-sync": ("Sincronização do Tasks espera o pull", "O sync do Tasks usa pull antes do push e bloqueia em conflito.", ["sincronizar o tasks"]),
    "R-hook": ("Hook de memória injeta pistas por prompt", "O hook injeta pistas de memória a cada prompt dentro do orçamento.", ["pistas do hook"]),
    "R-apk": ("APK de homologação copia para a pasta de saída", "O apk gerado é copiado para a pasta configurada.", ["gerar apk"]),
}
CASES = [
    dict(prompt="Como o sync do Tasks resolve conflito no pull antes do push?", esperados=["R-sync"]),
    dict(prompt="O hook injeta pistas de memória por prompt dentro do orçamento?", esperados=["R-hook"]),
    dict(prompt="Qual a cor do botão de login da tela inicial?", esperados=[]),
]


class UsageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        config = Path(self.tmp.name) / "config.json"
        config.write_text(json.dumps(dict(tasks=dict(machine="Casa"))), encoding="utf-8")
        env = patch.dict(os.environ, YABOOK_CONFIG=str(config))
        env.start(); self.addCleanup(env.stop)
        self.v = Vault(Path(self.tmp.name) / "v")
        self.v.bootstrap("demo")
        changes = [dict(collection="records", id=i, value=dict(
            title=t, scope=["Pessoa"], kind="knowledge", state="confirmed", content=c, application="Aplicar",
            evidence=EVIDENCE, triggers=tr)) for i, (t, c, tr) in RECORDS.items()]
        plan = self.v.prepare(changes, dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t"), "test")
        self.v.apply(plan["id"], plan["approval_hash"])

    def test_floor_mutes_weak_matches_but_keeps_strong_ones(self):
        weak = CASES[0]["prompt"]
        loose = retrieve(self.v, weak, [["Pessoa"]], budget=3500)
        muted = retrieve(self.v, weak, [["Pessoa"]], budget=3500, floor=999)
        self.assertTrue(loose["knowledge"])
        self.assertEqual((muted["knowledge"], muted["topics"]), ([], []))
        kept = retrieve(self.v, weak, [["Pessoa"]], budget=3500, floor=usage.FLOOR)
        self.assertIn("R-sync", [k["id"] for k in kept["knowledge"]])

    def test_case_set_precision_recall_and_silent_prompts(self):
        report = usage.evaluate(self.v, CASES, k=3)
        self.assertGreaterEqual(report["precisao_k"], 0.5)
        self.assertEqual(report["recall_k"], 1.0)
        self.assertEqual(report["sem_injecao_ok"], "1/1")

    def test_used_marks_citations_and_title_terms(self):
        items = [dict(id="R-sync", title="Sincronização do Tasks espera o pull"),
                 dict(id="R-apk", title="APK de homologação copia para a pasta de saída")]
        self.assertEqual(usage.used("Conforme a sincronização do Tasks, o pull vem antes.", items), ["R-sync"])
        self.assertEqual(usage.used("Vi o registro R-apk.", items), ["R-apk"])
        self.assertEqual(usage.used("Nada a ver com isso.", items), [])

    def test_report_counts_use_and_tokens_per_useful_record(self):
        path = Path(self.tmp.name) / "stats.jsonl"
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        rows = [dict(ts=now, event="UserPromptSubmit", result="pistas", ids=["a", "b"], tokens=400),
                dict(ts=now, event="UserPromptSubmit", result="sem_pistas"),
                dict(ts=now, event="MemoriaUso", injetados=2, usados=["a"]),
                dict(ts="2000-01-01T00:00:00", event="UserPromptSubmit", result="pistas", ids=["x"], tokens=999)]
        path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        result = usage.report(path, 7)
        self.assertEqual((result["prompts"], result["registros_injetados"], result["taxa_de_uso"], result["tokens_por_registro_util"]),
                         (2, 2, 0.5, 400))

    def test_learning_counts_applied_discarded_and_pending_by_origin(self):
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t",
                          learning=dict(trigger="user", mode="automatic"))
        change = lambda i: [dict(collection="records", id=i, value=dict(
            title="Registro " + i, scope=["Pessoa"], kind="knowledge", state="confirmed", content="c " + i,
            application="Aplicar", evidence=EVIDENCE))]
        applied = self.v.prepare(change("R-auto"), assessment, "claude")
        self.assertEqual(applied["machine"], "casa")
        self.v.apply(applied["id"], applied["approval_hash"])
        dropped = self.v.prepare(change("R-drop"), assessment, "codex")
        self.v.discard(dropped["id"])
        self.v.prepare(change("R-wait"), assessment, "codex")
        today = date.today().isoformat()
        result = usage.learning(self.v.root, today)
        self.assertEqual(result["aplicadas"], 2)  # o setUp também aplicou uma proposta
        self.assertEqual(result["por_gatilho"], {"manual": 1, "user": 1})
        self.assertEqual(result["por_modo"], {"automatico": 1, "pedido": 1})
        self.assertEqual(result["por_agente"], {"claude": 1, "test": 1})
        self.assertEqual((result["descartadas"], result["pendentes"]), (1, 1))
        self.assertEqual(usage.learning(self.v.root, today, machine="casa")["aplicadas"], 2)
        self.assertEqual(usage.learning(self.v.root, today, machine="trabalho")["aplicadas"], 0)
        self.assertEqual(usage.learning(self.v.root, "2000-01-01")["aplicadas"], 0)


if __name__ == "__main__":
    unittest.main()
