"""A resposta pesada do quadro é contada uma vez para quem pede junto e nunca sai velha depois de uma mudança (#1085)."""
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import server
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold


class SharedAnswerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "dados"
        scaffold(root)
        self.board = server.Board(TaskStore(root), dict(machine="casa"))
        self.mark, self.builds = "a", 0
        self.release = threading.Event()
        self.release.set()

    def build(self):
        self.release.wait(5)
        self.builds += 1
        return dict(conta=self.builds)

    def ask(self, **options):
        return json.loads(self.board.shared("tela", lambda: self.mark, self.build, **options))["conta"]

    def test_requests_at_the_same_time_wait_for_one_build(self):
        answers = []
        self.release.clear()
        threads = [threading.Thread(target=lambda: answers.append(self.ask())) for _ in range(5)]
        for thread in threads:
            thread.start()
        self.release.set()
        for thread in threads:
            thread.join(10)
        self.assertEqual((answers, self.builds), ([1] * 5, 1))

    def test_it_is_built_again_when_the_source_changes_when_something_is_saved_and_with_age(self):
        self.assertEqual([self.ask(), self.ask()], [1, 1])
        self.mark = "b"
        self.assertEqual(self.ask(), 2)
        self.board.forget_shared()
        self.assertEqual(self.ask(), 3)
        self.assertEqual(self.ask(age=0), 4)

    def test_a_save_during_a_build_is_not_hidden_by_it(self):
        self.release.clear()
        thread = threading.Thread(target=self.ask)
        thread.start()
        self.board.forget_shared()
        self.release.set()
        thread.join(10)
        self.assertEqual(self.ask(), 2)

    def test_the_state_served_shows_a_card_written_after_the_last_request(self):
        running = server.make_server(self.board.store, dict(machine="casa"), port=0)
        self.addCleanup(running.server_close)
        server.start_background(running)
        self.addCleanup(running.shutdown)
        url = "http://127.0.0.1:%d/api/estado" % running.server_address[1]

        def titles():
            with urllib.request.urlopen(url, timeout=30) as response:
                return [item["titulo"] for item in json.load(response)["tarefas"]]
        self.assertEqual(titles(), [])
        Tasks(self.board.store, dict(machine="casa")).add("tarefa", "Pintar a placa", coluna="andamento")
        self.assertEqual(titles(), ["Pintar a placa"])


class ScanTest(unittest.TestCase):
    def test_a_data_folder_without_cards_folder_lists_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            scaffold(Path(folder))
            store = TaskStore(folder)
            tasks = Path(folder) / "tarefas"
            for path in tasks.glob("*"):
                path.unlink()
            tasks.rmdir()
            self.assertEqual(store.list(), [])


if __name__ == "__main__":
    unittest.main()
