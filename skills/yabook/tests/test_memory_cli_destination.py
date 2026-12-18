"""A CLI da memória confere sozinha o destino e a proposta antes de gravar (#840)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from memory_runtime.core import Vault, write_json

ASSESSMENT = {key: "test" for key in ("reason", "utility", "application", "evidence_status")} | {"verdict": "add"}
GROUP = {"collection": "groups", "id": "G", "value": {"title": "Grupo", "scope": ["Demo"], "kind": "topic", "members": []}}


class MemoryCliDestinationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.memory = self.home / "memory"
        self.vault = Vault(self.memory)
        self.vault.bootstrap("test")
        self.other = Vault(self.home / "other")
        self.other.bootstrap("test")
        self.config = self.home / "config.json"
        write_json(self.config, {"memory_root": str(self.memory)})

    def cli(self, root, *args):
        result = subprocess.run([sys.executable, "-B", str(SCRIPTS / "yabook_memory.py"), "--root", str(root), *args],
                                capture_output=True, text=True, encoding="utf-8",
                                env=dict(os.environ, YABOOK_CONFIG=str(self.config)))
        return result.returncode, json.loads(result.stdout if result.returncode == 0 else result.stderr or "{}")

    def test_writes_only_reach_the_configured_base(self):
        for args in (["publish"], ["recover"], ["discard", "P-1a"], ["clean-check", "--save-before"],
                     ["apply", "P-1a", "--approval-hash", "x"], ["casos-descartar", "C-1"]):
            with self.subTest(args=args):
                code, report = self.cli(self.other.root, *args)
                self.assertEqual(code, 1)
                self.assertIn("diferente da base configurada", report["error"])
        for args in (["list"], ["review"], ["clean-check"], ["retrieve", "grupo"]):
            with self.subTest(args=args):
                self.assertEqual(self.cli(self.other.root, *args)[0], 0)
        proposal = self.vault.prepare([GROUP], ASSESSMENT, "test")
        self.assertEqual(self.cli(str(self.memory) + "/.", "discard", proposal["id"])[0], 0)  # mesma base, outra grafia
        write_json(self.config, {})
        self.assertIn("diferente da base configurada", self.cli(self.memory, "publish")[1]["error"])

    def test_bootstrap_creates_a_new_base_outside_the_config(self):
        self.assertEqual(self.cli(self.home / "nova", "bootstrap", "--owner", "test")[0], 0)
        (self.home / "cheia").mkdir()
        (self.home / "cheia/arquivo.txt").write_text("x", encoding="utf-8")
        self.assertEqual(self.cli(self.home / "cheia", "bootstrap", "--owner", "test")[0], 1)

    def test_learning_policy_refuses_another_base(self):
        code, report = self.cli(self.other.root, "learning-policy", "--mode", "manual", "--config", str(self.config))
        self.assertEqual(code, 1)
        self.assertIn("base configurada", report["error"])

    def test_apply_needs_an_existing_unchanged_proposal_and_its_hash(self):
        proposal = self.vault.prepare([GROUP], ASSESSMENT, "test")
        code, report = self.cli(self.memory, "apply", "P-0123abcd", "--approval-hash", proposal["approval_hash"])
        self.assertEqual((code, report["error"]), (1, "Proposta inexistente: P-0123abcd"))
        code, report = self.cli(self.memory, "apply", proposal["id"], "--approval-hash", "outro")
        self.assertEqual(code, 1)
        self.assertIn("Aprovação não corresponde", report["error"])
        path = self.memory / ".yabook-local/proposals" / (proposal["id"] + ".json")
        write_json(path, dict(json.loads(path.read_text(encoding="utf-8")), actor="outro"))
        code, report = self.cli(self.memory, "apply", proposal["id"], "--approval-hash", proposal["approval_hash"])
        self.assertEqual(code, 1)
        self.assertIn("Proposta foi alterada", report["error"])
        proposal = self.vault.prepare([dict(GROUP, id="H")], ASSESSMENT, "test")
        code, report = self.cli(self.memory, "apply", proposal["id"], "--approval-hash", proposal["approval_hash"])
        self.assertEqual(code, 0, report)
        self.assertIn("H", self.vault.snapshot()["groups"])

    def test_init_apply_only_targets_the_planned_base(self):
        plan = self.home / "plan.json"
        write_json(plan, {"root": str(self.other.root)})
        code, report = self.cli(self.memory, "init-apply", "--plan", str(plan), "--curated", str(plan),
                                "--approval-hash", "x", "--config", str(self.config))
        self.assertEqual(code, 1)
        self.assertIn("Base diferente do plano", report["error"])

    def test_clean_check_cli_leaves_base_unchanged(self):
        before = {p.relative_to(self.memory): p.read_bytes() for p in self.memory.rglob("*") if p.is_file()}
        code, _ = self.cli(self.memory, "clean-check")
        self.assertEqual(code, 0)
        after = {p.relative_to(self.memory): p.read_bytes() for p in self.memory.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(self.cli(self.memory, "clean-check", "--save-before")[0], 0)
        self.assertTrue((self.memory / ".yabook-local/clean-check.json").is_file())


if __name__ == "__main__":
    unittest.main()
