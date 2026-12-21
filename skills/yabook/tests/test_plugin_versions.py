import json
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


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8").stdout


class PluginVersionsTest(unittest.TestCase):
    def test_manifests_share_the_same_version(self):
        self.assertRegex(publicar_plugin.version(), r"^\d+\.\d+\.\d+$")

    def test_divergent_manifests_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, value in ((".claude-plugin", "1.0.0"), (".codex-plugin", "1.0.1")):
                (Path(folder) / name).mkdir()
                (Path(folder) / name / "plugin.json").write_text(json.dumps({"version": value}), encoding="utf-8")
            with self.assertRaises(SystemExit):
                publicar_plugin.version(Path(folder))

    def test_main_keeps_the_fixed_version(self):
        self.assertEqual(publicar_plugin.version(), publicar_plugin.MAIN_VERSION)

    def test_last_release_ignores_extension_and_compares_numbers(self):
        tags = "vscode-v9.0.0\nv0.9.0\nv0.10.0\nv1\n"
        with patch.object(publicar_plugin, "run", return_value=subprocess.CompletedProcess([], 0, tags, "")):
            self.assertEqual(publicar_plugin.last_release(), "v0.10.0")

    def test_assembly_writes_the_published_version_in_every_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            publicar_plugin.assemble(Path(folder), ROOT, "1.2.3")
            for manifest in ("plugins/yabook/.claude-plugin/plugin.json", "plugins/yabook/.codex-plugin/plugin.json",
                             "plugins/yabook-memoria/.claude-plugin/plugin.json"):
                data = json.loads((Path(folder) / manifest).read_text(encoding="utf-8"))
                self.assertEqual((list(data)[:2], data["version"]), (["name", "version"], "1.2.3"), manifest)


class PublishPlanTest(unittest.TestCase):
    """Simula merges na main e a publicação de cada um, sem GitHub (#959)."""
    PACKAGE, DOCS = "skills/yabook/scripts/a.py", "manual/guia.md"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.name", "Teste")
        git(self.root, "config", "user.email", "teste@yabook.invalid")
        self.write({self.PACKAGE: "0", self.DOCS: "0", ".claude-plugin/plugin.json": "0.0.0"})
        git(self.root, "commit", "-q", "-m", "base")
        self.released, self.features = [], set()
        self.publish("0.61.2")

    def write(self, files):
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"version": text}) if name.endswith(".json") else text, encoding="utf-8")
        git(self.root, "add", "--all")

    def pull_request(self, name, files, base="main"):
        git(self.root, "checkout", "-q", "-b", name, base)
        self.write(files)
        git(self.root, "commit", "-q", "-m", name)
        git(self.root, "checkout", "-q", "main")

    def merge(self, name):
        git(self.root, "merge", "-q", "--no-ff", "-m", "Merge " + name, name)
        return git(self.root, "rev-parse", "HEAD").strip()

    def plan(self, at=None):
        if at:
            git(self.root, "checkout", "-q", at)
        last = max(self.released, key=publicar_plugin.number, default=None)
        with patch.object(publicar_plugin, "last_release", return_value=last):
            result = publicar_plugin.plan(self.root, labels=lambda sha, repo: {"feature"} if sha in self.features else set())
        git(self.root, "checkout", "-q", "main")
        return result

    def publish(self, value, at="HEAD"):
        git(self.root, "tag", "v" + value, at)
        self.released.append("v" + value)

    def test_two_pull_requests_from_the_same_base_enter_in_turn_with_new_numbers(self):
        self.pull_request("pr1", {self.PACKAGE: "1"})
        self.pull_request("pr2", {"skills/yabook/scripts/b.py": "2"})
        first = self.merge("pr1")
        second = self.merge("pr2")  # sem conflito: nenhum dos dois toca a versão
        plan = self.plan(first)
        self.assertEqual((plan["acao"], plan["versao"]), ("publicar", "0.61.3"))
        self.publish("0.61.3", first)
        self.assertEqual(self.plan(second)["versao"], "0.61.4")

    def test_feature_raises_the_minor_counting_every_pull_request_since_the_last_version(self):
        self.pull_request("pr1", {self.PACKAGE: "1"})
        self.pull_request("pr2", {"skills/yabook/scripts/b.py": "2"})
        self.features.add(self.merge("pr1"))
        self.merge("pr2")  # só a execução mais recente chegou a rodar
        plan = self.plan()
        self.assertEqual((plan["versao"], len(plan["commits"]), len(plan["feature"])), ("0.62.0", 2, 1))

    def test_merge_without_package_change_publishes_nothing(self):
        self.pull_request("docs", {self.DOCS: "1", "skills/yabook/tests/test_a.py": "x"})
        self.merge("docs")
        self.assertEqual(self.plan()["acao"], "sem_mudanca")

    def test_running_again_on_the_same_commit_creates_no_other_version(self):
        self.pull_request("pr1", {self.PACKAGE: "1"})
        self.merge("pr1")
        self.publish(self.plan()["versao"])
        self.assertEqual(self.plan(), dict(acao="publicada", versao="0.61.3",
                                           motivo="Este commit já foi publicado como v0.61.3."))

    def test_failed_suite_consumes_no_number_and_older_run_does_not_replace_newer(self):
        self.pull_request("pr1", {self.PACKAGE: "1"})
        self.pull_request("pr2", {"skills/yabook/scripts/b.py": "2"})
        first = self.merge("pr1")  # suíte vermelha: o job de publicação não roda
        second = self.merge("pr2")
        self.assertEqual(self.plan(second)["versao"], "0.61.3")
        self.publish("0.61.3", second)
        self.assertEqual(self.plan(first)["acao"], "mais_nova")

    def test_main_publishes_the_planned_version_and_only_then_creates_the_release(self):
        calls = []
        plan = dict(acao="publicar", versao="0.61.3", anterior="v0.61.2", motivo="m")

        def run(*command, **options):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, "x\n", "")
        with patch.object(publicar_plugin, "plan", return_value=plan), \
                patch.object(publicar_plugin, "push_branch", return_value=True) as push, \
                patch.object(publicar_plugin, "run", run), patch("sys.stdout"):
            self.assertEqual(publicar_plugin.main([]), 0)
        self.assertEqual(push.call_args.args[0], "0.61.3")
        create = [c for c in calls if c[:3] == ("gh", "release", "create")]
        self.assertEqual(create[0][3], "v0.61.3")
        self.assertIn("v0.61.2", create[0])

    def test_main_without_a_new_version_does_not_touch_the_branch(self):
        for action in ("publicada", "mais_nova", "sem_mudanca"):
            with self.subTest(action), \
                    patch.object(publicar_plugin, "plan", return_value=dict(acao=action, motivo="m")), \
                    patch.object(publicar_plugin, "push_branch") as push, patch("sys.stdout"):
                self.assertEqual(publicar_plugin.main([]), 0)
                push.assert_not_called()


