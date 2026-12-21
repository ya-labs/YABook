"""Planejamento da semana e limites de uso (#927)."""
import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import editing, plan, server
from tasks_runtime.commands import Tasks, today
from tasks_runtime.store import TaskStore, scaffold


class PlanTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "dados"
        self.codex = Path(tmp.name) / "codex"
        scaffold(self.root)
        self.store = TaskStore(self.root, terms=["Segredo"])
        tasks = Tasks(self.store, {})
        for number in range(1, 6):
            tasks.add("tarefa", "Tarefa %d" % number, size=1, descricao="Teste")
        env = mock.patch.dict(os.environ, {"CODEX_HOME": str(self.codex)})
        env.start()
        self.addCleanup(env.stop)
        self.now = datetime.datetime.now().astimezone()
        monday = today() - datetime.timedelta(days=today().weekday())
        self.days = [(monday + datetime.timedelta(days=n)).isoformat() for n in range(7)]

    def week(self, current, activity=None):
        """Semana vista no dia `current`, com atividade capturada opcional por data."""
        days = [dict(data=date, tarefas=(activity or {}).get(date, [])) for date in self.days]
        return {day["data"]: day for day in plan.week(self.store, days, current)["dias"]}

    def account(self, name, now=None):
        return next(item for item in plan.usage(self.store, now) if item["conta"] == name)

    def reading(self, used, days=2, account="claude"):
        renews = self.now + datetime.timedelta(days=days)
        plan.record_usage(self.store, "casa", account, used, renews.strftime("%Y-%m-%d %H:%M"))
        return renews

    # Dias --------------------------------------------------------------------
    def test_plan_made_in_the_conversation_reaches_the_board_and_the_other_machine(self):
        board = server.Board(self.store)
        before, future = board.fingerprint(), (today() + datetime.timedelta(days=9)).isoformat()
        plan.edit_day(self.store, "casa", future, ["@1", "Enviar os convites"])
        self.assertNotEqual(board.fingerprint(), before)  # o site é avisado
        plan.edit_day(self.store, "trabalho", future, ["@2 Só a triagem"])
        day = next(d for d in board.plan(future)["dias"] if d["data"] == future)
        self.assertEqual([i["texto"] for i in day["itens"]], ["Tarefa 1", "Enviar os convites", "Só a triagem"])
        self.assertEqual([i.get("numero") for i in day["itens"]], [1, None, 2])
        self.assertEqual(day["situacao"], "planejado")
        self.assertEqual(sorted(p.name for p in (self.root / "plano").iterdir()), ["casa.jsonl", "trabalho.jsonl"])

    def test_situation_of_each_day(self):
        past, done, current, future = self.days[0], self.days[1], self.days[3], self.days[4]
        for date in (past, done, future):
            plan.edit_day(self.store, "casa", date, ["Reunião"])
        plan.close_item(self.store, "casa", done, 1, "feito")
        week = self.week(current)
        self.assertEqual([week[d]["situacao"] for d in self.days],
                         ["a_fechar", "fechado", "livre", "hoje", "planejado", "livre", "livre"])

    def test_item_not_done_needs_a_reason_and_goes_to_another_day(self):
        monday, tuesday, wednesday = self.days[:3]
        plan.edit_day(self.store, "casa", monday, ["@1 Convites"])
        for reason, to in ((None, tuesday), ("Faltou a data", monday)):
            with self.assertRaises(ValueError):
                plan.close_item(self.store, "casa", monday, 1, "nao_feito", reason, to)
        plan.close_item(self.store, "casa", monday, 1, "nao_feito", "Faltou a data", tuesday)
        week = self.week(tuesday)
        origin, moved = week[monday]["itens"][0], week[tuesday]["itens"][0]
        self.assertEqual((origin["estado"], origin["motivo"], origin["para"]), ("nao_feito", "Faltou a data", tuesday))
        self.assertEqual((moved["texto"], moved["estado"], moved["de"], moved["numero"]), ("Convites", "pendente", monday, 1))
        self.assertEqual(week[monday]["situacao"], "fechado")
        with self.assertRaises(ValueError):  # já está em outro dia: não duplica
            plan.close_item(self.store, "casa", monday, 1, "nao_feito", "De novo", wednesday)

    def test_day_has_no_limit_of_commitments(self):
        monday, tuesday = self.days[:2]
        plan.edit_day(self.store, "casa", monday, ["Convites"])
        plan.edit_day(self.store, "casa", tuesday, ["Item %d" % n for n in range(12)])
        plan.close_item(self.store, "casa", monday, 1, "nao_feito", "Sem tempo", tuesday)
        self.assertEqual(len(self.week(tuesday)[tuesday]["itens"]), 13)

    def test_card_finished_does_not_confirm_the_commitment(self):
        plan.edit_day(self.store, "casa", self.days[0], ["@1"])
        card = self.store.get(self.store.resolve("@1"))
        self.store.save(dict(card["data"], coluna=self.store.column_ids("concluido")[0]), card["body"], card["revision"])
        self.assertEqual(self.week(self.days[1])[self.days[0]]["itens"][0]["estado"], "pendente")

    def test_day_refuses_invalid_changes(self):
        date = self.days[0]
        for add, remove in ((["@99"], None), (["entregar Segredo"], None), ([" "], None),
                            ([], 1), ([], None)):
            with self.assertRaises((ValueError, KeyError)):
                plan.edit_day(self.store, "casa", date, add, remove)
        self.assertFalse((self.root / "plano").exists())
        plan.edit_day(self.store, "casa", date, ["A", "B"])
        self.assertEqual([i["texto"] for i in plan.edit_day(self.store, "casa", date, ["C"], 1)["itens"]], ["B", "C"])

    def test_free_comes_from_captured_work_without_the_commitments(self):
        date = self.days[0]
        ids = [self.store.resolve("@%d" % n) for n in range(1, 6)]
        captured = [dict(tarefa=key, titulo=key, horas=hours, informado=0) for key, hours in zip(ids, (3, .5, 2, 1, .2))]
        plan.edit_day(self.store, "casa", date, ["@1"])
        day = self.week(self.days[1], {date: captured})[date]
        self.assertEqual([t["tarefa"] for t in day["livre"]], [ids[2], ids[3], ids[1], ids[4]])

    # Período, ciclo e limite do dia --------------------------------------------
    def period(self, first, current, used=None):
        """Sete dias desde `first`, com o Claude lido em `used` e renovando na quarta, 23/12/2026, às 16h."""
        now = datetime.datetime.fromisoformat(current + "T12:00:00").astimezone()
        with mock.patch.object(plan, "_now", return_value=now):
            if used is not None:
                plan.record_usage(self.store, "casa", "claude", used, "2026-12-23 16:00")
            start = datetime.date.fromisoformat(first)
            days = [dict(data=(start + datetime.timedelta(days=n)).isoformat(), tarefas=[]) for n in range(7)]
            return plan.week(self.store, days, current)

    def test_board_opens_today_and_the_activity_stays_from_monday(self):
        board = server.Board(self.store)
        self.assertEqual([d["data"] for d in board.plan()["dias"]],
                         [(today() + datetime.timedelta(days=n)).isoformat() for n in range(8)])
        self.assertEqual([d["data"] for d in board.week()["dias"]], self.days)

    def test_cycle_closes_on_the_renewal_day(self):
        for used in (None, 59):  # sem leitura, vale a quarta-feira
            days = self.period("2026-12-19", "2026-12-19", used)["dias"]
            self.assertEqual([d["ciclo"]["situacao"] for d in days], ["atual"] * 5 + ["a_planejar"] * 2)
            self.assertEqual((days[0]["ciclo"]["inicio"], days[0]["ciclo"]["fim"]), ("2026-12-16", "2026-12-23"))
        before = self.period("2026-12-12", "2026-12-19")["dias"]
        self.assertEqual([d["ciclo"]["situacao"] for d in before], ["anterior"] * 5 + ["atual"] * 2)

    def test_daily_reference_reaches_the_limit_on_the_renewal_day(self):
        claude = lambda result: [day["uso"][1] for day in result["dias"]]
        result = self.period("2026-12-19", "2026-12-19", 64)
        self.assertEqual([[u["conta"] for u in d["uso"]] for d in result["dias"]], [["claude-empresa", "claude", "codex"]] * 7)
        self.assertTrue(all(d["uso"][0]["primeiro"] and "limite" not in d["uso"][0] for d in result["dias"]))
        days = claude(result)
        self.assertEqual([round(d["limite"]) for d in days], [71, 78, 85, 92, 94, 15, 30])
        self.assertEqual([d.get("limite_final") for d in days], [None] * 4 + [100] + [None] * 2)
        self.assertEqual([d.get("renova") for d in days], [None] * 4 + ["16:00"] + [None] * 2)
        later = claude(self.period("2026-12-26", "2026-12-19"))
        self.assertEqual([round(d["limite"]) for d in later], [44, 59, 74, 89, 94, 15, 30])
        above = claude(self.period("2026-12-19", "2026-12-19", 95))
        self.assertEqual([d["limite"] for d in above[:5]], [94] * 5)
        self.assertEqual(claude(self.period("2026-12-23", "2026-12-23"))[0]["limite"], 94)
        plan.remove_account(self.store, "casa", "codex")  # sai dos dias e volta pelo mesmo cadastro
        self.assertEqual(len(self.period("2026-12-19", "2026-12-19")["dias"][0]["uso"]), 2)
        plan.add_account(self.store, "casa", "Codex")
        self.assertEqual(self.period("2026-12-19", "2026-12-19")["dias"][0]["uso"][2]["conta"], "codex")

    def test_account_spent_first_rises_from_its_renewal_and_accepts_a_day_without_hour(self):
        now = datetime.datetime.fromisoformat("2026-12-19T12:00:00").astimezone()
        with mock.patch.object(plan, "_now", return_value=now):
            plan.record_usage(self.store, "casa", "claude-empresa", renews="2026-12-20")
        company = lambda: [day["uso"][0] for day in self.period("2026-12-19", "2026-12-19")["dias"]]
        self.assertEqual([d.get("renova") for d in company()], [None, ""] + [None] * 5)
        self.assertTrue(all(d["primeiro"] for d in company()))
        with mock.patch.object(plan, "_now", return_value=now):
            plan.record_usage(self.store, "casa", "claude-empresa", 80, "2026-12-20 10:00")
        self.assertEqual([d["limite"] for d in company()], [100, 100, 35, 70, 100, 100, 100])
        self.assertEqual(company()[1]["renova"], "10:00")

    def test_open_day_links_the_newest_pull_request_of_the_card(self):
        card = self.store.get(self.store.resolve("@1"))
        self.store.save(dict(card["data"], issue=["org/repo#7"], proximo_passo="Revisar o PR #12"),
                        "https://github.com/org/repo/pull/9 e https://github.com/outro/repo/pull/99", card["revision"])
        plan.edit_day(self.store, "casa", self.days[0], ["@1", "@2"])
        items = self.week(self.days[0])[self.days[0]]["itens"]
        self.assertEqual(items[0]["pr"], dict(numero=12, url="https://github.com/org/repo/pull/12"))
        self.assertNotIn("pr", items[1])

    def test_day_without_reading_has_no_number_and_the_past_shows_what_was_read(self):
        result = self.period("2026-12-16", "2026-12-19")
        self.assertFalse([item for day in result["dias"] for item in day["uso"] if "limite" in item or "usado" in item])
        self.period("2026-12-18", "2026-12-18", 50)
        self.period("2026-12-18", "2026-12-18", 57)
        days = self.period("2026-12-17", "2026-12-19")["dias"]
        self.assertEqual([day["uso"][1].get("usado") for day in days[:3]], [None, 57, None])

    def test_past_days_with_open_commitments_are_listed(self):
        for date in ("2026-12-10", "2026-12-18", "2026-12-19"):
            plan.edit_day(self.store, "casa", date, ["Reunião"])
        self.assertEqual(self.period("2026-12-19", "2026-12-19")["a_fechar"], ["2026-12-10", "2026-12-18"])
        plan.close_item(self.store, "casa", "2026-12-10", 1, "feito")
        self.assertEqual(self.period("2026-12-19", "2026-12-19")["a_fechar"], ["2026-12-18"])

    # Uso e limites -----------------------------------------------------------
    def test_without_source_there_is_no_percentage(self):
        accounts = plan.usage(self.store)
        self.assertEqual([a["conta"] for a in accounts], ["claude-empresa", "claude", "codex"])
        for account in accounts:
            self.assertEqual(account["estado"], "sem_dados")
            self.assertNotIn("usado", account)

    def test_accounts_are_separate_and_renewal_alone_is_not_a_reading(self):
        self.reading(57)
        self.reading(None, account="claude-empresa")
        self.assertEqual(self.account("claude")["resta"], 43)
        company = self.account("claude-empresa")
        self.assertEqual(company["estado"], "sem_dados")
        self.assertIn("renova", company)

    def test_percentage_and_warning_disappear_after_renewal(self):
        renews = self.reading(95)
        self.assertEqual(self.account("claude")["aviso"], "maximo")
        after = self.account("claude", renews + datetime.timedelta(minutes=1))
        self.assertEqual(after["estado"], "renovado")
        for key in ("usado", "resta", "aviso", "renova"):
            self.assertNotIn(key, after)

    def test_warnings_follow_editable_limits(self):
        for used, expected in ((75, None), (76, "desenvolver"), (90, "desenvolver"), (91, "maximo")):
            self.reading(used)
            self.assertEqual(self.account("claude").get("aviso"), expected, used)
        plan.set_limits(self.store, "casa", "claude", maximum=95)
        self.assertEqual(self.account("claude")["aviso"], "desenvolver")
        self.assertEqual([self.account("codex")[k] for k in ("desenvolver", "maximo")], [75, 90])
        with self.assertRaises(ValueError):
            plan.set_limits(self.store, "casa", develop=96)

    def app_reading(self, used, read, account="claude", **extra):
        """Leitura que o aplicativo grava sem a renovação, como `_import` em accounts.py."""
        entry = dict(ts=read.isoformat(), tipo="uso", conta=account, usado=used, fonte="aplicativo", **extra)
        (self.root / "plano").mkdir(exist_ok=True)
        with (self.root / "plano" / "trabalho.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")

    def test_app_reading_without_renewal_uses_the_renewal_informed_later(self):
        self.app_reading(56, self.now - datetime.timedelta(hours=5))
        renews = self.reading(None)
        account = self.account("claude")
        self.assertEqual((account["estado"], account["usado"]), ("atual", 56))
        self.assertEqual(account["renova"], renews.isoformat(timespec="minutes"))

    def test_app_reading_after_the_renewal_falls_in_the_next_week(self):
        renews = self.reading(95, days=1)
        later = renews + datetime.timedelta(days=1)
        self.app_reading(0, later, curta=dict(usado=0))
        account = self.account("claude", later + datetime.timedelta(hours=1))
        self.assertEqual((account["estado"], account["usado"]), ("atual", 0))
        self.assertEqual(account["renova"], (renews + datetime.timedelta(days=7)).isoformat(timespec="minutes"))
        self.assertEqual(account["curta"]["estado"], "sem_dados")  # a janela de 5 horas não se repete sozinha

    def test_app_reading_from_before_the_last_renewal_stays_hidden(self):
        renews = self.reading(None)
        self.app_reading(56, renews - datetime.timedelta(days=8))
        account = self.account("claude")
        self.assertEqual(account["estado"], "sem_dados")
        self.assertNotIn("usado", account)

    def test_usage_refuses_invalid_reading(self):
        valid = (self.now + datetime.timedelta(days=2)).isoformat()
        past = (self.now - datetime.timedelta(hours=1)).isoformat()
        for used, renews in ((101, valid), (10, past), (10, "quarta"), (10, None)):
            with self.assertRaises(ValueError):
                plan.record_usage(self.store, "casa", "claude", used, renews)

    def codex_session(self, number, read, used, renews, limit="codex"):
        folder = self.codex / "sessions"
        folder.mkdir(parents=True, exist_ok=True)
        short = int((self.now + datetime.timedelta(hours=1)).timestamp())
        limits = dict(limit_id=limit, primary=dict(used_percent=33, window_minutes=300, resets_at=short),
                      secondary=dict(used_percent=used, window_minutes=10080, resets_at=int(renews.timestamp())))
        event = dict(timestamp=read.isoformat(), type="event_msg", payload=dict(type="token_count", rate_limits=limits))
        name = "rollout-x-%08d-0000-0000-0000-000000000000.jsonl" % number
        (folder / name).write_text(json.dumps(event) + "\n", encoding="utf-8")

    def test_codex_uses_the_latest_weekly_window_and_ignores_other_limits(self):
        renews = self.now + datetime.timedelta(days=3)
        self.codex_session(1, self.now - datetime.timedelta(hours=1), 20, renews)
        self.codex_session(2, self.now - datetime.timedelta(hours=5), 12, renews)
        self.codex_session(3, self.now, 80, renews, limit="outro-modelo")
        self.assertEqual(self.account("codex")["usado"], 20)
        self.assertEqual(self.account("codex")["curta"]["usado"], 33)
        later = self.account("codex", self.now + datetime.timedelta(hours=2))  # as janelas viram em horas diferentes
        self.assertEqual((later["estado"], later["curta"]["estado"]), ("atual", "renovado"))
        self.assertNotIn("usado", later["curta"])
        self.assertEqual(self.account("codex", renews)["estado"], "renovado")

    def test_short_window_is_registered_apart_from_the_week(self):
        soon = (self.now + datetime.timedelta(hours=2)).isoformat()
        plan.record_usage(self.store, "casa", "Claude pessoal", short_used=30, short_renews=soon)
        account = self.account("claude")
        self.assertEqual((account["estado"], account["curta"]["resta"]), ("sem_dados", 70))
        for values in (dict(short_used=30), dict(short_used=30, short_renews=(self.now + datetime.timedelta(hours=9)).isoformat()), {}):
            with self.assertRaises(ValueError):
                plan.record_usage(self.store, "casa", "claude", **values)

    def test_accounts_are_added_and_removed_from_the_board(self):
        board, post = server.Board(self.store, {"machine": "casa"}), editing.handle
        self.reading(57)
        names = lambda: [item["nome"] for item in plan.usage(self.store)]
        post(board, "/api/plano/contas", dict(acao="adicionar", conta="Kilo"))
        self.reading(12, account="kilo")
        post(board, "/api/plano/contas", dict(acao="remover", conta="claude"))
        self.assertEqual(names(), ["Claude da empresa", "Codex", "Kilo"])
        for conta in ("kilo", "", "Conta Segredo"):
            with self.assertRaises(ValueError):
                post(board, "/api/plano/contas", dict(acao="adicionar", conta=conta))
        with self.assertRaises(ValueError):
            self.reading(10)  # conta removida não recebe leitura
        post(board, "/api/plano/contas", dict(acao="adicionar", conta="Claude pessoal"))
        self.assertEqual(self.account("claude")["usado"], 57)  # volta com a leitura que tinha


if __name__ == "__main__":
    unittest.main()
