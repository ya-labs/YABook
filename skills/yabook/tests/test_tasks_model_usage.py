"""#949: modelo e tokens de cada turno, somados por tarefa e por agente `$n`."""
import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import agents, capture, model_usage, rounds
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV
from test_tasks_tokens import claude

TZ = datetime.timezone(datetime.timedelta(hours=-3))
WHEN = datetime.datetime(2026, 12, 20, 21, 0, tzinfo=TZ)


class ModelUsageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        env = patch.dict(os.environ, dict(GIT_ENV, YABOOK_CONFIG=str(self.base / "config.json")))
        env.start(); self.addCleanup(env.stop)
        self.root = self.base / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root)
        self.task = Tasks(self.store, dict(machine="casa")).add("tarefa", "Medir modelos", coluna="pronto")["id"]
        self.cfg = dict(tasks=dict(root=str(self.root), machine="casa"))
        self.transcript = self.base / "sessao.jsonl"
        self.transcript.write_text("", encoding="utf-8")

    def turn(self, number, rows, when):
        capture.prompt(self.cfg, "s", when, "pedido", "claude", "chat", str(self.transcript))
        with self.transcript.open("a", encoding="utf-8") as stream:
            stream.writelines(json.dumps(row) + "\n" for row in rows)
        capture.record_round(self.cfg, "s", "claude", "chat", str(self.transcript),
                             "Turno %d feito.\n\n**Próxima etapa:** seguir." % number, when)

    def test_three_turns_show_model_tokens_and_totals_by_task_and_agent(self):
        capture.set_active(self.store, "s", self.task)
        self.turn(1, [claude("a", "claude-opus-5-5", input_tokens=3, cache_read_input_tokens=100,
                             cache_creation_input_tokens=10, output_tokens=20)], WHEN)
        self.turn(2, [claude("b", "claude-sonnet-5-5", input_tokens=1, cache_read_input_tokens=50, output_tokens=7),
                      claude("c", "claude-sonnet-5-5", input_tokens=1, output_tokens=3)], WHEN + datetime.timedelta(minutes=1))
        self.turn(3, [claude("d", "<synthetic>", input_tokens=0, output_tokens=0)], WHEN + datetime.timedelta(minutes=2))

        made = [(item.get("modelo"), item.get("tokens")) for item in rounds.history(self.store, self.task)]
        self.assertEqual(made[0], ("claude-opus-5-5", dict(entrada=3, cache_leitura=100, cache_escrita=10, saida=20, requisicoes=1)))
        self.assertEqual(made[1][1]["saida"], 10)
        self.assertIsNone(made[2][1], "turno sem uso é 'sem dado', não zero")
        shown = rounds.task_conversations(self.store, self.task)[0]["rodadas"]
        self.assertEqual([item["modelo"] for item in shown], ["claude-sonnet-5-5", "claude-sonnet-5-5", "claude-opus-5-5"])
        self.assertEqual([bool(item["tokens"]) for item in shown], [False, True, True])

        rows = [json.loads(line) for line in (self.root / "tokens" / "2026-12-casa.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(row["tarefa"], row["agente_id"]) for row in rows], [(self.task, 1)] * 2)

        usage = model_usage.by_task(self.store, self.task)
        self.assertEqual((usage["total"]["turnos"], usage["total"]["saida"], usage["total"]["cache_leitura"]), (2, 30, 150))
        self.assertEqual({item["modelo"]: (item["turnos"], item["saida"]) for item in usage["modelos"]},
                         {"claude-opus-5-5": (1, 20), "claude-sonnet-5-5": (1, 10)})
        self.assertEqual(usage["sem_dado"], 1)
        for field in ("entrada", "cache_leitura", "cache_escrita", "saida"):
            self.assertEqual(usage["total"][field], sum(row[field] for row in rows))
        sheet = agents.sheet(self.store, "$1")
        self.assertEqual(sheet["uso_modelos"], usage)

    def test_first_turn_picks_the_task_started_inside_it(self):
        self.turn(1, [claude("a", "claude-opus-5-5", input_tokens=1, output_tokens=2)], WHEN)  # sem tarefa
        capture.prompt(self.cfg, "s", WHEN, "pedido", "claude", "chat", str(self.transcript))
        capture.set_active(self.store, "s", self.task)  # `task start` no meio do turno
        with self.transcript.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(claude("b", "claude-opus-5-5", input_tokens=1, output_tokens=5)) + "\n")
        capture.record_round(self.cfg, "s", "claude", "chat", str(self.transcript), "Comecei.\n\n**Próxima etapa:** x.", WHEN)
        self.assertEqual(model_usage.by_task(self.store, self.task)["total"]["saida"], 5)

    def test_turn_with_several_models_splits_and_keeps_the_unknown_part(self):
        turn = dict(entrada=10, cache_leitura=0, cache_escrita=0, saida=30, requisicoes=3, modelo="b",
                    modelos=dict(a=dict(entrada=4, saida=10, requisicoes=1), b=dict(entrada=5, saida=15, requisicoes=1)))
        usage = model_usage.summarize([turn, dict(entrada=1, saida=1, requisicoes=1)])
        self.assertEqual([(item["modelo"], item["turnos"], item["saida"]) for item in usage["modelos"]],
                         [("a", 1, 10), ("b", 1, 15), (None, 2, 6)])
        self.assertEqual((usage["total"]["turnos"], usage["total"]["saida"], usage["sem_dado"]), (2, 31, 0))

    def test_repeated_agent_number_counts_only_its_machine(self):
        folder = self.root / "tokens"
        folder.mkdir(exist_ok=True)
        for machine, output in (("casa", 4), ("trabalho", 9)):
            (folder / ("2026-12-%s.jsonl" % machine)).write_text(
                json.dumps(dict(tarefa="t", agente_id=1, saida=output, requisicoes=1)) + "\n", encoding="utf-8")
        mine = dict(numero=1, maquina="casa", tarefas=[])
        self.assertEqual(model_usage.by_agent(self.store, mine)["total"]["saida"], 13)
        with patch.object(agents, "all_agents", return_value=[mine, dict(numero=1, maquina="trabalho")]):
            self.assertEqual(model_usage.by_agent(self.store, mine)["total"]["saida"], 4)


if __name__ == "__main__":
    unittest.main()
