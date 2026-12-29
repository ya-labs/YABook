"""A resposta pesada do quadro é contada uma vez para quem pede junto e nunca sai velha depois de uma mudança (#1085)."""
import datetime
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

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
        return json.loads(self.board.shared("tela", lambda: (self.mark, 0), self.build, **options))["conta"]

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

    def test_only_a_few_answers_are_kept_and_a_lock_in_use_stays(self):
        self.release.clear()
        thread = threading.Thread(target=self.ask)
        thread.start()
        while "tela" not in self.board._slots:
            time.sleep(0.01)
        for number in range(3 * server.KEPT_ANSWERS):
            self.board.shared("metricas %d" % number, lambda: ("a", 0), dict)
        self.assertIn("tela", self.board._slots)
        self.assertLessEqual(len(self.board._slots), server.KEPT_ANSWERS + 1)
        self.release.set()
        thread.join(10)


class RouteMarkTest(unittest.TestCase):
    """Cada rota guardada conta de novo, no pedido seguinte, quando muda o que ela lê."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        root = self.home / "dados"
        scaffold(root)
        (self.home / "confidencial" / "tarefas").mkdir(parents=True)
        (self.home / "termos.txt").write_text("outracoisa\n", encoding="utf-8")
        for item in (patch.object(Path, "home", return_value=self.home),
                     patch.dict(os.environ, dict(CLAUDE_CONFIG_DIR=str(self.home / ".claude"), CODEX_HOME=str(self.home / ".codex")))):
            item.start()
            self.addCleanup(item.stop)
        self.cfg = dict(machine="casa", confidential=str(self.home / "confidencial"), terms=str(self.home / "termos.txt"),
                        fila=str(self.home / "fila"))
        self.tasks = Tasks(TaskStore(root), dict(machine="casa"))
        running = server.make_server(TaskStore(root, ["outracoisa"]), self.cfg, port=0)
        self.addCleanup(running.server_close)
        server.start_background(running)
        self.addCleanup(running.shutdown)
        self.board, self.token = running.RequestHandlerClass.board, running.RequestHandlerClass.token
        self.url = "http://127.0.0.1:%d/api/" % running.server_address[1]
        self.settle()

    def ask(self, route):
        request = urllib.request.Request(self.url + route, headers={"X-YABook-Token": self.token})
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)

    def settle(self):
        """Envelhece o que já foi gravado, para a resposta poder ficar guardada."""
        past = time.time() - 60
        for path in [*self.board.store.root.rglob("*"), *(self.home / "confidencial").rglob("*"), self.home / "confidencial"]:
            os.utime(path, (past, past))

    def counted(self, name):
        """Troca a conta da rota por um contador: o que se testa é a marca."""
        count = []
        mocked = patch.object(self.board, name, lambda *args, **kwargs: count.append(1) or dict(conta=len(count)))
        mocked.start()
        self.addCleanup(mocked.stop)

    def write(self, relative, text="{}"):
        path = self.board.store.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")

    def card(self, **extra):
        return self.tasks.add("tarefa", "Pintar a placa", coluna="andamento", **extra)["id"]

    def test_state_sees_a_new_restricted_term_on_the_next_request(self):
        identifier = self.card()
        from tasks_runtime import fronts
        fronts.define(TaskStore(self.board.store.root), "Placas", plan=dict(cards=[identifier]))
        self.settle()
        self.assertEqual(self.ask("estado")["mapa_ocultos"], [])
        (self.home / "termos.txt").write_text("outracoisa\nplaca\n", encoding="utf-8")
        self.ask("tela-agentes/esperas")
        self.assertEqual(len(self.ask("estado")["mapa_ocultos"]), 1, identifier)

    def test_state_sees_a_complement_created_in_the_confidential_base(self):
        identifier = self.card()
        self.settle()
        self.assertNotIn("confidencial", self.ask("estado")["tarefas"][0])
        (self.home / "confidencial" / "tarefas" / (identifier + ".md")).write_text("x", encoding="utf-8")
        self.assertEqual(self.ask("estado")["tarefas"][0]["confidencial"], "disponivel")

    def test_state_does_not_keep_an_answer_about_a_file_just_written(self):
        identifier = self.card()
        path = self.board.store.root / "tarefas" / (identifier + ".md")
        stamp = time.time()
        os.utime(path, (stamp, stamp))
        self.assertEqual(self.ask("estado")["tarefas"][0]["titulo"], "Pintar a placa")
        path.write_bytes(path.read_bytes().replace(b"Pintar a placa", b"Pintar a porta"))  # mesmo tamanho e mesma data
        os.utime(path, (stamp, stamp))
        self.assertEqual(self.ask("estado")["tarefas"][0]["titulo"], "Pintar a porta")

    def test_metrics_are_counted_again_when_the_flow_summary_changes(self):
        self.counted("metrics")
        self.assertEqual([self.ask("metricas")["conta"], self.ask("metricas")["conta"]], [1, 1])
        self.write("metricas/fluxo.json")
        self.assertEqual(self.ask("metricas")["conta"], 2)

    def test_a_file_dated_in_the_future_does_not_turn_off_the_reuse(self):
        identifier = self.card()
        path = self.board.store.root / "tarefas" / (identifier + ".md")
        self.settle()
        later = time.time() + 3600
        os.utime(path, (later, later))
        self.counted("state")
        self.assertEqual([self.ask("estado")["conta"], self.ask("estado")["conta"]], [1, 1])
        self.write("anotacoes/nova.md", "x")  # o recém-gravado continua protegido
        self.assertEqual([self.ask("estado")["conta"], self.ask("estado")["conta"]], [2, 3])

    def test_the_queue_is_counted_again_when_a_turn_or_a_card_changes(self):
        self.counted("working")
        first = self.ask("fila")["agora"]["conta"]
        self.assertEqual(self.ask("fila")["agora"]["conta"], first)
        self.write("local/turnos/x.json")
        self.assertEqual(self.ask("fila")["agora"]["conta"], first + 1)
        self.card()
        self.assertEqual(self.ask("fila")["agora"]["conta"], first + 2)

    def test_conversations_are_counted_again_when_a_round_or_a_card_changes(self):
        self.counted("activity")
        self.assertEqual([self.ask("conversas")["conta"], self.ask("conversas")["conta"]], [1, 1])
        self.card()
        self.assertEqual(self.ask("conversas")["conta"], 2)
        self.write("rodadas/x/casa.jsonl")
        self.assertEqual(self.ask("conversas")["conta"], 3)

    def test_metrics_are_counted_again_when_a_summary_a_round_or_the_day_changes(self):
        self.counted("metrics")
        self.assertEqual([self.ask("metricas")["conta"], self.ask("metricas")["conta"]], [1, 1])
        self.write("metricas/resumo-casa.jsonl")
        self.assertEqual(self.ask("metricas")["conta"], 2)
        self.write("rodadas/x/casa.jsonl")
        self.assertEqual(self.ask("metricas")["conta"], 3)
        self.settle()
        self.ask("metricas")
        count = self.ask("metricas")["conta"]
        with patch.object(server, "today", lambda: datetime.date(2099, 1, 1)):
            self.assertEqual(self.ask("metricas")["conta"], count + 1)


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
