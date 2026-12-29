"""A extensão só é publicada de um commit integrado na `dev` com a suíte completa aprovada (#1229)."""
import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[3] / "apps/vscode/scripts"


@unittest.skipUnless(SCRIPTS.is_dir(), "só no repositório")
class ReleaseTest(unittest.TestCase):
    def refuse(self, **answers):
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(sys.path.remove, str(SCRIPTS))
        spec = importlib.util.spec_from_file_location("vscode_release", SCRIPTS / "release.py")
        release = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(release)
        reply = {"rev-parse": "a" * 40, "merge-base": 0, "run": json.dumps([dict(conclusion="success")]), "release": 1, **answers}

        def run(*args, check=True):
            value = reply.get(args[1], "")
            return subprocess.CompletedProcess(args, value if isinstance(value, int) else 0, value if isinstance(value, str) else "", "")
        with patch.object(release, "run", run), patch("builtins.print"):
            try:
                return release.main(["--dry-run"])
            except SystemExit as error:
                return str(error)

    def test_only_an_approved_commit_of_dev_is_published(self):
        self.assertEqual(self.refuse(), 0)
        self.assertIn("não está integrado em origin/dev", self.refuse(**{"merge-base": 1}))
        for runs in ([], [dict(conclusion="failure")], [dict(conclusion="")]):
            self.assertIn("suíte completa", self.refuse(run=json.dumps(runs)))
        self.assertIn("já existe", self.refuse(release=0))


if __name__ == "__main__":
    unittest.main()
