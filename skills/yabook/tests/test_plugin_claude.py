import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from host_claude import find_claude, marketplace_root, sync_claude
from host_directory import MARKER
from memory_runtime.core import read_json
from plugin_sync import sync_plugin
from yabook_plugin import build


class ClaudeAdapterTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.source = build(self.home / "source")
        self.installed = marketplace_root(self.home) / "plugins/yabook"
        self.calls = []
        self.listing = ""

    def runner(self, arguments):
        if arguments[0] == "list":  # só leitura: conferência da pasta ativa
            return self.listing
        self.calls.append(arguments[:2])
        return ""

    def listed(self, **entry):
        self.listing = json.dumps([dict(id="outro@x", installPath="C:/outro"), dict(id="yabook@yabook-local", **entry)])

    def stale_cache(self):
        """Cache com o pacote anterior, como fica quando a versão não muda."""
        sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        cache = self.home / ".claude/plugins/cache/yabook-local/yabook/1"
        shutil.copytree(self.installed, cache)
        (self.source / "assets/yabook-icon.png").write_bytes(b"novo")
        return cache

    def test_stale_cache_is_harmless_when_claude_reads_the_marketplace(self):
        cache = self.stale_cache()
        self.listed(installPath=str(cache), readFromFolder=str(self.installed))
        result = sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        self.assertEqual((result["status"], result["registration"], result["active"]),
                         ("updated", "updated", str(self.installed)))

    def test_stale_active_cache_is_reported_until_reinstalled(self):
        cache = self.stale_cache()
        self.listed(installPath=str(cache))  # versões sem readFromFolder carregam do cache
        for status in ("updated", "synchronized"):  # também com o marketplace já atual
            result = sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
            self.assertEqual(result["status"], status)
            self.assertTrue(result["registration"].startswith("pending"))
            self.assertIn("--keep-data", result["registration"])
        shutil.rmtree(cache)
        shutil.copytree(self.installed, cache)
        result = sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        self.assertNotIn("registration", result)

    def test_unreadable_listing_does_not_break_the_sync(self):
        for self.listing in ("", "{}", "[]", "[1]"):
            result = sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
            self.assertNotIn("active", result)

    def test_cache_is_refused_as_destination(self):
        cache = self.stale_cache()
        before = (cache / "assets/yabook-icon.png").read_bytes()
        with patch.dict(os.environ, CLAUDE_CONFIG_DIR=""):
            for adapter in ("auto", "directory"):
                with self.assertRaisesRegex(ValueError, "claude-marketplace"):
                    sync_plugin(self.source, cache, self.home, apply=True, adapter=adapter)
            self.assertEqual(sync_plugin(self.source, cache, self.home)["status"], "outdated")  # comparar pode
        self.assertEqual((cache / "assets/yabook-icon.png").read_bytes(), before)

    def test_fresh_install_registers_marketplace_and_plugin(self):
        self.assertEqual(sync_claude(self.source, self.installed, self.home)["status"], "not_installed")
        result = sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        self.assertEqual((result["status"], result["registration"]), ("updated", "installed"))
        self.assertEqual(self.calls, [["marketplace", "add"], ["install", "yabook@yabook-local"]])
        manifest = read_json(marketplace_root(self.home) / ".claude-plugin/marketplace.json")
        self.assertEqual(manifest["plugins"][0]["source"], "./plugins/yabook")
        self.assertTrue((self.installed / MARKER).exists())
        self.assertTrue((self.installed / "output-styles/yabook-curto.md").is_file())
        style = self.home / ".claude/output-styles/yabook-curto.md"
        self.assertEqual(result["estilos"], dict(instalados=["yabook-curto.md"], preservados=[]))
        self.assertIn("name: YABook curto", style.read_text(encoding="utf-8"))

    def test_styles_update_managed_copy_and_preserve_personal_file(self):
        styles = self.home / ".claude/output-styles"
        styles.mkdir(parents=True)
        (styles / "meu.md").write_text("---\nname: Meu\n---\nTexto.\n", encoding="utf-8")
        sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        result = sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        self.assertEqual(result["estilos"], dict(instalados=[], preservados=[]))  # já sincronizado
        (styles / "yabook-curto.md").write_text("---\nname: YABook curto\n---\nVersão da pessoa.\n", encoding="utf-8")
        result = sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        self.assertEqual(result["estilos"]["preservados"], ["yabook-curto.md"])
        self.assertIn("Versão da pessoa", (styles / "yabook-curto.md").read_text(encoding="utf-8"))
        self.assertEqual((styles / "meu.md").read_text(encoding="utf-8"), "---\nname: Meu\n---\nTexto.\n")

    def test_adopts_manual_install_updates_and_noop(self):
        sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        (self.installed / MARKER).unlink()  # instalação manual anterior ao adaptador
        self.calls.clear()
        (self.source / "assets/yabook-icon.png").write_bytes(b"novo")
        self.assertEqual(sync_plugin(self.source, self.installed, self.home)["status"], "outdated")
        result = sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        self.assertEqual((result["status"], result["adopted"], result["registration"]), ("updated", True, "updated"))
        self.assertEqual(self.calls, [["marketplace", "update"], ["update", "yabook@yabook-local"]])
        self.calls.clear()
        result = sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        self.assertEqual((result["status"], self.calls), ("synchronized", []))

    def backups(self):
        return sorted(p for p in self.installed.parent.iterdir() if p.name.startswith(".yabook-sync-"))

    def test_repeated_syncs_keep_only_latest_backup(self):
        sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        icon = self.source / "assets/yabook-icon.png"
        for content in (b"segundo", b"terceiro"):
            icon.write_bytes(content)
            result = sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        self.assertEqual(len(result["pruned"]), 1)
        self.assertEqual(self.backups(), [Path(result["previous"]).parent])
        self.assertEqual((Path(result["previous"]) / "assets/yabook-icon.png").read_bytes(), b"segundo")

    def test_noop_sync_keeps_existing_backups(self):
        sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        leftover = self.installed.parent / ".yabook-sync-antigo"
        (leftover / "previous").mkdir(parents=True)
        result = sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        self.assertEqual((result["status"], self.backups()), ("synchronized", [leftover]))

    def test_installation_in_use_reports_blocked_and_keeps_package(self):
        sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        old = (self.installed / "assets/yabook-icon.png").read_bytes()
        (self.source / "assets/yabook-icon.png").write_bytes(b"novo")
        self.calls.clear()
        original = Path.rename

        def in_use(path, destination):
            if path == self.installed:
                raise PermissionError(13, "Acesso negado")
            return original(path, destination)

        with patch.object(Path, "rename", in_use):
            result = sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        self.assertEqual((result["status"], result["restart_required"], self.calls), ("blocked", False, []))
        self.assertIn("task board --serve", result["reason"])
        self.assertEqual((self.installed / "assets/yabook-icon.png").read_bytes(), old)
        self.assertEqual([p.name for p in self.installed.parent.iterdir()], ["yabook"])

    def test_missing_claude_still_updates_package(self):
        def missing(arguments): raise FileNotFoundError("Claude Code não encontrado")
        result = sync_claude(self.source, self.installed, self.home, apply=True, runner=missing)
        self.assertEqual(result["status"], "updated")
        self.assertNotIn("hook_review_notice", result)
        self.assertIn("nova sessão", result["registration"])

    def test_failed_registration_is_retried_by_the_next_sync(self):
        def failing(arguments):
            raise ValueError("claude plugin marketplace add falhou")
        with self.assertRaises(ValueError):
            sync_claude(self.source, self.installed, self.home, apply=True, runner=failing)
        self.listing = "[]"  # o Claude respondeu e o plugin não está instalado
        sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)
        self.assertIn(["install", "yabook@yabook-local"], self.calls)

    def test_rejects_other_destination_and_foreign_marketplace(self):
        with self.assertRaisesRegex(ValueError, "marketplace local"):
            sync_claude(self.source, self.home / "outro", self.home, apply=True, runner=self.runner)
        manifest = marketplace_root(self.home) / ".claude-plugin/marketplace.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text('{"name": "outro"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "outro instalador"):
            sync_claude(self.source, self.installed, self.home, apply=True, runner=self.runner)


class FindClaudeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.addCleanup(patch.stopall)
        patch("host_claude.shutil.which", return_value=None).start()

    def extension(self, folder, name):
        binary = self.home / ".vscode/extensions" / folder / "resources/native-binary" / name
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"")
        return binary

    def found(self, name):
        with patch("host_claude.EXTENSION_BINARY", name):
            result = find_claude(self.home)
        return Path(result) if result else None

    def test_path_wins_over_extension(self):
        self.extension("anthropic.claude-code-2.1.337-win32-x64", "claude.exe")
        with patch("host_claude.shutil.which", return_value="C:/bin/claude.exe"):
            self.assertEqual(find_claude(self.home), "C:/bin/claude.exe")

    def test_windows_extension_brings_exe(self):
        expected = self.extension("anthropic.claude-code-2.1.337-win32-x64", "claude.exe")
        self.assertEqual(self.found("claude.exe"), expected)

    def test_unix_extension_brings_binary_without_suffix(self):
        expected = self.extension("anthropic.claude-code-2.1.337-linux-x64", "claude")
        self.assertEqual(self.found("claude"), expected)
        self.assertIsNone(self.found("claude.exe"))

    def test_newest_extension_compares_versions_as_numbers(self):
        self.extension("anthropic.claude-code-2.1.99-win32-x64", "claude.exe")
        newest = self.extension("anthropic.claude-code-2.1.337-win32-x64", "claude.exe")
        self.assertEqual(self.found("claude.exe"), newest)

    def test_without_path_or_extension_finds_nothing(self):
        self.assertIsNone(self.found("claude.exe"))
        self.extension("anthropic.claude-code-2.1.337-win32-x64", "outro.exe")
        self.assertIsNone(self.found("claude.exe"))


if __name__ == "__main__":
    unittest.main()
