"""Cortes de latência do início de sessão e do prompt (#566), sem mudar o resultado."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from memory_runtime import core
from memory_runtime.core import Vault
from tasks_runtime import capture
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV


class SnapshotCacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = Vault(Path(self.tmp.name) / "vault")
        self.vault.bootstrap("demo")
        self.path = self.vault.root / "records" / "R1.json"
        self.write("Primeiro")

    def write(self, title):
        self.path.parent.mkdir(exist_ok=True)
        core.write_json(self.path, dict(id="R1", title=title, scope=["Org"], content="c", application="a",
                                        state="hypothesis", evidence=[]))

    def test_repeated_reads_come_from_cache_and_changes_invalidate_it(self):
        first = self.vault.snapshot()
        with patch.object(Vault, "_read_snapshot", side_effect=AssertionError("releu do disco")):
            again = self.vault.snapshot()
        self.assertEqual(again, first)
        again["records"]["R1"]["title"] = "Alterado por quem leu"
        self.assertEqual(self.vault.snapshot()["records"]["R1"]["title"], "Primeiro")  # cópia, não a referência
        self.write("Segundo título")
        self.assertEqual(self.vault.snapshot()["records"]["R1"]["title"], "Segundo título")
        self.path.unlink()
        self.assertNotIn("R1", self.vault.snapshot()["records"])

    def test_validate_rejects_invalid_identifier_without_touching_disk(self):
        snapshot = self.vault.snapshot()
        snapshot["records"]["../fora"] = dict(snapshot["records"]["R1"], id="../fora")
        with self.assertRaisesRegex(ValueError, "identificador inválido"):
            self.vault.validate(snapshot)


class SessionStartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, GIT_ENV)
        env.start(); self.addCleanup(env.stop)
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        subprocess.run(["git", "-C", str(self.root), "init", "-q", "-b", "main"], check=True)
        self.tasks_cfg = dict(root=str(self.root), machine="casa")

    def test_configured_repository_moves_pull_to_background(self):
        cfg = dict(tasks=dict(self.tasks_cfg, repository="org/tarefas"))
        with patch("tasks_runtime.sync_worker.schedule", return_value=True) as schedule, \
                patch.object(capture, "_pull", side_effect=AssertionError("pull no início")):
            text = capture.session_start(cfg, "s1")
        schedule.assert_called_once()
        self.assertNotIn("Pull do repositório", text)

    def test_without_repository_keeps_short_pull(self):
        with patch.object(capture, "_pull", return_value=False) as pull:
            text = capture.session_start(dict(tasks=self.tasks_cfg), "s1")
        pull.assert_called_once()
        self.assertIn("Pull do repositório de tarefas não concluído", text)

    def test_duplicate_check_still_finds_similar_titles_of_the_day(self):
        tasks = Tasks(TaskStore(self.root), self.tasks_cfg)
        tasks.add("tarefa", "Ajustar o relatório de comissão por vendedor")
        tasks.add("issue", "Ajustar relatório de comissão por vendedor", issue=["org/repo#5"])
        tasks.add("tarefa", "Revisar outro assunto completamente diferente")
        found = tasks.review()["possiveis_duplicatas"]
        self.assertEqual([item["issue"] for item in found], [["org/repo#5"]])


if __name__ == "__main__":
    unittest.main()
