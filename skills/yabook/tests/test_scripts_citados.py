"""O manual e a skill só citam scripts e arquivos de teste que existem."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CITED = re.compile(r"skills/yabook/(?:scripts|tests)/[\w/.-]+\.(?:py|ps1|json|md)\b")


class ScriptsCitadosTest(unittest.TestCase):
    def test_documentacao_cita_so_o_que_existe(self):
        pages = [page for folder in ("manual", "skills/yabook") for page in (ROOT / folder).rglob("*.md")]
        cited = {(page.relative_to(ROOT).as_posix(), path)
                 for page in pages for path in CITED.findall(page.read_text(encoding="utf-8"))}
        self.assertTrue(cited)
        self.assertEqual([], sorted(item for item in cited if not (ROOT / item[1]).exists()))


if __name__ == "__main__":
    unittest.main()
