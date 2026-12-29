"""Leitura do quadro com o Git juntando as tarefas de dois computadores: conflito de verdade, servidor de verdade, sem rede."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import commands, server, steady, sync_data
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV

CARD = "issue-agenda"
REMOTE = "../remoto"


class MergeReadingTest(unittest.TestCase):
    @staticmethod
    def git(directory, *args):
        return subprocess.run(["git", "-C", str(directory), *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout

    @classmethod
    def setUpClass(cls):
        """Monta os dois clones uma vez; cada teste usa uma cópia, com o remoto em caminho relativo."""
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(tmp.cleanup)
        for item in (patch.dict(os.environ, GIT_ENV, YABOOK_CONFIG=str(Path(tmp.name) / "config.json")), patch("tasks_runtime.remote.url", return_value=REMOTE)):
            item.start()
            cls.addClassCleanup(item.stop)
        cls.model = Path(tmp.name) / "modelo"
        home, work = cls.model / "casa", cls.model / "trabalho"
        scaffold(home)
        Tasks(TaskStore(home), {}).add("issue", "Agenda")
        cls.git(cls.model, "init", "-q", "--bare", "-b", "main", "remoto")
        cls.git(home, "init", "-q", "-b", "main")
        cls.git(home, "remote", "add", "origin", REMOTE)
        cls.git(home, "add", "-A")
        cls.git(home, "commit", "-qm", "inicio")
        cls.git(home, "push", "-q", "-u", "origin", "main")
        shutil.copytree(home, work)
        Tasks(TaskStore(work), {}).edit(CARD, append="Feito no trabalho.")
        commands.sync(work, repository="org/tarefas")
        Tasks(TaskStore(home), {}).edit(CARD, append="Feito em casa.")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name) / "base"
        shutil.copytree(self.model, base)
        self.home = base / "casa"
        self.server = server.make_server(TaskStore(self.home), dict(machine="casa"), port=0, poll_seconds=0.05)
        self.handler = self.server.RequestHandlerClass
        server.start_background(self.server)
        self.addCleanup(self.close)

    def close(self):
        self.server.stopping = True
        self.server.shutdown()
        self.server.server_close()

    def get(self, path, token=True):
        request = urllib.request.Request("http://127.0.0.1:%d%s" % (self.server.server_address[1], path),
                                         headers={"X-YABook-Token": self.handler.token} if token else {})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.load(error)

    def merging(self, action):
        """Sincroniza e roda `action` com o conflito aberto na pasta, antes de o Tasks resolver."""
        real, seen = sync_data.merge_conflicts, []

        def merge(root, git):
            seen.append((self.home / "tarefas" / (CARD + ".md")).read_text(encoding="utf-8"))
            action()
            return real(root, git)
        with patch.object(sync_data, "merge_conflicts", merge):
            commands.sync(self.home, repository="org/tarefas")
        self.assertIn("<<<<<<<", seen[0])

    def test_reading_during_the_merge_never_fails_and_catches_up_after_it(self):
        paths = ["/api/estado", "/api/lembretes", "/api/tarefa/" + CARD, "/api/historico"]
        before = {path: self.get(path) for path in paths}
        during, late = {}, []
        waiting = threading.Thread(target=lambda: late.append(self.get("/api/tarefa/%s?novo=1" % CARD)))  # sem nada guardado: espera

        def action():
            during.update({path: self.get(path) for path in paths})
            waiting.start()
            time.sleep(0.3)
            self.assertEqual(late, [])
        self.merging(action)
        waiting.join(30)
        self.assertEqual(during, before)
        for status, card in (late[0], self.get("/api/tarefa/" + CARD)):
            self.assertEqual(status, 200)
            for text in ("Feito no trabalho.", "Feito em casa."):
                self.assertIn(text, card["body"])

    def test_the_page_is_told_to_read_again_when_the_merge_ends(self):
        self.get("/api/estado")
        events, stream = [], urllib.request.urlopen("http://127.0.0.1:%d/api/stream" % self.server.server_address[1], timeout=30)
        self.assertEqual(stream.readline(), b"event: pronto\n")

        def listen():
            for line in stream:
                if line == b"event: mudou\n":
                    events.append(self.handler.board.steady.merging())
                    return
        thread = threading.Thread(target=listen)
        thread.start()

        def action():
            self.get("/api/estado")
            time.sleep(0.3)
            self.assertEqual(events, [])
        self.merging(action)
        thread.join(30)
        stream.close()
        self.assertEqual(events, [False])

    def test_a_kept_answer_never_reaches_who_has_no_token(self):
        path = "/api/testes"
        self.handler.board.tests = lambda: dict(duelos=[])
        self.assertEqual(self.get(path)[0], 200)
        (self.home / ".git" / "MERGE_HEAD").write_text("x", encoding="utf-8")
        self.assertEqual(self.get(path)[0], 200)
        with patch.object(steady, "WAIT", 0.1):
            self.assertEqual(self.get(path, token=False)[0], 403)

    def test_a_broken_card_without_a_merge_still_shows_the_error(self):
        self.assertEqual(self.get("/api/estado")[0], 200)
        (self.home / "tarefas" / "issue-ruim.md").write_text("---\nid: issue-ruim\n<<<<<<< HEAD\n---\n", encoding="utf-8")
        status, answer = self.get("/api/estado")
        self.assertEqual(status, 400)
        self.assertIn("Esperado `chave: valor`", answer["error"])

    def test_a_stopped_merge_goes_back_to_what_is_on_disk(self):
        self.get("/api/tarefa/" + CARD)
        mark = self.home / ".git" / "MERGE_HEAD"
        mark.write_text("x", encoding="utf-8")
        old = time.time() - steady.STOPPED - 5
        os.utime(mark, (old, old))
        Tasks(TaskStore(self.home), {}).edit(CARD, append="Depois da parada.")
        self.assertIn("Depois da parada.", self.get("/api/tarefa/" + CARD)[1]["body"])
        (self.home / "tarefas" / "issue-ruim.md").write_text("---\n<<<<<<< HEAD\n---\n", encoding="utf-8")
        status, card = self.get("/api/tarefa/" + CARD)  # com arquivo em conflito, vale a última leitura boa
        self.assertEqual((status, "Depois da parada." in card["body"]), (200, True))

    def test_what_the_person_saves_is_never_hidden_by_a_kept_answer(self):
        self.get("/api/estado")
        board = self.handler.board
        self.assertTrue(board.steady._kept)
        board.forget_shared()
        self.assertFalse(board.steady._kept)

    def test_a_file_that_vanishes_between_the_listing_and_the_reading_is_read_again(self):
        store, real, tries = TaskStore(self.home), TaskStore._stamps, []

        def stamps(self):
            tries.append(1)
            if len(tries) == 1:
                raise FileNotFoundError("sumiu")
            return real(self)
        with patch.object(TaskStore, "_stamps", stamps):
            self.assertEqual(len(store.list()), 1)
        self.assertEqual(len(tries), 2)

    def test_kept_answers_have_a_limit(self):
        firm = steady.Steady(self.home)
        with patch.object(steady, "KEPT_BYTES", 10):
            for name in "abc":
                firm.read(lambda: (200, b"12345"), name)
        self.assertEqual((list(firm._kept), firm._size), (["b", "c"], 10))


if __name__ == "__main__":
    unittest.main()
