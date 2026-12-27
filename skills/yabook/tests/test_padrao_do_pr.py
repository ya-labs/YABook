import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import padrao_do_pr

ISSUES = ("976", "1038")


def pull(title="Barrar PR fora do padrão", branch="1038-barrar-pr", body="", head="o/r"):
    return dict(title=title, body=body, head=dict(ref=branch, repo=dict(full_name=head)),
                base=dict(ref="dev", repo=dict(full_name="o/r")))


def errors(**fields):
    return [title for title, _ in padrao_do_pr.check(pull(**fields), ISSUES.__contains__)]


class PadraoDoPrTest(unittest.TestCase):
    def test_title_with_a_type_fails(self):
        for title in ("feat: entregar o Modo Direto", "ci: publicar pela dev", "fix(tasks): x", "FEAT!: x", " Docs : x"):
            with self.subTest(title):
                self.assertEqual(errors(title=title), ["Título do PR"])
        for title in ("Corrigir o fix: do título", "Testar feat", "Tasks: mostrar o quadro", "Fixar: x"):
            with self.subTest(title):
                self.assertEqual(errors(title=title), [])

    def test_branch_needs_the_number_of_an_existing_issue(self):
        for branch in ("1038-barrar-pr", "976-x2"):
            self.assertEqual(errors(branch=branch), [])
        for branch in ("ttq-juntar-recados", "card992-registro-sozinho", "docs/nomes-de-exemplo", "923-numero-de-card",
                       "1038", "1038-", "1038-Barrar", "1038-ação", "01038-x", "1038-a--b", "1038-x\n"):
            with self.subTest(branch):
                self.assertEqual(errors(branch=branch), ["Branch do PR"])
        self.assertEqual(errors(title="fix: x", branch="x"), ["Título do PR", "Branch do PR"])

    def test_pull_requests_between_dev_and_main_need_no_issue(self):
        for branch in ("dev", "main"):
            self.assertEqual(errors(branch=branch), [])
            self.assertEqual(errors(branch=branch, head="outra/r"), ["Branch do PR"])
            self.assertEqual(errors(branch=branch, title="feat: x"), ["Título do PR"])

    def test_bypass_is_declared_in_a_line_of_the_body(self):
        line = padrao_do_pr.BYPASS
        for body in (line, "Texto.\r\n\r\n- %s\r\n" % line):
            self.assertEqual(errors(branch="ajuste", body=body), [])
            self.assertEqual(errors(branch="ajuste", body=body, title="fix: x"), ["Título do PR"])
        for body in (None, "Não é um " + line, "<!--\n%s\n-->" % line, "```\n%s\n```" % line):
            with self.subTest(body):
                self.assertEqual(errors(branch="ajuste", body=body), ["Branch do PR"])

    def test_only_a_missing_issue_counts_as_missing(self):
        def answer(code, out="", err=""):
            return patch.object(padrao_do_pr.subprocess, "run", return_value=subprocess.CompletedProcess([], code, out, err))
        with answer(0, '{"number": 1}'):
            self.assertTrue(padrao_do_pr.issue_exists("o/r", "1"))
        with answer(0, '{"number": 1, "pull_request": {}}'):
            self.assertFalse(padrao_do_pr.issue_exists("o/r", "1"))
        with answer(1, err="gh: Not Found (HTTP 404)"):
            self.assertFalse(padrao_do_pr.issue_exists("o/r", "1"))
        with answer(1, err="gh: Server Error (HTTP 502)"), self.assertRaises(OSError):
            padrao_do_pr.issue_exists("o/r", "1")

    def test_cli_reads_the_event_file_and_explains_the_error(self):
        script = str(ROOT / ".github" / "scripts" / "padrao_do_pr.py")
        with tempfile.TemporaryDirectory() as folder:
            event = Path(folder) / "evento.json"
            for fields, code in ((dict(branch="dev"), 0), (dict(title="fix: $(x)", branch="dev"), 1)):
                event.write_text(json.dumps(dict(pull_request=pull(**fields))), encoding="utf-8")
                result = subprocess.run([sys.executable, script], capture_output=True, encoding="utf-8",
                                        env=dict(os.environ, GITHUB_EVENT_PATH=str(event), PYTHONIOENCODING="utf-8"))
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
            self.assertIn("::error title=Título do PR::", result.stdout)

    def test_workflow_checks_every_pull_request_in_the_required_job(self):
        text = (ROOT / ".github/workflows/testes.yml").read_text(encoding="utf-8")
        self.assertIn("types: [opened, synchronize, reopened, edited]", text)
        self.assertIn("issues: read", text)
        step = text.split("- name: Título e branch do PR\n")[1].split("\n\n")[0]
        self.assertIn("if: ${{ !cancelled() && steps.codigo.outcome == 'success' }}\n", step)  # sem depender dos arquivos
        self.assertIn("run: python3 .github/scripts/padrao_do_pr.py", step)
        checkout = text.split("uses: actions/checkout")[0].rsplit("\n\n", 1)[1]
        self.assertNotIn("if:", checkout)
        for field in ("title", "body", "head.ref"):  # texto do PR só pelo arquivo do evento
            self.assertNotIn("github.event.pull_request." + field, text)
        self.assertNotIn("github.head_ref", text)


if __name__ == "__main__":
    unittest.main()
