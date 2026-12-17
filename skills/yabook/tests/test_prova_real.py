import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import prova_real

DETAILS = "<details>\n<summary>Informações para IA</summary>\n\n- Contexto.\n</details>\n"


def body(proof):
    return "## Resumo rápido\n\n- Objetivo: x\n\n## O que mudou\n\n- y\n\n" + proof + "## Observações\n\n- z\n\n" + DETAILS


class ProvaRealTest(unittest.TestCase):
    def test_filled_section_passes_and_missing_or_empty_fails(self):
        filled = "## Prova real\n\n- `yabook_tasks.py conversas` na máquina casa: 3 chats, um aguardando.\n\n"
        self.assertIsNone(prova_real.check(body(filled)))
        self.assertIsNone(prova_real.check(body("## Prova Real\n```\n$ comando\nsaída\n```\n").replace("\n", "\r\n")))
        cases = {
            "ausente": body(""),
            "nula": None,
            "só marcadores": body("## Prova real\n\n-\n* \n1.\n\n"),
            "só subtítulo e cerca vazia": body("## Prova real\n\n### Comando\n```bash\n```\n\n"),
            "só comentário": body("## Prova real\n\n<!-- comando e resultado -->\n\n"),
            "título de outro nível": body("### Prova real\n\n- feito\n\n"),
            "dentro de bloco de código": "```md\n## Prova real\n\n- feito\n```\n",
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.assertIsNotNone(prova_real.check(text))

    def test_last_section_stops_at_the_ai_block(self):
        self.assertIsNotNone(prova_real.check("## O que mudou\n\n- y\n\n## Prova real\n\n-\n\n" + DETAILS))

    def test_cli_reads_the_body_from_the_event_file(self):
        with tempfile.TemporaryDirectory() as folder:
            event = Path(folder) / "evento.json"
            script = str(ROOT / ".github" / "scripts" / "prova_real.py")
            for text, code in ((body("## Prova real\n\n- `$(rm -rf x)` rodou: ok\n\n"), 0), (body(""), 1)):
                event.write_text(json.dumps(dict(pull_request=dict(body=text))), encoding="utf-8")
                result = subprocess.run([sys.executable, script], capture_output=True, text=True,
                                        env=dict(os.environ, GITHUB_EVENT_PATH=str(event)))
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
            self.assertIn("::error title=Prova real::", result.stdout)

    def test_workflow_checks_only_pull_requests_that_touch_the_scripts(self):
        workflow = (ROOT / ".github/workflows/testes.yml").read_text(encoding="utf-8")
        self.assertIn("types: [opened, synchronize, reopened, edited]", workflow)
        self.assertIn("skills/yabook/scripts/*|plugins/*.py) scripts=true", workflow)
        self.assertIn("github.event_name == 'pull_request' && env.SCRIPTS == 'true'", workflow)
        self.assertNotIn("github.event.pull_request.body", workflow)  # corpo só pelo arquivo do evento


if __name__ == "__main__":
    unittest.main()
