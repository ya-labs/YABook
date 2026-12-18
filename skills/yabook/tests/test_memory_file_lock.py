import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from memory_runtime.file_lock import file_lock
from memory_runtime.core import Vault


class MemoryFileLockTest(unittest.TestCase):
    def test_read_only_snapshot_uses_existing_shared_lock(self):
        from unittest.mock import patch
        from memory_runtime import core
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(Path(directory) / "vault")
            vault.bootstrap("test")
            vault.snapshot()  # cria a trava antes da consulta
            with patch.object(core, "file_lock", wraps=core.file_lock) as lock:
                self.assertEqual(vault.snapshot(read_only=True)["metadata"]["owner"], "test")
                self.assertEqual([call.kwargs.get("shared") for call in lock.call_args_list], [True])
            if os.name != "nt":  # msvcrt não tem trava compartilhada; no POSIX, confere o flock real
                import fcntl
                with patch("fcntl.flock", wraps=fcntl.flock) as flock:
                    vault.snapshot(read_only=True)
                    self.assertEqual([call.args[1] for call in flock.call_args_list], [fcntl.LOCK_SH, fcntl.LOCK_UN])
            core.write_json(vault.root / ".yabook-local/transaction.json", {})
            with self.assertRaisesRegex(ValueError, "Transação interrompida"):
                vault.snapshot(read_only=True)

    def test_exclusive_lock_blocks_other_process_and_releases_on_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lock"
            script = ("import sys; from memory_runtime.file_lock import file_lock; "
                      "f=open(sys.argv[1], 'a'); "
                      "exec('with file_lock(f):\\n print(\\\"acquired\\\", flush=True)')")
            env = dict(os.environ, PYTHONPATH=str(SCRIPTS))
            process = None
            try:
                with path.open("a", encoding="utf-8") as stream:
                    with self.assertRaisesRegex(RuntimeError, "release"):
                        with file_lock(stream):
                            process = subprocess.Popen([sys.executable, "-c", script, str(path)],
                                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                       text=True, env=env, encoding="utf-8")
                            time.sleep(0.4)
                            self.assertIsNone(process.poll())
                            raise RuntimeError("release")
                output, error = process.communicate(timeout=10)
                self.assertEqual((process.returncode, output.strip()), (0, "acquired"), error)
            finally:
                if process and process.poll() is None:
                    process.kill()
                    process.communicate()


if __name__ == "__main__":
    unittest.main()
