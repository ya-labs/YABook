import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from tasks_runtime import sync_worker
from tasks_runtime.store import TaskStore, atomic_write, scaffold


class SyncWorkerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.local = self.root / "local"
        scaffold(self.root)
        self.store = TaskStore(self.root)
        atomic_write(self.local / sync_worker.REQUEST, "primeiro")

    def test_retry_preserves_pending_state_and_confirms_only_after_success(self):
        seen = []

        def sync(root, *, repository, confidential=None):
            seen.append(sync_worker.status(self.store))
            if len(seen) == 1:
                raise ValueError("offline")

        with patch.object(sync_worker, "sync", side_effect=sync), patch.object(sync_worker.time, "sleep") as sleep:
            sync_worker.work(self.store, "owner/tasks")
        self.assertEqual(seen, ["sincronizando", "sincronizando"])
        sleep.assert_any_call(sync_worker.RETRY_DELAYS[0])
        self.assertEqual(sync_worker.status(self.store), "sincronizado")

    def test_conflict_waits_for_new_request(self):
        with patch.object(sync_worker, "sync", side_effect=sync_worker.SyncConflict("conflito")) as sync:
            with patch.object(sync_worker.time, "sleep"):
                sync_worker.work(self.store, "owner/tasks")
                sync_worker.work(self.store, "owner/tasks")
            sync.assert_called_once()
        self.assertEqual(sync_worker.status(self.store), "revisao")

    def test_two_clones_share_edit_without_sending_local_files(self):
        def git(directory, *args):
            subprocess.run(["git", "-C", str(directory), *args], check=True, capture_output=True)

        remote = self.root / "remote"
        home = self.root / "home"
        work = self.root / "work"
        git(self.root, "init", "-q", "--bare", "--initial-branch=main", str(remote))
        git(self.root, "clone", "-q", str(remote), str(home))
        git(home, "config", "user.name", "Teste")
        git(home, "config", "user.email", "teste@example.invalid")
        scaffold(home)
        (home / "card.md").write_text("original\n", encoding="utf-8")
        git(home, "add", ".")
        git(home, "commit", "-qm", "original")
        git(home, "push", "-u", "origin", "main")
        git(self.root, "clone", "-q", str(remote), str(work))
        (home / "card.md").write_text("salvo em casa\n", encoding="utf-8")
        atomic_write(home / "local" / "rascunho", "apenas local")
        for root in (home, work):
            atomic_write(root / "local" / sync_worker.REQUEST, "pedido")
            with patch("tasks_runtime.remote.url", return_value=str(remote)), patch.object(sync_worker.time, "sleep"):
                sync_worker.work(TaskStore(root), "owner/tasks")
            self.assertEqual(sync_worker.status(TaskStore(root)), "sincronizado")
        self.assertEqual((work / "card.md").read_text(encoding="utf-8"), "salvo em casa\n")
        self.assertFalse((work / "local" / "rascunho").exists())

        git(work, "config", "user.name", "Teste")
        git(work, "config", "user.email", "teste@example.invalid")
        (home / "card.md").write_text("nova edição em casa\n", encoding="utf-8")
        (work / "card.md").write_text("edição concorrente no trabalho\n", encoding="utf-8")
        for root in (home, work):
            atomic_write(root / "local" / sync_worker.REQUEST, "segundo")
            with patch("tasks_runtime.remote.url", return_value=str(remote)), patch.object(sync_worker.time, "sleep"):
                sync_worker.work(TaskStore(root), "owner/tasks")
        self.assertEqual(sync_worker.status(TaskStore(work)), "revisao")
        self.assertEqual((work / "card.md").read_text(encoding="utf-8"), "edição concorrente no trabalho\n")
        self.assertFalse((work / ".git" / "rebase-merge").exists())
