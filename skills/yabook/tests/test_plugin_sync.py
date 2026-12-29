import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import host_codex
from memory_runtime.core import read_json, write_json
from plugin_sync import ROOTS, compare, package_files, sync_codex, validate_package
from yabook_plugin import build, fingerprint, register_codex
from yabook_remote_update import package_digest


def line_endings(root, ending):
    """Regrava os textos do pacote com a quebra pedida; binários ficam intactos."""
    for path in Path(root).rglob("*"):
        data = path.read_bytes() if path.is_file() else b"\0"
        if b"\0" not in data:
            path.write_bytes(data.replace(b"\r\n", b"\n").replace(b"\n", ending))


class PluginSyncTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.source = build(self.home / "source")
        registered = register_codex(self.home, source=self.source)
        self.old = Path(registered["path"])
        self.installed = self.home / "cache"
        shutil.copytree(self.old, self.installed)
        self.registry = self.home / ".agents/plugins/marketplace.json"
        data = read_json(self.registry)
        data["plugins"].append(dict(name="other", source={}))
        write_json(self.registry, data)
        self.calls = []

    def host(self, arguments):
        self.calls.append(arguments)
        if arguments[0] == "remove":
            shutil.rmtree(self.installed)
        else:
            data = read_json(self.registry)
            entry = next(p for p in data["plugins"] if p["name"] == "yabook")
            shutil.copytree(self.home / entry["source"]["path"], self.installed)

    def test_legacy_codex_manifest_keeps_plugin_hooks_loadable(self):
        self.assertTrue((self.source / ".codex-plugin/plugin.json").is_file())
        self.assertFalse((self.source / "plugin.json").exists())
        manifest = read_json(self.source / ".codex-plugin/plugin.json")
        self.assertEqual((manifest["skills"], manifest["hooks"]), ("./skills/", "./hooks/codex.json"))
        self.assertLessEqual(len(manifest["interface"]["shortDescription"]), 30)
        # Instalação antiga com manifesto Agent Plugins não pode parecer sincronizada.
        write_json(self.installed / "plugin.json", {"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"})
        report = compare(self.source, self.installed)
        self.assertEqual((report["status"], report["extra"]), ("outdated", ["plugin.json"]))
        write_json(self.source / "plugin.json", {"name": "yabook"})
        with self.assertRaisesRegex(ValueError, "Agent Plugins"):
            validate_package(self.source)

    def test_previous_agent_plugin_package_remains_recoverable(self):
        old = self.home / "old"
        shutil.copytree(self.source, old)
        shutil.rmtree(old / ".codex-plugin")
        claude_manifest = old / ".claude-plugin/plugin.json"
        write_json(claude_manifest, dict(read_json(claude_manifest), version="0.1.0"))
        write_json(old / "plugin.json", {"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
                                         "name": "yabook", "version": "0.1.0",
                                         "extensions": {"com.openai": {"hooks": "./hooks/hooks.json"}}})
        with self.assertRaisesRegex(ValueError, "Agent Plugins"):
            validate_package(old)
        validate_package(old, previous=True)
        copy = self.home / "old-installed"
        shutil.copytree(old, copy)
        self.assertEqual(compare(old, copy, previous=True)["status"], "synchronized")

    def change(self):
        (self.source / "assets/yabook-icon.png").write_bytes(b"new icon")

    def test_preview_compares_entire_plugin_without_writes(self):
        self.change()
        before = self.registry.read_bytes()
        result = sync_codex(self.source, self.installed, self.home, runner=self.host)
        self.assertEqual(result["changed"], ["assets/yabook-icon.png"])
        self.assertNotIn("hook_review_notice", result)
        self.assertEqual(before, self.registry.read_bytes())
        self.assertEqual(self.calls, [])

    def test_update_then_noop_preserves_other_plugins_and_old_package(self):
        self.change()
        result = sync_codex(self.source, self.installed, self.home, True, self.host)
        self.assertEqual(result["status"], "updated")
        self.assertIn("Configurações > Hooks", result["hook_review_notice"])
        self.assertIn("/hooks", result["hook_review_notice"])
        self.assertEqual(compare(self.source, self.installed)["status"], "synchronized")
        self.assertTrue(self.old.exists())
        self.assertEqual(read_json(self.registry)["plugins"][-1]["name"], "other")
        calls = list(self.calls)
        noop = sync_codex(self.source, self.installed, self.home, True, self.host)
        self.assertEqual(noop["status"], "synchronized")
        self.assertNotIn("hook_review_notice", noop)
        self.assertEqual(calls, self.calls)

    def test_crlf_checkout_and_lf_tarball_are_the_same_package(self):
        # No Windows (core.autocrlf), o checkout tem CRLF; o tarball do GitHub, LF.
        line_endings(self.source, b"\r\n")
        line_endings(self.installed, b"\n")
        self.assertEqual(sync_codex(self.source, self.installed, self.home, True, self.host)["status"], "synchronized")
        self.assertEqual(self.calls, [])
        self.assertEqual(compare(self.installed, self.source)["status"], "synchronized")
        self.assertEqual({fingerprint(self.source), fingerprint(self.installed)}, {self.old.name})
        self.assertEqual(package_digest(self.source), package_digest(self.installed))
        # Binário segue byte a byte (o PNG tem CRLF na assinatura); texto alterado continua diferente.
        icon, skill = self.installed / "assets/yabook-icon.png", self.installed / "skills/yabook/SKILL.md"
        icon.write_bytes(icon.read_bytes().replace(b"\r\n", b"\n", 1))
        skill.write_bytes(skill.read_bytes() + b"Linha nova\n")
        self.assertEqual(compare(self.source, self.installed)["changed"],
                         ["assets/yabook-icon.png", "skills/yabook/SKILL.md"])

    def old_package(self, name="0123456789abcdef"):
        package = self.old.parent / name
        shutil.copytree(self.old, package)
        return package

    def test_update_keeps_only_active_and_previous_packages(self):
        older, foreign = self.old_package(), self.old.parent / "outra-pasta"
        foreign.mkdir()
        self.change()
        result = sync_codex(self.source, self.installed, self.home, True, self.host)
        active = Path(result["package"])
        self.assertEqual((result["pruned"], result["prune_failed"]), ([older.name], []))
        self.assertEqual(sorted(p.name for p in self.old.parent.iterdir()),
                         sorted([active.name, self.old.name, foreign.name]))

    def test_open_sessions_keep_the_hook_path_of_previous_versions(self):
        cache = self.home / "versions"
        hook = "skills/yabook/scripts/yabook_hook.py"
        installed = cache / "0.9.0"
        for number, version in enumerate(("0.9.0", "0.10.0", "0.11.0")):
            target = cache / version
            names = host_codex.version_aliases(installed) if number else set()
            shutil.rmtree(cache, ignore_errors=True)  # `codex plugin remove` apaga a pasta inteira
            shutil.copytree(self.source, target)
            report = host_codex.keep_version_paths(target, names)
            installed = target
        self.assertEqual(report, dict(version_paths=["0.9.0", "0.10.0"], version_paths_failed=[]))
        for version in ("0.9.0", "0.10.0"):
            self.assertTrue((cache / version).is_symlink())
            self.assertEqual((cache / version / hook).resolve(), (target / hook).resolve())
        self.assertEqual([p.name for p in cache.iterdir() if not host_codex._is_alias(p)], ["0.11.0"])
        # Voltar a uma versão que virou atalho não deixa atalho apontando para si mesmo.
        self.assertNotIn("0.11.0", host_codex.keep_version_paths(target, {"0.11.0", "0.9.0"})["version_paths"])

    def test_going_back_leaves_no_path_for_the_newer_version(self):
        cache = self.home / "versions"
        target = cache / "0.9.0"
        shutil.copytree(self.source, target)
        for name in ("0.8.0", "0.10.0"):
            host_codex._link_directory(target, cache / name)
        report = host_codex.keep_version_paths(target, {"0.8.0", "0.10.0"})
        self.assertEqual(report["version_paths"], ["0.8.0"])
        self.assertFalse(host_codex._is_alias(cache / "0.10.0"))  # a próxima atualização instala a pasta de verdade aqui

    def test_previous_paths_have_a_limit_and_never_replace_a_real_folder(self):
        cache = self.home / "versions"
        target = cache / "1.0.0"
        shutil.copytree(self.source, target)
        (cache / "0.50.0").mkdir()
        names = {"0.%d.0" % number for number in range(1, 13)} | {"0.50.0", "outra-pasta"}
        report = host_codex.keep_version_paths(target, {name for name in names if host_codex.VERSION.fullmatch(name)})
        self.assertEqual(report["version_paths"], ["0.%d.0" % number for number in range(4, 13)])
        self.assertEqual(report["version_paths_failed"], ["0.50.0"])
        self.assertFalse((cache / "0.50.0").is_symlink())

    def test_failed_previous_path_is_reported_without_undoing_the_update(self):
        (self.home / "0.1.0").symlink_to(self.installed.name)
        self.change()
        with patch("host_codex._link_directory", side_effect=OSError("sem permissão")):
            result = sync_codex(self.source, self.installed, self.home, True, self.host)
        self.assertEqual((result["status"], result["version_paths_failed"]), ("updated", ["0.1.0"]))
        self.assertEqual(compare(self.source, self.installed)["status"], "synchronized")

    def test_package_in_use_stays_and_is_reported(self):
        older = self.old_package()
        self.change()
        original = shutil.rmtree

        def in_use(path, *args, **kwargs):
            if Path(path) == older:
                raise PermissionError(13, "Acesso negado")
            return original(path, *args, **kwargs)

        with patch("plugin_sync.shutil.rmtree", in_use):
            result = sync_codex(self.source, self.installed, self.home, True, self.host)
        self.assertEqual((result["status"], result["pruned"], result["prune_failed"]), ("updated", [], [older.name]))
        self.assertTrue(older.exists())

    def test_failed_install_restores_old_package_and_registry(self):
        older = self.old_package()
        self.change()
        failed = False

        def flaky(arguments):
            nonlocal failed
            if arguments[0] == "add" and not failed:
                failed = True
                raise RuntimeError("host failure")
            self.host(arguments)

        with self.assertRaisesRegex(RuntimeError, "origem anterior restaurada"):
            sync_codex(self.source, self.installed, self.home, True, flaky)
        self.assertEqual(compare(self.old, self.installed)["status"], "synchronized")
        entry = next(p for p in read_json(self.registry)["plugins"] if p["name"] == "yabook")
        self.assertEqual((self.home / entry["source"]["path"]).resolve(), self.old)
        self.assertTrue(older.exists())

    def test_incomplete_source_cannot_touch_installation(self):
        (self.source / "hooks/hooks.json").unlink()
        before = self.registry.read_bytes()
        with self.assertRaises(ValueError):
            sync_codex(self.source, self.installed, self.home, True, self.host)
        self.assertEqual(self.registry.read_bytes(), before)
        self.assertEqual(self.calls, [])

    def test_host_content_mismatch_triggers_verified_recovery(self):
        self.change()
        corrupt = True

        def wrong_package(arguments):
            nonlocal corrupt
            self.host(arguments)
            if arguments[0] == "add" and corrupt:
                corrupt = False
                (self.installed / "hooks/hooks.json").write_text("{}", encoding="utf-8")

        with self.assertRaisesRegex(RuntimeError, "origem anterior restaurada"):
            sync_codex(self.source, self.installed, self.home, True, wrong_package)
        self.assertEqual(compare(self.old, self.installed)["status"], "synchronized")

    def test_recovery_failure_is_reported_explicitly(self):
        self.change()

        def unavailable(arguments):
            if arguments[0] == "add":
                raise RuntimeError("host unavailable")
            self.host(arguments)

        with self.assertRaisesRegex(RuntimeError, "recuperação pelo host falhou"):
            sync_codex(self.source, self.installed, self.home, True, unavailable)
        self.assertTrue(self.old.exists())

    def test_symlink_is_rejected(self):
        (self.source / "assets/external").symlink_to(self.registry)
        with self.assertRaisesRegex(ValueError, "Link simbólico"):
            validate_package(self.source)

    def test_crlf_skill_front_matter_is_accepted(self):
        skill = self.source / "skills/yabook/SKILL.md"
        skill.write_bytes(skill.read_bytes().replace(b"---\n", b"---\r\n", 1))

        validate_package(self.source)


class PackageRootsTest(unittest.TestCase):
    """Pastas de ROOTS no pacote montado, sem a instalação do PluginSyncTest."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)

    def test_agents_arrive_through_the_old_folder_list(self):
        # As fichas ficam em skills/yabook, que toda versão já copia: o Sincronizar de programa antigo as entrega.
        self.assertEqual(ROOTS, (".codex-plugin", "assets", "hooks", ".claude-plugin", "output-styles",
                                 "skills/yabook", "kilo"))
        files = package_files(build(self.home / "pacote"))
        agents = json.loads(files[".claude-plugin/plugin.json"])["agents"]
        self.assertEqual(len(agents), 6)
        for path in agents:
            self.assertIn(path.removeprefix("./"), set(files))
        self.assertIn("skills/yabook/agents/pesquisador.md", set(files))

    def test_build_skips_a_root_missing_from_an_older_source(self):
        older = build(self.home / "antigo")
        shutil.rmtree(older / "kilo")
        built = build(self.home / "novo", older)
        self.assertFalse((built / "kilo").exists())
        self.assertIn("skills/yabook/agents/pesquisador.md", set(package_files(built)))
