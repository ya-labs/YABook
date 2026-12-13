import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks as cli
from tasks_runtime import capture, metrics, panel, reminders
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV

WHEN = datetime.datetime(2026, 11, 11, 14, 37, tzinfo=datetime.timezone(datetime.timedelta(hours=-3)))


class RemindersTest(unittest.TestCase):
    def setUp(self):
        offline = patch("tasks_runtime.merge_check.can_conclude", return_value=True)
        offline.start(); self.addCleanup(offline.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, GIT_ENV)
        env.start(); self.addCleanup(env.stop)
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        subprocess.run(["git", "-C", str(self.root), "init", "-q", "-b", "main"], check=True)
        self.store = TaskStore(self.root)
        self.cfg = dict(tasks=dict(root=str(self.root), machine="trabalho"))
        self.tasks = Tasks(self.store, self.cfg["tasks"])
        self.tasks.add("projeto", "Geral", projeto="9001", coluna="andamento", nivel="epico")
        self.tasks.add("demanda", "Filha", demanda="1001", coluna="andamento", pai="projeto-9001")
        self.tasks.add("demanda", "Outra", demanda="1002", coluna="andamento")

    def other_machine(self):
        """Simula a outra máquina: mesmo repositório, depois do sync, com outro nome."""
        return dict(tasks=dict(root=str(self.root), machine="casa"))

    def test_machine_reminder_only_on_target_machine_and_after_date(self):
        reminders.create(self.root, "casa", "Rodar o avaliador com os casos do trabalho", "maquina:trabalho")
        future = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
        reminders.create(self.root, "casa", "Depois", "maquina:trabalho", due=future)
        work = capture.session_start(self.cfg, "s1")
        self.assertIn("Lembretes nesta máquina (1)", work)
        self.assertIn("Rodar o avaliador", work)
        self.assertNotIn("Depois", work)
        self.assertNotIn("Lembretes nesta máquina", capture.session_start(self.other_machine(), "s2"))
        reminders.create(self.root, "trabalho", "Qualquer uma", "maquina:qualquer")
        self.assertIn("Qualquer uma", capture.session_start(self.other_machine(), "s3"))

    def test_read_keeps_pending_and_conclude_removes_everywhere(self):
        item = reminders.create(self.root, "casa", "Conferir base", "maquina:qualquer")
        reminders.read(self.root, "trabalho", item["id"])
        self.assertIn("(lido)", capture.session_start(self.cfg, "s1"))
        reminders.conclude(self.root, "trabalho", item["id"])
        self.assertNotIn("Conferir base", capture.session_start(self.cfg, "s2"))
        self.assertNotIn("Conferir base", capture.session_start(self.other_machine(), "s3"))
        self.assertFalse(reminders.conclude(self.root, "casa", item["id"])["alterado"])

    def test_epic_reminder_on_start_of_epic_or_child_with_origin_and_once_per_session(self):
        reminders.create(self.root, "casa", "Aviso do planejamento", "epico:projeto-9001", task="demanda-1002",
                         store=self.store)
        state = self.root / "local" / "ativa.json"
        started = self.tasks.start("projeto-9001", state)
        self.assertIn("Aviso do planejamento", started["lembretes"][0])
        self.assertIn("de @", started["lembretes"][0])
        self.assertNotIn("lembretes", self.tasks.start("demanda-1002", state))
        capture.set_active(self.store, "s1", "demanda-1001")
        first = capture.prompt(self.cfg, "s1", WHEN, "continue")
        self.assertIn("Aviso do planejamento", first)
        self.assertNotIn("Aviso do planejamento", capture.prompt(self.cfg, "s1", WHEN, "segue"))
        # O próximo passo da tarefa não muda.
        self.assertIsNone(self.store.get("demanda-1001")["data"].get("proximo_passo"))

    def test_agent_follows_chat_change_and_conversation_stays_exact(self):
        reminders.create(self.root, "casa", "Para o agente", "agente:claude")
        reminders.create(self.root, "casa", "Só nesta conversa", "conversa:claude:abc")
        same = capture.prompt(self.cfg, "s1", WHEN, "oi", agent="claude", conversation="abc")
        self.assertIn("Para o agente", same)
        self.assertIn("Só nesta conversa", same)
        other = capture.prompt(self.cfg, "s2", WHEN, "oi", agent="claude", conversation="xyz")
        self.assertIn("Para o agente", other)
        self.assertNotIn("Só nesta conversa", other)
        codex = capture.prompt(self.cfg, "s3", WHEN, "oi", agent="codex", conversation="abc")
        self.assertNotIn("Só nesta conversa", codex)
        self.assertNotIn("Para o agente", capture.prompt(self.cfg, "s4", WHEN, "oi", agent="", conversation=""))

    def test_target_validation(self):
        for bad in ("", "maquina", "planeta:x", "conversa:claude", "tarefa:"):
            with self.assertRaises(ValueError):
                reminders.parse_target(bad)
        with self.assertRaises(ValueError):
            reminders.parse_target("tarefa:projeto-9001", self.store)
        self.assertEqual(reminders.parse_target("epico:projeto-9001", self.store)["valor"], "projeto-9001")
        self.assertEqual(reminders.parse_target("maquina:Trabalho")["valor"], "trabalho")

    def test_metrics_only_counts(self):
        item = reminders.create(self.root, "trabalho", "Texto secreto", "maquina:trabalho", origin="agente")
        reminders.record_shown(self.root, "trabalho", [item])
        reminders.record_shown(self.root, "trabalho", [item])
        reminders.conclude(self.root, "trabalho", item["id"])
        day = datetime.date.today().isoformat()
        counts = reminders.counts(self.root, "trabalho", day)
        self.assertEqual(counts["criados"], dict(agente=1))
        self.assertEqual((counts["exibidos"], counts["concluidos"], counts["concluidos_ate_2_dias"]), (1, 1, 1))
        summary = metrics._tasks(self.root, "trabalho", day)
        self.assertNotIn("Texto secreto", json.dumps(summary, ensure_ascii=False))
        self.assertNotIn(item["id"], json.dumps(summary))
        rendered = panel.render(panel.build([dict(dia=day, maquina="trabalho", tarefas=summary)]))
        self.assertIn("1 pelo agente", rendered)

    def test_cli_add_list_conclude(self):
        config = Path(self.tmp.name) / "config.json"
        config.write_text(json.dumps(self.cfg), encoding="utf-8")
        args = cli.build_parser().parse_args(["--config", str(config), "lembrete", "add", "--texto", "Oi",
                                              "--destino", "tarefa:@2", "--origem", "agente"])
        created = cli.run(args)
        self.assertEqual(created["destino"], dict(tipo="tarefa", valor="demanda-1001"))
        listed = cli.run(cli.build_parser().parse_args(["--config", str(config), "lembrete", "list"]))
        self.assertEqual([item["id"] for item in listed["lembretes"]], [created["id"]])
        cli.run(cli.build_parser().parse_args(["--config", str(config), "lembrete", "concluir", created["id"]]))
        self.assertEqual(cli.run(cli.build_parser().parse_args(["--config", str(config), "lembrete", "list"]))["lembretes"], [])


if __name__ == "__main__":
    unittest.main()
