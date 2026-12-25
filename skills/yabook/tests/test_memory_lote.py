"""O formato do lote de learn e prepare: exemplo da ajuda aceito e todos os erros numa resposta só."""
import copy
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
from memory_runtime.learning import learn
from memory_runtime.lote import EXAMPLE, LoteError

TECHNICAL = ("dictionary update", "Traceback", "object has no attribute", "indices must be")


class MemoryBatchFormatTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.vault = Vault(self.home / "memory"); self.vault.bootstrap("test")
        self.config = self.home / "config.json"
        write_json(self.config, {"memory_root": str(self.vault.root), "learning": {"mode": "automatic"},
                                 "projects": {str(self.home): ["Organização", "Projeto"]}})
        self.batch = copy.deepcopy(EXAMPLE)

    def cli(self, command, *args):
        return subprocess.run([sys.executable, "-B", str(SCRIPTS / "yabook_memory.py"), "--root", str(self.vault.root), command, *args],
                              capture_output=True, text=True, encoding="utf-8", cwd=self.home,
                              env=dict(os.environ, YABOOK_CONFIG=str(self.config), PYTHONUTF8="1"))

    def refused(self, batch, prepare=False):
        with self.assertRaises(LoteError) as raised:
            if prepare:
                self.vault.prepare(batch.get("changes"), batch.get("assessment"), "test")
            else:
                learn(self.vault, batch, "test", self.config, self.home)
        self.assertFalse(any(text in str(raised.exception) for text in TECHNICAL), str(raised.exception))
        self.assertEqual(self.vault.snapshot()["records"], {})
        return raised.exception

    def assertAll(self, error, *expected):
        for text in expected:
            self.assertIn(text, str(error))

    def test_help_example_is_accepted_by_the_command(self):
        # prepare primeiro: não grava, só deixa a proposta. A marca UTF-8 é a que o PowerShell põe no arquivo.
        for command, status in (("prepare", None), ("learn", "memory_updated")):
            with self.subTest(command=command):
                text = self.cli(command, "--help").stdout
                example = text[text.index("{"):text.rindex("}") + 1]
                path = self.home / (command + ".json")
                path.write_text(example, encoding="utf-8-sig")
                result = self.cli(command, "--input", str(path), "--actor", "test")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout).get("status"), status)

    def test_the_four_real_refusals_come_in_one_answer(self):
        batch = dict(learning={"source": "development"}, assessment="vale gravar",
                     changes=[dict(title="Sem coleção nem id", content="x", evidence="código lido")])
        for prepare in (False, True):
            with self.subTest(prepare=prepare):
                error = self.refused(batch, prepare)
                self.assertAll(error, "Corrija os", "assessment", "changes[0]: collection ausente", "changes[0]: id ausente",
                               "changes[0]: value ausente", "scope", "application", "evidence")
                self.assertEqual("learning.conflicts" in str(error), not prepare)

    def test_each_missing_field_has_a_plain_message(self):
        for field in ("assessment", "changes", "learning"):
            batch = copy.deepcopy(self.batch); del batch[field]
            with self.subTest(field=field):
                self.assertIn(field, str(self.refused(batch)))
        for field in ("collection", "id", "value"):
            batch = copy.deepcopy(self.batch); del batch["changes"][0][field]
            with self.subTest(field=field):
                self.assertIn(field + " ausente", str(self.refused(batch)))
        for field in ("title", "scope", "content", "application", "evidence", "triggers"):
            batch = copy.deepcopy(self.batch); del batch["changes"][0]["value"][field]
            with self.subTest(field=field):
                self.assertEqual(len(self.refused(batch).problems), 1)
        self.assertAll(self.refused(dict(self.batch, assessment={"verdict": "add", "reason": "r"})),
                       "utility, application, evidence_status")

    def test_wrong_types_are_reported_without_technical_errors(self):
        for field in ("title", "scope", "content", "application", "triggers", "evidence", "provenance", "members", "relations",
                      "project_id", "state", "kind", "origin"):
            for wrong in (7, {"a": 1}, [{}]):
                if (field, wrong) == ("origin", {"a": 1}):
                    continue  # objeto é o formato certo de origin
                batch = copy.deepcopy(self.batch); batch["changes"][0]["value"][field] = wrong
                with self.subTest(field=field, wrong=wrong):
                    self.refused(batch)
        for changes in (7, "texto", {}, None, ["texto"], [None]):
            with self.subTest(changes=changes):
                self.refused(dict(self.batch, changes=changes))
        for batch in ([], "texto", None):
            with self.subTest(batch=batch), self.assertRaises(LoteError):
                learn(self.vault, batch, "test", self.config, self.home)

    def test_wrong_types_outside_records_are_reported_without_technical_errors(self):
        place = {"title": "Outro", "scope": ["Organização", "Projeto"]}
        for collection, field, wrong, both in (("entities", "origin", "texto", False), ("episodes", "origin", [1], False),
                                               ("entities", "kind", [None], True), ("groups", "kind", {}, True),
                                               ("groups", "summary", None, True), ("groups", "summary", ["x"], True)):
            batch = dict(self.batch, changes=[{"collection": collection, "id": "outro", "value": dict(place, **{field: wrong})}])
            for prepare in (False, True) if both else (False,):
                with self.subTest(collection=collection, field=field, wrong=wrong, prepare=prepare):
                    self.assertIn(field, str(self.refused(batch, prepare)))

    def test_delete_ignores_whatever_comes_in_value(self):
        done = learn(self.vault, self.batch, "test", self.config, self.home)
        self.assertEqual(done["status"], "memory_updated")
        for value in (None, 7, "texto"):
            batch = dict(self.batch, changes=[{"collection": "records", "id": "kn-envio-pendente", "delete": True, "value": value}])
            with self.subTest(value=value):
                self.assertEqual(learn(self.vault, batch, "test", self.config, self.home)["status"], "pending_review")
        proposal = self.vault.prepare(batch["changes"], batch["assessment"], "test")
        self.vault.apply(proposal["id"], proposal["approval_hash"])
        self.assertEqual(self.vault.snapshot()["records"], {})

    def test_errors_of_every_change_are_listed(self):
        second = copy.deepcopy(self.batch["changes"][0]); second["id"] = "kn-outro"; del second["value"]["title"]
        self.batch["changes"][0]["value"]["state"] = "certo"
        self.batch["changes"].append(second)
        self.assertAll(self.refused(self.batch), "(kn-envio-pendente): Situação inválida", "(kn-outro): Falta o título")

    def test_cli_answers_with_help_and_explains_broken_json(self):
        path = self.home / "lote.json"
        for text, expected in (('{"changes": [', "não é JSON válido"), ("[]", "objeto JSON"), ("{}", "Corrija os")):
            for command in ("learn", "prepare"):
                with self.subTest(text=text, command=command):
                    path.write_text(text, encoding="utf-8")
                    result = self.cli(command, "--input", str(path), "--actor", "test")
                    self.assertEqual(result.returncode, 1)
                    report = json.loads(result.stderr)
                    self.assertIn(expected, report["error"])
                    self.assertIn("--help", report["ajuda"])


if __name__ == "__main__":
    unittest.main()
