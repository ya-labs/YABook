"""Os arquivos dos painéis: entregues pelo servidor, embutidos na página única e só com as cores do tema."""
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]
from tasks_runtime import server
from tasks_runtime.store import TaskStore, scaffold


class PaineisFilesTest(unittest.TestCase):
    def test_the_page_asks_only_for_files_the_server_delivers(self):
        page = (server.SITE / "index.html").read_text(encoding="utf-8")
        asked = re.findall(r'<(?:script src|link rel="(?:stylesheet|icon)" href)="([^"]+)"', page)
        self.assertLess(asked.index("app.js"), asked.index("paineis.js"))
        self.assertLessEqual(set(asked), set(server.SHELL))

    def test_the_single_page_carries_the_panels_inside(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "dados"
            scaffold(root)
            server.Board(TaskStore(root), dict(machine="casa")).export(Path(folder) / "quadro.html")
            page = (Path(folder) / "quadro.html").read_text(encoding="utf-8")
        self.assertNotRegex(page, r'(?:src|href)="paineis\.')
        for name in ("paineis.js", "paineis.css"):
            self.assertIn((server.SITE / name).read_text(encoding="utf-8"), page)

    def test_the_colors_come_from_the_theme(self):
        css = re.sub(r"/\*.*?\*/", "", (server.SITE / "paineis.css").read_text(encoding="utf-8"), flags=re.S)
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,8}\b|(?:rgba?|hsla?)\(\s*[\d.][^)]*\)|:\s*(?:white|black)\b", css), [])
        defined = set(re.findall(r"(--[\w-]+)\s*:", css + (server.SITE / "app.css").read_text(encoding="utf-8")))
        script = (server.SITE / "paineis.js").read_text(encoding="utf-8")
        self.assertEqual({name for name in re.findall(r"var\((--[\w-]+)\)", css) if name not in defined and name not in script}, set())


if __name__ == "__main__":
    unittest.main()
