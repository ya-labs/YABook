"""Gasto do chat fora dos turnos da pessoa (#1277): entra uma vez, à parte, sem hora, pedido nem card."""
import datetime
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import capture, issue_cost, metrics, model_usage, tokens
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

DAY = "2026-12-29"


class GastoAutomaticoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.cfg = dict(tasks=dict(root=str(self.root), machine="casa"))
        self.store = TaskStore(self.root)
        self.path = Path(self.tmp.name) / "conversa.jsonl"
        self.minute = 0

    def say(self, *ids, cut=False, **extra):
        """Respostas do modelo; cada uma gasta 1 de entrada e 10 de saída."""
        with self.path.open("a", encoding="utf-8", newline="\n") as stream:
            for number in ids:
                self.minute += 1
                line = json.dumps(dict(dict(type="assistant", timestamp="%sT15:%02d:00.000Z" % (DAY, self.minute), entrypoint="claude-desktop",
                                            message=dict(id=number, model="claude-a", usage=dict(input_tokens=1, output_tokens=10))), **extra))
                stream.write(line[:-20] if cut else line + "\n")
        return line

    def when(self):
        return datetime.datetime.fromisoformat("%sT15:%02d:30+00:00" % (DAY, self.minute)).astimezone()

    def ask(self, **extra):
        capture.prompt(self.cfg, "s", self.when(), "ajuste o texto", "claude", "c", str(self.path), **extra)

    def stop(self, message="Feito.", **extra):
        return capture.record_round(self.cfg, "s", "claude", "c", str(self.path), message, self.when(), **extra)

    def rows(self, automatic=True):
        found = [json.loads(line) for path in sorted((self.root / "tokens").glob("*.jsonl")) for line in path.read_text(encoding="utf-8").splitlines()]
        return [row for row in found if bool(row.get("automatico")) == automatic]

    def spent(self, automatic=True):
        return [row["requisicoes"] for row in self.rows(automatic)]

    def person(self, *ids):
        self.ask(); self.say(*ids); self.stop()

    def test_notice_answers_become_automatic_turns_and_the_sum_is_the_transcript(self):
        self.person("p1", "p2")
        self.say("a1"); self.stop("Aviso um.")
        self.say("a2", "a3"); self.stop("Aviso dois.")
        self.person("p3")
        self.assertEqual((self.spent(), self.spent(False)), ([1, 2], [2, 1]))
        self.assertEqual(sum(row["saida"] for row in self.rows() + self.rows(False)), tokens.turn(self.path)["saida"])
        row = self.rows()[1]
        self.assertEqual((row["tarefa"], row["modelo"], "agente_id" in row), (None, "claude-a", False))
        self.assertEqual(datetime.datetime.fromisoformat(row["ts"]), datetime.datetime.fromisoformat(DAY + "T15:05:00+00:00"))
        self.assertNotIn("Aviso", json.dumps(self.rows()))

    def test_notice_inside_the_turn_of_the_person_stays_in_it(self):
        self.person("p1")
        self.ask(); self.say("p2")
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(type="user", message=dict(content="<task-notification>x</task-notification>"))) + "\n")
        self.say("p3"); self.stop()
        self.assertEqual((self.spent(), self.spent(False)), ([], [1, 2]))

    def test_request_before_the_stop_and_missing_stop_are_collected_once(self):
        self.person("p1")
        self.say("a1")  # o aviso ainda respondia quando a pessoa escreveu
        self.ask(); self.say("p2")  # interrompido: sem Stop
        self.ask(); self.say("p3"); self.stop(); self.stop()
        self.assertEqual((self.spent(), self.spent(False)), ([2], [1, 1]))

    def test_message_split_across_the_border_counts_once(self):
        self.person("p1")
        self.say("p1", "a1")  # último bloco gravado depois do Stop
        self.ask(); self.say("a1", "p2", "p2"); self.stop()  # o pedido chegou entre dois blocos: a resposta fica nele
        self.assertEqual((self.spent(), self.spent(False)), ([], [1, 2]))
        self.say("p2", "a2", "a2"); self.stop("Outra.")
        self.assertEqual(self.spent(), [1])

    def test_first_run_in_an_old_conversation_only_marks_the_point(self):
        self.say(*("v%d" % number for number in range(9))); self.stop()
        self.assertEqual(self.rows() + self.rows(False), [])
        self.say("a1"); self.stop("Outra.")
        self.assertEqual(self.spent(), [1])

    def test_compaction_keeps_the_point_and_a_cleared_chat_starts_its_own(self):
        self.person("p1"); self.say("a1")
        capture.session_start(self.cfg, "s", "compact")
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(type="system", subtype="compact_boundary")) + "\n")
        self.say("a2"); self.stop("Aviso.")
        self.assertEqual(self.spent(), [2])
        other = Path(self.tmp.name) / "limpa.jsonl"
        other.write_bytes(self.path.read_bytes())
        capture.record_round(self.cfg, "s2", "claude", "c2", str(other), "Oi.", self.when())
        self.assertEqual(self.spent(), [2])

    def test_cut_missing_and_shorter_transcript(self):
        self.person("p1"); self.say("a1")
        size = self.path.stat().st_size
        whole = self.say("a2", cut=True); self.stop("Um.")
        self.assertEqual(self.spent(), [1])
        with self.path.open("r+b") as stream:  # a linha cortada termina de ser gravada
            stream.truncate(size); stream.seek(0, 2); stream.write((whole + "\n").encode())
        kept = self.path.rename(self.path.with_suffix(".fora")); self.stop("Dois.")
        self.assertEqual(self.spent(), [1])
        kept.rename(self.path); self.stop("Três.")
        self.assertEqual(self.spent(), [1, 1])
        self.path.write_text("", encoding="utf-8"); self.say("n1"); self.stop("Quatro.")  # trocada por uma menor: só marca
        self.say("n2"); self.stop("Cinco.")
        self.assertEqual(self.spent(), [1, 1, 1])

    def test_helper_lines_and_chat_without_a_person_stay_out(self):
        self.person("p1")
        self.say("h1", isSidechain=True); self.say("a1"); self.stop("Um.")
        self.assertEqual(self.spent(), [1])
        self.say("x1", entrypoint="sdk-cli"); self.stop("Dois.")
        self.assertEqual(self.spent(), [1])

    def test_two_stops_at_once_and_busy_base_record_once(self):
        self.person("p1"); self.say("a1")
        threads = [threading.Thread(target=self.stop, args=("Um.",)) for _ in range(4)]
        [thread.start() for thread in threads]; [thread.join() for thread in threads]
        self.assertEqual(self.spent(), [1])
        self.say("a2")
        held, free = threading.Event(), threading.Event()

        def hold():
            with self.store.lock():
                held.set(); free.wait(10)
        holder = threading.Thread(target=hold); holder.start(); held.wait(10)
        with self.assertRaises(BlockingIOError):
            self.stop("Dois.", wait=0)
        free.set(); holder.join()
        self.say("p2-ainda-nao-contada")
        capture.catch_up(self.cfg, "s", None)
        self.assertEqual(self.spent(), [1, 1])
        self.stop("Três.")
        self.assertEqual(self.spent(), [1, 1, 1])

    def test_interrupted_write_does_not_repeat_the_row(self):
        self.person("p1"); self.say("a1")
        with patch.object(capture, "_write_session", side_effect=OSError), self.assertRaises(OSError):
            self.stop("Um.")
        self.stop("Um.")
        self.assertEqual(self.spent(), [1])

    def crash(self, message="Um."):
        with patch.object(capture, "_write_session", side_effect=OSError), self.assertRaises(OSError):
            self.stop(message)

    def stuck(self, automatic=True):
        """O arquivo de gasto não aceita escrita: a medição falha sem parar o fim da resposta."""
        real = Path.open

        def held(path, mode="r", *args, **options):
            if mode == "a" and path.parent.name == "tokens" and path.stem.endswith("-automatico") == automatic:
                raise PermissionError("preso")
            return real(path, mode, *args, **options)
        return patch.object(Path, "open", held)

    def half(self):
        """Disco cheio: parte da linha de gasto entra e a escrita falha."""
        real = Path.open

        def cut(path, mode="r", *args, **options):
            if mode != "a" or path.parent.name != "tokens":
                return real(path, mode, *args, **options)
            real(path, mode, *args, **options).close()  # abrir cria o arquivo
            stream = MagicMock()

            def partial(text):
                with real(path, mode, *args, **options) as target:
                    target.write(text[:self.keep])
                raise OSError("disco cheio")
            stream.__enter__.return_value.write = partial
            stream.__exit__.return_value = False
            return stream
        return patch.object(Path, "open", cut)

    def point(self):
        return json.loads(capture._session_file(self.store, "s").read_text(encoding="utf-8"))["gasto_lido"]

    def assertWhole(self):
        """Pessoa e automático somam a gravação, sem falta nem repetição."""
        found = self.rows() + self.rows(False)
        total = tokens.turn(self.path)
        self.assertEqual([sum(row[key] for row in found) for key in ("requisicoes", "entrada", "saida")],
                         [total[key] for key in ("requisicoes", "entrada", "saida")])

    def test_stretch_that_grew_after_an_interrupted_write_is_counted_once(self):
        self.person("p1"); self.say("a1"); self.crash()
        self.say("a1", "a2"); self.crash("Dois.")  # o resto da resposta já gravada não conta de novo
        self.say("a3", "a4"); self.stop("Três.")
        self.assertEqual(self.spent(), [1, 1, 2])
        self.stop("Três.")
        self.assertEqual(self.spent(), [1, 1, 2])
        self.assertWhole()

    def test_interrupted_write_before_the_turn_of_the_person(self):
        self.person("p1"); self.say("a1")
        self.ask(); self.say("p2"); self.crash()  # caiu depois da linha do aviso e antes da do turno
        self.say("a2"); self.stop("Dois.")
        self.assertEqual((self.spent(), self.spent(False)), ([1, 2], [1]))
        self.assertWhole()

    def test_failed_row_keeps_the_point_and_enters_later(self):
        self.person("p1"); self.say("a1")
        before = self.point()
        with self.stuck():
            self.stop("Um."); self.stop("Um.")
        self.assertEqual((self.spent(), self.point()), ([], before))
        self.say("a2"); self.stop("Dois.")
        self.assertEqual(self.spent(), [2])
        self.assertWhole()

    def test_row_written_in_part_does_not_swallow_the_next(self):
        for self.keep in (40, -2):  # -2: falta só o fecho, com o identificador já escrito
            with self.subTest(self.keep):
                self.setUp()
                self.person("p1"); self.say("a1")
                before = self.point()
                with self.half():
                    self.stop("Um.")
                self.assertEqual(self.point(), before)
                self.stop("Um.")
                [path] = (self.root / "tokens").glob("*-automatico.jsonl")
                cut, row = path.read_text(encoding="utf-8").splitlines()
                self.assertEqual((json.loads(row)["requisicoes"], self.point()[0]), (1, self.path.stat().st_size))

    def test_split_answer_of_the_person_survives_an_interrupted_write(self):
        self.person("p1"); self.say("a1", "p2")
        self.ask(); self.say("p2", "p3"); self.crash()
        self.say("a2"); self.stop("Dois.")
        self.assertEqual((self.spent(), self.spent(False)), ([1, 3], [1]))
        self.assertWhole()

    def test_stretch_without_spending_does_not_open_the_recorded_rows(self):
        self.person("p1"); self.say("a1"); self.stop("Um.")
        read, real = [], Path.read_bytes
        with patch.object(Path, "read_bytes", lambda path: read.append(path.name) or real(path)):
            self.say("n1", type="user"); self.stop("Dois.")
        self.assertEqual([name for name in read if "automatico" in name], [])

    def test_failed_row_before_turns_of_the_person_does_not_count_them_twice(self):
        self.person("p1"); self.say("a1")
        with self.stuck():
            self.person("p2"); self.say("a2"); self.person("p3"); self.stop("Feito.")
        self.assertEqual((self.spent(), self.spent(False)), ([], [1, 1, 1]))
        self.say("a3"); self.stop("Três.")
        self.assertEqual((self.spent(), self.spent(False)), ([1, 1, 1], [1, 1, 1]))
        self.assertWhole()
        self.say("a4"); self.stop("Quatro."); self.person("p4")
        self.assertWhole()

    def test_stretch_without_spending_is_not_read_again(self):
        self.person("p1")
        for extra in (dict(type="user", message=dict(content="aviso")), dict(isSidechain=True), dict(entrypoint="sdk-cli")):
            with self.subTest(extra), self.stuck():
                self.say("n1", **extra); self.stop("Aviso.")
                self.assertEqual(self.point()[0], self.path.stat().st_size)
        self.assertEqual(self.spent(), [])

    def test_readers_of_the_person_do_not_change(self):
        card = Tasks(self.store, self.cfg["tasks"]).add("tarefa", "Entrega", coluna="pronto")["id"]
        path = capture._session_file(self.store, "s")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(ativa=card)), encoding="utf-8")
        self.person("p1")

        def seen():
            number = json.loads(path.read_text(encoding="utf-8"))["agente_id"]
            hours = [item.read_text(encoding="utf-8") for item in sorted((self.root / "horas").glob("*"))]
            return (metrics._tokens(self.root, "casa", DAY, 5), model_usage.by_task(self.store, card)["total"],
                    model_usage.by_agent(self.store, dict(numero=number, maquina="casa"))["total"], hours,
                    issue_cost.by_issue(self.store, today=datetime.date(2026, 12, 30)))
        before = seen()
        self.assertEqual(before[1]["turnos"], 1)
        self.say("a1"); self.stop("")
        self.assertEqual(self.rows()[0]["card_do_chat"], card)
        self.assertEqual(seen(), before)

    def test_only_the_new_stretch_of_a_big_transcript_is_read(self):
        self.person("p1")
        with self.path.open("ab") as stream:  # passado grande já contado
            stream.truncate(20 * 2 ** 20); stream.seek(0, 2); stream.write(b"\n")
        state = capture._session_file(self.store, "s")
        data = json.loads(state.read_text(encoding="utf-8"))
        data["gasto_lido"][0] = self.path.stat().st_size
        state.write_text(json.dumps(data), encoding="utf-8")
        self.say("a1")
        read, real = [], tokens.entries

        def spy(path, start=0, *args, **options):
            read.append(self.path.stat().st_size - start)
            return real(path, start, *args, **options)
        with patch.object(tokens, "entries", spy):
            self.stop("Um.")
        self.assertEqual(self.spent(), [1])
        self.assertLess(max(read), 600 * 1024)  # o fim lido por `last_model`, nunca a gravação inteira


if __name__ == "__main__":
    unittest.main()
