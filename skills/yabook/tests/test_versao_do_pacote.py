import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import publicar_plugin
import versao_do_pacote

CLAUDE, CODEX = ".claude-plugin/plugin.json", ".codex-plugin/plugin.json"
EXTENSION = "apps/vscode/package.json"
SCRIPT = "skills/yabook/scripts/yabook_hook.py"


class PackageVersionTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Teste")
        self.git("config", "user.email", "teste@yabook.invalid")
        self.commit({CLAUDE: "0.0.0", CODEX: "0.0.0", EXTENSION: "0.2.0", SCRIPT: "a", "apps/vscode/extension.js": "a"})
        self.git("checkout", "-q", "-b", "pr")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout

    def commit(self, files):
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"version": text}) if name.endswith(".json") else text, encoding="utf-8")
        self.git("add", "--all")
        self.git("commit", "-q", "-m", "teste")

    def check(self, files, base="main"):
        self.commit(files)
        return versao_do_pacote.check(base, "HEAD", self.root)

    def test_extension_without_new_version_fails_and_passes_after_the_bump(self):
        problems = self.check({"apps/vscode/extension.js": "b"})
        self.assertEqual(len(problems), 1)
        self.assertIn("extensão do VS Code", problems[0])
        self.assertIn("0.2.0", problems[0])
        self.assertEqual(self.check({EXTENSION: "0.2.1"}), [])

    def test_plugin_change_passes_without_writing_the_version(self):
        # A versão do plugin sai na publicação, depois do merge (#959).
        self.assertEqual(self.check({SCRIPT: "b"}), [])

    def test_plugin_version_written_in_the_pr_fails(self):
        problems = self.check({SCRIPT: "b", CLAUDE: "0.10.0"})
        self.assertEqual(len(problems), 1)
        self.assertIn(CLAUDE + " (0.10.0)", problems[0])
        self.assertNotIn(CODEX, problems[0])
        self.assertIn("0.0.0", problems[0])

    def test_skill_text_and_memory_plugin_count_as_package(self):
        for name in ("skills/yabook/references/task.md", "plugins/yabook-memoria/hooks/hooks.txt"):
            self.assertTrue(publicar_plugin.packaged(name), name)
        for name in ("skills/yabook/tests/test_x.py", "manual/guia.md", ".github/scripts/x.py"):
            self.assertFalse(publicar_plugin.packaged(name), name)

    def test_docs_tests_and_workflows_do_not_count(self):
        self.assertEqual(self.check({
            "manual/guia.md": "x", "README.md": "x", "apps/vscode/README.md": "x", "apps/vscode/test/a.test.js": "x",
            "apps/vscode/scripts/release.py": "x", "skills/yabook/tests/test_x.py": "x", ".github/workflows/x.yml": "x",
        }), [])

    def test_removed_or_moved_file_counts(self):
        self.git("mv", "apps/vscode/extension.js", "apps/vscode/fora.js")
        self.assertEqual(len(self.check({})), 1)

    def test_version_already_used_by_main_fails_in_the_merge(self):
        # Outro PR entrou na main com a mesma versão: o merge não tem conflito, mas a versão deixa de ser nova.
        self.commit({"apps/vscode/extension.js": "b", EXTENSION: "0.2.1"})
        self.git("checkout", "-q", "main")
        self.commit({EXTENSION: "0.2.1"})
        self.git("merge", "-q", "--no-ff", "-m", "merge do PR", "pr")
        self.assertEqual(len(versao_do_pacote.check("HEAD^1", "HEAD", self.root)), 1)

    def test_workflow_compares_the_merge_with_main(self):
        workflow = (ROOT / ".github/workflows/testes.yml").read_text(encoding="utf-8")
        step = workflow.split("name: Versão do pacote")[0].rsplit("- if:", 1)[1]
        self.assertIn("env.CODIGO == 'true'", step)
        self.assertIn("run: python3 .github/scripts/versao_do_pacote.py", workflow)
        self.assertIn("fetch-depth: 2", workflow)


if __name__ == "__main__":
    unittest.main()
