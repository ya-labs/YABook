"""O quadro lê do disco só o que mudou: conta bytes e aberturas, com históricos inventados que crescem (#1286)."""
import builtins
import contextlib
import io
import json
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import chat_title
from tasks_runtime import agents, authors, conversations, decisions, rounds

CHAT = "11111111-2222-4333-8444-%012d"
START = 1766656800  # 25/12/2025 10:00 UTC
real_open = io.open


def stamp(minute):
    return "2025-12-25T%02d:%02d:00Z" % (10 + minute // 60, minute % 60)


def row(kind, minute, content, **extra):
    message = dict(role=kind, content=content, **extra.pop("message", {}))
    return (json.dumps(dict(type=kind, timestamp=stamp(minute), message=message, **extra), separators=(",", ":"), ensure_ascii=False) + "\n").encode()


def said(minute, text, **extra):
    return row("assistant", minute, [dict(type="text", text=text)], message=dict(stop_reason="end_turn"), **extra)


def person(minute, text, origin=True):
    return row("user", minute, text, **(dict(origin=dict(kind="human")) if origin else {}))


def command(minute, text):
    return row("assistant", minute, [dict(type="tool_use", id="t%d" % minute, name="Bash", input=dict(command=text))], message=dict(stop_reason="tool_use"))


FILLER = row("user", 0, [dict(type="tool_result", tool_use_id="x", content="ação " * 400)])


@contextlib.contextmanager
def counted():
    """{arquivo: [aberturas, bytes]} do que foi lido, por qualquer caminho do Python."""
    found = {}

    class Raw(io.FileIO):
        def readinto(self, buffer):
            size = super().readinto(buffer)
            self.seen[1] += size or 0
            return size

        def read(self, size=-1):
            data = super().read(size)
            self.seen[1] += len(data or b"")
            return data

        def readall(self):
            data = super().readall()
            self.seen[1] += len(data or b"")
            return data

    def opened(file, mode="r", buffering=-1, encoding=None, errors=None, newline=None, *rest, **options):
        if isinstance(file, int) or set(mode) - set("rbt"):
            return real_open(file, mode, buffering, encoding, errors, newline, *rest, **options)
        raw = Raw(file, "r")
        raw.seen = found.setdefault(Path(file).name, [0, 0])
        raw.seen[0] += 1
        if not buffering:
            return raw
        stream = io.BufferedReader(raw, buffering if buffering > 1 else io.DEFAULT_BUFFER_SIZE)
        return stream if "b" in mode else io.TextIOWrapper(stream, encoding, errors, newline)
    with patch.object(builtins, "open", opened), patch.object(io, "open", opened), patch.object(Path, "open", opened):
        yield found


class OnlyWhatChangedTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.path = self.home / (CHAT % 1 + ".jsonl")
        files = patch.object(conversations, "_files", lambda: {path.stem: path for path in self.home.glob("*.jsonl")})
        files.start()
        self.addCleanup(files.stop)

    def append(self, *rows, path=None):
        with real_open(path or self.path, "ab") as handle:
            handle.write(b"".join(rows))

    def find(self, number, minute=5):
        return authors.search(("feat: entrega %d" % number, " commit"), START + minute * 60)

    # Quem gravou o commit ----------------------------------------------------
    def test_many_commits_are_searched_with_one_reading_of_the_history(self):
        self.append(*[command(n % 5, 'git commit -m "feat: entrega %d"' % n) + FILLER * 20 for n in range(30)])
        size = self.path.stat().st_size
        with counted() as read:
            self.assertEqual([self.find(n) for n in range(30)], [CHAT % 1] * 30)
            self.assertIsNone(self.find(99))
        self.assertLess(read[self.path.name][1], size * 1.7)  # a leitura inteira e, por busca, só as linhas de comando
        self.append(FILLER, command(4, 'git commit -m "feat: entrega 99"'))
        with counted() as read:
            self.assertEqual(self.find(99), CHAT % 1)
        self.assertLess(read[self.path.name][1], 60000)

    def test_a_half_written_command_counts_when_it_ends(self):
        whole = command(3, 'git commit -m "feat: entrega 7"')
        self.append(FILLER, whole[:-30])
        self.assertIsNone(self.find(7))
        self.append(whole[-30:])
        self.assertEqual(self.find(7), CHAT % 1)

    def test_a_history_cut_rewritten_or_replaced_is_read_from_the_start(self):
        old, new = (command(3, 'git commit -m "feat: entrega %d"' % n) for n in (1, 2))
        self.append(old, FILLER * 3)
        self.assertEqual(self.find(1), CHAT % 1)
        for change in ("encurtado", "reescrito", "trocado"):
            with self.subTest(change):
                data = dict(encurtado=new, reescrito=FILLER * 2 + old + FILLER * 9, trocado=new + FILLER * 20)[change]
                if change == "trocado":
                    other = self.home / "novo.tmp"
                    other.write_bytes(data)
                    os.replace(other, self.path)
                else:
                    self.path.write_bytes(data)
                expected = (None, CHAT % 1) if new in data else (CHAT % 1, None)
                self.assertEqual((self.find(1), self.find(2)), expected)

    # Registros do aplicativo -------------------------------------------------
    def test_each_record_of_the_app_is_read_again_only_when_it_changes(self):
        folder = self.home / "app/claude-code-sessions/a/b"
        folder.mkdir(parents=True)

        def record(number, **extra):
            (folder / ("local_%d.json" % number)).write_text(json.dumps(dict(dict(
                cliSessionId=CHAT % number, sessionId="local_%d" % number, title="Chat %d" % number, outro="x" * 5000), **extra)), encoding="utf-8")
        for number in range(12):
            record(number, priorCliSessionIds=[CHAT % (100 + number)])
        with patch.object(decisions, "_app_folders", return_value=[self.home / "app"]), patch.object(agents, "app_folders", return_value=[self.home / "app"]):
            with counted() as read:
                for _ in range(4):
                    texts = []
                    self.assertEqual(len(decisions.app_chats(texts)), 24)
                    self.assertEqual(agents._earlier_conversations(CHAT % 3), [CHAT % 103])
                    self.assertEqual(agents._earlier_conversations(CHAT % 3, texts), [CHAT % 103])
                    self.assertEqual(agents.current_conversations([CHAT % 105]), {CHAT % 105: CHAT % 5})
            self.assertEqual({name: times for name, (times, _) in read.items()}, {"local_%d.json" % number: 1 for number in range(12)})
            self.assertLess(sum(map(len, texts)), 12 * 500)  # na memória fica só o que o Tasks usa
            record(3, title="Nome novo do chat")
            (folder / "local_4.json").write_text('{"cliSessionId": "', encoding="utf-8")  # o aplicativo no meio da gravação
            with counted() as read:
                found = decisions.app_chats()
            self.assertEqual(sorted(read), ["local_3.json", "local_4.json"])
            self.assertEqual((found[CHAT % 3]["titulo"], found[CHAT % 4]["titulo"]), ("Nome novo do chat", "Chat 4"))

    # Fim das conversas -------------------------------------------------------
    def test_a_growing_chat_is_not_read_again_from_the_tail(self):
        self.append(person(0, "arrume"), FILLER * 400, said(1, "Pronto.\n\nPosso publicar?"))
        self.assertEqual(decisions._chat(self.path)["texto"], "Posso publicar?")
        with counted() as read:
            for minute in range(2, 12):
                self.append(FILLER * 2)
                self.assertEqual(decisions._chat(self.path)["texto"], "Posso publicar?")
            self.append(person(20, "sim"))
            self.assertIsNone(decisions._chat(self.path))
        self.assertLess(read[self.path.name][1], self.path.stat().st_size / 2)

    def test_what_was_read_in_parts_equals_the_whole_reading(self):
        chance = random.Random(1286)
        asked = row("assistant", 0, [dict(type="tool_use", id="p", name="AskUserQuestion", input=dict(questions=[dict(question="Azul ou verde?")]))])
        kinds = [lambda n: person(n, "siga", origin=False), lambda n: person(n, "faça"), lambda n: said(n, "Feito.\n\nPosso juntar o %d?" % n),
                 lambda n: said(n, "**Você decide:** nada."), lambda n: said(n, "Lembrete.\n\n**Você decide:** a cor %d." % n), lambda n: FILLER, lambda n: asked,
                 lambda n: row("user", n, [dict(type="tool_result", tool_use_id="p", content="azul")]),
                 lambda n: row("user", n, [dict(type="text", text="[Request interrupted by user]")]),
                 lambda n: row("user", n, "recado", origin=dict(kind="peer"), isMeta=True)]
        for turn in range(5):
            path, waiting = self.home / ("%d.jsonl" % turn), b""
            for minute in range(60):
                # as primeiras linhas, sem a marca de quem falou, são de um histórico antigo
                line = waiting + chance.choice(kinds[:1] + kinds[2:4] if minute < 8 else kinds)(minute)
                cut = chance.choice((0, 0, len(line) // 2))
                self.append(line[:-cut] if cut else line, path=path)
                waiting = line[-cut:] if cut else b""
                found, speeches = decisions._chat(path), decisions._found[path][3][5]
                decisions._found.pop(path)
                state = decisions._chat(path), decisions._found[path][3][5]
                if minute % 3:  # segue das duas maneiras: de onde parou e de uma leitura inteira
                    decisions._found.pop(path)
                    decisions._chat(path)
                self.assertEqual((found, speeches), state, (turn, minute))

    def test_a_failed_reading_is_not_kept(self):
        self.append(person(0, "arrume"), command(1, "ls"))
        self.assertTrue(rounds._turn_of(self.path)[0])
        self.append(said(2, "Pronto."))
        with patch.object(builtins, "open", side_effect=PermissionError("em uso")):
            rounds._turn_of(self.path)
            decisions._chat(self.path)
        self.assertFalse(rounds._turn_of(self.path)[0])

    def test_name_turn_and_limit_are_read_once_per_change(self):
        self.append(b'{"type":"custom-title","customTitle":"Vitrine"}\n', person(0, "arrume"), command(1, "ls"),
                    said(2, "Limite.", isApiErrorMessage=True, error="rate_limit"), FILLER * 60)
        since = rounds._moment(stamp(0))

        def look():
            return chat_title.chat_titles(self.path), rounds._turn_of(self.path)[0], rounds._claude_limit(self.path, since)
        first = look()
        self.assertEqual(first, (dict(custom="Vitrine"), True, rounds._moment(stamp(2))))
        self.assertIsNone(rounds._claude_limit(self.path, rounds._moment(stamp(3))))
        with counted() as read:
            self.assertEqual([look() for _ in range(5)], [first] * 5)
        self.assertEqual(read, {})
        self.append(b'{"type":"custom-title","customTitle":"Balc\xc3\xa3o"}\n', said(4, "Feito."))
        self.assertEqual(look(), (dict(custom="Balcão"), False, None))


if __name__ == "__main__":
    unittest.main()
