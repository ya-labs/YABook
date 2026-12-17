import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from host_kilo import MARKER, PLUGIN_FILE, kilo_plugin_dir, sync_kilo
from memory_runtime.core import read_json
from plugin_sync import sync_plugin
from yabook_plugin import build


class KiloAdapterTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.source = build(self.home / "source")
        self.plugin_dir = kilo_plugin_dir(self.home)

    def test_build_includes_kilo_template(self):
        self.assertTrue((self.source / "kilo/plugin.js").is_file())

    def test_dry_run_does_not_modify_host(self):
        result = sync_kilo(self.source, self.plugin_dir, self.home)
        self.assertEqual(result["status"], "not_installed")
        self.assertFalse(self.plugin_dir.exists())

    def test_apply_installs_managed_plugin_and_marker(self):
        result = sync_kilo(self.source, self.plugin_dir, self.home, apply=True)
        self.assertEqual(result["status"], "updated")
        self.assertTrue((self.plugin_dir / PLUGIN_FILE).is_file())
        marker = read_json(self.plugin_dir / MARKER)
        self.assertEqual(marker["manager"], "yabook-kilo-v1")
        self.assertEqual(marker["package"], str(self.source))
        self.assertEqual(marker["hook"], str(self.source / "skills/yabook/scripts/yabook_hook.py"))
        generated = (self.plugin_dir / PLUGIN_FILE).read_text(encoding="utf-8")
        self.assertNotIn("{{YABOOK_", generated)
        self.assertIn(str(self.source / "skills/yabook/scripts/yabook_hook.py").replace("\\", "\\\\"), generated)
        self.assertTrue(result["restart_required"])

    def test_noop_is_synchronized_without_new_backup(self):
        sync_kilo(self.source, self.plugin_dir, self.home, apply=True)
        before = sorted(path.name for path in self.plugin_dir.parent.glob(".yabook-sync-*"))
        result = sync_kilo(self.source, self.plugin_dir, self.home, apply=True)
        self.assertEqual(result["status"], "synchronized")
        self.assertEqual(sorted(path.name for path in self.plugin_dir.parent.glob(".yabook-sync-*")), before)

    def test_update_regenerates_plugin_and_keeps_previous(self):
        sync_kilo(self.source, self.plugin_dir, self.home, apply=True)
        old = (self.plugin_dir / PLUGIN_FILE).read_text(encoding="utf-8")
        template = self.source / "kilo/plugin.js"
        template.write_text(template.read_text(encoding="utf-8").replace('agent: "kilo"', 'agent: "kilo2"'), encoding="utf-8")
        result = sync_kilo(self.source, self.plugin_dir, self.home, apply=True)
        self.assertEqual(result["status"], "updated")
        self.assertIn("kilo2", (self.plugin_dir / PLUGIN_FILE).read_text(encoding="utf-8"))
        self.assertNotIn("kilo2", old)
        self.assertTrue(Path(result["previous"], PLUGIN_FILE).is_file())

    def test_update_from_different_source_updates_plugin_and_marker(self):
        sync_kilo(self.source, self.plugin_dir, self.home, apply=True)
        other = build(self.home / "other")
        other.joinpath("kilo/plugin.js").write_text(
            other.joinpath("kilo/plugin.js").read_text(encoding="utf-8").replace('agent: "kilo"', 'agent: "kilo-other"'),
            encoding="utf-8",
        )
        result = sync_kilo(other, self.plugin_dir, self.home, apply=True)
        self.assertEqual(result["status"], "updated")
        self.assertEqual(read_json(self.plugin_dir / MARKER)["package"], str(other))
        self.assertIn("kilo-other", (self.plugin_dir / PLUGIN_FILE).read_text(encoding="utf-8"))

    def test_foreign_plugin_is_not_replaced(self):
        self.plugin_dir.mkdir(parents=True)
        (self.plugin_dir / PLUGIN_FILE).write_text("// pessoal\n", encoding="utf-8")
        self.assertEqual(sync_kilo(self.source, self.plugin_dir, self.home)["status"], "foreign")
        with self.assertRaisesRegex(ValueError, "independente"):
            sync_kilo(self.source, self.plugin_dir, self.home, apply=True)
        self.assertEqual((self.plugin_dir / PLUGIN_FILE).read_text(encoding="utf-8"), "// pessoal\n")

    def test_rollback_when_marker_replace_fails(self):
        sync_kilo(self.source, self.plugin_dir, self.home, apply=True)
        old_plugin = (self.plugin_dir / PLUGIN_FILE).read_text(encoding="utf-8")
        old_marker = (self.plugin_dir / MARKER).read_text(encoding="utf-8")
        template = self.source / "kilo/plugin.js"
        template.write_text(template.read_text(encoding="utf-8").replace('agent: "kilo"', 'agent: "kilo-rollback"'), encoding="utf-8")
        calls = {"n": 0}
        original = os.replace

        def failing_replace(source, destination):
            calls["n"] += 1
            if calls["n"] == 3 and Path(destination).name == MARKER:
                raise OSError("falha simulada")
            return original(source, destination)

        with patch("host_kilo.os.replace", side_effect=failing_replace):
            with self.assertRaisesRegex(OSError, "falha simulada"):
                sync_kilo(self.source, self.plugin_dir, self.home, apply=True)
        self.assertEqual((self.plugin_dir / PLUGIN_FILE).read_text(encoding="utf-8"), old_plugin)
        self.assertEqual((self.plugin_dir / MARKER).read_text(encoding="utf-8"), old_marker)

    def test_sync_plugin_dispatch_kilo(self):
        result = sync_plugin(self.source, self.plugin_dir, self.home, apply=True, adapter="kilo")
        self.assertEqual(result["status"], "updated")
        self.assertTrue((self.plugin_dir / MARKER).is_file())


