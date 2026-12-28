"""O servidor do quadro devolve a memória livre ao Linux e não muda nada nos outros sistemas (#1091)."""
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from tasks_runtime import freed_memory, server
from tasks_runtime.store import TaskStore, scaffold

# Várias threads juntas alocam pedaços pequenos e soltam quase tudo: sem a devolução, cerca de 126 MB ficam no processo.
GROWTH = """
import sys, threading
sys.path.insert(0, sys.argv[1])
from tasks_runtime import freed_memory
def rss():
    return int(next(line for line in open("/proc/self/status") if line.startswith("VmRSS")).split()[1]) / 1024
libc = freed_memory.library()
freed_memory.limit(libc)
kept, gate = [], threading.Barrier(8)
def work():
    gate.wait()
    blocks = [bytes(2000) for _ in range(8000)]
    gate.wait()
    kept.append(blocks[-1])
start = rss()
threads = [threading.Thread(target=work) for _ in range(8)]
[thread.start() for thread in threads]; [thread.join() for thread in threads]
libc.malloc_trim(0)
print(rss() - start)
"""


class FreedMemoryTest(unittest.TestCase):
    def test_other_systems_change_nothing(self):
        with patch.object(sys, "platform", "win32"):
            self.assertIsNone(freed_memory.library())
        with patch.object(sys, "platform", "linux"), patch.object(freed_memory.ctypes, "CDLL", side_effect=OSError):
            self.assertIsNone(freed_memory.library())
        freed_memory.limit(None)
        freed_memory.run(None, types.SimpleNamespace(), every=60)  # volta na hora, sem esperar

    def test_returns_the_memory_until_the_server_stops(self):
        board, libc = types.SimpleNamespace(stopping=False), Mock()

        def trim(_):
            board.stopping = libc.malloc_trim.call_count == 3

        libc.malloc_trim.side_effect = trim
        released = Mock(side_effect=lambda: self.assertEqual(released.call_count, libc.malloc_trim.call_count + 1))  # solta antes
        freed_memory.run(libc, board, every=0, release=released)
        self.assertEqual((libc.malloc_trim.call_count, released.call_count), (3, 3))

    def test_the_board_limits_before_answering_and_starts_the_return(self):
        with tempfile.TemporaryDirectory() as folder:
            scaffold(Path(folder) / "dados")
            store, order, returned, libc = TaskStore(Path(folder) / "dados"), [], threading.Event(), Mock()
            make = server.make_server

            def made(*args, **kwargs):
                order.append("servidor")
                found = make(store, {}, port=0)
                found.serve_forever = lambda: returned.wait(5)
                return found

            with patch.object(freed_memory, "library", return_value=libc), patch.object(server, "make_server", made), \
                    patch.object(freed_memory, "limit", lambda found: order.append(found)), \
                    patch.object(freed_memory, "run", lambda *args, release: (order.extend([args[0], release]), returned.set())), \
                    patch("builtins.print"):
                server.serve(store, {})
            self.assertEqual(order, [libc, "servidor", libc, store.release])

    @unittest.skipUnless(freed_memory.library(), "só a glibc cria uma área por thread")
    def test_memory_freed_by_the_threads_goes_back_to_the_system(self):
        found = subprocess.run([sys.executable, "-c", GROWTH, str(SCRIPTS)], capture_output=True, text=True, timeout=60)
        self.assertEqual(found.returncode, 0, found.stderr)
        self.assertLess(float(found.stdout), 40)  # as threads usaram cerca de 128 MB


if __name__ == "__main__":
    unittest.main()
