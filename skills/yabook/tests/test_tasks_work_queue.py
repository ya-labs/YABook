"""Fila de trabalhos no Tasks: pedidos da tela, confirmação do programa (falso) e proteção da escrita."""
import http.client
import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from fila_falsa import FakeQueue
from tasks_runtime import editing, server, work_queue
from tasks_runtime.store import TaskStore, scaffold


def click(action, job=None, **extra):
    return dict(dict(id=str(uuid.uuid4()), acao=action, trabalho=job), **extra)


class WorkQueueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "fila"
        self.queue = FakeQueue(self.root, [dict(id=name, titulo=name.upper()) for name in "abcd"])
        self.queue.step()

    def ask(self, action, job=None, **extra):
        return work_queue.request(self.root, click(action, job, **extra))

    def order(self, state="agendado"):
        return [job["id"] for job in work_queue.overview(self.root)["trabalhos"] if job["situacao"] == state]

    def answer(self, item):
        return next(entry for entry in work_queue.overview(self.root)["pedidos"] if entry["id"] == item["id"])

    def test_stop_and_resume_keep_the_work_done(self):
        self.queue.step()
        self.ask("parar", "a")
        self.queue.slots = 0  # nada mais ocupa a vaga
        self.queue.step()
        self.assertEqual((self.order("parado"), self.queue.job("a")["feito"]), (["a"], 2))
        self.ask("continuar", "a")
        self.queue.step()
        self.assertEqual((self.order("rodando"), self.queue.job("a")["feito"]), (["a"], 3))

    def test_request_is_only_done_after_the_program_confirms(self):
        item = self.ask("parar", "a")
        self.assertEqual((item["situacao"], self.order("rodando")), ("enviado", ["a"]))
        self.queue.read()
        self.assertEqual((self.answer(item)["situacao"], self.order("rodando")), ("recebido", ["a"]))
        self.queue.step()
        self.assertEqual(self.answer(item)["situacao"], "cumprido")
        refused = self.ask("parar", "d")
        self.queue.step()
        self.assertEqual([self.answer(refused)[key] for key in ("situacao", "detalhe")], ["recusado", "o trabalho está agendado"])

    def test_run_now_goes_first_and_starts_when_a_slot_opens(self):
        item = self.ask("rodar agora", "d")
        self.queue.step()
        self.assertEqual((self.order("rodando"), self.order()), (["a"], ["d", "b", "c"]))
        self.assertIn("quando abrir uma vaga", self.answer(item)["detalhe"])
        self.queue.job("a")["situacao"] = "terminado"
        self.queue.step()
        self.assertEqual(self.order("rodando"), ["d"])

    def test_held_job_loses_its_turn_until_released(self):
        self.ask("segurar", "b")
        self.queue.step()
        self.queue.job("a")["situacao"] = "terminado"
        self.queue.step()
        self.assertEqual((self.order("segurado"), self.order("rodando")), (["b"], ["c"]))
        self.ask("soltar", "b")
        self.queue.step()
        self.assertEqual(self.order(), ["b", "d"])

    def test_repeated_request_runs_once_even_after_a_crash(self):
        body = click("subir", "d")
        first = work_queue.request(self.root, body)
        self.assertEqual(work_queue.request(self.root, body)["id"], first["id"])
        self.assertEqual(self.ask("subir", "d")["id"], first["id"])  # segundo clique antes da resposta
        self.queue.fulfil(work_queue.pending(self.root)[0])          # cumpriu e caiu antes de confirmar
        self.queue.step()
        self.assertEqual(self.order(), ["b", "d", "c"])
        done = len(self.queue.executed)
        work_queue.request(self.root, body)
        self.queue.step()
        self.assertEqual(len(self.queue.executed), done)
        work_queue.confirm(self.root, first["id"], "recusado")
        self.assertEqual(self.answer(first)["situacao"], "cumprido")

    def test_stop_resume_stop_ends_stopped(self):
        for action in ("parar", "continuar", "parar"):
            self.ask(action, "a")
        self.assertEqual([item["acao"] for item in work_queue.pending(self.root)], ["parar", "continuar", "parar"])
        self.queue.step()
        self.assertEqual(self.order("parado"), ["a"])

    def test_clicks_keep_their_order_when_the_clock_repeats(self):
        for _ in range(5):  # sem desempate, a ordem sairia do nome sorteado do arquivo
            with patch.object(work_queue.time, "time_ns", return_value=5):
                sent = [self.ask(action, "a")["id"] for action in ("parar", "continuar", "parar", "continuar")]
            self.assertEqual([item["id"] for item in work_queue.pending(self.root)], sent)
            self.queue.step()

    def test_stop_after_turning_the_queue_on_is_a_new_request(self):
        for action, job in (("parar", "a"), ("ligar", None), ("parar", "a"), ("parar", "a")):
            self.ask(action, job)
        self.assertEqual([item["acao"] for item in work_queue.pending(self.root)], ["parar", "ligar", "parar"])
        self.queue.step()
        self.assertEqual(self.order("parado"), ["a"])

    def test_run_now_repeated_after_a_crash_is_fulfilled(self):
        item = self.ask("rodar agora", "b")
        self.queue.fulfil(work_queue.pending(self.root)[0])
        self.queue.job("b")["situacao"] = "rodando"  # começou, e o programa caiu antes de confirmar
        self.queue.step()
        self.assertEqual(self.answer(item)["situacao"], "cumprido")

    def test_whole_queue_and_slots_without_a_maximum(self):
        self.ask("vagas", vagas=250)
        self.queue.step()
        self.assertEqual((work_queue.overview(self.root)["vagas"], len(self.order("rodando"))), (250, 4))
        self.ask("parar tudo")
        self.queue.step()
        self.assertEqual((work_queue.overview(self.root)["modo"], len(self.order("parado"))), ("parada", 4))
        self.ask("ligar")
        self.queue.step()
        self.assertEqual(len(self.order("rodando")), 4)
        self.ask("terminar")
        self.queue.step()
        self.assertEqual((work_queue.overview(self.root)["modo"], len(self.order("rodando"))), ("terminando", 4))
        for value in (0, -1, True, "3", 1.5, None):
            with self.subTest(vagas=value), self.assertRaises(ValueError):
                self.ask("vagas", vagas=value)

    def test_program_off_silent_or_never_started(self):
        self.assertEqual(work_queue.overview(self.root)["programa"], "ligado")
        before = work_queue.signature(self.root)
        with patch.object(work_queue, "SILENCE_SECONDS", -1):
            self.assertEqual(work_queue.overview(self.root)["programa"], "sem sinal")
            self.assertNotEqual(work_queue.signature(self.root), before)  # a página é avisada sem arquivo novo
        self.queue.publish(closed=True)
        self.assertEqual(work_queue.overview(self.root)["programa"], "desligado")
        (self.root / "situacao.json").write_text("{", encoding="utf-8")
        self.assertEqual(work_queue.overview(self.root)["programa"], "sem sinal")
        self.assertEqual(work_queue.overview(self.root / "outra")["programa"], "ausente")

    def test_rejects_unknown_job_action_and_unsafe_id(self):
        for body in (click("parar", "z"), click("apagar", "a"), click("parar", "a", id="../../fora"), click("subir", "b"), []):
            with self.subTest(body=body), self.assertRaises(ValueError):
                work_queue.request(self.root, body)
        self.assertEqual(work_queue.pending(self.root), [])

    def expire(self, item):
        path = self.root / "confirmacoes" / (item["id"] + ".json")
        path.write_text(json.dumps(dict(json.loads(path.read_text(encoding="utf-8")), em="2020-01-01T00:00:00-03:00")), encoding="utf-8")

    def test_cleaning_a_file_in_use_does_not_fail_the_click(self):
        old = self.ask("parar", "a")
        self.queue.step()
        self.expire(old)
        with patch.object(Path, "unlink", side_effect=PermissionError):
            work_queue._clean(self.root, work_queue._requests(self.root))
        self.assertEqual(work_queue.pending(self.root), [])
        self.ask("continuar", "a")
        self.assertFalse((self.root / "pedidos" / (old["id"] + ".json")).exists())

    def test_request_cleaned_while_being_read_does_not_come_back(self):
        self.ask("parar tudo")
        self.queue.step()
        read = work_queue._read

        def read_then_clean(path):
            value = read(path)
            if path.parent.name == "pedidos":
                for name in ("pedidos", "confirmacoes"):
                    (self.root / name / path.name).unlink()
            return value
        with patch.object(work_queue, "_read", read_then_clean):
            self.assertEqual(work_queue.pending(self.root), [])

    def test_old_answers_are_removed_and_recent_ones_stay(self):
        old, recent = self.ask("parar", "a"), self.ask("segurar", "b")
        self.queue.step()
        self.expire(old)
        self.ask("continuar", "a")
        names = {item.stem for folder in ("pedidos", "confirmacoes") for item in (self.root / folder).glob("*.json")}
        self.assertNotIn(old["id"], names)
        self.assertIn(recent["id"], names)

    def test_other_page_cannot_press_the_buttons(self):
        store = TaskStore(scaffold_at(self.root.parent / "dados"))
        site = server.make_server(store, dict(fila=str(self.root)), port=0, poll_seconds=0.05, writer=editing.handle)
        server.start_background(site)
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        self.addCleanup(setattr, site, "stopping", True)
        port, token = site.server_address[1], site.RequestHandlerClass.token

        def call(method, headers, body=None):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            connection.request(method, "/api/fila", json.dumps(body) if body else None, headers)
            response = connection.getresponse()
            result = response.status, json.loads(response.read())
            connection.close()
            return result
        body = click("parar", "a")
        self.assertEqual(call("GET", {})[0], 403)
        self.assertEqual(call("POST", {}, body)[0], 403)
        self.assertEqual(call("POST", {"X-YABook-Token": token, "Origin": "http://outro.exemplo"}, body)[0], 403)
        self.assertEqual(call("POST", {"X-YABook-Token": token, "Host": "outro.exemplo"}, body)[0], 403)
        self.assertEqual(work_queue.pending(self.root), [])

        stream = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        stream.request("GET", "/api/stream")
        events = stream.getresponse()
        self.assertEqual(events.readline(), b"event: pronto\n")
        self.assertEqual(call("POST", {"X-YABook-Token": token, "Origin": "http://127.0.0.1:%d" % port}, body)[0], 200)
        self.assertEqual(call("GET", {"X-YABook-Token": token})[1]["pedidos"][0]["acao"], "parar")
        self.assertIn(b"event: fila\n", [events.readline() for _ in range(3)])
        stream.close()
        self.assertEqual(call("POST", {"X-YABook-Token": token}, click("parar", "z"))[0], 400)


def scaffold_at(root):
    scaffold(root)
    return root


if __name__ == "__main__":
    unittest.main()
