"""A leitura pesada das telas é feita uma vez e só se repete quando a origem muda: aqui se contam leituras."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from tasks_runtime import screen_cache, server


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
            self.mark, clock[0] = "b", clock[0] + 20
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


class WarmTest(unittest.TestCase):
    def test_only_screens_opened_before_are_read_at_start(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = screen_cache.ScreenCache(Path(folder), "a")
            board = server.Board.__new__(server.Board)
            board.screens, asked = cache, []
            board.screen = asked.append
            board.warm()
            self.assertEqual(asked, [])
            cache.get(server.SCREENS[0], lambda: "m", dict)
            board.warm()
            self.assertEqual(asked, [server.SCREENS[0]])

if __name__ == "__main__":
    unittest.main()
