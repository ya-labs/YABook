"""Trava órfã do Git dos cards (#784): gravação fora do hook, recuperação e aviso."""
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import yabook_hook as hook
from tasks_runtime import capture, commands, processes, remote, sync_worker
from tasks_runtime.store import TaskStore, atomic_write, scaffold
from test_tasks_store import GIT_ENV


def wait_for(path, seconds=15):
    limit = time.monotonic() + seconds
    while not path.exists() and time.monotonic() < limit:
        time.sleep(0.05)
    return path.exists()


class LaunchTest(unittest.TestCase):
    def test_background_work_survives_the_end_of_the_hook_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            started, done = Path(tmp, "iniciou"), Path(tmp, "terminou")
            work = ("import pathlib,sys,time;pathlib.Path(sys.argv[1]).touch();time.sleep(2);"
                    "pathlib.Path(sys.argv[2]).touch()")
            parent = ("import sys,time;sys.path.insert(0,sys.argv[1]);from background import launch;"
                      "launch([sys.executable,'-c',sys.argv[2],sys.argv[3],sys.argv[4]]);time.sleep(60)")
            process = subprocess.Popen([sys.executable, "-c", parent, str(SCRIPTS), work, str(started), str(done)],
                                       start_new_session=True)
            try:
                self.assertTrue(wait_for(started))
            finally:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
                else:
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            self.assertFalse(done.exists())
            self.assertTrue(wait_for(done), "o trabalho morreu junto com o hook")


class GitLockTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, GIT_ENV)
        env.start()
        self.addCleanup(env.stop)
        base = Path(tmp.name)
        self.root = base / "dados"
        scaffold(self.root)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(base / "remoto")], check=True)
        self.git("init", "-q", "-b", "main")
        self.git("remote", "add", "origin", str(base / "remoto"))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "inicio")
        self.git("push", "-q", "-u", "origin", "main")
        self.store = TaskStore(self.root)
        self.cfg = dict(tasks=dict(root=str(self.root), machine="casa", repository="org/tarefas"))
        self.lock = self.root / ".git" / "index.lock"

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True).stdout

    def orphan(self, age):
        self.lock.touch()
        os.utime(self.lock, (time.time() - age,) * 2)

    def test_sync_recovers_from_an_old_orphan_lock(self):
        self.orphan(commands.STALE_LOCK_SECONDS + 60)
        (self.root / "card.md").write_text("novo\n", encoding="utf-8")
        with patch.object(commands, "_git_running", return_value=False):
            result = commands.sync(self.root)
        self.assertTrue(result["trava_removida"])
        self.assertTrue(result["pushed"])
        self.assertFalse(self.lock.exists())

    def test_recent_lock_or_running_git_keeps_the_lock(self):
        for age, running in ((5, False), (commands.STALE_LOCK_SECONDS + 60, True)):
            with self.subTest(age=age, running=running), patch.object(commands, "_git_running", return_value=running):
                self.orphan(age)
                self.assertFalse(commands._clear_stale_lock(self.root))
                self.assertTrue(self.lock.exists())

    def test_deadline_keeps_the_lock_of_another_git(self):
        def slow(command, **options):
            self.lock.touch()  # o commit de outra pessoa começa enquanto o nosso comando demora
            raise subprocess.TimeoutExpired(command, 5)

        with patch.object(processes, "run", slow), self.assertRaisesRegex(ValueError, "Tempo esgotado"):
            remote.git(self.root, "fetch", timeout=5)
        self.assertTrue(self.lock.exists())

    def test_unknown_process_list_counts_as_running(self):
        with patch.object(commands.subprocess, "run", side_effect=OSError("indisponível")):
            self.assertTrue(commands._git_running())

    def test_stop_leaves_git_writes_to_the_queue(self):
        (self.root / "card.md").write_text("novo\n", encoding="utf-8")
        before = self.git("rev-parse", "HEAD")
        with patch("tasks_runtime.sync_worker.launch") as sync, patch.object(capture, "launch") as mirror:
            result = capture.stop(self.cfg)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        self.assertIn("card.md", self.git("status", "--porcelain"))
        self.assertTrue(result["push"])
        sync.assert_called_once()
        mirror.assert_called_once()

    def test_hook_reads_do_not_take_optional_locks(self):
        seen = []
        with patch.dict(os.environ), patch.object(
                hook, "run", side_effect=lambda event: seen.append(os.environ.get("GIT_OPTIONAL_LOCKS")) or {}), \
                patch.object(hook, "record_stats"), patch("sys.stdout", io.StringIO()):
            hook.main([], io.StringIO(json.dumps(dict(hook_event_name="Stop", session_id="s", cwd=str(self.root)))))
        self.assertEqual(seen, ["0"])

    def test_command_context_does_not_rewrite_the_project_index(self):
        index, card = self.root / ".git" / "index", self.root / "quadro.yml"
        (self.root / "novo.md").write_text("novo\n", encoding="utf-8")
        os.utime(card, (time.time() - 500,) * 2)  # só a data mudou: o Git tentaria atualizar o índice
        before = index.read_bytes()
        event = dict(hook_event_name="PreToolUse", session_id="s", cwd=str(self.root), tool_name="Bash",
                     tool_input=dict(command="ls"))
        config = self.root.parent / "config.json"
        config.write_text("{}", encoding="utf-8")
        with patch.dict(os.environ, YABOOK_CONFIG=str(config), YABOOK_STATE=str(self.root.parent / "estado")), \
                patch("sys.stdout", io.StringIO()) as out:
            hook.main([], io.StringIO(json.dumps(event)))
        self.assertEqual(json.loads(out.getvalue()), {})  # PreToolUse não envia o estado do Git (#841)
        self.assertEqual(index.read_bytes(), before)

    def test_notice_counts_from_the_first_unanswered_request(self):
        with patch.object(sync_worker, "launch"):
            sync_worker.schedule(self.cfg["tasks"])
            self.assertEqual(capture.sync_notice(self.cfg), "")
            pending = self.root / "local" / sync_worker.PENDING
            atomic_write(pending, str(time.time() - 3 * 3600))
            sync_worker.schedule(self.cfg["tasks"])  # novo pedido não zera a espera
            self.assertIn("sem sincronizar há 3 h", capture.sync_notice(self.cfg))
            request = sync_worker._read(self.root / "local", sync_worker.REQUEST)
            sync_worker.settle(self.store, request)
            self.assertEqual(capture.sync_notice(self.cfg), "")
            sync_worker.schedule(self.cfg["tasks"])  # depois de sincronizar, a contagem recomeça
            self.assertEqual(capture.sync_notice(self.cfg), "")


if __name__ == "__main__":
    unittest.main()
