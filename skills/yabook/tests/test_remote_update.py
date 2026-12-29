import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import yabook_remote_update as update
import plugin_sync


def make_archive(path, entries):
    with tarfile.open(path, 'w:gz') as tar:
        for name, data, link in entries:
            info = tarfile.TarInfo(name)
            if link:
                info.type = tarfile.SYMTYPE
                info.linkname = link
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))


class RemoteUpdateTest(unittest.TestCase):
    def test_retries_network_error_with_clean_output(self):
        popen = subprocess.Popen
        scripts = iter([
            "import sys; print('partial'); sys.stderr.write('connection reset by peer'); sys.exit(1)",
            "import sys; sys.stdout.buffer.write(b'complete\\n')",
        ])

        def launch(command, **kwargs):
            return popen([sys.executable, '-c', next(scripts)], **kwargs)

        output = io.BytesIO()
        with patch.object(update.subprocess, 'Popen', side_effect=launch) as process:
            update.download_archive('a' * 40, output)
        self.assertEqual(process.call_count, 2)
        self.assertEqual(output.getvalue(), b'complete\n')

    def test_reports_permanent_error_without_retry_and_hides_url(self):
        popen = subprocess.Popen
        def launch(command, **kwargs):
            return popen([sys.executable, '-c',
                          "import sys; sys.exit('HTTP 403 for https://example.com/?secret=value')"], **kwargs)

        with patch.object(update.subprocess, 'Popen', side_effect=launch) as process:
            with self.assertRaisesRegex(update.DownloadError, r'HTTP 403 for \[URL\]'):
                update.download_archive('a' * 40, io.BytesIO())
        self.assertEqual(process.call_count, 1)

    def test_reports_timeout_and_stops_after_second_attempt(self):
        popen = subprocess.Popen
        def launch(command, **kwargs):
            return popen([sys.executable, '-c', 'import time; time.sleep(10)'], **kwargs)

        with patch.object(update, 'DOWNLOAD_TIMEOUT', 0.1), \
             patch.object(update.subprocess, 'Popen', side_effect=launch) as process:
            with self.assertRaisesRegex(update.DownloadError, r'excedeu 0.1 segundos .*2 tentativas'):
                update.download_archive('a' * 40, io.BytesIO())
        self.assertEqual(process.call_count, 2)

    def test_apply_uses_immutable_revision_and_records_verified_installation(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            listing = {'installed': [{'pluginId': 'yabook@yabook-local', 'installed': True,
                                      'enabled': True, 'version': '0.7.8'}]}
            with patch.dict(os.environ, {'CODEX_HOME': str(home / '.codex')}), \
                 patch.object(update, 'gh', return_value=subprocess.CompletedProcess([], 0, b'a' * 40)), \
                 patch.object(update.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, json.dumps(listing))) as run, \
                 patch.object(update, 'download_archive') as download, \
                 patch.object(update, 'extract_package'), \
                 patch.object(update, 'sync_plugin', return_value={'status': 'updated'}) as sync, \
                 patch.object(update, 'package_digest', return_value='digest'), \
                 patch.object(update, 'read_json', return_value={'version': '0.7.8'}), \
                 patch.object(update, 'write_json') as write:
                result = update.update(home, apply=True)
            self.assertEqual(result['revision'], 'a' * 40)
            self.assertEqual(run.call_args.args[0],
                             ['rtk', 'proxy', 'codex', 'plugin', 'list', '--marketplace', 'yabook-local', '--json'])
            self.assertEqual(download.call_args.args[0], 'a' * 40)
            self.assertTrue(sync.call_args.kwargs['apply'])
            self.assertEqual(write.call_args.args[1], {'revision': 'a' * 40, 'digest': 'digest'})

    def test_cached_revision_skips_download_only_after_installed_digest_matches(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            marker = home / '.local/share/yabook/plugin-sync-state.json'
            marker.parent.mkdir(parents=True)
            marker.write_text(json.dumps({'revision': 'a' * 40, 'digest': 'expected'}), encoding='utf-8')
            listing = {'installed': [{'pluginId': 'yabook@yabook-local', 'installed': True,
                                      'enabled': True, 'version': '0.7.8'}]}
            with patch.dict(os.environ, {'CODEX_HOME': str(home / '.codex')}), \
                 patch.object(update, 'gh', return_value=subprocess.CompletedProcess([], 0, b'a' * 40)), \
                 patch.object(update.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, json.dumps(listing))), \
                 patch.object(update, 'package_digest', return_value='expected'), \
                 patch.object(update, 'download_archive') as download:
                result = update.update(home, apply=True)
            self.assertTrue(result['components']['codex']['cached'])
            download.assert_not_called()

    def test_changed_installation_does_not_trust_cached_revision(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            marker = home / '.local/share/yabook/plugin-sync-state.json'
            marker.parent.mkdir(parents=True)
            marker.write_text(json.dumps({'revision': 'a' * 40, 'digest': 'previous'}), encoding='utf-8')
            listing = {'installed': [{'pluginId': 'yabook@yabook-local', 'installed': True,
                                      'enabled': True, 'version': '0.7.8'}]}
            with patch.dict(os.environ, {'CODEX_HOME': str(home / '.codex')}), \
                 patch.object(update, 'gh', return_value=subprocess.CompletedProcess([], 0, b'a' * 40)), \
                 patch.object(update.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, json.dumps(listing))), \
                 patch.object(update, 'package_digest', return_value='changed'), \
                 patch.object(update, 'download_archive', side_effect=ValueError('download necessário')):
                with self.assertRaisesRegex(ValueError, 'download necessário'):
                    update.update(home, apply=True)

    def test_manual_and_automatic_apply_use_shared_lock_without_affecting_preview(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            lock = home / '.local/share/yabook/locks/plugin-update.lock'
            with patch.object(plugin_sync, 'sync_codex', return_value={'status': 'synchronized'}) as sync:
                plugin_sync.sync_plugin(home / 'source', home / 'installed', home, adapter='codex')
                self.assertFalse(lock.exists())
                plugin_sync.sync_plugin(home / 'source', home / 'installed', home, apply=True, adapter='codex')
                self.assertTrue(lock.is_file())
                self.assertEqual(sync.call_count, 2)

    def test_extracts_only_plugin_and_preserves_forbidden_manifest_for_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / 'archive.tar.gz'
            make_archive(archive, [('repo/plugins/yabook/.codex-plugin/plugin.json', b'{}', None),
                                   ('repo/plugins/yabook/plugin.json', b'{}', None),
                                   ('repo/plugins/yabook/skills/yabook/SKILL.md', b'content', None),
                                   ('repo/plugins/yabook/skills/yabook/tests/test.py', b'ignore', None),
                                   ('repo/plugins/yabook/unrelated.txt', b'ignore', None),
                                   ('repo/plugins/yabook-memoria/skills/yabook/SKILL.md', b'other', None),
                                   ('repo/skills/yabook/SKILL.md', b'main', None)])
            destination = root / 'package'
            destination.mkdir()
            with patch.object(update, 'validate_package') as validate:
                update.extract_package(archive, destination)
            validate.assert_called_once_with(destination.resolve())
            self.assertEqual((destination / 'skills/yabook/SKILL.md').read_bytes(), b'content')
            self.assertTrue((destination / 'plugin.json').is_file())
            self.assertFalse((destination / 'unrelated.txt').exists())
            self.assertFalse((destination / 'skills/yabook/tests').exists())

    def test_extracts_every_packaged_root(self):
        self.assertEqual(set(update.ROOTS), set(plugin_sync.ROOTS) | {plugin_sync.PREVIOUS_MANIFEST})
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / 'archive.tar.gz'
            make_archive(archive, [(f'repo/plugins/yabook/{name}/file.txt', name.encode(), None)
                                   for name in plugin_sync.ROOTS])
            destination = root / 'package'
            destination.mkdir()
            with patch.object(update, 'validate_package'):
                update.extract_package(archive, destination)
            for name in plugin_sync.ROOTS:
                self.assertEqual((destination / name / 'file.txt').read_bytes(), name.encode())
            self.assertTrue((destination / 'kilo/file.txt').is_file())

    def test_reads_the_published_branch(self):
        calls = []

        def gh(path, *args, **kwargs):
            calls.append(path)
            return subprocess.CompletedProcess([], 0, b'a' * 40 + b'\n')
        with patch.object(update, 'gh', side_effect=gh):
            self.assertEqual(update.published_revision()[1], 'a' * 40)
        self.assertTrue(calls[0].endswith('/commits/plugins'))

    def test_goes_back_to_a_published_version(self):
        calls = []

        def gh(*args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess([], 0, b'b' * 40 + b'\n' if '"Publicar a vers\u00e3o 0.82.5"' in args[-1] else b'')
        with patch.object(update, 'gh', side_effect=gh):
            self.assertEqual(update.published_revision('0.82.5')[1], 'b' * 40)
            with self.assertRaisesRegex(ValueError, 'n\u00e3o foi publicada'):
                update.published_revision('0.1.0')
        self.assertIn('sha=plugins', calls[0][1])

    def test_rejects_traversal_and_symlinks(self):
        for entry in [('repo/plugins/yabook/skills/yabook/../../escape', b'bad', None),
                      ('repo/plugins/yabook/skills/yabook/link', b'', '../../outside')]:
            with self.subTest(entry=entry), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                archive = root / 'archive.tar.gz'
                make_archive(archive, [entry])
                destination = root / 'package'
                destination.mkdir()
                with self.assertRaises(ValueError):
                    update.extract_package(archive, destination)
                self.assertFalse((root / 'escape').exists())


if __name__ == '__main__':
    unittest.main()
