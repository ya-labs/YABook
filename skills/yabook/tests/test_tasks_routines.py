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
        found = routines._schedule(rule, at(since), at(last) if last else None, at(now))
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
                                               "24": ["vai"], "25": ["vai"], "26": ["vai"], "27": ["vai"]})
        self.assertEqual((result["hoje"], [item["estado"] for item in result["itens_hoje"]]), ("2026-12-24", ["vai"]))
        other = self.week("2026-12-24 06:00", "2027-01-02")
        self.assertEqual((other["dias"][0]["data"], other["hoje"], len(other["itens_hoje"])), ("2026-12-28", "2026-12-24", 1))

    def test_late_run_shows_on_its_day_and_clears_the_planned_one(self):
        routines.define(self.store, "casa", "Plano", "seg 16:00")
        with mock.patch.object(routines, "_now", return_value=at("2026-12-24 12:00")):
            routines.register(self.store, "casa", "Plano", "Feito", when="2026-12-22 09:00")
        self.assertEqual(self.states(self.week("2026-12-24 12:00")), {"22": ["rodou"]})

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
        self.assertEqual(today("2026-12-21 02:00"), [("agora", None), ("vai", None)])
        self.assertEqual(today("2026-12-21 08:00"), [("vai", None)])
        with mock.patch.object(routines, "_now", return_value=at("2026-12-24 12:00")):
            routines.register(self.store, "casa", "Noite", "Três achados", when="2026-12-21 06:30")
        self.assertEqual(today("2026-12-21 08:00"), [("rodou", "Três achados"), ("vai", None)])
        self.assertEqual(today("2026-12-22 08:00"), [("vai", None)])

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
        self.assertEqual(self.states(self.week("2026-12-24 12:00")), {"26": ["vai"], "27": ["vai"]})
        routines.define(self.store, "casa", "Nova", start="")
        self.assertEqual(self.states(self.week("2026-12-24 12:00", since="2026-12-23 20:00")),
                         {"24": ["sem_registro"], "25": ["vai"], "26": ["vai"], "27": ["vai"]})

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


if __name__ == "__main__":
    unittest.main()
