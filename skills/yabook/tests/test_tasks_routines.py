"""Rotinas: próxima vez, última vez e histórico (#926)."""
import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import editing, routines, server
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

at = datetime.datetime.fromisoformat


class RoutinesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fsync = mock.patch("os.fsync")  # base temporária: esperar o disco só atrasa a suíte
        fsync.start()
        self.addCleanup(fsync.stop)
        self.root = Path(tmp.name) / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root, terms=["Segredo"])

    def schedule(self, rule, now, last=None, since="2026-12-01"):
        runs = [dict(data=last, situacao="rodou")] if last else []
        routines._bind(rule, at(since), runs)
        found = routines._schedule(rule, at(since), runs[0]["previsto"] if runs else None, at(now))
        return found["proxima"], found["agora"], found["atrasada"]

    # 2026-12-20 é domingo.
    def test_weekly_routine_shows_the_next_day_and_the_missed_one(self):
        self.assertEqual(self.schedule("qua 16:00", "2026-12-20 22:00", "2026-12-16 17:00"), ("2026-12-23 16:00", False, None))
        self.assertEqual(self.schedule("qua 16:00", "2026-12-20 22:00", "2026-12-09 17:00"),
                         ("2026-12-23 16:00", False, "2026-12-16 16:00"))

    def test_done_earlier_on_the_same_day_skips_to_the_following_one(self):
        self.assertEqual(self.schedule("qua 16:00", "2026-12-23 12:00", "2026-12-23 09:00"), ("2026-12-30 16:00", False, None))

    def test_new_routine_is_not_late(self):
        self.assertEqual(self.schedule("todo-dia 07:00", "2026-12-20 22:00", since="2026-12-20 21:00"),
                         ("2026-12-21 07:00", False, None))

    def test_routine_that_starts_later_waits_for_the_first_day(self):
        routines.define(self.store, "casa", "Ideia da semana", "sex 09:00", "agente", start="2027-01-01")
        row = lambda now: routines.listing(self.store, now=at(now))["rotinas"][0]
        with mock.patch.object(routines, "_state", return_value={k: dict(v, desde=at("2026-12-01")) for k, v in routines._state(self.store).items()}):
            self.assertEqual((row("2026-12-26 10:00")["proxima"], row("2026-12-26 10:00")["atrasada"]), ("2027-01-01 09:00", None))
            self.assertEqual((row("2027-01-02 10:00")["proxima"], row("2027-01-02 10:00")["atrasada"]), ("2027-01-08 09:00", "2027-01-01 09:00"))

    def test_routine_without_fixed_day_shows_only_the_marked_date_and_is_never_late(self):
        routines.define(self.store, "casa", "Reunião", "sem-dia", marked="2026-12-21")
        row = lambda now: routines.listing(self.store, now=at(now))["rotinas"][0]
        self.assertEqual(row("2026-12-20 22:00")["proxima"], "2026-12-21")
        self.assertEqual(row("2026-12-21 23:00")["proxima"], "2026-12-21")
        self.assertEqual((row("2027-01-10 08:00")["proxima"], row("2027-01-10 08:00")["atrasada"]), (None, None))
        with mock.patch.object(routines, "_now", return_value=at("2026-12-21 15:00")):
            routines.register(self.store, "casa", "Reunião", "Ata enviada", when="2026-12-21")
        self.assertIsNone(row("2026-12-21 16:00")["proxima"])
        with self.assertRaises(ValueError):
            routines.define(self.store, "casa", "Plano", "qua", marked="2026-12-21")

    def test_night_window_crosses_midnight(self):
        rule = "todo-dia 22:30-06:30"
        self.assertEqual(self.schedule(rule, "2026-12-21 02:00", "2026-12-20 06:30"), ("2026-12-20 22:30", True, None))
        # A vez terminada às 6h30 é da noite anterior e não cobre a noite do mesmo dia.
        self.assertEqual(self.schedule(rule, "2026-12-22 08:00", "2026-12-21 06:30"),
                         ("2026-12-22 22:30", False, "2026-12-21 22:30"))

    def test_day_without_time_lasts_the_whole_day(self):
        self.assertEqual(self.schedule("dom", "2026-12-20 22:00", "2026-12-13 23:59"), ("2026-12-20 00:00", True, None))

    def test_invalid_rule_is_refused(self):
        for rule in ("quarta", "qua 25:00", "07:00", "qua 7h"):
            with self.assertRaises(ValueError):
                routines.define(self.store, "casa", "Plano", rule)

    def test_registering_keeps_the_history_and_joins_machines(self):
        routines.define(self.store, "casa", "Plano da semana", "qua 16:00", "pedido")
        routines.register(self.store, "casa", "Plano da semana", "Plano fechado", when="2026-12-16 17:00")
        row = routines.register(self.store, "trabalho", "plano da semana", "Plano revisto", "Falta a ata", "2026-12-09")
        self.assertEqual((row["vezes"], row["ultima"]["data"]), (2, "2026-12-16 17:00"))
        lines = (self.root / "rotinas" / "casa.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue((self.root / "rotinas" / "trabalho.jsonl").is_file())

    def test_editing_changes_only_what_was_given_and_closing_hides(self):
        routines.define(self.store, "casa", "Resumo", "todo-dia 07:00", "agente", "casa", "proposta")
        row = routines.define(self.store, "casa", "Resumo", situation="ativa")
        self.assertEqual((row["quando"], row["quem"], row["onde"], row["situacao"]), ("todo-dia 07:00", "agente", "casa", "ativa"))
        self.assertEqual(routines.define(self.store, "casa", "Resumo", "")["quando"], "")
        routines.define(self.store, "casa", "Resumo", situation="encerrada")
        self.assertEqual(routines.listing(self.store)["rotinas"], [])

    def test_only_active_routine_is_late_and_proposals_go_last(self):
        with mock.patch.object(routines, "_now", return_value=at("2026-12-20 22:00")):
            for name, situation in (("A proposta", "proposta"), ("B desligada", "desligada"), ("C ativa", "ativa")):
                routines.define(self.store, "casa", name, "todo-dia 07:00", situation=situation)
            rows = routines.listing(self.store, now=datetime.datetime.now() + datetime.timedelta(days=5))["rotinas"]
        self.assertEqual([row["nome"] for row in rows], ["C ativa", "B desligada", "A proposta"])
        self.assertEqual([bool(row["atrasada"]) for row in rows], [True, False, False])

    def test_deliveries_routine_reads_the_reviews(self):
        folder = self.root / "revisoes"
        folder.mkdir(exist_ok=True)
        (folder / "2026-12-14-retro.json").write_text(json.dumps(dict(
            data="2026-12-14", cobertura=dict(de_pr=1, ate_pr=10), propostas=[dict(titulo="x")],
            avaliadas=[dict(entrega="y", avaliacao="funciona")])), encoding="utf-8")
        routines.define(self.store, "casa", "Revisão do YABook", "entregas")
        row = routines.listing(self.store, dict(retro=dict(entregas=5, dias=3)), at("2026-12-20 10:00"))["rotinas"][0]
        self.assertEqual((row["contador"]["dias"], row["contador"]["minimo_entregas"], row["contador"]["pronta"]), (6, 5, False))
        self.assertEqual((row["ultima"]["data"], row["ultima"]["resultado"], row["geraram"]), ("2026-12-14", "Entregas avaliadas: 1; propostas: 1", 1))

    def test_confidential_future_and_unknown_are_refused(self):
        routines.define(self.store, "casa", "Plano", "qua")
        with self.assertRaises(ValueError):
            routines.register(self.store, "casa", "Plano", "Conversa sobre Segredo")
        with self.assertRaises(ValueError):
            routines.register(self.store, "casa", "Plano", "Feito", when="2999-01-01")
        with self.assertRaises(KeyError):
            routines.register(self.store, "casa", "Outra", "Feito")

    def week(self, now, day=None, cfg=None, since="2026-12-01"):
        state = {key: dict(value, desde=at(since)) for key, value in routines._state(self.store).items()}
        with mock.patch.object(routines, "_state", return_value=state):
            return routines.week(self.store, cfg, day, at(now))

    def states(self, result):
        return {day["data"][8:]: [item["estado"] for item in day["itens"]] for day in result["dias"] if day["itens"]}

    # 2026-12-24 é quinta; a semana vai de 21 a 27.
    def test_week_goes_from_monday_to_sunday_with_what_ran_failed_or_has_no_record(self):
        routines.define(self.store, "casa", "Resumo", "todo-dia 07:00")
        with mock.patch.object(routines, "_now", return_value=at("2026-12-24 12:00")):
            routines.register(self.store, "casa", "Resumo", "Nada parado", when="2026-12-21 07:02")
            routines.register(self.store, "casa", "Resumo", "Parou no meio", when="2026-12-23 07:02", failed=True)
        result = self.week("2026-12-24 06:00")
        self.assertEqual(self.states(result), {"21": ["rodou"], "22": ["sem_registro"], "23": ["falhou"],
                                               "24": ["marcada"], "25": ["marcada"], "26": ["marcada"], "27": ["marcada"]})
        self.assertEqual((result["hoje"], [item["estado"] for item in result["itens_hoje"]]), ("2026-12-24", ["marcada"]))
        other = self.week("2026-12-24 06:00", "2027-01-02")
        self.assertEqual((other["dias"][0]["data"], other["hoje"], len(other["itens_hoje"])), ("2026-12-28", "2026-12-24", 1))

    def test_late_run_stays_on_the_day_it_was_planned_for(self):
        routines.define(self.store, "casa", "Plano", "seg 16:00")
        with mock.patch.object(routines, "_now", return_value=at("2026-12-24 12:00")):
            routines.register(self.store, "casa", "Plano", "Feito", when="2026-12-22 09:00")
        self.assertEqual(self.states(self.week("2026-12-24 12:00")), {"21": ["rodou_atrasada"]})

    def test_night_run_belongs_to_the_day_it_started(self):
        routines.define(self.store, "casa", "Estudos", "seg 22:30-06:30")
        self.assertEqual(self.states(self.week("2026-12-22 02:00")), {"21": ["agora"]})
        with mock.patch.object(routines, "_now", return_value=at("2026-12-24 12:00")):
            routines.register(self.store, "casa", "Estudos", "Feito", when="2026-12-22 06:30")
        self.assertEqual(self.states(self.week("2026-12-24 12:00")), {"21": ["rodou"]})

    def test_today_shows_the_night_in_progress_and_what_it_brought(self):
        routines.define(self.store, "casa", "Noite", "todo-dia 22:30-06:30")
        today = lambda now: [(item["estado"], (item["vez"] or {}).get("resultado")) for item in self.week(now)["itens_hoje"]]
        # 2026-12-21 é segunda: a noite começou no domingo, na semana anterior.
        self.assertEqual(today("2026-12-21 02:00"), [("agora", None), ("marcada", None)])
        self.assertEqual(today("2026-12-21 08:00"), [("marcada", None)])
        with mock.patch.object(routines, "_now", return_value=at("2026-12-24 12:00")):
            routines.register(self.store, "casa", "Noite", "Três achados", when="2026-12-21 06:30")
        self.assertEqual(today("2026-12-21 08:00"), [("rodou", "Três achados"), ("marcada", None)])
        self.assertEqual(today("2026-12-22 08:00"), [("marcada", None)])

    def bound(self, rule, *runs, since="2026-12-01"):
        runs = [dict(data=when, situacao=state) for when, state in runs]
        routines._bind(rule, at(since), runs)
        return [(run["estado"], (run["previsto"] or "")[5:]) for run in runs]

    def test_late_failed_and_on_time(self):
        for rule, when, state, expected in (
                ("todo-dia 07:00", "2026-12-23 08:00", "rodou", ("rodou", "12-23 07:00")),
                ("todo-dia 07:00", "2026-12-23 08:01", "rodou", ("rodou_atrasada", "12-23 07:00")),
                ("todo-dia 07:00", "2026-12-23 12:00", "falhou", ("falhou", "12-23 07:00")),
                ("todo-dia 07:00", "2026-12-23 06:50", "rodou", ("rodou", "12-23 07:00")),
                ("todo-dia 07:00", "2026-12-23", "rodou", ("rodou", "12-23 07:00")),  # sem a hora, não há como acusar
                ("todo-dia 23:00", "2026-12-24 00:10", "rodou", ("rodou_atrasada", "12-23 23:00")),
                ("todo-dia 23:30", "2026-12-24 00:10", "rodou", ("rodou", "12-23 23:30")),
                ("todo-dia 22:30-06:30", "2026-12-24 06:30", "rodou", ("rodou", "12-23 22:30")),
                ("todo-dia 22:30-06:30", "2026-12-24 07:10", "rodou", ("rodou_atrasada", "12-23 22:30")),
                ("todo-dia 06:00-23:30", "2026-12-24 00:20", "rodou", ("rodou_atrasada", "12-23 06:00")),
                ("qua 16:00", "2026-12-28 09:00", "rodou", ("rodou_atrasada", "12-23 16:00")),
                ("todo-dia 00:10", "2026-12-29 23:50", "rodou", ("rodou", "12-30 00:10")),
                ("todo-dia 00:10", "2026-12-29", "rodou", ("rodou", "12-29 00:10")),
                ("qua 16:00", "2026-12-29 20:00", "rodou", ("rodou", "12-30 16:00")),
                ("todo-dia 07:00", "2026-12-23 20:00", "rodou", ("rodou_atrasada", "12-23 07:00")),  # não adianta a de amanhã
                ("sab", "2026-12-27 10:00", "rodou", ("rodou", "12-26 00:00")),
                ("a-cada 5min", "2026-12-23 12:00", "rodou", ("rodou", "")), ("", "2026-12-23 12:00", "rodou", ("rodou", ""))):
            with self.subTest(rule=rule, when=when):
                self.assertEqual(self.bound(rule, (when, state)), [expected])

    def test_repeated_runs_and_changed_schedule_are_not_late(self):
        rule = "todo-dia 07:00"
        self.assertEqual(self.bound(rule, ("2026-12-23 07:01", "rodou"), ("2026-12-23 15:00", "rodou")), [("rodou", "12-23 07:00")] * 2)
        self.assertEqual(self.bound(rule, ("2026-12-23 07:01", "falhou"), ("2026-12-23 09:00", "rodou")),
                         [("falhou", "12-23 07:00"), ("rodou_atrasada", "12-23 07:00")])
        self.assertEqual(self.bound("qua 16:00", ("2026-12-23 16:10", "rodou"), ("2026-12-28 09:00", "rodou")), [("rodou", "12-23 16:00"), ("rodou", "")])
        self.assertEqual(self.bound("todo-dia 22:00", ("2026-12-23 07:01", "rodou"), since="2026-12-28"), [("rodou", "")])

    def test_early_run_covers_only_the_next_day(self):
        routines.define(self.store, "casa", "Virada", "todo-dia 00:10", start="2026-12-23")
        with mock.patch.object(routines, "_now", return_value=at("2026-12-23 23:55")):
            routines.register(self.store, "casa", "Virada", "Feito", when="2026-12-23 23:50")
        result = self.week("2026-12-23 23:55")
        self.assertEqual({day: found for day, found in self.states(result).items() if day < "26"}, {"23": ["sem_registro"], "24": ["rodou"], "25": ["marcada"]})
        self.assertEqual((result["rotinas"][0]["proxima"], [item["estado"] for item in result["itens_hoje"]]), ("2026-12-25 00:10", ["rodou", "sem_registro"]))

    def test_late_run_shows_the_planned_hour_and_when_it_ran(self):
        routines.define(self.store, "casa", "Plano", "seg 16:00")
        with mock.patch.object(routines, "_now", return_value=at("2026-12-24 12:00")):
            routines.register(self.store, "casa", "Plano", "Feito", when="2026-12-22 09:00")
        entry, = self.week("2026-12-24 12:00")["dias"][0]["itens"]
        self.assertEqual((entry["hora"], entry["rodou_em"]), ("16:00", "2026-12-22 09:00"))

    def test_check_without_zone_or_in_the_future_is_ignored(self):
        routines.define(self.store, "casa", "Resumo", "sab 07:00")
        path, before = self.root / "rotinas" / "casa.jsonl", (self.root / "rotinas" / "casa.jsonl").read_text(encoding="utf-8")

        def seen(*checks):
            path.write_text(before + "".join(json.dumps(dict(tipo="disparo", rotina="resumo", onde="windows", ligada=on, proxima=None, conferida_em=when)) + "\n"
                                             for when, on in checks), encoding="utf-8")
            return self.week("2026-12-24 12:00")["rotinas"][0]["estado"]
        for when, expected in (("2026-12-24T12:02-03:00", "vai"), ("2026-12-24T12:03-03:00", "marcada"), ("2027-01-03T12:00-03:00", "marcada"),
                               ("2026-12-24T11:00", "marcada"), ("2026-12-24", "marcada"), ("2026-12-24T15:00Z", "vai"), (5, "marcada"),
                               ("2026-12-23T10:00-03:00", "vai"), ("2026-12-23T09:59-03:00", "marcada")):
            with self.subTest(when=when):
                self.assertEqual(seen((when, True)), expected)
        valid = ("2026-12-24T11:00-03:00", False)
        for bad in ("2026-12-24T14:00-03:00", "2026-12-24T11:30", "2026-12-25"):
            self.assertEqual(seen(valid, (bad, True)), "desligada")
        with self.assertRaises(ValueError):
            routines.dispatch(self.store, "casa", "Resumo", "windows", checked="2026-12-24")

    def test_computer_in_another_zone_uses_the_same_clock(self):
        code = """if True:
            import datetime, json, sys, time
            from pathlib import Path
            sys.path.insert(0, sys.argv[1])
            from tasks_runtime import calendar_data, routines
            from tasks_runtime.store import TaskStore, scaffold
            assert datetime.datetime(2026, 12, 30).astimezone().utcoffset() == datetime.timedelta(hours=int(sys.argv[3]))
            root = Path(sys.argv[2]); scaffold(root); (root / "rotinas").mkdir(exist_ok=True)
            line = lambda age: dict(tipo="disparo", rotina="n", onde="windows", ligada=True, proxima=None, conferida_em=age)
            found = []
            for checked in ("2026-12-29T05:31-03:00", "2026-12-29T05:29-03:00"):
                (root / "rotinas/casa.jsonl").write_text("\\n".join(map(json.dumps, [dict(tipo="definicao", ts="2026-12-30T06:00:00-03:00", rotina="n", nome="N",
                    quando="todo-dia 07:00", quem="agente", situacao="ativa"), line(checked)])), encoding="utf-8")
                read = calendar_data.reading(TaskStore(root), dict(machine="casa"), "2026-12-30", "2026-12-31", lambda: dict(decisoes=[]), now=datetime.datetime(2026, 12, 30, 7, 30))
                found.append([item["estado"] for item in read["vezes"]] + [read["rotinas"][0]["agendador"]["conferida_em"]])
            now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.timedelta(hours=3)
            print(json.dumps([found, abs(routines._now() - now).total_seconds() < 60]))"""
        import os
        import subprocess
        for zone, hours in (("AAA-9", 9), ("BBB8", -8)):
            with self.subTest(zone), tempfile.TemporaryDirectory() as folder:
                done = subprocess.run([sys.executable, "-c", code, str(Path(routines.__file__).parents[1]), str(Path(folder) / "dados"), str(hours)],
                                      env=dict(os.environ, TZ=zone, CODEX_HOME=folder), capture_output=True, text=True)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(json.loads(done.stdout), [[["aguardando", "vai", "2026-12-29 05:31"], ["aguardando", "marcada", "2026-12-29 05:29"]], True])

    def test_late_night_run_does_not_cancel_the_next_night(self):
        self.assertEqual(self.schedule("todo-dia 23:00", "2026-12-24 12:00", "2026-12-24 00:10"), ("2026-12-24 23:00", False, None))

    def test_waits_for_the_record_during_the_tolerance(self):
        routines.define(self.store, "casa", "Resumo", "qui 07:00")
        self.assertEqual(self.states(self.week("2026-12-24 07:30")), {"24": ["aguardando"]})
        self.assertEqual(self.week("2026-12-24 07:30")["rotinas"][0]["estado"], "aguardando")
        self.assertEqual(self.states(self.week("2026-12-24 08:00")), {"24": ["sem_registro"]})
        row = self.week("2026-12-24 08:00")["rotinas"][0]
        self.assertEqual((row["estado"], row["proxima"], bool(row["atrasada"])), ("marcada", "2026-12-31 07:00", True))

    def test_interval_routine_never_misses_a_record(self):
        row = routines.define(self.store, "casa", "Vigia", "a-cada 5min")
        self.assertEqual((row["quando"], row["proxima"], row["atrasada"], row["estado"]), ("a-cada 5min", None, None, None))
        self.assertEqual(self.states(self.week("2026-12-24 12:00")), {})
        for rule in ("a-cada 0min", "a-cada 5", "a-cada 5h"):
            with self.assertRaises(ValueError):
                routines.define(self.store, "casa", "Vigia", rule)

    def test_front_is_optional_and_must_exist(self):
        self.front()
        routines.define(self.store, "casa", "Noite", "todo-dia 23:30")
        self.assertNotIn("frente", json.loads(self.lines()[-1]))
        self.assertEqual(routines.define(self.store, "casa", "Noite", front="+Docs")["frente"], "docs")
        self.assertEqual(routines.define(self.store, "casa", "Noite", note="x")["frente"], "docs")
        with self.assertRaises(KeyError):
            routines.define(self.store, "casa", "Noite", front="+Outra")
        self.assertEqual(routines.define(self.store, "casa", "Noite", front="")["frente"], "")

    def test_only_a_fresh_check_says_it_will_run(self):
        routines.define(self.store, "casa", "Resumo", "sab 07:00")
        state = lambda now: self.states(self.week(now))["26"][0]
        with mock.patch.object(routines, "_now", return_value=at("2026-12-24 10:00")):
            routines.dispatch(self.store, "casa", "Resumo", "windows", following="2026-12-26 07:00")
            self.assertEqual(set(json.loads(self.lines()[-1])), {"tipo", "rotina", "onde", "ligada", "proxima", "conferida_em"})
            with self.assertRaises(ValueError):
                routines.dispatch(self.store, "casa", "Resumo", "windows", checked="2026-12-24 11:00")
            with self.assertRaises(ValueError):
                routines.dispatch(self.store, "casa", "Resumo", "cron")
            with self.assertRaises(KeyError):
                routines.dispatch(self.store, "casa", "Outra", "windows")
        self.assertEqual((state("2026-12-25 12:00"), state("2026-12-25 12:01")), ("vai", "marcada"))
        with mock.patch.object(routines, "_now", return_value=at("2026-12-24 11:00")):
            routines.dispatch(self.store, "casa", "Resumo", "windows", False)
        self.assertEqual((state("2026-12-24 12:00"), state("2026-12-25 13:01")), ("desligada", "marcada"))
        with mock.patch.object(routines, "_now", return_value=at("2026-12-24 11:30")):  # passou do Windows para o GitHub
            routines.dispatch(self.store, "casa", "Resumo", "github")
        self.assertEqual(state("2026-12-24 12:00"), "vai")

    def test_closing_a_routine_keeps_its_pending_decision_on_the_screen(self):
        routines.define(self.store, "casa", "Descobertas", "sab 10:00")
        row = routines.register(self.store, "casa", "Descobertas", "Uma ideia", decision="Testar a busca?")
        routines.define(self.store, "casa", "Descobertas", situation="encerrada")
        result = routines.week(self.store)
        self.assertEqual([item["vez"]["decisao"] for item in result["decisoes"]], ["Testar a busca?"])
        self.assertEqual([item["id"] for item in result["rotinas"]], [result["decisoes"][0]["rotina"]])  # a tela busca o nome aqui
        self.assertEqual((self.states(result), result["itens_hoje"]), ({}, []))
        routines.decide(self.store, "casa", row["ultima"]["id"])
        result = routines.week(self.store)
        self.assertEqual((result["decisoes"], result["rotinas"]), ([], []))

    def test_week_skips_what_is_off_and_what_came_before_the_routine(self):
        routines.define(self.store, "casa", "Proposta", "todo-dia 07:00", situation="proposta")
        routines.define(self.store, "casa", "Nova", "todo-dia 07:00", start="2026-12-26")
        self.assertEqual(self.states(self.week("2026-12-24 12:00")), {"26": ["marcada"], "27": ["marcada"]})
        routines.define(self.store, "casa", "Nova", start="")
        self.assertEqual(self.states(self.week("2026-12-24 12:00", since="2026-12-23 20:00")),
                         {"24": ["sem_registro"], "25": ["marcada"], "26": ["marcada"], "27": ["marcada"]})

    def test_decision_waits_until_the_person_decides_and_stays_in_the_history(self):
        card = Tasks(self.store, {}).add("tarefa", "Testar a busca", descricao="Teste")
        routines.define(self.store, "casa", "Descobertas", "sab 10:00")
        routines.register(self.store, "casa", "Descobertas", "Duas ideias", decision="Testar a busca?", tasks=[card["id"]])
        routines.register(self.store, "casa", "Descobertas", "Nada novo")
        waiting = routines.week(self.store)["decisoes"]
        self.assertEqual([(item["vez"]["decisao"], item["vez"]["tarefas"][0]["titulo"]) for item in waiting],
                         [("Testar a busca?", "Testar a busca")])
        editing.handle(server.Board(self.store, dict(machine="trabalho")), "/api/rotinas", dict(vez=waiting[0]["vez"]["id"]))
        result = routines.week(self.store)
        row = result["rotinas"][0]
        self.assertEqual((result["decisoes"], row["vezes"], row["geraram"]), ([], 2, 1))
        self.assertTrue(any(run["decidida"] for run in row["historico"]))
        with self.assertRaises(KeyError):
            routines.decide(self.store, "casa", "vez-00000000")

    def test_confidential_document_never_enters_the_synced_repository(self):
        base = self.root.parent / "base"
        base.mkdir()
        source = self.root.parent / "ata-do-cliente.md"
        source.write_text("conteúdo reservado", encoding="utf-8")
        routines.define(self.store, "casa", "Reunião", "sem-dia")
        with self.assertRaises(ValueError):  # sem base confidencial não há onde guardar
            routines.register(self.store, "casa", "Reunião", "Ata feita", document=str(source), confidential=True, cfg={})
        with self.assertRaises(ValueError):  # caminho local não vai para o registro
            routines.register(self.store, "casa", "Reunião", "Ata feita", document=str(source))
        cfg = dict(confidential=str(base))
        routines.register(self.store, "casa", "Reunião", "Ata feita", document=str(source), confidential=True, cfg=cfg)
        synced = "".join(str(path) + path.read_text(encoding="utf-8") for path in (self.root / "rotinas").rglob("*") if path.is_file())
        self.assertNotIn("ata-do-cliente", synced)
        self.assertNotIn("reservado", synced)
        here, there = (routines.listing(self.store, item)["rotinas"][0]["ultima"] for item in (cfg, {}))
        self.assertEqual((here["disponivel"], there["disponivel"], there["maquina"]), (True, False, "casa"))
        self.assertEqual(routines.document(self.store, cfg, here["id"])[1].decode(), "conteúdo reservado")
        with self.assertRaises(KeyError):
            routines.document(self.store, cfg, "../../dados")

    def test_routine_never_becomes_a_card_and_refreshes_the_screen(self):
        board = server.Board(self.store)
        before = board.fingerprint()
        routines.define(self.store, "casa", "Plano", "qua")
        self.assertNotEqual(board.fingerprint(), before)
        self.assertEqual(self.store.list(), [])


    # Itens da vez (#918)
    ACHADO = dict(tipo="achado", frente="+Docs", texto="Página sem dono", prova="docs/mapa.md")
    DECISAO = dict(tipo="decisao", frente="docs", pergunta="Trocar o nome da página?", sobre="O nome atual confunde.",
                   recomendacao="Trocar.", se_sim="A página muda de nome.", prova="docs/mapa.md")

    def night(self, items=(), round_id=None, when=None, **extra):
        return routines.register(self.store, "casa", "Noite", "Feito", when=when, items=list(items), round_id=round_id, **extra)["ultima"]

    def front(self, name="docs"):
        folder = self.root / "frentes"
        folder.mkdir(exist_ok=True)
        (folder / (name + ".json")).write_text(json.dumps(dict(nome="+" + name.capitalize(), cards=[])), encoding="utf-8")

    def lines(self):
        return (self.root / "rotinas" / "casa.jsonl").read_text(encoding="utf-8").splitlines()

    def test_each_item_goes_to_the_place_of_its_type(self):
        self.front()
        routines.define(self.store, "casa", "Noite", "todo-dia 23:30")
        run = self.night([self.ACHADO, self.DECISAO, dict(tipo="falha", texto="Um chat não foi lido"), dict(self.ACHADO, frente="geral")])
        self.assertEqual([item["destino"] for item in run["itens"]], ["docs", "pessoa", "rotinas", "rotinas"])
        self.assertEqual([item["texto"] for item in routines.items(self.store, "+Docs")], ["Página sem dono"])
        self.assertEqual([entry["vez"]["decisao"] for entry in routines.week(self.store)["decisoes"]], ["Trocar o nome da página?"])

    def test_answered_item_does_not_come_back(self):
        self.front()
        routines.define(self.store, "casa", "Noite", "todo-dia 23:30")
        first, second = self.night([self.ACHADO, dict(self.ACHADO, texto="Outra página")])["itens"]
        with self.assertRaises(ValueError):
            routines.decide(self.store, "casa", first["id"], "talvez")
        self.assertEqual(routines.decide(self.store, "casa", first["id"], "aceito", "Virou card")["resposta"], "aceito")
        routines.decide(self.store, "casa", first["id"], "aceito", "Virou card")
        routines.decide(self.store, "casa", second["id"], "depois")
        self.assertEqual(len(self.lines()), 4)  # definição, vez e uma resposta de cada item
        self.night([self.ACHADO])
        self.assertNotIn("itens", json.loads(self.lines()[-1]))
        self.assertEqual([(item["texto"], item["resposta"]) for item in routines.items(self.store, "docs")], [("Outra página", "depois")])
        self.assertEqual(routines.notice(self.store, "docs"), [])

    def test_same_round_is_recorded_once(self):
        routines.define(self.store, "casa", "Noite", "todo-dia 23:30")
        for _ in range(2):
            self.night([self.ACHADO, self.ACHADO], "20261225-noite")
        self.assertEqual((len(self.lines()), len(routines.items(self.store))), (2, 1))

    def test_refused_item_does_not_lose_the_others_and_warns(self):
        self.front()
        routines.define(self.store, "casa", "Noite", "todo-dia 23:30")
        bad = [dict(self.ACHADO, texto="Sobre Segredo"), dict(self.DECISAO, recomendacao=""), dict(self.DECISAO, pergunta="Sem interrogação"),
               dict(self.ACHADO, prova=""), dict(tipo="outro"), "solto", dict(self.DECISAO, sobre="x" * 201), dict(self.ACHADO, extra="y")]
        run = self.night(bad + [self.ACHADO])
        self.assertEqual((len(run["recusados"]), [item["destino"] for item in run["itens"]]), (8, ["docs", "rotinas"]))
        self.assertNotIn("Segredo", "".join(self.lines()))
        self.assertIn("8 itens recusados", routines.notice(self.store, "rotinas")[0])

    def test_two_failures_in_a_row_give_one_warning_and_a_good_run_clears_it(self):
        routines.define(self.store, "casa", "Noite", "todo-dia 23:30")
        fail = lambda day: self.night(when=day, failed=True)
        fail("2026-12-20 23:30")
        self.assertEqual([(item["texto"], item["grave"]) for item in routines.items(self.store, "rotinas")], [("Noite falhou: Feito", False)])
        fail("2026-12-21 23:30"), fail("2026-12-22 23:30")
        only, = routines.items(self.store, "rotinas")
        self.assertEqual((only["texto"], only["grave"]), ("Noite falhou 3 vezes seguidas: Feito", True))
        routines.decide(self.store, "casa", only["id"], "aceito")
        fail("2026-12-23 23:30")
        self.assertEqual(routines.items(self.store, "rotinas"), [])
        self.night(when="2026-12-24 23:30")
        fail("2026-12-25 08:00")
        self.assertEqual(len(routines.items(self.store, "rotinas")), 1)
        self.night(when="2026-12-25 23:30")
        self.assertEqual(routines.items(self.store, "rotinas"), [])

    def test_risk_warns_once_while_open_and_again_after_answered(self):
        routines.define(self.store, "casa", "Noite", "todo-dia 23:30")
        risk = dict(tipo="falha", texto="Falas perdidas", risco=True)
        self.night([risk]), self.night([risk])
        found, = routines.items(self.store, "rotinas")
        line, = routines.notice(self.store, "rotinas")
        self.assertTrue(line.startswith("Aviso das rotinas (1"))
        routines.decide(self.store, "casa", found["id"], "aceito")
        self.night([risk])
        self.assertEqual(len(routines.items(self.store, "rotinas")), 1)

    def test_notice_is_short_and_silent_without_news(self):
        self.front()
        routines.define(self.store, "casa", "Noite", "todo-dia 23:30")
        self.night()
        self.assertEqual(routines.notice(self.store, "docs"), [])
        self.night([dict(self.ACHADO, texto="Achado %d; com ponto e vírgula " % n + "x" * 120) for n in range(9)])
        line, = routines.notice(self.store, "docs")
        self.assertIn("(9", line)
        self.assertTrue(line.endswith(" e mais 6"))
        self.assertLess(len(line), 420)

    def test_person_answers_the_item_on_the_screen(self):
        self.front()
        routines.define(self.store, "casa", "Noite", "todo-dia 23:30")
        self.night([self.DECISAO])
        entry, = routines.week(self.store)["decisoes"]
        routines.define(self.store, "casa", "Noite", situation="encerrada")
        self.assertEqual(len(routines.week(self.store)["decisoes"]), 1)
        self.assertEqual(entry["vez"]["item"]["recomendacao"], "Trocar.")
        editing.handle(server.Board(self.store, dict(machine="casa")), "/api/rotinas", dict(vez=entry["vez"]["id"], resposta="depois"))
        result = routines.week(self.store)
        self.assertEqual((result["decisoes"], len(result["para_depois"])), ([], 1))

    def test_old_record_without_items_still_reads(self):
        folder = self.root / "rotinas"
        folder.mkdir(exist_ok=True)
        old = [dict(ts="2026-12-20T10:00:00-03:00", tipo="definicao", rotina="antiga", nome="Antiga", quando="sab", quem="agente", onde="",
                    situacao="ativa", nota=""),
               dict(ts="2026-12-20T11:00:00-03:00", tipo="vez", id="vez-0a0a0a0a", rotina="antiga", data="2026-12-20 11:00",
                    resultado="Algo", pendente="", situacao="rodou", tarefas=[], decisao="Testar?")]
        (folder / "casa.jsonl").write_text("".join(json.dumps(line) + "\n" for line in old), encoding="utf-8")
        self.assertEqual((routines.listing(self.store)["rotinas"][0]["ultima"]["itens"], routines.items(self.store)), ([], []))
        routines.decide(self.store, "casa", "vez-0a0a0a0a", "Sim")
        self.assertEqual(routines.week(self.store)["decisoes"], [])

    # Correções da revisão do #918
    RISCO = dict(tipo="falha", texto="Falas perdidas", risco=True)

    def other_pc(self, *entries):
        """Linhas que chegam de outra máquina pela sincronização."""
        base = dict(ts="2026-12-20T10:00:00-03:00", rotina="noite")
        with (self.root / "rotinas" / "trabalho.jsonl").open("a", encoding="utf-8") as stream:
            stream.write("".join(json.dumps(dict(base, **entry)) + "\n" for entry in entries))

    def ready(self):
        self.front()
        routines.define(self.store, "casa", "Noite", "todo-dia 23:30")

    def test_refusal_never_repeats_what_was_typed(self):
        self.ready()
        fields = dict(self.DECISAO, prazo="2026-12-30", se_nao="Fica.")
        bad = [dict(fields, **{field: "Segredo do cliente"}) for field in fields]
        bad += [dict(self.ACHADO, **{field: "Segredo do cliente"}) for field in ("frente", "texto", "prova")]
        bad += [dict(self.ACHADO, **{"Segredo": "x"}), dict(self.DECISAO, tarefa="Segredo"), dict(self.DECISAO, prazo="Segredo")]
        run = self.night(bad)
        self.assertEqual(len(run["recusados"]), len(bad))
        self.assertNotIn("segredo", "".join(self.lines()).casefold())

    def test_wrong_type_refuses_only_that_item(self):
        self.ready()
        wrong = [dict(self.ACHADO, **{field: value}) for field in ("tipo", "frente", "texto", "prova") for value in (5, ["x"], {"a": 1})]
        wrong += [dict(self.DECISAO, **{field: 5}) for field in ("sobre", "tarefa", "prazo", "se_nao")] + [dict(self.RISCO, risco="não"), None, 3]
        run = self.night(wrong + [self.ACHADO])
        self.assertEqual((len(run["recusados"]), run["itens"][0]["texto"]), (len(wrong), "Página sem dono"))

    def test_malformed_record_is_ignored_and_the_good_ones_stay(self):
        self.ready()
        self.night([self.ACHADO])
        good = dict(id="item-1", tipo="achado", frente="docs", prova="x", texto="Bom", destino="docs")
        run = lambda number, **extra: dict(dict(tipo="vez", id="vez-%d" % number, data="2026-12-20 10:00", resultado="x", situacao="rodou"), **extra)
        without = lambda item, field: {key: value for key, value in item.items() if key != field}
        self.other_pc(without(run(1), "data"), run(2, data="ontem"), run(3, data=None), run(4, itens="x"), run(5, itens={"a": 1}), without(run(6), "id"),
                      run(7, itens=[without(good, "id"), without(good, "destino"), dict(good, texto=None), dict(good, tipo=[]), "x", None]),
                      run(8, itens=[dict(good, id="item-2", tipo="decisao", destino="pessoa", texto="", pergunta=None)]), run(9, id=["x"]),
                      run(10, itens=[good], tarefas=5, recusados=5, resultado=None), dict(tipo="definicao"), dict(tipo="definicao", nome=None, quando="qua"),
                      dict(tipo="definicao", nome="Noite", quando="nunca", situacao="ativa"), dict(tipo="definicao", nome="Noite", quando="qua", situacao="outra"),
                      dict(tipo="resposta", item=["x"], resposta="aceito"), dict(tipo="decidida", vez={}), dict(tipo="vez", rotina=["x"]), dict(tipo="vez", ts="0001-01-01T00:00:00"))
        self.assertEqual({item["texto"] for item in routines.items(self.store, "docs")}, {"Bom", "Página sem dono"})
        self.assertEqual(len(routines.notice(self.store, "docs")), 1)
        self.assertEqual(routines.week(self.store)["rotinas"][0]["quando"], "todo-dia 23:30")

    def test_same_round_from_two_machines_shows_once_and_keeps_every_item(self):
        self.ready()
        self.night([self.ACHADO, self.DECISAO], "r1")
        twin = json.loads(self.lines()[-1])
        extra = dict(twin["itens"][0], id="item-extra", texto="Só no outro")
        self.other_pc(dict(twin, maquina="trabalho", itens=twin["itens"] + [extra]))
        self.other_pc(dict(twin, id="vez-0b0b0b0b", itens=twin["itens"][:1]))  # o mesmo item noutra vez
        self.assertEqual(sorted(item["texto"] for item in routines.items(self.store)), ["Página sem dono", "Só no outro", "Trocar o nome da página?"])
        result = routines.week(self.store)
        self.assertEqual((len(result["decisoes"]), result["rotinas"][0]["vezes"]), (1, 2))

    def test_small_writing_differences_are_the_same_item_and_are_counted(self):
        self.ready()
        run = self.night([self.ACHADO, dict(self.ACHADO, texto=" PAGINA  sem dono. ", prova="outra hora"), self.DECISAO,
                          dict(self.DECISAO, sobre="O NOME atual  confunde"), dict(self.DECISAO, sobre="Outro motivo")])
        self.assertEqual((len(run["itens"]), run["repetidos"]), (3, 2))
        routines.decide(self.store, "casa", run["itens"][0]["id"], "descartado")
        self.night([dict(self.ACHADO, texto="página sem dono!")])
        self.assertEqual(json.loads(self.lines()[-1])["repetidos"], 1)
        self.assertEqual(routines.items(self.store, "docs"), [])

    def test_failure_that_comes_back_with_risk_warns(self):
        self.ready()
        open_ones = lambda: [(item["grave"], item["resposta"]) for item in routines.items(self.store, "rotinas")]
        self.night([dict(self.RISCO, risco=False)])
        self.night([self.RISCO])
        self.assertEqual(open_ones(), [(True, "")])
        self.night([dict(self.RISCO, risco=False)]), self.night([self.RISCO])
        self.assertEqual(open_ones(), [(True, "")])
        routines.decide(self.store, "casa", routines.items(self.store, "rotinas")[0]["id"], "depois")
        self.assertEqual(routines.notice(self.store, "rotinas"), [])
        self.night([self.RISCO])
        self.assertEqual(open_ones(), [(True, "")])
        self.night([dict(self.RISCO, texto="Outra", risco=False), dict(self.RISCO, texto="Outra")])
        self.assertEqual(open_ones(), [(True, ""), (True, "")])

    def test_older_run_from_another_machine_does_not_reopen_answered_failures(self):
        for situation, expected in (("falhou", []), ("rodou", [])):
            with self.subTest(situation=situation):
                self.setUp()
                self.ready()
                self.night(when="2026-12-21 23:30", failed=True), self.night(when="2026-12-23 23:30", failed=True)
                routines.decide(self.store, "casa", routines.items(self.store, "rotinas")[0]["id"], "aceito")
                day = "2026-12-20 23:30" if situation == "falhou" else "2026-12-22 23:30"
                self.other_pc(dict(tipo="vez", id="vez-0c0c0c0c", data=day, resultado="x", situacao=situation))
                self.assertEqual(routines.items(self.store, "rotinas"), expected)

    def test_older_item_from_another_machine_does_not_reopen_the_answered_one(self):
        self.ready()
        run = self.night([self.RISCO])
        routines.decide(self.store, "casa", run["itens"][0]["id"], "aceito")
        self.other_pc(dict(tipo="vez", id="vez-0d0d0d0d", data="2026-12-20 10:00", resultado="x", itens=[dict(
            run["itens"][0], id="item-antigo")]))
        self.assertEqual(routines.items(self.store, "rotinas"), [])

    def test_answer_to_the_first_failure_does_not_hide_the_second(self):
        self.ready()
        self.night(when="2026-12-21 23:30", failed=True)
        routines.decide(self.store, "casa", routines.items(self.store, "rotinas")[0]["id"], "aceito")
        self.assertEqual(routines.items(self.store, "rotinas"), [])
        self.night(when="2026-12-22 23:30", failed=True)
        found, = routines.items(self.store, "rotinas")
        self.assertTrue(found["grave"])
        routines.decide(self.store, "casa", found["id"], "depois")
        self.assertEqual(routines.notice(self.store, "rotinas"), [])
        self.night(when="2026-12-23 23:30", failed=True)
        self.assertEqual(len(routines.notice(self.store, "rotinas")), 1)

    def test_risk_text_is_never_cut(self):
        self.ready()
        text = "Perda " + "x" * 180 + " fim"
        self.night([dict(self.RISCO, texto=text)])
        self.assertIn(text, routines.notice(self.store, "rotinas")[0])


if __name__ == "__main__":
    unittest.main()
