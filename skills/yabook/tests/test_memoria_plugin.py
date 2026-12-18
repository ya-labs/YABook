"""Plugin yabook-memoria (#843): montagem, imports do pacote, hook e convivência com o plugin yabook."""
import importlib.util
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
sys.path.insert(0, str(ROOT / "skills/yabook/scripts"))
import publicar_plugin
from memory_runtime.core import Vault

EVIDENCE = [dict(type="code", ref="fixture", level="static")]


class AssemblyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.branch = Path(cls.tmp.name) / "branch"
        cls.branch.mkdir()
        publicar_plugin.assemble(cls.branch)
        cls.plugin = cls.branch / "plugins/yabook-memoria"
        cls.scripts = cls.plugin / "skills/memoria/scripts"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.folder = Path(self.home.name)
        self.config = self.folder / "yabook/config.json"
        self.config.parent.mkdir()
        self.claude = self.folder / "claude"
        self.claude.mkdir()
        self.project = self.folder / "app"
        (self.project / ".git").mkdir(parents=True)
        patcher = patch.dict(os.environ, YABOOK_CONFIG=str(self.config), CLAUDE_CONFIG_DIR=str(self.claude))
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CLAUDE_PROJECT_DIR", None)

    def base(self, topics=1):
        vault = Vault(self.folder / "base")
        vault.bootstrap("demo")
        base = dict(scope=["Org", "App"], kind="knowledge", state="confirmed", evidence=EVIDENCE, application="Aplicar")
        changes = [dict(collection="records", id="R1", value=dict(base, title="Envio pendente", content="Token expira."))]
        changes += [dict(collection="groups", id="T%d" % i, value=dict(title="Assunto %03d do aplicativo" % i,
                         scope=["Org", "App"], kind="topic", members=["R1"], summary="Resumo.", summary_sources={"R1": 1}))
                    for i in range(topics)]
        proposal = vault.prepare(changes, dict(verdict="add", reason="t", utility="t", application="t",
                                               evidence_status="t"), "test")
        vault.apply(proposal["id"], proposal["approval_hash"])
        self.config.write_text(json.dumps(dict(memory_root=str(vault.root), projects={str(self.project): ["Org", "App"]})),
                               encoding="utf-8")

    def hook(self, event="SessionStart", stdin=None):
        payload = stdin if stdin is not None else json.dumps(dict(hook_event_name=event, cwd=str(self.project)))
        result = subprocess.run([sys.executable, str(self.scripts / "memoria_hook.py")], input=payload, text=True,
                                capture_output=True, cwd=self.project, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
                                timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"] if result.stdout.strip() else None

    def settings(self, path, **plugins):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(enabledPlugins=plugins)), encoding="utf-8")

    def stats(self):
        path = self.config.parent / "hook-stats.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def test_marketplace_lists_both_plugins_with_the_same_version(self):
        market = json.loads((self.branch / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual([(p["name"], p["source"]) for p in market["plugins"]],
                         [("yabook", "./plugins/yabook"), ("yabook-memoria", "./plugins/yabook-memoria")])
        manifest = json.loads((self.plugin / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], publicar_plugin.version())
        self.assertNotIn("version", json.loads((ROOT / publicar_plugin.MEMORY / ".claude-plugin/plugin.json")
                                               .read_text(encoding="utf-8")))

    def test_package_has_only_memory_code_and_resolves_every_import(self):
        files = {p.relative_to(self.plugin).as_posix() for p in self.plugin.rglob("*") if p.is_file()}
        self.assertFalse([f for f in files if "tasks" in f or "yabook_hook" in f or "/tests/" in f or f.endswith(".pyc")])
        self.assertIn("skills/memoria/scripts/memory_runtime/retrieval.py", files)
        self.assertEqual(publicar_plugin.missing_imports(self.scripts), [])
        hooks = json.loads((self.plugin / "hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(sorted(hooks), ["PostToolUseFailure", "SessionStart", "Stop"])

    def test_missing_module_fails_the_assembly_check(self):
        folder = self.folder / "pacote"
        folder.mkdir()
        (folder / "a.py").write_text("import json\nfrom tasks_runtime.store import TaskStore\n", encoding="utf-8")
        (folder / "b.py").write_text("try:\n    import opcional\nexcept ImportError:\n    opcional = None\n",
                                     encoding="utf-8")
        self.assertEqual(publicar_plugin.missing_imports(folder), ["tasks_runtime em a.py"])

    def test_start_without_base_says_how_to_begin(self):
        text = self.hook()
        self.assertIn("sem base", text)
        self.assertEqual(len(text.splitlines()), 1)

    def test_start_shows_project_records_and_how_to_search_within_budget(self):
        self.base(topics=200)
        text = self.hook()
        self.assertIn("escopo Org / App: 1 registro (1 de conhecimento)", text)
        self.assertIn('retrieve "<termos>" --scope "Org/App"', text)
        self.assertIn("Assunto 000 do aplicativo", text)
        self.assertLessEqual(len(text), 1600)
        self.assertEqual([(row["event"], row["plugin"]) for row in self.stats()], [("SessionStart", "yabook-memoria")])

    def test_stop_and_unknown_events_add_no_text(self):
        self.base()
        self.assertIsNone(self.hook("Stop"))
        self.assertIsNone(self.hook("UserPromptSubmit"))
        self.assertIsNone(self.hook(stdin="não é json"))

    def test_failure_never_blocks(self):
        self.config.write_text(json.dumps(dict(memory_root=str(self.folder))), encoding="utf-8")  # pasta sem base
        self.assertIsNone(self.hook())
        self.assertEqual(self.stats()[-1]["result"], "erro")

    def test_silent_and_writes_nothing_with_yabook_enabled(self):
        self.base()
        self.settings(self.claude / "settings.json", **{"yabook@ya-labs": True, "yabook-memoria@ya-labs": True})
        self.assertIsNone(self.hook())
        self.assertIsNone(self.hook("Stop"))
        self.assertEqual(self.stats(), [])

    def test_yabook_state_follows_settings_precedence(self):
        self.base()
        user, shared, local = (self.claude / "settings.json", self.project / ".claude/settings.json",
                               self.project / ".claude/settings.local.json")
        self.settings(user, **{"yabook-memoria@ya-labs": True})
        self.assertTrue(self.hook())  # ausente
        self.settings(shared, **{"yabook@yabook-local": True})
        self.assertIsNone(self.hook())  # habilitado no projeto, outro marketplace
        self.settings(local, **{"yabook@yabook-local": False})
        self.assertTrue(self.hook())  # desabilitado na configuração local do projeto
        self.settings(user, **{"yabook@ya-labs": True})
        self.settings(shared)
        local.unlink()
        self.assertIsNone(self.hook())  # habilitado só no usuário
        self.settings(user, **{"yabook@ya-labs": False})
        self.assertTrue(self.hook())  # desabilitado

    def test_stop_schedules_pending_publication(self):
        self.base()
        spec = importlib.util.spec_from_file_location("memoria_hook", self.scripts / "memoria_hook.py")
        module = importlib.util.module_from_spec(spec)
        with patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(module)
        self.addCleanup(sys.path.remove, str(self.scripts.resolve()))
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        with patch("memory_runtime.publish_worker.schedule", return_value="agendado") as schedule:
            self.assertIsNone(module.stop({}, cfg, self.project))
            module.stop({"stop_hook_active": True}, cfg, self.project)
        self.assertEqual(schedule.call_count, 1)
        with patch("memory_runtime.publish_worker.schedule", return_value="failed"):
            self.assertIn("Envio da memória pendente (failed)", module.start({}, cfg, self.project))


class MapLinksTest(unittest.TestCase):
    def test_map_links_without_tasks_configuration_is_empty(self):
        from tasks_runtime.memory_links import map_links
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "config.json"
            config.write_text("{}", encoding="utf-8")
            self.assertEqual(map_links(config), {})
            self.assertEqual(map_links(None), {})


if __name__ == "__main__":
    unittest.main()