class KiloPluginMappingTest(unittest.TestCase):
    def test_mapping_functions(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node ausente")
        root = Path(__file__).resolve().parents[3]
        template = (root / "kilo/plugin.js").read_text(encoding="utf-8")
        hook = "C:/hooks/yabook_hook.py"
        python = "C:/Python/python.exe"
        content = template.replace("{{YABOOK_HOOK}}", json.dumps(hook))
        content = content.replace("{{YABOOK_PYTHON}}", json.dumps(python))
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            plugin = temp / "plugin.mjs"
            runner = temp / "runner.mjs"
            plugin.write_text(content, encoding="utf-8")
            runner.write_text(
                """
import assert from "node:assert/strict";
import { mapTool, toGeneric, extractText, toolFromHook, decision, reason } from "./plugin.mjs";

const results = {};
results.bash = mapTool("bash", { command: "git status" });
results.edit = mapTool("edit", { filePath: "a.txt", content: "x" });
results.write = mapTool("write", { filePath: "b.txt", content: "y" });
results.before = toGeneric("tool.before", "s1", "/ws", { tool: mapTool("edit", { filePath: "a.txt", content: "x" }) });
results.after = toGeneric("tool.after", "s1", "/ws", {
  tool: { ...mapTool("bash", { command: "ls" }), response: "out" },
});
results.text = extractText({ parts: [{ type: "text", text: "oi" }] });
results.toolInput = toolFromHook({ tool: "bash", args: { command: "ls" } }, {});
results.deny = decision({ decision: "deny", reason: "nao" });
results.fallback = reason({ context: "porque" });
console.log(JSON.stringify(results));
""",
                encoding="utf-8",
            )
            run = subprocess.run([node, str(runner)], capture_output=True, text=True, check=False)
            self.assertEqual(run.returncode, 0, run.stderr)
            data = json.loads(run.stdout)
        self.assertEqual(data["bash"], {"kind": "shell", "name": "Bash", "input": {"command": "git status"}})
        self.assertEqual(data["edit"]["kind"], "edit")
        self.assertEqual(data["edit"]["name"], "Edit")
        self.assertEqual(data["edit"]["input"]["file_path"], "a.txt")
        self.assertEqual(data["write"]["kind"], "edit")
        self.assertEqual(data["before"]["event"], "tool.before")
        self.assertEqual(data["before"]["agent"], "kilo")
        self.assertEqual(data["before"]["session"], "s1")
        self.assertEqual(data["before"]["workspace"], "/ws")
        self.assertEqual(data["before"]["tool"]["name"], "Edit")
        self.assertEqual(data["before"]["tool"]["kind"], "edit")
        self.assertEqual(data["after"]["tool"]["response"], "out")
        self.assertEqual(data["text"], "oi")
        self.assertEqual(data["toolInput"]["name"], "Bash")
        self.assertEqual(data["toolInput"]["kind"], "shell")
        self.assertEqual(data["toolInput"]["input"], {"command": "ls"})
        self.assertEqual(data["deny"], "deny")
        self.assertEqual(data["fallback"], "porque")


if __name__ == "__main__":
    unittest.main()
