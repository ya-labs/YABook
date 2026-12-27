"""Quem trabalha agora e quantos agentes cabem: comando `yabook_estado.py` e bloco da tela Fila."""
import contextlib
import datetime
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_estado
from tasks_runtime import server, work_queue, working
from tasks_runtime.store import TaskStore, scaffold


def stamp(minutes=0):
    return (datetime.datetime.now().astimezone() - datetime.timedelta(minutes=minutes)).isoformat(timespec="seconds")


class WorkingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.contract, self.panel = self.home / "contrato", self.home / "antiga"
        self.panel.mkdir()
        self.cfg = dict(machine="casa", fila=str(self.contract), estado=dict(filas=[str(self.panel)]))
        for target, value in (("free_memory", 6.7), ("accounts.claude_reading", None)):
            mock = patch("tasks_runtime.working." + target, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        for target, value in (("conversations._files", {}),):  # sem os históricos reais deste PC
            mock = patch("tasks_runtime." + target, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)

    def publish(self, usage=None, **extra):
        work_queue.publish(self.contract, "ligada", [
            dict(id="a", titulo="Trabalho A", situacao="rodando", desde=stamp(65), sinal=stamp(), etapa="revisão", conversa="c-1"),
            dict(id="b", titulo="Trabalho B", situacao="agendado")], 2, usage, **extra)

    def write_panel(self, at=None, **extra):
        data = dict(h=at or stamp(), vivos={"plugin-fazer-revisao": dict(min=7, sinal_seg=400)}, itens={"plugin": "pronto", "plugin-fazer": "rodando"})
        (self.panel / "painel.json").write_text(json.dumps(dict(data, **extra)), encoding="utf-8")
        (self.panel / "itens.json").write_text(json.dumps([dict(id="plugin", titulo="Conferir"), dict(id="plugin-fazer", titulo="Fazer")]), encoding="utf-8")

    def store(self):
        scaffold(self.home / "tasks")
        return TaskStore(self.home / "tasks")

    def turn(self, store, name, minutes, **extra):
        folder = Path(store.root) / "local/turnos"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / (name + ".json")).write_text(json.dumps(dict(dict(agente="claude", conversa=name, desde=stamp(minutes), maquina="casa"), **extra)), encoding="utf-8")

    def test_reads_both_queue_formats_and_open_conversations_without_counting_twice(self):
        self.publish()
        self.write_panel()
        store = self.store()
        self.turn(store, "c-1", 3)                       # a mesma conversa do trabalho A
        self.turn(store, "c-2", 4)
        self.turn(store, "c-3", 90)                      # turno sem fim registrado
        self.turn(store, "c-4", 1, maquina="trabalho")
        data = working.collect(store, self.cfg)
        self.assertEqual([(a["titulo"], a["etapa"], a["minutos"], a["origem"]) for a in data["agentes"]],
                         [("Trabalho A", "revisão", 65, "fila"), ("Fazer", "revisao", 7, "fila"), ("Conversa sem tarefa", None, 4, "claude")])
        text = working.render(data)
        self.assertIn("Trabalho A · revisão · há 1 h 05 · fila", text)
        self.assertIn("sem sinal há 6 min", text)
        self.assertIn("Ainda cabem: 9 = (6,7 GB livres − 1,8 de reserva) ÷ 0,5 por agente", text)
        self.assertLessEqual(len(text.splitlines()), 15)

    def test_queue_without_signal_or_closed_counts_nobody(self):
        self.publish(closed=True)
        self.write_panel(at=stamp(10))
        data = working.collect(None, self.cfg)
        self.assertEqual((data["agentes"], [line["programa"] for line in data["filas"]]), ([], ["desligado", "sem sinal"]))
        (self.panel / "painel.json").unlink()
        self.assertEqual(working.collect(None, self.cfg)["filas"][1]["programa"], "ausente")

    def test_capacity_follows_memory_usage_and_configuration(self):
        def fits(free=6.7, usage=None, **options):
            self.publish(usage)
            with patch("tasks_runtime.working.free_memory", return_value=free):
                return working.collect(None, dict(self.cfg, estado=options))
        window = lambda pct, renews=3600, **extra: dict(dict(pct=pct, renova=time.time() + renews, lido=time.time()), **extra)
        self.assertEqual(fits(gb_por_agente=1, gb_reserva=2)["cabem"], 4)
        self.assertEqual(fits(free=1.0)["cabem"], 0)
        self.assertIsNone(fits(free=None)["cabem"])
        self.assertEqual(fits(usage=dict(five_hour=window(99)))["cabem"], 9)
        full = fits(usage=dict(five_hour=window(100)))
        self.assertEqual((full["cabem"], full["conta"]), (0, "janela de 5 horas em 100% ou mais"))
        self.assertEqual(fits(usage=dict(seven_day=window(80)), uso_max=75)["cabem"], 0)
        self.assertEqual(fits(usage=dict(five_hour=window(None, estado="rejected")))["cabem"], 0)
        renewed = fits(usage=dict(five_hour=window(100, renews=-60)))  # percentual de antes da renovação não vale mais
        self.assertEqual((renewed["cabem"], renewed["uso"]["five_hour"]["pct"]), (9, None))
        self.assertIn("sem leitura da janela de 5 horas", renewed["conta"])
        for wrong in (dict(gb_por_agente=0), dict(uso_max="75"), dict(filas="pasta")):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                fits(**wrong)

    def test_newest_usage_reading_wins(self):
        old, new = time.time() - 7200, time.time() - 60
        self.publish(dict(five_hour=dict(pct=90, renova=time.time() + 600, lido=old)))
        reading = (new, "conta", dict(usado=20, curta=dict(usado=30, renova=stamp(-60))))
        with patch("tasks_runtime.working.accounts.claude_reading", return_value=reading):
            usage = working.collect(None, self.cfg)["uso"]
        self.assertEqual((usage["five_hour"]["pct"], usage["seven_day"]["pct"]), (30, 20))

    def test_command_measures_use_time_and_failure_and_can_be_turned_off(self):
        config = self.home / "config.json"

        def run(estado, *args):
            config.write_text(json.dumps(dict(tasks=dict(self.cfg, estado=estado))), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), patch.object(yabook_estado, "utf8_stdio"):
                return yabook_estado.main(["--config", str(config), *args]), out.getvalue()
        self.publish()
        code, text = run({}, "--json")
        self.assertEqual((code, len(json.loads(text)["agentes"])), (0, 1))
        code, text = run(dict(gb_por_agente="muito"))
        self.assertEqual(code, 1)
        self.assertIn("tasks.estado.gb_por_agente", text)
        self.assertEqual(run(dict(ligado=False)), (0, "Desligado em tasks.estado.ligado do config do YABook.\n"))
        lines = [json.loads(line) for line in (self.home / "hook-stats.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(line["event"], line["result"]) for line in lines], [("Estado", "ok"), ("Estado", "erro")])
        self.assertTrue(all(isinstance(line["ms"], float) for line in lines))
        self.assertNotIn("Trabalho A", json.dumps(lines))

    def test_field_in_another_format_does_not_hide_the_rest(self):
        self.publish()
        for wrong in (dict(vivos=["a"]), dict(vivos=dict(a=3)), dict(vivos=dict(a=dict(min="7", sinal_seg="x"))),
                      dict(itens=["a"]), dict(uso=[1]), dict(h=123)):
            with self.subTest(wrong=wrong):
                self.write_panel(**wrong)
                self.assertIn("Trabalho A", working.render(working.collect(None, self.cfg)))
        for wrong in (True, False, ["pasta"]):
            with self.subTest(estado=wrong):
                with self.assertRaisesRegex(ValueError, "tasks.estado"):
                    working.options(dict(estado=wrong))
                self.assertEqual(working.marks(dict(estado=wrong)), [])  # não derruba os avisos do quadro
        self.assertTrue(working.options(dict(estado=None))["ligado"])

    def test_only_the_jobs_of_the_screen_queue_are_marked_as_listed(self):
        self.publish()
        self.write_panel(vivos=dict(a=dict(min=1, sinal_seg=0)))  # o mesmo id nas duas filas
        agents = working.collect(None, self.cfg)["agentes"]
        self.assertEqual([(a["trabalho"], a["fila"], bool(a.get("na_tela"))) for a in agents],
                         [("a", "contrato", True), ("a", "antiga", False)])

    def test_screen_gets_the_same_picture_and_survives_a_bad_option(self):
        self.publish()
        board = server.Board(self.store(), self.cfg)
        self.assertEqual(board.working()["cabem"], 9)
        before = working.marks(self.cfg)
        self.write_panel()
        self.assertNotEqual(working.marks(self.cfg), before)
        board.cfg = dict(self.cfg, estado=dict(uso_max=0))
        self.assertIn("uso_max", board.working()["erro"])
        with patch("tasks_runtime.working.collect", side_effect=TypeError("formato")):
            self.assertEqual(board.working()["erro"], "formato")


if __name__ == "__main__":
    unittest.main()
