"""Tela Semana: limites de uso, metas por dia, reuniões e o próximo card de cada plano (#927, #965)."""
import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import editing, fronts, plan, reminders, server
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
        for context in (mock.patch.dict(os.environ, {"CODEX_HOME": str(self.codex)}), mock.patch("os.fsync")):  # sem forçar o disco
            context.start()
            self.addCleanup(context.stop)
        self.now = datetime.datetime.now().astimezone()
        monday = today() - datetime.timedelta(days=today().weekday())
        self.days = [(monday + datetime.timedelta(days=n)).isoformat() for n in range(7)]

    def account(self, name, now=None):
        return next(item for item in plan.usage(self.store, now) if item["conta"] == name)

    def reading(self, used, days=2, account="claude"):
        renews = self.now + datetime.timedelta(days=days)
        plan.record_usage(self.store, "casa", account, used, renews.strftime("%Y-%m-%d %H:%M"))
        return renews

    # Dias e metas --------------------------------------------
    def period(self, first, current, used=None):
        """Sete dias desde `first`, com o Claude lido em `used` e renovando na quarta, 23/12/2026, às 16h."""
        now = datetime.datetime.fromisoformat(current + "T12:00:00").astimezone()
        with mock.patch.object(plan, "_now", return_value=now):
            if used is not None:
                plan.record_usage(self.store, "casa", "claude", used, "2026-12-23 16:00")
            result = plan.week(self.store, first, current, "casa")
            return dict(result, dias=result["dias"][:7])

    def test_board_opens_today_and_the_activity_stays_from_monday(self):
        board = server.Board(self.store)
        self.assertEqual([d["data"] for d in board.plan()["dias"]],
                         [(today() + datetime.timedelta(days=n)).isoformat() for n in range(8)])
        self.assertEqual([d["data"] for d in board.week()["dias"]], self.days)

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
        self.assertEqual([d["limite"] for d in above[:5]], [70.9] + [94] * 4)  # a meta de hoje não sobe com o uso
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

    def test_day_without_reading_has_no_number_and_the_past_shows_what_was_read(self):
        result = self.period("2026-12-16", "2026-12-19")
        self.assertFalse([item for day in result["dias"] for item in day["uso"] if "limite" in item or "usado" in item])
        self.period("2026-12-18", "2026-12-18", 50)
        self.period("2026-12-18", "2026-12-18", 57)
        days = self.period("2026-12-17", "2026-12-19")["dias"]
        self.assertEqual([day["uso"][1].get("usado") for day in days[:3]], [None, 57, None])

    def test_goal_of_today_stays_still_while_the_usage_grows(self):
        def limits(used, hour):
            now = datetime.datetime.fromisoformat("2026-12-19T%02d:00:00" % hour).astimezone()
            with mock.patch.object(plan, "_now", return_value=now):
                plan.record_usage(self.store, "casa", "claude", used, "2026-12-23 16:00")
                return [day["uso"][1]["limite"] for day in plan.week(self.store, "2026-12-19", "2026-12-19")["dias"][:3]]
        first = limits(64, 8)
        self.assertEqual(limits(70, 15), first)
        self.assertEqual(first[0], limits(80, 20)[0])  # passou da meta: hoje não muda, os seguintes dividem o que sobrou
        self.assertGreater(limits(80, 21)[1], first[1])

    def test_changing_the_renewal_changes_the_goals_of_the_next_days(self):
        now = datetime.datetime.fromisoformat("2026-12-21T12:00:00").astimezone()
        with mock.patch.object(plan, "_now", return_value=now):
            limits = lambda: [round(day["uso"][1].get("limite")) for day in plan.week(self.store, "2026-12-21", "2026-12-21")["dias"][:4]]
            plan.record_usage(self.store, "casa", "claude", 86, "2026-12-23 16:00")
            self.assertEqual(limits(), [89, 93, 94, 15])
            plan.record_usage(self.store, "casa", "claude", 0, "2026-12-28 11:00")  # limite redefinido hoje
            self.assertEqual(limits(), [13, 26, 38, 51])

    def test_day_brings_meetings_still_to_come_and_nothing_to_charge(self):
        create = lambda text, target, date: reminders.create(self.store.root, "casa", text, target, due=date, store=self.store)
        create("Reunião do time", "maquina:casa", "2026-12-21 09:30")
        create("Levar o crachá", "maquina:casa", "2026-12-21")
        create("Reunião de outro lugar", "maquina:trabalho", "2026-12-21 10:00")
        result = self.period("2026-12-19", "2026-12-19")
        self.assertEqual(result["dias"][2]["lembretes"], [dict(texto="Levar o crachá", hora=""), dict(texto="Reunião do time", hora="09:30")])
        self.assertEqual(set(result["dias"][0]), {"data", "uso", "lembretes"})

    def test_old_reading_is_marked_and_keeps_its_hour(self):
        self.reading(57)
        self.assertNotIn("antiga", self.account("claude"))
        later = self.account("claude", self.now + datetime.timedelta(hours=1))
        self.assertTrue(later["antiga"])
        self.assertIn("lido", later)

    # Planos ------------------------------------------------------------------
    def move(self, number, column, **fields):
        card = self.store.get(self.store.resolve("@%d" % number))
        self.store.save(dict(card["data"], coluna=column, **fields), card["body"], card["revision"])

    def test_pick_now_brings_the_next_free_card_of_each_active_plan(self):
        for number, title in enumerate(("Sexta", "Sétima"), 6):
            Tasks(self.store, {}).add("tarefa", title, size=1, descricao="Teste")
        fronts.define(self.store, "+Tasks", plan=dict(cards=[dict(card=n) for n in (1, 2, 3, 4)]))
        fronts.define(self.store, "+Docs", plan=dict(cards=[dict(card=5)]))
        fronts.define(self.store, "+Pronta", plan=dict(cards=[dict(card=6)]))
        self.move(1, self.store.column_ids("ativo")[0])
        self.move(2, "backlog", dependencias=[self.store.resolve("@1")])  # depende de um card aberto
        self.move(3, "backlog", aguardando="Resposta do cliente")
        self.move(5, "backlog", prioridade=1)
        self.move(6, "concluido")
        found = fronts.next_cards(self.store)
        self.assertEqual([(item["plano"], item["card"]["numero"], [card["numero"] for card in item["andamento"]]) for item in found],
                         [("+Docs", 5, []), ("+Tasks", 4, [1])])

    def test_finished_cards_are_split_between_the_plan_and_outside(self):
        fronts.define(self.store, "+Tasks", plan=dict(cards=[dict(card=1), dict(card=2)]))
        for number in (1, 3, 4):
            self.move(number, "concluido")
        self.assertEqual(fronts.delivered(self.store), dict(dias=7, do_plano=1, fora_do_plano=2))
        later = today() + datetime.timedelta(days=30)
        self.assertEqual(fronts.delivered(self.store, today=later), dict(dias=7, do_plano=0, fora_do_plano=0))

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
        self.reading(95, account="claude-empresa")
        self.assertNotIn("aviso", self.account("claude-empresa"))  # gasta primeiro, até 100%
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
