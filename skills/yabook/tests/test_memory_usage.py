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
from memory_runtime.retrieval import delivered_levels, retrieve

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

    def test_limit_keeps_the_strongest_and_lists_the_rest_by_title(self):
        prompt = "O hook de memória injeta pistas e o sync do Tasks usa pull antes do push; o apk gerado é copiado para a pasta?"
        free = retrieve(self.v, prompt, [["Pessoa"]], budget=3500)
        ids = [k["id"] for k in free["knowledge"]]
        self.assertEqual(len(ids), 3)
        self.assertNotIn("others", free)  # a consulta do agente continua sem limite
        cut = retrieve(self.v, prompt, [["Pessoa"]], budget=3500, limit=2)
        self.assertEqual([k["id"] for k in cut["knowledge"]], ids[:2])
        self.assertEqual([set(o) for o in cut["others"]], [{"id", "revision", "title"}])
        self.assertEqual([o["id"] for o in cut["others"]], ids[2:])
        # Mensagem seguinte igual: não repete nada nem desce para os mais fracos.
        delivered = {k: list(v) for k, v in delivered_levels(cut).items()}
        again = retrieve(self.v, prompt, [["Pessoa"]], budget=3500, limit=2, delivered=delivered)
        self.assertEqual((again["knowledge"], again.get("others", []), again["already_delivered"]), ([], [], 2))
        # Título não é conteúdo: se virar o mais forte noutra mensagem, chega completo.
        name = ids[2]
        own = retrieve(self.v, RECORDS[name][1], [["Pessoa"]], budget=3500, limit=2, delivered=delivered)
        self.assertIn(name, [k["id"] for k in own["knowledge"]])

    def test_clue_options_come_from_config_and_ignore_invalid_values(self):
        self.assertEqual(usage.clue_options({}), dict(floor=usage.FLOOR, limit=2))
        self.assertEqual(usage.clue_options(dict(memory_floor=5, memory_limit=0)), dict(floor=5, limit=0))
        self.assertEqual(usage.clue_options(dict(memory_floor="x", memory_limit=-1)), dict(floor=usage.FLOOR, limit=2))

    def test_topics_only_fill_in_when_no_record_matches(self):
        members = list(RECORDS)
        plan = self.v.prepare([dict(collection="groups", id="T-hook", value=dict(
            title="Pistas de memória", scope=["Pessoa"], kind="topic", members=members, summary="Pistas do hook por prompt.",
            summary_sources={m: 1 for m in members}))],
            dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t"), "test")
        self.v.apply(plan["id"], plan["approval_hash"])
        prompt = CASES[1]["prompt"]
        self.assertTrue(retrieve(self.v, prompt, [["Pessoa"]], budget=3500)["topics"])
        cut = retrieve(self.v, prompt, [["Pessoa"]], budget=3500, limit=2)
        self.assertTrue(cut["knowledge"])
        self.assertEqual(cut["topics"], [])

    def test_case_set_precision_recall_and_silent_prompts(self):
        report = usage.evaluate(self.v, CASES, k=3)
        self.assertGreaterEqual(report["precisao_k"], 0.5)
        self.assertEqual(report["recall_k"], 1.0)
        self.assertEqual(report["sem_injecao_ok"], "1/1")

    def test_evaluation_ranks_slices_and_identifies_the_run(self):
        """#603: acerto por posição, MRR, recortes por tipo e escopo, proibidos, latência e identidade."""
        cases = CASES + [dict(prompt="Como gerar o apk de homologação?", esperados=["R-apk"], proibidos=["R-sync"], tipo="procedure")]
        report = usage.evaluate(self.v, cases, k=3)
        self.assertEqual(report["casos"], 4)
        self.assertEqual(report["recall_k"], 1.0)
        self.assertEqual((report["acerto_1"], report["acerto_k"], report["mrr"]), (1.0, 1.0, 1.0))
        self.assertEqual(report["proibidos_ok"], "1/1")
        self.assertEqual(sorted(report["por_tipo"]), ["knowledge", "procedure", "sem_injecao"])
        self.assertEqual(report["por_tipo"]["knowledge"]["casos"], 2)
        self.assertEqual(list(report["por_escopo"]), ["Pessoa"])
        self.assertIsNotNone(report["latencia_ms"]["p95"])
        self.assertGreater(report["tokens_medios"], 0)
        self.assertEqual(len(report["identidade"]["casos"]), 16)
        self.assertEqual(report["identidade"]["base"], usage.evaluate(self.v, CASES)["identidade"]["base"])
        self.assertEqual(report["detalhe"][0]["posicao"], 1)

    def test_banned_record_delivered_only_by_title_is_reported(self):
        prompt = "O hook de memória injeta pistas e o sync do Tasks usa pull antes do push; o apk gerado é copiado para a pasta?"
        result = retrieve(self.v, prompt, [["Pessoa"]], budget=3500, limit=2)
        banned = result["others"][0]["id"]
        report = usage.evaluate(self.v, [dict(prompt=prompt, esperados=[result["knowledge"][0]["id"]], proibidos=[banned])])
        self.assertEqual(report["detalhe"][0]["proibidos_recebidos"], [banned])
        self.assertEqual(report["proibidos_ok"], "0/1")

    def test_compare_lists_cases_that_improved_or_worsened(self):
        before = usage.evaluate(self.v, CASES, k=3)
        after = json.loads(json.dumps(before))
        after["detalhe"][0].update(posicao=None, recebidos=[])
        after["detalhe"][2].update(recebidos=["R-apk"])
        after["por_tipo"]["knowledge"]["acerto_1"] = 0.5
        before["detalhe"][1].update(posicao=2)
        diff = usage.compare(before, after)
        self.assertTrue(diff["mesmos_casos"])
        self.assertEqual([c["prompt"] for c in diff["melhoraram"]], [CASES[1]["prompt"][:60]])
        self.assertEqual([c["prompt"] for c in diff["pioraram"]], [CASES[0]["prompt"][:60], CASES[2]["prompt"][:60]])
        self.assertEqual(diff["por_tipo"]["knowledge"]["acerto_1"], -0.5)
        self.assertEqual(diff["geral"]["mrr"], 0.0)
        legacy = dict(detalhe=[dict(prompt=CASES[0]["prompt"][:60], recebidos=["R-sync"], esperados=["R-sync"])])
        self.assertEqual(usage.compare(legacy, before)["pioraram"], [])  # saída antiga, sem posição: sem quebra

    def test_compare_does_not_mix_questions_with_the_same_beginning(self):
        start = "No projeto de exemplo, antes de abrir o pedido de revisão, me diga "
        cases = [dict(prompt=start + "como o sync do Tasks usa pull antes do push", esperados=["R-sync"]),
                 dict(prompt=start + "a cor do botão de login", esperados=["R-apk"])]
        before = usage.evaluate(self.v, cases, k=3)
        before["detalhe"][0].update(posicao=1)
        before["detalhe"][1].update(posicao=None)
        same = usage.compare(before, before)
        self.assertEqual((same["melhoraram"], same["pioraram"], same["sem_par"]), ([], [], 0))
        after = json.loads(json.dumps(before))
        after["detalhe"][0].update(posicao=2)
        diff = usage.compare(before, after)
        self.assertEqual([(c["antes"], c["depois"]) for c in diff["pioraram"]], [(1, 2)])
        self.assertEqual(diff["melhoraram"], [])
        after["identidade"]["casos"] = "outros"  # sem a mesma lista, a posição não vale
        after["detalhe"][1] = dict(before["detalhe"][1], esperados=["R-hook"], posicao=1)
        other = usage.compare(before, after)  # mesmo começo, outra pergunta: uma sobra de cada lado
        self.assertEqual((other["melhoraram"], len(other["pioraram"]), other["sem_par"]), ([], 1, 2))
        after["detalhe"] = [before["detalhe"][0]] * 2  # repetida: não dá para saber qual é qual
        self.assertEqual(usage.compare(before, after)["sem_par"], 4)
        after["detalhe"] = before["detalhe"][:1]
        self.assertEqual(usage.compare(before, after)["sem_par"], 1)  # a removida também conta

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

    def test_report_counts_tokens_of_messages_with_titles_only(self):
        path = Path(self.tmp.name) / "stats.jsonl"
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        rows = [dict(ts=now, event="UserPromptSubmit", result="pistas", ids=["a"], tokens=300),
                dict(ts=now, event="UserPromptSubmit", result="pistas", ids=[], titulos=2, tokens=100)]
        path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        result = usage.report(path, 7)
        self.assertEqual((result["prompts_com_memoria"], result["registros_injetados"], result["tokens_injetados"]), (1, 1, 400))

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
