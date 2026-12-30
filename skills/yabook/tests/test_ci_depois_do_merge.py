"""Conferências rápidas no PR, suíte depois do merge e testes da parte alterada no PC (#916)."""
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
        self.assertIn("if: github.ref == 'refs/heads/dev'\n", publish)
        self.assertNotRegex(publish, r"always\(|failure\(|cancelled\(")  # qualquer uma publicaria com a suíte vermelha

    def test_pull_request_to_dev_runs_the_whole_suite_under_the_required_names(self):
        text = workflow("suite-do-pr.yml")
        self.assertIn("branches: [dev]\n", text)
        block = job(text, "suite")
        self.assertIn("name: Suíte do PR\n", block)
        self.assertIn("uses: ./.github/workflows/suite.yml", block)
        self.assertNotRegex(text, r"(?m)^\s*(?:if|paths(?:-ignore)?|continue-on-error):")  # pulado contaria como aprovado
        suite = job(workflow("suite.yml"), "suite")
        self.assertIn("name: Suíte · Python ${{ matrix.python }}\n", suite)
        self.assertIn('"3.10", "3.x"]', suite)

    def test_pull_request_to_dev_also_runs_the_tests_of_the_change(self):
        text = workflow("testes-do-pr.yml")
        self.assertIn("branches: [dev]\n", text)
        self.assertNotRegex(text, r"(?m)^\s*(?:- )?(?:if|paths(?:-ignore)?|continue-on-error):")  # pulado contaria como aprovado
        self.assertIn("permissions:\n  contents: read\n\n", text)
        block = job(text, "mudou")
        for item in ("name: Testes do que mudou\n", "timeout-minutes:", "fetch-depth: 0\n", 'python-version: "3.10"\n',
                     "shell: bash\n", "testar.py --ci --base HEAD^1 |"):
            self.assertIn(item, block)
        self.assertIn("cancel-in-progress: true", text)

    def test_pull_request_bills_a_single_job(self):
        # O GitHub cobra cada job arredondado ao minuto; o filtro e a validação do plugin ficam no job exigido (#992).
        text = workflow("testes.yml")
        self.assertEqual(re.findall(r"(?m)^  (\w+):\n", text.split("\njobs:\n")[1]), ["rapidas"])
        required = job(text, "rapidas")
        self.assertIn("claude plugin validate . --strict", required)
        self.assertNotIn("continue-on-error", required)
        self.assertIn("statuses: write", text)

    @unittest.skipUnless(shutil.which("bash"), "precisa de bash")
    def test_plugin_status_reports_the_validation_on_the_pull_request_commit(self):
        # Status, e não check run: um segundo run no mesmo commit não deixa o PR barrado (#992).
        block = workflow("testes.yml").split("- name: Validação do plugin")[1].split("run: |\n")[1]
        script = "\n".join(line[10:] for line in block.splitlines())
        fake = 'gh() { printf "%s\\n" "$@" > "$SAIDA"; }\n'
        for codigo, resultado, code, conclusion in (("true", "success", 0, "success"),
                                                    ("true", "failure", 1, "failure"),
                                                    ("true", "skipped", 1, "failure"),
                                                    ("false", "", 0, "success")):
            with self.subTest(codigo=codigo, resultado=resultado), tempfile.TemporaryDirectory() as folder:
                out, summary = Path(folder, "gh.txt"), Path(folder, "resumo.md")
                env = dict(os.environ, GITHUB_REPOSITORY="o/r", SHA="abc123", CODIGO=codigo, RESULTADO=resultado,
                           EXECUCAO="http://x/1", SAIDA=str(out), GITHUB_STEP_SUMMARY=str(summary))
                result = subprocess.run(["bash", "-e", "-s"], input=(fake + script).encode(), capture_output=True,
                                        env=env)
                self.assertEqual(result.returncode, code, result.stderr)
                sent = out.read_text(encoding="utf-8").splitlines()
                for item in ("repos/o/r/statuses/abc123", "context=Validação do plugin", "state=" + conclusion):
                    self.assertIn(item, sent)

    def test_publication_reads_the_feature_label(self):
        publish = job(workflow("release-plugin.yml"), "publicar")
        for item in ("pull-requests: read", "issues: read", "fetch-depth: 0"):
            self.assertIn(item, publish)

    def test_suite_runs_daily_after_the_merge_and_fails_for_real(self):
        text = workflow("suite.yml")
        for item in ("workflow_call:", 'cron: "0 9 * * *"', "unittest discover -s .", "npm run vscode:test"):
            self.assertIn(item, text)
        self.assertNotIn("continue-on-error", text)
        self.assertNotRegex(text, r"(?m)^\s*concurrency:")  # um merge não cancela a suíte do anterior

    def test_schedule_runs_one_python_and_skips_an_unchanged_dev(self):
        text = workflow("suite.yml")
        suite = job(text, "suite")
        self.assertIn("""github.event_name == 'schedule' && '["3.10"]' || '["3.10", "3.x"]'""", suite)
        self.assertIn("event=schedule&status=success", suite)
        self.assertIn("actions: read", job(workflow("release-plugin.yml"), "suite"))  # a chamada não recebe mais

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

    def test_screens_are_chosen_when_their_tests_change(self):
        changed = T + "telas/test_telas.py"
        self.write({changed: "import unittest\n"})
        tests, extras, unknown, _, _ = self.plan(changed)
        self.assertEqual((tests, extras, unknown), ([], [mudanca.SCREENS], []))

    def test_the_fixed_group_exists(self):
        for name in mudanca.FIXED:
            self.assertTrue((ROOT / name).exists(), name)

    def test_history_changes_the_order_and_never_the_choice(self):
        tests = [T + "test_%s.py" % name for name in "abcde"]
        solto, outro = S + "solto.py", S + "yabook_hub.py"
        order = lambda *files: mudanca.likely_first(tests, files, self.root)
        self.assertEqual(order(solto, tests[4]), [tests[4], *tests[:4]])  # sem Git, só o alterado passa à frente
        git = lambda *args: subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        git("config", "user.name", "Teste")
        git("config", "user.email", "teste@yabook.invalid")

        def deliver(*names):
            self.count = getattr(self, "count", 0) + 1
            self.write({name: "# %d" % self.count for name in names})
            git("add", *names)
            git("commit", "-qm", "x")

        wide = [S + "x%d.py" % number for number in range(mudanca.WIDE)]
        deliver(outro, tests[0]), deliver(solto, tests[2]), deliver(solto, tests[2], tests[3])
        for _ in range(4):
            deliver(solto, tests[1], *wide)  # entrega enorme não conta
        self.assertEqual(order(solto), [tests[2], tests[3], tests[0], tests[1], tests[4]])
        self.assertEqual(order(solto, tests[4])[0], tests[4])
        git("checkout", "-qb", "ramo"), deliver(outro, tests[4]), deliver(outro, tests[4])
        git("checkout", "-q", "main"), git("merge", "-q", "--no-ff", "-m", "junta", "ramo")
        self.assertEqual(set(order(outro)[:2]), {tests[0], tests[4]})  # o merge commit conta como uma entrega
        self.assertEqual(sorted(order(solto, outro)), tests)
        accent = S + "ação.py"
        deliver(accent, tests[3])
        self.assertEqual(order(accent)[0], tests[3])

    def test_a_strange_name_in_the_history_does_not_stop_the_tests(self):
        strange, real = b"\x01\n\nsolto\xe7.py\n", subprocess.run

        def run(command, **options):
            """O Git de verdade não grava esse nome no Windows; aqui, um programa o imprime."""
            return real([sys.executable, "-c", "import sys; sys.stdout.buffer.write(%r)" % strange], **options)

        with patch.object(mudanca.subprocess, "run", side_effect=run):
            self.assertEqual(mudanca.likely_first(["b", "a"], ["x"], self.root), ["a", "b"])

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
