"""A leitura pesada das telas é feita uma vez e só se repete quando a origem muda: aqui se contam leituras."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tasks_runtime import decision_alert, screen_cache, server, steady
from tasks_runtime.store import TaskStore, scaffold


class ScreenCacheTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.mark, self.reads = Path(folder.name), "a", 0
        self.release = threading.Event()
        self.release.set()

    def cache(self):
        return screen_cache.ScreenCache(self.folder, wait=5)

    def build(self):
        self.release.wait(5)
        self.reads += 1
        return dict(leitura=self.reads)

    def get(self, cache):
        return cache.get("tela", lambda: self.mark, self.build)

    def test_the_source_is_read_again_only_when_it_changes(self):
        cache = self.cache()
        self.assertEqual([self.get(cache)["leitura"] for _ in range(3)], [1, 1, 1])
        self.mark = "b"
        self.assertEqual((self.get(cache)["leitura"], self.get(cache)["leitura"], self.reads), (2, 2, 2))

    def test_a_costly_read_rests_before_being_repeated(self):
        cache, clock = self.cache(), [1000.0]
        def costly():
            clock[0] += 3  # três segundos de leitura
            return self.build()
        with patch.object(screen_cache.time, "time", lambda: clock[0]):
            read = lambda: cache.get("tela", lambda: self.mark, costly)["leitura"]
            self.assertEqual(read(), 1)
            self.mark, clock[0] = "b", clock[0] + 10
            self.assertEqual(read(), 1)  # mudou, mas ainda descansa
            clock[0] += 20
            with patch.object(screen_cache.time, "sleep", lambda seconds: None):
                self.assertEqual(read(), 2)

    def test_requests_at_the_same_time_wait_for_one_read(self):
        cache, answers = self.cache(), []
        self.release.clear()
        threads = [threading.Thread(target=lambda: answers.append(self.get(cache))) for _ in range(5)]
        for thread in threads:
            thread.start()
        self.release.set()
        for thread in threads:
            thread.join(10)
        self.assertEqual((len(answers), self.reads), (5, 1))

    def test_after_a_restart_the_last_read_comes_at_once_and_is_refreshed_behind(self):
        self.get(self.cache())
        self.mark = "b"
        self.release.clear()
        cache = screen_cache.ScreenCache(self.folder, wait=0.05)
        old = self.get(cache)
        self.assertEqual((old["leitura"], old["atualizando"], bool(old["lido_em"])), (1, True, True))
        self.release.set()
        cache.wait = 5
        new = self.get(cache)
        self.assertEqual((new["leitura"], new["atualizando"], self.reads), (2, False, 2))

    def test_what_the_person_writes_is_read_anew(self):
        cache = self.cache()
        self.get(cache)
        cache.drop("tela")
        self.assertEqual(self.get(cache)["leitura"], 2)

    def test_a_read_held_by_the_rest_is_reported_as_still_to_update(self):
        cache, clock = self.cache(), [1000.0]
        def costly():
            clock[0] += 3
            return self.build()
        with patch.object(screen_cache.time, "time", lambda: clock[0]):
            read = lambda: cache.get("tela", lambda: self.mark, costly)
            self.assertFalse(read()["atualizando"])
            self.assertFalse(read()["atualizando"])  # marca conferida e igual: está em dia
            self.mark = "b"
            self.assertEqual((read()["leitura"], read()["atualizando"]), (1, True))
            clock[0] += screen_cache.REST_MAX + 1  # dez vezes o custo seriam 30 s: o teto solta antes
            with patch.object(screen_cache.time, "sleep", lambda seconds: None):
                self.assertEqual((read()["leitura"], read()["atualizando"]), (2, False))

    def test_a_failed_reread_shows_the_old_value_and_says_so(self):
        cache = self.cache()
        first = self.get(cache)
        def broken():
            raise OSError("disco")
        self.mark = "b"
        answer = cache.get("tela", lambda: self.mark, broken)
        self.assertEqual((answer["leitura"], answer["lido_em"], answer["falhou"]), (1, first["lido_em"], True))
        self.assertEqual((self.get(cache)["leitura"], self.get(cache)["falhou"]), (2, False))


class DecisionsMarkTest(unittest.TestCase):
    def test_an_answer_saved_by_the_terminal_changes_the_mark(self):
        with tempfile.TemporaryDirectory() as folder:
            board = server.Board.__new__(server.Board)
            board.store, board.cfg, marks = SimpleNamespace(root=Path(folder)), {}, []
            board.screens = SimpleNamespace(get=lambda name, mark, build, wait=None: marks.append(mark()))
            board.steady = steady.Steady(folder)
            board.fingerprint = lambda: "quadro"
            board.screen("decisoes")
            (Path(folder) / "local").mkdir()
            (Path(folder) / "local" / "decisoes.json").write_text('{"a": {"marca": "resolvida"}}', encoding="utf-8")
            board.screen("decisoes")
            self.assertNotEqual(marks[0], marks[1])

    def test_the_watcher_drops_the_stored_decisions_when_the_list_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            scaffold(Path(folder))
            dropped, items = [], [dict(chave="a", marca=None, chat=None, origem="fila", em="")]
            watch = decision_alert.Watch(TaskStore(Path(folder)), {}, "u", changed=lambda: dropped.append(1))
            chat = dict(chave="b", marca=None, chat=None, origem="chat", em="", nome="n", resumo="r")
            with patch("tasks_runtime.decisions.overview", side_effect=lambda *a, **k: dict(decisoes=list(items))), \
                    patch("tasks_runtime.accounts.notify"):
                watch.tick()
                items.append(chat)
                watch.tick()
                watch.tick()
                items.remove(chat)  # respondida no chat
                watch.tick()
            self.assertEqual(len(dropped), 2)


class ToComeTest(unittest.TestCase):
    def test_what_already_runs_or_ended_is_not_listed_to_come(self):
        board = server.Board.__new__(server.Board)
        board.cfg = {}
        board.screen = lambda name: dict(duelos=[dict(id="a", situacao="rodando"), dict(id="b", situacao="terminado")])
        texts = {key: dict(id=key, situacao="a seguir") for key in "abc"}
        with patch.object(server, "duel_texts", return_value=texts):
            self.assertEqual([item["id"] for item in board.tests()["a_seguir"]], ["c"])


class WarmTest(unittest.TestCase):
    def test_only_screens_opened_before_are_read_at_start(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = screen_cache.ScreenCache(Path(folder), "a")
            board = server.Board.__new__(server.Board)
            board.screens, asked = cache, []
            board.store, board.cfg = SimpleNamespace(root=Path(folder)), {}
            board.screen = asked.append
            board.warm()
            self.assertEqual(asked, [])
            cache.get(server.SCREENS[0], lambda: "m", dict)
            board.warm()
            self.assertEqual(asked, [server.SCREENS[0]])

if __name__ == "__main__":
    unittest.main()
