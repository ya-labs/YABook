"""Os caminhos citados no AGENTS.md existem no repositório (card @887)."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def cited_paths(text):
    """Destinos de links locais e, entre crases, pastas (`nome/`) e arquivos com extensão."""
    links = [target.split("#")[0] for target in re.findall(r"\]\(([^)\s]+)\)", text) if "://" not in target]
    words = [word for code in re.findall(r"`([^`\n]+)`", text) for word in code.split()]
    return sorted(set(filter(None, links)) | {word for word in words if re.fullmatch(r"[\w./-]+(/|\.\w+)", word)})


def missing_paths(text, root=ROOT):
    return [path for path in cited_paths(text) if not (root / path).exists()]


class CaminhosDoAgentsTest(unittest.TestCase):
    def test_caminhos_citados_existem(self):
        text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("manual/", cited_paths(text))
        self.assertEqual([], missing_paths(text), "AGENTS.md cita caminho que não existe")

    def test_acusa_pasta_arquivo_e_link_que_sairam(self):
        text = ("Leia `pasta-que-saiu/`, `python manual/saiu.py` e [guia](manual/saiu.md#parte). "
                "Valem `manual/`, `AGENTS.md`, `git status`, `docs`, `--admin` e [site](https://example.com/a.md).")
        self.assertEqual(["manual/saiu.md", "manual/saiu.py", "pasta-que-saiu/"], missing_paths(text))


if __name__ == "__main__":
    unittest.main()
