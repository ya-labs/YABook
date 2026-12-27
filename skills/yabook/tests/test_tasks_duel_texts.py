"""Textos da tela Testes: vêm de `metricas/testes.json` no Docs; sem ele, a tela usa o nome de hoje."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tasks_runtime import server


class DuelTextsTest(unittest.TestCase):
    def test_reads_by_id_and_survives_a_missing_file(self):
        with tempfile.TemporaryDirectory() as folder, patch("tasks_runtime.card_docs.root_of", return_value=Path(folder)):
            self.assertEqual(server.duel_texts({}), {})
            (Path(folder) / "metricas").mkdir()
            (Path(folder) / "metricas" / "testes.json").write_text(
                json.dumps({"testes": [{"id": "a1", "nome": "Curto"}, {"nome": "sem id"}]}), encoding="utf-8")
            self.assertEqual(server.duel_texts({}), {"a1": {"id": "a1", "nome": "Curto"}})

    def test_without_docs_there_are_no_texts(self):
        with patch("tasks_runtime.card_docs.root_of", return_value=None):
            self.assertEqual(server.duel_texts({}), {})


if __name__ == "__main__":
    unittest.main()
