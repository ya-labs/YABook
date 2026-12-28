"""O caminho da configuração é lido na hora do uso, e um teste não abre a base real (#1038, o engano)."""
import argparse
import contextlib
import importlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import real_config
import yabook_estado
import yabook_metricas
import yabook_observador
import yabook_pcs
import yabook_plan_retro
import yabook_tasks
from tasks_runtime import init as task_init
from tasks_runtime.store import TaskStore, scaffold


class ConfigPathTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root, self.config = self.base / "dados", self.base / "config.json"
        scaffold(self.root)
        real_config.write(self.config, tasks_root=self.root)

    def test_config_chosen_after_the_import_receives_the_write(self):
        with patch.dict(os.environ, YABOOK_CONFIG=str(self.config)), patch("tasks_runtime.sync_worker.schedule"), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(yabook_tasks.main(["frente", "definir", "+Teste"]), 0)
        self.assertTrue((self.root / "frentes" / "teste.json").exists())

    def test_every_command_line_reads_the_variable_when_it_runs(self):
        seen = []

        def stop(parser, *args, **kwargs):
            seen.append(parser.get_default("config"))
            raise SystemExit

        with patch.dict(os.environ, YABOOK_CONFIG=str(self.config)), patch.object(argparse.ArgumentParser, "parse_args", stop):
            for module in (yabook_estado, yabook_metricas, yabook_observador, yabook_pcs):
                with self.subTest(module=module.__name__), self.assertRaises(SystemExit):
                    module.main([])
        self.assertEqual(seen, [str(self.config)] * 4)
        with patch.dict(os.environ, YABOOK_CONFIG=str(self.config)):
            self.assertEqual(yabook_tasks.build_parser().get_default("config"), str(self.config))
            self.assertEqual(yabook_plan_retro._open_store(None).root, self.root.resolve())

    def test_default_data_folder_follows_the_home_of_the_moment(self):
        home = self.base / "casa"
        with patch.dict(os.environ, HOME=str(home), USERPROFILE=str(home)):
            self.assertEqual(task_init.default_root(), home / ".local/share/yabook/tasks")


class RealBaseTest(unittest.TestCase):
    """A proteção da suíte, com uma pasta temporária no lugar da base real."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "real"
        scaffold(self.root)
        self.guard = self.base / "guarda"
        self.guard.mkdir()
        self.env = dict(YABOOK_TESTE_BASE_REAL=str(self.root.resolve()), YABOOK_TESTE_GUARDA=str(self.guard))

    def test_opening_the_real_base_fails_and_leaves_a_mark_even_if_the_error_is_swallowed(self):
        with patch.dict(os.environ, self.env):
            with self.assertRaisesRegex(RuntimeError, "base real.*YABOOK_CONFIG"):
                TaskStore(self.root)
            code = ("import sys; sys.path.insert(0, sys.argv[1]); from tasks_runtime.store import TaskStore\n"
                    "try: TaskStore(sys.argv[2])\nexcept Exception: pass")
            subprocess.run([sys.executable, "-c", code, str(SCRIPTS), str(self.root)], check=True)
        self.assertEqual([path.name for path in self.guard.iterdir()], ["abriu-a-base-real"])

    def test_the_suite_marks_the_base_of_the_person_as_forbidden(self):
        forbidden = os.environ.get("YABOOK_TESTE_BASE_REAL", "").split(os.pathsep)
        self.assertTrue(os.environ.get("YABOOK_TESTE_GUARDA"))
        self.assertTrue(any(path.endswith(os.path.join("yabook", "tasks")) for path in forbidden), forbidden)


if __name__ == "__main__":
    unittest.main()
