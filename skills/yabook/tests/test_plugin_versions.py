import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def version(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))["version"]


class PluginVersionsTest(unittest.TestCase):
    def test_manifests_and_release_please_share_the_same_version(self):
        claude, codex = version(".claude-plugin/plugin.json"), version(".codex-plugin/plugin.json")
        self.assertEqual(claude, codex)

    def test_release_please_updates_both_manifests(self):
        config = json.loads((ROOT / "release-please-config.json").read_text(encoding="utf-8"))
        package = config["packages"]["."]
        paths = {item["path"] for item in package["extra-files"]}
        self.assertEqual(paths, {".claude-plugin/plugin.json", ".codex-plugin/plugin.json"})
        self.assertIn("apps/vscode", package["exclude-paths"])
        self.assertIn(".", json.loads((ROOT / ".release-please-manifest.json").read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
