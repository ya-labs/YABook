import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

FILE = Path(__file__).resolve().parents[3] / 'apps/vscode/lib/vsix_check.py'
spec = importlib.util.spec_from_file_location('vsix_check', FILE)
vsix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vsix)


class VsixCheckTest(unittest.TestCase):
    def test_matches_real_installation_shape_and_rejects_extra_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / 'test.vsix'
            installed = root / 'installed'
            installed.mkdir()
            manifest = {'name': 'yabook', 'publisher': 'yalabs', 'version': '0.8.0'}
            with zipfile.ZipFile(archive, 'w') as package:
                package.writestr('extension/package.json', json.dumps(manifest))
                package.writestr('extension/file.js', 'content')
                package.writestr('extension.vsixmanifest', 'vsix')
            (installed / 'package.json').write_text(json.dumps(dict(manifest, __metadata={'installed': True})), encoding='utf-8')
            (installed / 'file.js').write_text('content', encoding='utf-8')
            (installed / '.vsixmanifest').write_text('vsix', encoding='utf-8')
            self.assertTrue(vsix.matches_installation(archive, installed))
            (installed / 'extra.js').write_text('local', encoding='utf-8')
            self.assertFalse(vsix.matches_installation(archive, installed))

    def test_rejects_unsafe_zip_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / 'test.vsix'
            with zipfile.ZipFile(archive, 'w') as package:
                package.writestr('extension/package.json', '{}')
                package.writestr('extension/../escape', 'unsafe')
            with self.assertRaises(ValueError):
                vsix.inspect(archive)


if __name__ == '__main__':
    unittest.main()
