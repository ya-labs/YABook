import base64
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import materials
from tasks_runtime.commands import Tasks, sync
from tasks_runtime.store import ATTRIBUTES, TaskStore, scaffold
from test_tasks_store import GIT_ENV


class AttachmentSyncTest(unittest.TestCase):
    """Duas máquinas com o mesmo repositório; a de casa converte LF em CRLF, como o Git do Windows."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, GIT_ENV)
        env.start()
        self.addCleanup(env.stop)
        self.base = Path(temp.name)
        self.work, self.home = self.base / "trabalho", self.base / "casa"
        scaffold(self.work)
        (self.work / ".gitattributes").unlink()  # base criada antes da regra
        self.git(self.base, "init", "-q", "--bare", "-b", "main", "remoto.git")
        self.git(self.work, "init", "-q", "-b", "main")
        self.git(self.work, "remote", "add", "origin", str(self.base / "remoto.git"))

    def git(self, cwd, *args):
        return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout

    def publish(self, root):
        """Publica como a versão antiga, sem criar a regra dos anexos."""
        self.git(root, "add", "-A")
        self.git(root, "commit", "-q", "-m", "dados")
        self.git(root, "push", "-q", "-u", "origin", "main")

    def clone(self):
        self.git(self.base, "clone", "-q", "-c", "core.autocrlf=true", "remoto.git", "casa")

    def attach(self, root, title, name, raw):
        tasks = Tasks(TaskStore(root), dict(machine=root.name))
        task = tasks.add("tarefa", title)["id"]
        tasks.update_materials(task, uploads=[dict(nome=name, base64=base64.b64encode(raw).decode(), local=False)])
        return task

    def read(self, root, task):
        store = TaskStore(root)
        item = store.get(task)["data"]["anexos"][0]
        return item["nome"], materials.read_attachment(store, {}, task, item["id"])[1]

    def disk(self, root, task):
        return next((root / "anexos-tasks" / task).iterdir()).read_bytes()

    def test_existing_repositories_gain_the_rule_and_open_attachments_on_both_sides(self):
        old = self.attach(self.work, "Antiga", "a.md", b"um\ndois\n")
        self.publish(self.work)
        self.clone()
        self.assertEqual(self.disk(self.home, old), b"um\r\ndois\r\n")  # o Git converteu
        self.assertEqual(self.read(self.home, old), ("a.md", b"um\ndois\n"))
        new = self.attach(self.work, "Nova", "b.md", b"tres\n")
        sync(self.work)
        self.assertEqual((self.work / ".gitattributes").read_text(encoding="utf-8"), ATTRIBUTES)
        sync(self.home)
        self.assertEqual(self.disk(self.home, new), b"tres\n")  # a regra vale já no mesmo pull
        windows = self.attach(self.home, "De casa", "c.md", b"quatro\r\n")
        sync(self.home)
        sync(self.work)
        self.assertEqual(self.disk(self.work, windows), b"quatro\r\n")
        for root in (self.work, self.home):
            self.assertEqual([self.read(root, task) for task in (old, new, windows)],
                             [("a.md", b"um\ndois\n"), ("b.md", b"tres\n"), ("c.md", b"quatro\r\n")])
            self.assertEqual(self.git(root, "status", "--porcelain"), "")

    def test_renumbered_context_reaches_the_other_machine(self):
        self.attach(self.work, "Base", "a.md", b"a")
        sync(self.work)
        self.clone()
        with patch("tasks_runtime.store.now", lambda: "2026-12-01T10:00:00-03:00"):
            Tasks(TaskStore(self.home), dict(machine="casa")).add("tarefa", "Primeira a nascer")
        sync(self.home)
        epic = self.attach(self.work, "Nasceu depois", "contexto-2.md", b"# Contexto\n")
        self.assertEqual(sync(self.work)["renumeradas"], [dict(id=epic, numero=3, anterior=2)])
        sync(self.home)
        for root in (self.work, self.home):
            self.assertEqual(self.read(root, epic), ("contexto-3.md", b"# Contexto\n"))
            self.assertEqual(len(list((root / "anexos-tasks" / epic).iterdir())), 1)
            self.assertEqual(self.git(root, "status", "--porcelain"), "")

    def test_rule_preserves_existing_attributes(self):
        path = self.work / ".gitattributes"
        path.write_text("*.md text", encoding="utf-8")
        scaffold(self.work)
        scaffold(self.work)
        self.assertEqual(path.read_text(encoding="utf-8"), "*.md text\n" + ATTRIBUTES)


if __name__ == "__main__":
    unittest.main()
