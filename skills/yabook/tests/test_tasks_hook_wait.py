"""O hook espera a trava uma vez só no total e registra o que deixou de gravar (#979)."""
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import yabook_hook as hook  # noqa: E402
from tasks_runtime import capture  # noqa: E402
from tasks_runtime.store import data_lock  # noqa: E402


class HookWaitTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        held, self.release = threading.Event(), threading.Event()

        def hold():
            with data_lock(self.root):
                held.set()
                self.release.wait(30)

        thread = threading.Thread(target=hold)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.release.set)
        held.wait(10)

    def test_the_wait_is_one_deadline_for_the_whole_hook(self):
        from tasks_runtime.store import TaskStore

        def run(event, age):
            for _ in range(3):
                with self.assertRaises(BlockingIOError):
                    with TaskStore(self.root).lock(hook.lock_wait()):
                        pass
            return {}, []

        started = time.monotonic()
        with patch.object(hook, "respond", run), patch.object(hook, "LOCK_WAIT", 1), patch.object(hook, "leave"):
            hook.main([], io.StringIO(json.dumps(dict(hook_event_name="Stop", session_id="s"))))
        self.assertLess(time.monotonic() - started, 2)
        self.assertIsNone(hook.lock_wait())

    def test_what_was_not_written_is_recorded(self):
        rows = []

        def busy(*args):
            with data_lock(self.root, 0.1):
                pass

        record = lambda name, chars, **details: rows.append((name, details.get("result")))
        with patch.object(hook, "record_stats", record), patch.object(hook, "config", return_value=dict(tasks=dict(root="x"))), \
                patch.object(capture, "work", busy):
            hook.tasks_capture("work", "s")
        self.assertEqual(rows, [("tasks.work", "trava_ocupada")])
        rows.clear()
        with patch.object(hook, "record_stats", record), patch.object(hook, "run", side_effect=BlockingIOError("em uso")):
            hook.main([], io.StringIO(json.dumps(dict(hook_event_name="Stop", session_id="s"))))
        self.assertIn(("TravaOcupada", "trava_ocupada"), rows)


if __name__ == "__main__":
    unittest.main()
