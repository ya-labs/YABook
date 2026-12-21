"""Conferências rápidas no PR, suíte depois do merge e testes da parte alterada no PC (#916)."""
import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import publicar_plugin
import testes_da_mudanca as mudanca

T = "skills/yabook/tests/"
S = "skills/yabook/scripts/"


def workflow(name):
    return (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")


def job(text, name):
    """Bloco de um job, sem comentários."""
    block = re.search(r"^  %s:\n((?:    .*\n|\s*\n|  #.*\n)*)" % name, text, re.M).group(1)
    return re.sub(r"\s*#.*", "", block)


class WorkflowTest(unittest.TestCase):
    def test_pull_request_keeps_the_required_names_and_leaves_the_suite_out(self):
        text = workflow("testes.yml")
        for name in ("name: ubuntu-latest · Python 3.x\n", "name: Validação do plugin\n"):
            self.assertIn(name, text)
        self.assertNotIn("unittest", text)
        self.assertNotIn("vscode:test", text)
        for script in ("prova_real.py", "versao_do_pacote.py", "check_context_budget.py"):
            self.assertIn(script, job(text, "rapidas"))

    def test_publication_waits_for_the_suite_of_the_same_run(self):
        text = workflow("release-plugin.yml")
        self.assertIn("uses: ./.github/workflows/suite.yml", job(text, "suite"))
        self.assertNotIn("if:", job(text, "suite"))
        publish = job(text, "publicar")
        self.assertIn("needs: suite\n", publish)
        self.assertIn("if: github.ref == 'refs/heads/main'\n", publish)
        self.assertNotRegex(publish, r"always\(|failure\(|cancelled\(")  # qualquer uma publicaria com a suíte vermelha

    def test_suite_runs_daily_after_the_merge_and_fails_for_real(self):
        text = workflow("suite.yml")
        for item in ("workflow_call:", 'cron: "0 9 * * *"', "unittest discover -s .", "npm run vscode:test"):
            self.assertIn(item, text)
        self.assertNotIn("continue-on-error", text)
        self.assertNotRegex(text, r"(?m)^\s*concurrency:")  # um merge não cancela a suíte do anterior

    @unittest.skipUnless(shutil.which("bash"), "precisa de bash")
    def test_warning_mentions_the_person_in_the_merged_pull_request(self):
        block = workflow("release-plugin.yml").split("name: Avisar no PR integrado")[1].split("run: |\n")[1]
        script = "\n".join(line[10:] for line in block.splitlines())
        fake = 'gh() { case "$2" in */pulls) echo "$PR";; *) printf "%s|%s\\n" "$2" "$4";; esac; }\n'
        env = dict(os.environ, GITHUB_REPOSITORY="o/r", GITHUB_SHA="abcdef1234", PESSOA="fulano", EXECUCAO="http://x/1")
        for pr, suite, target, text in (("7", "failure", "issues/7/comments", "O plugin não foi publicado"),
                                        ("7", "success", "issues/7/comments", "a publicação do plugin falhou"),
                                        ("", "failure", "commits/abcdef1234/comments", "O plugin não foi publicado")):
            with self.subTest(pr=pr, suite=suite):
                result = subprocess.run(["bash", "-e", "-s"], input=(fake + script).encode(), capture_output=True,
                                        env=dict(env, PR=pr, SUITE=suite))
                out = result.stdout.decode("utf-8")
                self.assertEqual(result.returncode, 0, result.stderr)
                for item in ("repos/o/r/" + target, "body=@fulano ", text, "abcdef1.", "http://x/1"):
                    self.assertIn(item, out)


class PublishOrderTest(unittest.TestCase):
    def test_older_version_does_not_replace_a_newer_release(self):
        tags = "vscode-v9.0.0\nv0.10.0\nv0.9.0\n"
        with patch.object(publicar_plugin, "run", return_value=subprocess.CompletedProcess([], 0, tags, "")):
            self.assertEqual(publicar_plugin.newer_release("0.9.1"), "v0.10.0")
            self.assertIsNone(publicar_plugin.newer_release("0.10.1"))

        def run(*command, **options):
            self.assertNotEqual(command[:3], ("gh", "release", "create"))
            return subprocess.CompletedProcess(command, int(command[2] == "view"), "v99.0.0\n", "")
        with patch.object(publicar_plugin, "run", run), patch.object(publicar_plugin, "push_branch") as push, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(publicar_plugin.main([]), 0)
        push.assert_not_called()
        self.assertIn("v99.0.0 é mais nova", output.getvalue())


class ChangedTestsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.write({S + "pacote/base.py": "", S + "pacote/meio.py": "from . import base\n",
                    S + "solto.py": "", S + "yabook_hub.py": "",
                    T + "test_0_isolamento.py": "", T + "test_meio.py": "from pacote import meio\n",
                    T + "test_hub_a.py": "import yabook_hub\n", T + "test_texto.py": "'guia.md'\n",
                    **{T + "test_x%d.py" % n: "import yabook_hub\n" for n in range(mudanca.HUB)}})

    def write(self, files):
        for name, text in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(text, encoding="utf-8")

    def plan(self, *files):
        return mudanca.plan(files, mudanca.Selector(self.root))

    def test_direct_indirect_and_busy_modules(self):
        self.assertEqual(self.plan(S + "pacote/meio.py")[0], [T + "test_meio.py"])
        self.assertEqual(self.plan(S + "pacote/base.py")[0], [T + "test_meio.py"])
        tests, _, _, _, later = self.plan(S + "yabook_hub.py")
        self.assertEqual((tests, later), ([T + "test_hub_a.py"], {S + "yabook_hub.py": mudanca.HUB}))

    def test_documents_extension_and_the_test_itself(self):
        tests, extras, unknown, docs, _ = self.plan(
            "skills/yabook/references/guia.md", "apps/vscode/extension.js", T + "test_x1.py", "manual/a.md")
        self.assertEqual(tests, [T + "test_texto.py", T + "test_x1.py"])
        self.assertEqual(set(extras), {mudanca.EXTENSION, mudanca.BUDGET})
        self.assertEqual((unknown, docs), ([], ["manual/a.md"]))

    def test_unknown_file_is_reported_and_changes_the_exit_code(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = mudanca.main([S + "solto.py"], self.root)
        self.assertEqual(code, mudanca.UNKNOWN)
        self.assertIn("sem teste conhecido para: " + S + "solto.py", output.getvalue())

    def test_failure_wins_and_the_guard_runs_first(self):
        self.write({T + "test_meio.py": "import unittest\nclass A(unittest.TestCase):\n    def test(self): self.fail('quebrou')\n"})
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(mudanca.main([T + "test_meio.py", S + "solto.py"], self.root), 1)
        self.assertIn("quebrou", output.getvalue())
        (command, _), = mudanca.commands([T + "test_meio.py"], [])
        self.assertEqual(command[-2:], [mudanca.GUARD, "test_meio"])

    def test_changed_files_include_commits_worktree_new_and_removed(self):
        git = lambda *args: subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        git("config", "user.name", "Teste")
        git("config", "user.email", "teste@yabook.invalid")
        git("add", "-A"); git("commit", "-qm", "base"); git("checkout", "-qb", "pr")
        self.write({"a.txt": "a"}); git("add", "-A"); git("commit", "-qm", "a")
        self.write({"ação nova.txt": "b"}); (self.root / S / "solto.py").unlink()
        self.assertEqual(mudanca.changed_files("main", self.root), ["a.txt", "ação nova.txt", S + "solto.py"])


if __name__ == "__main__":
    unittest.main()
