"""O executável gravado na instalação deixa o hook rápido, mas não pode deixar os hooks sem Python nem parecer outra versão."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "skills/yabook/scripts"))
import python_direto
from plugin_sync import compare
from yabook_plugin import build


class PythonDiretoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.package = build(self.home / "pacote", source=ROOT)
        self.direct = self.home / "Python/bin/python3.exe"
        self.direct.parent.mkdir(parents=True); self.direct.write_bytes(b"")

    def commands(self, name):
        groups = json.loads((self.package / "hooks" / name).read_text(encoding="utf-8"))["hooks"].values()
        return {hook["command"] for group in groups for item in group for hook in item["hooks"]}

    def test_installed_copy_uses_the_executable_and_still_equals_the_source(self):
        original = {path.name: path.read_bytes() for path in (self.package / "hooks").glob("*.json")}
        with patch.object(python_direto, "find", return_value=self.direct.as_posix()):
            for _ in range(2):
                self.assertEqual(python_direto.apply(self.package), self.direct.as_posix())
        self.assertEqual([self.commands(name) for name in ("hooks.json", "claude.json")], [{self.direct.as_posix()}] * 2)
        self.assertEqual((self.package / "hooks/codex.json").read_bytes(), original["codex.json"])
        self.assertEqual(compare(ROOT, self.package)["status"], "synchronized")
        with patch.object(python_direto, "find", return_value=None):
            self.assertEqual(python_direto.apply(self.package), "python3")
        self.assertEqual({path.name: path.read_bytes() for path in (self.package / "hooks").glob("*.json")}, original)

    def test_another_change_in_the_hooks_still_counts_as_different(self):
        path = self.package / "hooks/hooks.json"
        path.write_bytes(path.read_bytes().replace(b'"python3"', b'"C:/outro/python3.exe"', 1))
        self.assertEqual(compare(ROOT, self.package)["changed"], ["hooks/hooks.json"])

    def test_missing_executable_is_reported(self):
        self.assertEqual(python_direto.warning(self.package), "")
        with patch.object(python_direto, "find", return_value=self.direct.as_posix()):
            python_direto.apply(self.package)
        self.assertEqual(python_direto.warning(self.package), "")
        self.direct.unlink()
        self.assertIn("os hooks não estão rodando", python_direto.warning(self.package))

    @unittest.skipUnless(os.name == "nt", "o atalho da Loja só existe no Windows")
    def test_only_replaces_the_store_shortcut_when_both_open_the_same_python(self):
        store = "C:\\Users\\x\\AppData\\Local\\Microsoft\\WindowsApps\\python3.EXE"
        cases = [(store, ["a", "a"], self.direct.as_posix()), (store, ["a", "b"], None), (store, [None, None], None),
                 ("C:\\Python\\python3.exe", ["a", "a"], None), (None, ["a", "a"], None)]
        with patch.dict(os.environ, LOCALAPPDATA=str(self.home)):
            for current, opened, expected in cases:
                with patch.object(shutil, "which", return_value=current), \
                        patch.object(python_direto, "_opens", side_effect=opened):
                    self.assertEqual(python_direto.find(), expected, (current, opened))
            self.direct.unlink()
            with patch.object(shutil, "which", return_value=store):
                self.assertIsNone(python_direto.find())


if __name__ == "__main__":
    unittest.main()