class PublishBranchTest(unittest.TestCase):
    def test_branch_is_created_updated_and_left_alone_without_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            source, remote = Path(folder) / "fonte", Path(folder) / "remoto.git"
            git(folder, "init", "-q", "--bare", str(remote))
            from yabook_plugin import build
            build(source, ROOT)
            shutil.copytree(ROOT / publicar_plugin.MEMORY, source / publicar_plugin.MEMORY)
            git(source, "init", "-q")
            git(source, "config", "user.name", "Teste")
            git(source, "config", "user.email", "teste@yabook.invalid")
            self.assertTrue(publicar_plugin.push_branch("1.0.0", str(remote), source))
            self.assertFalse(publicar_plugin.push_branch("1.0.0", str(remote), source))

            files = git(remote, "ls-tree", "-r", "--name-only", "plugins").splitlines()
            self.assertIn("plugins/yabook/hooks/hooks.json", files)
            self.assertFalse([name for name in files if "/tests/" in name or name.endswith(".pyc")])
            market = json.loads(git(remote, "show", "plugins:.claude-plugin/marketplace.json"))
            self.assertEqual([p["source"] for p in market["plugins"]], ["./plugins/yabook", "./plugins/yabook-memoria"])
            self.assertIn("plugins/yabook-memoria/skills/memoria/scripts/memory_runtime/core.py", files)

            # Arquivo retirado da fonte sai do branch, e o histórico fica.
            (source / "output-styles").joinpath("novo.md").write_text("x\n", encoding="utf-8")
            publicar_plugin.push_branch("1.0.1", str(remote), source)
            (source / "output-styles/novo.md").unlink()
            publicar_plugin.push_branch("1.0.2", str(remote), source)
            self.assertNotIn("novo.md", git(remote, "ls-tree", "-r", "--name-only", "plugins"))
            self.assertEqual(len(git(remote, "log", "--oneline", "plugins").splitlines()), 3)


if __name__ == "__main__":
    unittest.main()
