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

    def test_previous_tag_ignores_extension_and_newer_versions(self):
        tags = "v0.9.0\nv0.10.0\nv0.36.5\nv0.38.0\nv1\n"
        with patch.object(publicar_plugin, "run", return_value=subprocess.CompletedProcess([], 0, tags, "")):
            self.assertEqual(publicar_plugin.previous_tag("0.37.0"), "v0.36.5")
            self.assertIsNone(publicar_plugin.previous_tag("0.9.0"))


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
