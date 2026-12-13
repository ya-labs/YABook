"""Custo por issue entregue (#593)."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import events, issue_cost, panel
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV


def append(path, *rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")


class IssueCostTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, GIT_ENV); env.start(); self.addCleanup(env.stop)
        offline = patch("tasks_runtime.merge_check.can_conclude", return_value=True)  # sem consulta ao GitHub
        offline.start(); self.addCleanup(offline.stop)
        self.root = Path(self.tmp.name)
        scaffold(self.root)
        self.store = TaskStore(self.root)
        self.tasks = Tasks(self.store, dict(machine="casa"))

    def test_issue_sums_its_tree_and_counts_switches(self):
        issue = self.tasks.add("issue", "Medir custo", issue=["ya-labs/YABook#593"], size=2, nivel="historia")["id"]
        child = self.tasks.add("tarefa", "Parte filha", pai=issue, nivel="tarefa")["id"]
        self.tasks.edit(child, {"memorias": ["proc-memoria"]})
        self.tasks.update_materials(child, [dict(acao="criar", titulo="Decisão", texto="Validar o fluxo")],
                                   [dict(nome="evidencia.txt", local=False, base64="eA==")])
        other = self.tasks.add("issue", "Em andamento", issue=["ya-labs/YABook#594"], size=1)["id"]
        append(self.root / "horas" / "2026-12-casa.jsonl",
               dict(tipo="janela", data="2026-12-12", janela="10:00", minutos=30, tarefa=issue),
               dict(tipo="janela", data="2026-12-12", janela="10:30", minutos=30, tarefa=child))
        append(self.root / "tokens" / "2026-12-casa.jsonl",
               dict(tarefa=issue, entrada=10, cache_leitura=100, cache_escrita=0, saida=5),
               dict(tarefa=child, entrada=0, cache_leitura=50, cache_escrita=0, saida=5),
               dict(tarefa=other, entrada=999, saida=1))
        rounds = [("2026-12-12T10:00", "codex", "a"), ("2026-12-12T10:10", "codex", "a"),
                  ("2026-12-12T10:20", "claude", "b"), ("2026-12-12T10:30", "codex", "c")]
        for ts, agent, conversation in rounds:
            append(self.root / "rodadas" / (child if agent == "claude" else issue) / "casa.jsonl",
                   dict(ts=ts, agente=agent, conversa=conversation))
        events.record(self.root, "casa", "agente", "retomar", tarefa="@%s" % self.store.get(issue)["data"]["numero"])
        self.tasks.move(issue, "concluido")
        result = issue_cost.by_issue(self.store, 30)
        self.assertEqual(result["issues"], 1)
        row = result["mais_caras"][0]
        self.assertEqual((row["issue"], row["horas"], row["tokens"], row["rodadas"], row["agentes"], row["trocas"]),
                         ("ya-labs/YABook#593", 1.0, 170, 4, ["claude", "codex"], 2))
        self.assertEqual((result["retomadas"], result["trocas_so_aviso_pct"]), (1, 50))
        self.assertEqual(result["com_memoria"], 1)
        self.assertEqual((result["com_anexo"], result["com_anotacao"]), (1, 1))
        self.assertEqual(result["por_size"]["2"], dict(n=1, horas_mediana=1.0, tokens_mediana=170, com_tokens=1))
        self.assertEqual(issue_cost.by_issue(self.store, 30, today=date(2027, 3, 1))["issues"], 0)

    def test_cycle_steps_in_minutes_skip_missing_phases(self):
        rows = [dict(size=1, horas=0, tokens=3, retomadas=0, trocas=0, rodadas=0, agentes=[], issue="o/r#1", numero=1, titulo="a",
                     tempos=issue_cost._times(dict(criada="2026-12-12T10:00:00-03:00", inicio="2026-12-12T10:05:00-03:00",
                                                   revisao="2026-12-12T10:35:00-03:00", merge="2026-12-12T10:40:00-03:00"))),
                dict(size=1, horas=0, tokens=4, retomadas=0, trocas=0, rodadas=0, agentes=[], issue="o/r#2", numero=2, titulo="b",
                     tempos=issue_cost._times(dict(criada="2026-12-12T09:00:00-03:00", merge="2026-12-12T12:00:00-03:00")))]
        result = issue_cost.summarize(rows)
        self.assertEqual(result["tempos"]["desenvolvimento"], dict(n=1, mediana=30, p90=30))
        self.assertEqual(result["tempos"]["ciclo"], dict(n=2, mediana=110, p90=180))
        self.assertEqual(result["por_size"]["1"]["tokens_mediana"], 4)  # inteiro, sem meio token
        text = "\n".join(panel.issue_lines(result))
        self.assertIn("ciclo 1,8 h (p90 3,0 h, 2); até o início 5 min (p90 5 min, 1)", text)

    def test_render_shows_issue_block(self):
        issues = issue_cost.summarize([dict(issue="o/r#1", numero=7, titulo="T", size=1, horas=0.5, tokens=2000,
                                            saida=10, rodadas=3, agentes=["claude"], trocas=0, retomadas=0)])
        text = panel.render(dict(panel.build([dict(dia="2026-12-12", maquina="casa")]), issues=issues))
        self.assertIn("**Issues entregues**", text)
        self.assertIn("Size 1: 1 issues, mediana 0,5 h e 2,0 mil tokens (1 com tokens)", text)
        self.assertIn("@7 2,0 mil tokens, 3 rodadas", text)
        self.assertIn("Memória vinculada: 0 de 1 issues concluídas (0%).", text)
        self.assertIn("Cards com anexo: 0 de 1 issues concluídas (0%); com anotação: 0 de 1 (0%).", text)


if __name__ == "__main__":
    unittest.main()
