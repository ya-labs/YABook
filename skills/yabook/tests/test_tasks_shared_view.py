"""A cópia dividida dos cards: uma leitura para quem lê junto, sempre em dia e sem ninguém alterar (#1093)."""
import os
import pickle
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import authors, rounds, server, store as store_module
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold


class SharedViewTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root)
        self.tasks = Tasks(self.store, dict(machine="casa"))
        epic = self.tasks.add("projeto", "Reforma", nivel="epico", projeto="2468", coluna="andamento")["id"]
        self.ids = [self.tasks.add("tarefa", "Card %d" % n, pai=epic, nivel="historia", coluna="andamento")["id"] for n in range(3)]
        self.tasks.ask("Qual a cor?", self.ids[0])
        self.age()

    def age(self, *names, seconds=60):
        """O arquivo recém-gravado é sempre relido; aqui ele já não é."""
        for path in (self.root / "tarefas").glob("*.md"):
            if not names or path.stem in names:
                stamp = time.time() - seconds
                os.utime(path, (stamp, stamp))

    def by_id(self, tasks):
        return {task["data"]["id"]: task for task in tasks}

    def test_readers_share_the_same_objects_and_writers_get_their_own(self):
        first, second, own = self.by_id(self.store.view()), self.by_id(self.store.view()), self.by_id(self.store.list())
        self.assertEqual(first, own)
        for identifier in first:
            self.assertIs(first[identifier], second[identifier])
            self.assertIsNot(first[identifier]["data"], own[identifier]["data"])
        own[self.ids[0]]["data"]["titulo"] = "Outro"
        self.assertEqual(self.by_id(self.store.view())[self.ids[0]]["data"]["titulo"], "Card 0")

    def test_only_the_changed_card_is_read_again(self):
        before = self.by_id(self.store.view())
        self.tasks.edit(self.ids[1], dict(titulo="Novo título"))
        self.age(self.ids[1], seconds=30)
        with patch.object(store_module, "read_text", wraps=store_module.read_text) as read:
            after = self.by_id(self.store.view())
        self.assertEqual([call.args[0].stem for call in read.call_args_list], [self.ids[1]])
        self.assertEqual(after[self.ids[1]]["data"]["titulo"], "Novo título")
        self.assertEqual(before[self.ids[1]]["data"]["titulo"], "Card 1")  # quem já lia não vê a troca no meio
        self.assertIs(before[self.ids[0]], after[self.ids[0]])

    def test_a_card_just_written_and_a_removed_one_are_never_stale(self):
        self.store.view()
        path = self.store.path(self.ids[2])
        stamp = time.time_ns()
        for title in ("Um", "Do"):  # mesmo tamanho e mesma hora: a marca não muda
            path.write_text(path.read_text(encoding="utf-8").replace("Card 2", title).replace("Um", title), encoding="utf-8")
            os.utime(path, ns=(stamp, stamp))
            self.assertEqual(self.by_id(self.store.view())[self.ids[2]]["data"]["titulo"], title)
        path.unlink()
        self.assertNotIn(self.ids[2], self.by_id(self.store.view()))

    def test_release_drops_the_copy_without_hurting_who_still_reads(self):
        kept = self.by_id(self.store.view())
        self.store.release()
        again = self.by_id(self.store.view())
        self.assertEqual(kept, again)
        self.assertIsNot(kept[self.ids[0]], again[self.ids[0]])

    def test_readers_arriving_together_read_the_files_once(self):
        fresh, gate, found = TaskStore(self.root), threading.Barrier(6), []
        with patch.object(store_module, "read_text", wraps=store_module.read_text) as read:
            def work():
                gate.wait()
                found.append(len(fresh.view()))
            threads = [threading.Thread(target=work) for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(found, [5] * 6)
        self.assertEqual(read.call_count, 5)

    def test_no_screen_changes_the_shared_copy(self):
        board = server.Board(self.store, dict(machine="casa"))
        before = pickle.dumps(self.store.view())
        shared = self.store.view()
        board.state(), board.reminders(), board.activity(), board.agent_list(), board.week(), board.task(self.ids[0])
        for name in server.SCREENS:
            board.reading(name)()
        self.assertIs(self.store.view()[0], shared[0])
        self.assertEqual(pickle.dumps(shared), before)

    def test_tail_of_a_conversation_keeps_the_same_lines(self):
        path = self.root / "conversa.jsonl"
        text = "primeira ção\n" + "segunda \u2028 com 🙂\n\n" + "última sem fim"
        path.write_bytes(text.encode() + b"\xe7\nfim")
        whole = (text.encode() + b"\xe7\nfim").decode("utf-8", errors="replace")
        self.assertEqual(rounds._lines(path, None), whole.split("\n"))
        self.assertEqual(rounds._lines(path, 12), path.read_bytes()[-12:].decode("utf-8", errors="replace").split("\n")[1:])

    def test_history_is_searched_in_blocks_without_losing_a_line(self):
        path = self.root / "historico.jsonl"
        rows = [b"%d alvo " % n + b"x" * (n * 7 % 23) if n % 3 else b"%d outra" % n for n in range(60)]
        rows.append(b"60 alvo ainda sendo escrita")
        path.write_bytes(b"\n".join(rows))
        data = path.read_bytes()
        end = data.rindex(b"\n") + 1
        for block in (1, 5, 16, 64, 10 ** 6):  # a palavra e a linha caem cortadas em todo lugar
            for start in (0, data.index(b"\n", 200) + 1):
                expected = [(data.index(row + b"\n", start), row) for row in data[start:end].split(b"\n") if b"alvo" in row]
                with patch.object(authors, "BLOCK", block), path.open("rb") as handle:
                    self.assertEqual(list(authors._rows(handle, b"alvo", start)), [*expected, (end, None)])


if __name__ == "__main__":
    unittest.main()
