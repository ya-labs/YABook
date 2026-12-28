"""Uso das contas do Claude (#815): contagem, estimativa, correção, avisos e várias conversas ao mesmo tempo."""
import datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import real_config
import yabook_hook
from tasks_runtime import accounts, plan
from tasks_runtime.store import TaskStore, scaffold

HOUR, DAY = 3600, 86400
COMPANY, PERSONAL = "org-empresa", "org-pessoal"


def iso(moment):
    return datetime.datetime.fromtimestamp(moment).astimezone().isoformat()


def reply(identifier, moment, dollars=1.0, **extra):
    """Uma linha de resposta que custa `dollars` na tabela: saída do Opus a 20 por milhão."""
    usage = dict(input_tokens=0, output_tokens=int(dollars * 50000), cache_read_input_tokens=0, cache_creation_input_tokens=0)
    return json.dumps(dict(type="assistant", timestamp=iso(moment), message=dict(
        id=identifier, model="claude-opus-5-5", usage=usage, content=[]), **extra)) + "\n"


class AccountsCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "dados"
        self.config = self.base / "cfg" / "config.json"
        self.environ = dict(HOME=str(self.base), USERPROFILE=str(self.base), LOCALAPPDATA=str(self.base / "local"),
                            APPDATA=str(self.base / "roaming"), YABOOK_CONFIG=str(self.config),
                            CLAUDE_CODE_ORGANIZATION_UUID=COMPANY, CLAUDE_CONFIG_DIR="", CODEX_HOME="", CLAUDECODE="1")
        self.asked = []
        for context in (patch.dict(os.environ, self.environ), patch.object(accounts, "notify", self.notify),
                        patch.object(accounts, "ask", lambda: self.asked.append(1)),
                        patch("os.fsync")):  # sem forçar o disco: só deixa os testes rápidos
            context.start()
            self.addCleanup(context.stop)
        scaffold(self.root)
        self.store = TaskStore(self.root)
        self.cfg = real_config.write(self.config, tasks_root=self.root)
        self.shown, self.now = [], time.time()
        self.chat = self.base / "projeto" / "conversa.jsonl"
        self.chat.parent.mkdir()

    def notify(self, text, title=""):
        self.shown.append(text)
        return True

    def connect(self, organization):
        os.environ["CLAUDE_CODE_ORGANIZATION_UUID"] = organization

    def track(self, since=None, rate=1.0):
        """Duas contas nomeadas e acompanhadas desde `since`, com `rate` dólar por ponto."""
        since = since or self.now - 30 * HOUR
        for key, organization in (("claude-empresa", COMPANY), ("claude", PERSONAL)):
            accounts._record(self.store, "casa", dict(tipo="identidade", conta=key, id=accounts._short(organization)), since)
        state = accounts._state(self.store)
        calibration = {accounts._short(item): dict(custo=100 * rate, pontos=100) for item in (COMPANY, PERSONAL)}
        state.update(desde=since, calibragem=dict(ate=self.now, contas=calibration))
        accounts._save(self.store, state, self.now)
        (self.root / "plano" / "gasto-casa.json").write_text(json.dumps(dict(gasto={}, calibragem=calibration)), encoding="utf-8")

    def reading(self, account, used, moment=None, renews=None, **extra):
        accounts._record(self.store, "casa", dict(tipo="uso", conta=account, usado=used,
                                                  renova=iso(renews or self.now + 3 * DAY), **extra), moment or self.now - HOUR)

    def write(self, *lines, path=None):
        path = path or self.chat
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.writelines(lines)

    def finish(self, path=None):
        return accounts.after_reply(self.cfg, str(path or self.chat))

    def account(self, key, now=None):
        return next(item for item in accounts.overview(self.store, "casa", now)["contas"] if item["conta"] == key)


class RefusedCopyTest(AccountsCase):
    """A conversa retomada vira outro arquivo, lido desde o início, com a recusa antiga dentro (#1038)."""

    def setUp(self):
        super().setUp()
        self.track()
        self.reading("claude", 20)
        self.reading("claude-empresa", 50)
        self.refusals = [json.dumps(dict(type="assistant", timestamp=iso(self.now - 60 + n), message=dict(id="r%d" % n),
                                         quotaLimits=dict(status="rejected", rateLimitType="five_hour",
                                                          resetsAt=self.now + 2 * HOUR))) + "\n" for n in range(2)]
        self.copy = self.chat.with_name("retomada.jsonl")

    def recorded(self):
        book = accounts.Book(self.store, "casa")
        return sorted(account for account, rows in book.readings.items() for _, item in rows if item.get("fonte") == "limite")

    def test_conversation_copied_after_switching_accounts_does_not_record_the_refusal_again(self):
        self.write(*self.refusals)
        self.finish()
        self.connect(PERSONAL)
        self.write(*self.refusals, path=self.copy)
        self.finish(self.copy)
        self.assertEqual(self.recorded(), ["claude-empresa"])
        self.assertIsNone(self.account("claude")["curta"])
        self.assertEqual(len(self.shown), 1)

    def test_copy_read_on_a_pc_that_only_has_the_record_is_recognized(self):
        self.write(*self.refusals)
        self.finish()
        state = accounts._state(self.store)
        state.update(vistos={}, arquivos={})  # quem instala agora tem o registro, e não a lembrança da recusa
        accounts._save(self.store, state, self.now)
        self.connect(PERSONAL)
        self.write(*self.refusals, path=self.copy)
        self.finish(self.copy)
        self.assertEqual(self.recorded(), ["claude-empresa"])

    def test_copies_already_recorded_stop_counting_after_a_preview(self):
        renews = iso(self.now + 2 * HOUR)
        for account in ("claude-empresa", "claude"):  # a primeira linha é a da conta que recebeu a recusa
            accounts._record(self.store, "casa", dict(tipo="uso", conta=account, fonte="limite",
                                                      curta=dict(usado=100, renova=renews)), self.now - 60)
        folder = self.root / "plano" / "casa.jsonl"
        before = folder.read_text(encoding="utf-8")
        preview = accounts.void_copies(self.store, "casa", preview=True)
        self.assertEqual([(item["conta"], item["recebida_por"]) for item in preview["copias"]], [("claude", "claude-empresa")])
        self.assertEqual(folder.read_text(encoding="utf-8"), before)
        self.assertEqual(self.account("claude")["curta"]["usado"], 100)
        accounts.void_copies(self.store, "casa")
        self.assertTrue(folder.read_text(encoding="utf-8").startswith(before))  # o histórico fica
        self.assertIsNone(self.account("claude")["curta"])
        self.assertEqual(self.account("claude-empresa")["curta"]["usado"], 100)
        self.assertEqual(accounts.void_copies(self.store, "casa")["copias"], [])


class CountingTest(AccountsCase):
    def spent(self, organization=COMPANY):
        return round(sum(accounts._state(self.store)["gasto"].get(accounts._short(organization), {}).values()), 4)

    def test_blocks_of_the_same_reply_and_second_stop_count_once(self):
        self.track()
        self.write(reply("m1", self.now - 60, .5), reply("m1", self.now - 60, 1), reply("m2", self.now - 50))
        self.finish()
        self.finish()
        self.write(reply("m2", self.now - 50), reply("m3", self.now - 40))
        self.finish()
        self.assertEqual(self.spent(), 3)

    def test_forked_chat_repeats_messages_without_counting_twice(self):
        self.track()
        self.write(reply("m1", self.now - 60), reply("m2", self.now - 50))
        self.finish()
        fork = self.chat.with_name("bifurcada.jsonl")
        self.write(reply("m1", self.now - 60), reply("m2", self.now - 50), reply("m3", self.now - 10), path=fork)
        self.finish(fork)
        self.assertEqual(self.spent(), 3)

    def test_subagents_count_and_half_written_line_waits(self):
        self.track()
        self.write(reply("m1", self.now - 60))
        self.write(reply("s1", self.now - 55, isSidechain=True), path=self.chat.with_suffix("") / "subagents/agent-a.jsonl")
        whole = reply("m2", self.now - 50)
        self.write(whole[:40])
        self.finish()
        self.assertEqual(self.spent(), 2)
        self.write(whole[40:])
        self.finish()
        self.assertEqual(self.spent(), 3)

    def test_each_account_keeps_its_own_spending(self):
        self.track()
        self.write(reply("m1", self.now - 60))
        self.finish()
        self.connect(PERSONAL)
        self.write(reply("m2", self.now - 50, 2))
        self.finish()
        self.assertEqual((self.spent(), self.spent(PERSONAL)), (1, 2))

    def test_messages_before_the_installation_are_ignored(self):
        self.track(since=self.now - 100)
        self.write(reply("antiga", self.now - HOUR), reply("nova", self.now - 50))
        self.finish()
        self.assertEqual(self.spent(), 1)

    def test_cache_and_model_weigh_as_the_price_table(self):
        # Total conferido com o `costUSD` que o próprio Claude grava para estes mesmos tokens.
        usage = dict(input_tokens=12731, output_tokens=279462, cache_read_input_tokens=116456254,
                     cache_creation_input_tokens=1072137, cache_creation=dict(ephemeral_1h_input_tokens=1071627))
        self.assertAlmostEqual(accounts.cost(dict(model="claude-opus-5-5", usage=usage)), 37.5069808, places=6)
        self.assertEqual(accounts.cost(dict(model="<synthetic>", usage=usage)), 0)

    def test_haiku_cobra_mais_no_pedido_acima_de_100_mil(self):
        def answer(model, read):
            return accounts.cost(dict(model=model, usage=dict(input_tokens=1000, cache_read_input_tokens=read,
                                                               output_tokens=1000)))

        self.assertAlmostEqual(answer("claude-haiku-5-5", 99_000), (100 + 500 + 990) / 1e6)
        self.assertAlmostEqual(answer("claude-haiku-5-5", 99_001), 5 * (100 + 500 + 990.01) / 1e6)
        self.assertAlmostEqual(answer("claude-haiku-4-5", 0), 6000 / 1e6)
        self.assertAlmostEqual(answer("claude-sonnet-5-6", 500_000), (2000 + 10000 + 50000) / 1e6)

    def test_registro_somado_do_tasks_e_pontos(self):
        record = dict(modelo="claude-haiku-5-5", entrada=0, saida=2_000, cache_leitura=300_000, cache_escrita=0,
                      requisicoes=2)
        self.assertAlmostEqual(accounts.record_cost(record), 5 * (1000 + 3000) / 1e6)  # 150 mil por pedido
        record["requisicoes"] = 4
        self.assertAlmostEqual(accounts.record_cost(record), (1000 + 3000) / 1e6)
        self.assertEqual([accounts.points(value) for value in (0, 0.99, 1, 2.5, 17.4)],
                         ["menos de 1", "menos de 1", "1", "3", "17"])

    def test_no_account_identifier_is_stored_in_full(self):
        self.track()
        self.write(reply("m1", self.now - 60))
        self.finish()
        saved = "".join(path.read_text(encoding="utf-8") for path in [*self.root.glob("plano/*"), self.root / "local/uso.json"])
        self.assertNotIn(COMPANY, saved)
        self.assertNotIn(str(self.chat), saved)

    def test_connected_account_comes_from_environment_or_state_file(self):
        self.assertEqual(accounts.current_identity(), accounts._short(COMPANY))
        self.connect("")
        self.assertEqual(accounts.current_identity(), "")
        (self.base / ".claude.json").write_text(json.dumps(dict(oauthAccount=dict(organizationUuid=PERSONAL))), encoding="utf-8")
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.base)
        self.assertEqual(accounts.current_identity(), accounts._short(PERSONAL))


class EstimateTest(AccountsCase):
    def test_account_without_reading_has_no_number(self):
        self.track()
        item = self.account("claude")
        self.assertEqual(item["estado"], "sem_dados")
        self.assertNotIn("usado", item)
        self.assertIsNone(item["curta"])

    def test_reading_is_real_until_new_spending_makes_it_an_estimate(self):
        self.track(rate=2)
        self.reading("claude-empresa", 40)
        self.assertEqual((self.account("claude-empresa")["estado"], self.account("claude-empresa")["usado"]), ("real", 40))
        self.write(reply("m1", self.now - 60, 10))
        self.finish()
        item = self.account("claude-empresa")
        self.assertEqual((item["estado"], item["usado"]), ("estimado", 45))
        self.assertIn("lido", item)

    def test_without_calibration_the_reading_is_kept_and_marked(self):
        self.track()
        (self.root / "plano/gasto-casa.json").unlink()
        self.reading("claude-empresa", 40)
        self.write(reply("m1", self.now - 60, 10))
        self.finish()
        item = self.account("claude-empresa")
        self.assertEqual((item["usado"], item["estado"], item["sem_calibragem"]), (40, "estimado", True))

    def test_renewal_drops_the_old_value_even_with_the_computer_off(self):
        self.track()
        self.reading("claude", 80, moment=self.now - 2 * DAY, renews=self.now + DAY)
        after = self.now + DAY + HOUR
        item = self.account("claude", after)
        self.assertEqual((item["usado"], item["estado"]), (0, "estimado"))
        self.assertNotIn("lido", item)
        self.assertGreater(accounts._epoch(item["renova"]), after)
        late = self.account("claude", self.now + 16 * DAY)  # duas renovações sem abrir o computador
        self.assertEqual(late["usado"], 0)
        self.assertGreater(accounts._epoch(late["renova"]), self.now + 16 * DAY)

    def test_other_machine_spending_enters_the_estimate(self):
        self.track()
        self.reading("claude-empresa", 10, moment=self.now - 5 * HOUR)
        hour = str(int((self.now - 2 * HOUR) // HOUR))
        (self.root / "plano/gasto-trabalho.json").write_text(json.dumps(dict(
            gasto={accounts._short(COMPANY): {hour: 7}}, calibragem={})), encoding="utf-8")
        self.assertEqual(self.account("claude-empresa")["usado"], 17)

    def test_short_window_disappears_after_renewal_or_five_hours(self):
        self.track()
        self.reading("claude", 10, curta=dict(usado=42))
        self.assertEqual(self.account("claude")["curta"]["usado"], 42)
        self.assertIsNone(self.account("claude", self.now + 4.5 * HOUR)["curta"])

    def test_goal_divides_what_is_left_and_carries_the_remainder(self):
        self.track()
        noon = datetime.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
        self.reading("claude", 60, moment=noon - 14 * HOUR, renews=noon + 3.5 * DAY)
        accounts._record(self.store, "casa", dict(tipo="uso", conta="claude", usado=65), noon - HOUR)
        goal = self.account("claude", noon)["meta"]
        self.assertEqual(goal, dict(pontos=7.8, usado_hoje=5.0, ate=67.8))  # 34 até a manhã da renovação, como na tela Semana
        self.assertNotIn("meta", self.account("claude-empresa", noon))
        tomorrow = self.account("claude", noon + DAY)["meta"]
        self.assertAlmostEqual(tomorrow["pontos"], 29 / (3 + 1 / 3), places=1)

    def test_installed_mid_week_does_not_charge_the_whole_week_to_today(self):
        self.track(since=self.now - 1)
        self.reading("claude", 61, moment=self.now)
        self.assertEqual(self.account("claude", self.now + 1)["meta"]["usado_hoje"], 0)

    def app(self, *samples):
        path = self.base / "local/Claude-Data/claude_x/plan-usage-history.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(version=2, samples=[
            dict(t=int(moment * 1000), org=organization, u=dict(fh=short, sd=week)) for moment, organization, short, week in samples])),
            encoding="utf-8")

    def test_app_reading_corrects_and_records_the_error(self):
        self.track()
        self.reading("claude-empresa", 40, moment=self.now - 3 * HOUR)
        self.write(reply("m1", self.now - 2 * HOUR, 10))
        self.app((self.now - 4 * HOUR, COMPANY, 1, 39))
        self.finish()
        self.app((self.now - 4 * HOUR, COMPANY, 1, 39), (self.now - HOUR, COMPANY, 30, 52))
        self.write(reply("m2", self.now - 30 * 60, 1))
        self.finish()
        item = self.account("claude-empresa")
        self.assertEqual((item["usado"], item["curta"]["usado"]), (53, 30))
        report = next(row for row in accounts.errors(self.store, "casa")["contas"] if row["conta"] == "Claude da empresa")
        self.assertEqual((report["comparacoes"], report["erro_maximo"]), (1, 2))  # lido 52, estimado 50
        self.finish()
        self.assertEqual(self.account("claude-empresa")["usado"], 53)

    def test_damaged_or_changed_app_file_is_ignored(self):
        self.track()
        self.app()
        path = accounts.app_history()
        for content in ("{", "[]", '{"samples":[{"x":1}]}', '{"samples":null}'):
            path.write_text(content, encoding="utf-8")
            self.assertEqual(accounts.app_samples(path), [])

    def test_calibration_uses_only_stretches_with_the_app_open(self):
        start = self.now - 3 * HOUR
        samples = [(start + minute * 60, "a", week, 0) for minute, week in ((0, 10), (15, 12), (30, 14), (120, 40), (130, 41))]
        self.assertEqual([(round(end - begin), points) for _, begin, end, points in accounts.chains(samples)],
                         [(900, 2), (900, 2), (600, 1)])
        state = dict(desde=start - 1, gasto={"a": {str(int((start + 60 * n) // 300)): 5 for n in (5, 20, 60)}})
        result = accounts._calibrate(state, samples, self.now)["a"]
        self.assertEqual(result["pontos"], 5)
        self.assertAlmostEqual(result["custo"], 10, delta=.1)

    def test_calibration_survives_days_without_the_app(self):
        self.track(since=self.now - 20 * DAY)
        state = accounts._state(self.store)
        state.pop("calibragem")  # sem `uso calibrar`: só o observado pelo hook
        accounts._save(self.store, state, self.now)
        self.app((self.now - 9 * DAY, COMPANY, 1, 20), (self.now - 60, COMPANY, 1, 5))
        self.write(reply("m1", self.now - 30))
        self.finish()
        self.assertEqual(accounts.Book(self.store, "casa").rate("claude-empresa"), 1)

    def test_calibration_with_few_points_keeps_growing(self):
        self.track(since=self.now - 20 * DAY)
        path = self.root / "plano" / "gasto-casa.json"
        key = accounts._short(COMPANY)
        path.write_text(json.dumps(dict(gasto={}, calibragem={key: dict(custo=1, pontos=1)})), encoding="utf-8")
        self.app((self.now - 60, COMPANY, 1, 5))
        self.write(reply("m1", self.now - 30))
        with patch.object(accounts, "_calibrate", return_value={key: dict(custo=2, pontos=2)}):
            self.finish()
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["calibragem"][key]["pontos"], 2)

    def test_informed_reading_uses_the_week_screen_format(self):
        self.track()
        renews = datetime.datetime.fromtimestamp(self.now + 2 * DAY).strftime("%Y-%m-%d %H:%M")
        accounts.record_reading(self.store, "casa", "Claude pessoal", 61, renews)
        row = json.loads((self.root / "plano/casa.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((row["tipo"], row["conta"], row["usado"]), ("uso", "claude", 61))
        self.assertTrue(row["renova"] and row["ts"])
        for arguments in (("Outra", 10, renews), ("claude", 101, renews), ("claude", 10, "ontem"), ("claude",)):
            with self.assertRaises(ValueError):
                accounts.record_reading(self.store, "casa", *arguments)


class NoticeTest(AccountsCase):
    def spend(self, dollars):
        self.count = getattr(self, "count", 0) + 1
        self.write(reply("n%d" % self.count, self.now - 60, dollars))
        self.finish()

    def test_estimate_never_warns_and_only_the_reading_does(self):
        self.track()
        self.connect(PERSONAL)
        self.reading("claude", 86, renews=self.now + 3 * DAY)
        with patch.object(accounts, "_goal", return_value=dict(pontos=50, usado_hoje=0, ate=100)):
            self.spend(8)
            self.assertEqual(round(self.account("claude")["usado"]), 94)
            self.assertNotIn("90", [notice for _, notice, _ in accounts.Book(self.store, "casa").sent])
            self.shown.clear()
            self.reading("claude", 91, moment=self.now - 5)
            self.spend(.01)
        self.assertEqual(len(self.shown), 1)
        self.assertIn("91% da semana, lido às", self.shown[0])
        self.assertLessEqual(next(item for item in accounts.errors(self.store, "casa")["contas"]
                                  if item["conta"] == "Claude pessoal")["leitura_no_aviso_max_min"], 60)

    def test_smaller_account_warns_only_at_the_limit_and_points_to_the_reserve(self):
        self.track()
        self.reading("claude", 61, moment=self.now - 30 * HOUR)
        self.reading("claude-empresa", 92)
        self.spend(.01)
        self.assertEqual(self.shown, [])  # os avisos de 75% e 90% não valem para ela
        self.assertTrue(self.account("claude-empresa")["usar_agora"])
        self.reading("claude-empresa", 100, moment=self.now - 5)
        self.spend(.01)
        self.spend(1)
        self.assertEqual(self.shown, ["Claude da empresa chegou ao limite da semana. Use Claude pessoal: restam 39%."])
        self.assertTrue(self.account("claude")["usar_agora"])

    def test_reserve_warns_once_per_mark_and_only_the_highest(self):
        self.track()
        self.connect(PERSONAL)
        self.reading("claude", 91)
        with patch.object(accounts, "_goal", return_value=dict(pontos=50, usado_hoje=0, ate=100)):
            self.spend(.01)
            self.spend(1)
        self.assertEqual(len(self.shown), 1)
        self.assertIn("91% da semana", self.shown[0])

    def test_goal_warns_near_and_reached_once_a_day(self):
        self.track()
        self.connect(PERSONAL)
        self.reading("claude", 10, renews=self.now + 3 * DAY)
        for used in (5, 8.5, 8.6, 10, 11):
            with patch.object(accounts, "_goal", return_value=dict(pontos=10, usado_hoje=used, ate=20)):
                self.spend(.01)
        self.assertEqual([text.split(" em ")[0] for text in self.shown], ["Perto da meta de hoje", "Meta de hoje atingida"])

    def goal_at(self, *readings):
        """Avisos e resumo às 9h05 de 20/12/2026, com renovação na quarta às 16h, e a meta da tela Semana."""
        moment = lambda text: datetime.datetime.fromisoformat(text).timestamp()
        self.track(since=moment("2026-12-10T00:00:00"))
        for at, used in readings:
            self.reading("claude", used, moment=moment(at), renews=moment("2026-12-23T16:00:00"))
        now = moment("2026-12-20T09:05:00")
        book = accounts.Book(self.store, "casa")
        summary = accounts.summary(book, now)
        week = plan.week(self.store, "2026-12-20", "2026-12-20", "casa", datetime.datetime.fromtimestamp(now).astimezone())
        find = lambda items: next(item["meta"] for item in items if item["conta"] == "claude")
        return [notice for _, notice, *_ in accounts.due(book, summary, now)], find(summary), find(week["contas"])

    def test_goal_of_the_notice_is_the_one_on_the_week_screen(self):
        for hour in ("10", "22"):
            with self.subTest(hour):
                (self.root / "plano" / "casa.jsonl").unlink(missing_ok=True)
                _, goal, screen = self.goal_at(("2026-12-19T%s:00:00" % hour, 60), ("2026-12-20T09:00:00", 70))
                self.assertEqual(goal["ate"], screen["limite"])

    def test_day_that_starts_above_the_goal_has_no_goal_notice(self):
        notices, *_ = self.goal_at(("2026-12-19T22:00:00", 95), ("2026-12-20T09:00:00", 95))
        self.assertIn("90", notices)
        self.assertFalse({"meta", "meta-perto"} & set(notices))

    def test_leftover_before_renewal_is_suggested_instead_of_the_goal(self):
        self.track()
        self.connect(PERSONAL)
        self.reading("claude", 60, moment=self.now - 60, renews=self.now + 10 * HOUR)
        self.spend(.01)
        self.spend(.01)
        self.assertEqual(len(self.shown), 1)
        self.assertIn("ainda restam 40%", self.shown[0])

    def test_refused_by_the_limit_is_a_real_reading(self):
        self.track()
        self.reading("claude", 20)
        self.reading("claude-empresa", 50)
        refused = dict(isApiErrorMessage=True, error="rate_limit", quotaLimits=dict(
            status="rejected", rateLimitType="five_hour", resetsAt=self.now + 2 * HOUR))
        self.write(*[json.dumps(dict(type="assistant", timestamp=iso(self.now - 5 + n), message=dict(id="r%d" % n), **refused)) + "\n"
                     for n in range(3)])
        self.finish()
        self.assertEqual(len(self.shown), 1)
        self.assertIn("limite de 5 horas", self.shown[0])
        self.assertIn("Use Claude pessoal: restam 80%", self.shown[0])
        refused["quotaLimits"] = dict(status="rejected", rateLimitType="seven_day", resetsAt=self.now + 2 * DAY)
        self.write(json.dumps(dict(type="assistant", timestamp=iso(self.now), message=dict(id="r9"), **refused)) + "\n")
        self.finish()
        self.assertEqual(self.account("claude-empresa")["usado"], 100)
        self.assertIn("limite da semana", self.shown[-1])

    def test_renewal_warns_on_the_first_use_after_it(self):
        self.track(since=self.now - 5 * DAY)
        self.reading("claude", 20, renews=self.now + DAY * 1.5)
        self.reading("claude-empresa", 100, moment=self.now - 2 * DAY, renews=self.now - DAY)
        self.connect(PERSONAL)
        self.spend(.01)
        self.spend(.01)
        self.assertEqual(self.shown, ["Claude da empresa renovou o limite da semana."])

    def test_unnamed_account_is_listed_and_never_warns(self):
        self.write(reply("m1", time.time() + 1))
        self.finish()
        self.assertEqual(accounts.overview(self.store, "casa")["sem_nome"], [accounts._short(COMPANY)])
        self.assertEqual(self.shown, [])
        view = accounts.name_account(self.store, "casa", "Conta nova", reserve=False)
        self.assertEqual((view["conectada"], view["sem_nome"]), ("conta-nova", []))

    def test_system_without_notification_returns_the_text_to_the_chat(self):
        self.track()
        self.reading("claude-empresa", 100)
        self.write(reply("m1", self.now - 60, 5))
        with patch.object(accounts, "notify", return_value=False):
            self.assertIn("chegou ao limite", self.finish())


class ClaudeReadingTest(AccountsCase):
    """A leitura que o Claude Code guarda ao rodar `/usage` (#965)."""

    def cache(self, week=40, short=18, moment=None, renews=None, account="pessoa", organization=COMPANY, owner="pessoa"):
        window = lambda used, end: dict(utilization=used, resets_at=iso(end))
        (self.base / ".claude.json").write_text(json.dumps(dict(
            oauthAccount=dict(accountUuid=owner, organizationUuid=organization),
            cachedUsageUtilization=dict(fetchedAtMs=(moment or time.time()) * 1000, accountUuid=account, utilization=dict(
                seven_day=window(week, renews or self.now + 2 * DAY), five_hour=window(short, self.now + 3 * HOUR))))), encoding="utf-8")

    def test_reading_brings_percentage_and_both_renewals(self):
        self.track()
        self.reading("claude-empresa", 30, renews=self.now + 5 * DAY)
        self.cache()
        self.finish()
        self.finish()  # a mesma leitura não entra duas vezes
        account = self.account("claude-empresa")
        self.assertEqual((account["usado"], account["leitura"]["usado"], account["curta"]["usado"]), (40, 40, 18))
        self.assertEqual(account["renova"][:16], iso(self.now + 2 * DAY)[:16])  # a data mudou junto
        self.assertIn("renova", account["curta"])
        self.assertEqual(len(accounts.Book(self.store, "casa").readings["claude-empresa"]), 2)

    def test_short_reading_without_renewal_ends_at_the_known_one(self):
        self.track()
        self.reading("claude", 40, moment=self.now - 2 * HOUR, curta=dict(usado=80, renova=iso(self.now - 600)))
        self.reading("claude", 41, moment=self.now - 3000, curta=dict(usado=100))  # do aplicativo, antes de renovar
        self.assertEqual(self.account("claude", self.now - 1200)["curta"]["usado"], 100)
        self.assertIsNone(self.account("claude")["curta"])

    def test_first_reading_of_a_machine_creates_the_local_folder(self):
        folder = self.root / "nova" / "local"
        with patch("host_claude.find_claude", return_value=sys.executable), patch.dict(os.environ, CLAUDE_CODE_EXECPATH=""):
            self.assertFalse(accounts._run_usage(folder))  # o Python recusa as opções e termina sem leitura
        self.assertTrue(folder.is_dir())

    def test_reading_of_another_login_is_never_attributed(self):
        for fields in (dict(account="outra"), dict(organization=PERSONAL)):
            with self.subTest(fields):
                self.cache(**fields)
                self.assertIsNone(accounts.claude_reading())
        (self.base / ".claude.json").write_text("{}", encoding="utf-8")
        self.assertIsNone(accounts.claude_reading())

    def test_asks_every_fifteen_minutes_and_every_five_near_a_limit(self):
        self.track()
        for used, short, minutes, expected in ((40, 10, 10, 0), (40, 10, 16, 1), (40, 80, 6, 1), (80, 10, 6, 1), (80, 10, 4, 0)):
            with self.subTest(used=used, short=short, minutes=minutes):
                (self.root / "plano" / "casa.jsonl").unlink()
                (self.root / "local" / "uso.json").unlink()
                self.track()
                self.asked.clear()
                self.reading("claude-empresa", used, moment=time.time() - minutes * 60,
                             curta=dict(usado=short, renova=iso(self.now + HOUR)))
                self.finish()
                self.finish()  # o pedido já feito não se repete
                self.assertEqual(len(self.asked), expected)

    def test_update_records_what_claude_code_saved_and_warns(self):
        self.track()
        self.connect(PERSONAL)
        self.reading("claude", 70, moment=self.now - 3 * HOUR)
        self.cache(organization=COMPANY)
        with patch.object(accounts, "_run_usage") as usage:  # o login é de outra conta: não pede
            self.assertFalse(accounts.update(self.store, "casa")["atualizado"])
        usage.assert_not_called()
        self.cache(organization=PERSONAL, moment=self.now - 4 * HOUR)

        def run(folder):
            self.cache(week=92, organization=PERSONAL)
            return True
        with patch.object(accounts, "_run_usage", side_effect=run) as usage, patch.object(accounts, "can_notify", return_value=True):
            self.assertEqual(accounts.update(self.store, "casa"), dict(atualizado=True, conta="claude"))
            self.assertEqual(accounts.update(self.store, "casa")["atualizado"], False)
        self.assertEqual(usage.call_count, 1)  # leitura de menos de um minuto é reaproveitada
        self.assertIn("92% da semana", self.shown[0])

    def test_without_claude_code_the_last_reading_stays_and_turns_old(self):
        self.track()
        self.reading("claude-empresa", 50, moment=self.now - 3 * HOUR)
        with patch("host_claude.find_claude", return_value=None), patch.dict(os.environ, CLAUDE_CODE_EXECPATH=""):
            self.assertFalse(accounts.update(self.store, "casa")["atualizado"])
        self.assertTrue(self.account("claude-empresa")["leitura"]["antiga"])


class HookTest(AccountsCase):
    def hook(self, name):
        output, event = io.StringIO(), dict(hook_event_name=name, session_id="s", cwd=str(self.base),
                                            transcript_path=str(self.chat), last_assistant_message="Pronto.")
        # A conferência de merges continuaria usando a pasta temporária depois do teste.
        with patch("sys.stdout", output), patch.object(yabook_hook, "spawn_background"):
            self.assertEqual(yabook_hook.main([], io.StringIO(json.dumps(event))), 0)
        return json.loads(output.getvalue())

    def test_stop_and_refused_turn_run_the_count_and_failures_stay_silent(self):
        self.track()
        self.write(reply("m1", self.now - 60))
        for event in ("Stop", "StopFailure"):
            with self.subTest(event=event):
                self.assertEqual(self.hook(event), {})
                with patch.object(accounts, "after_reply", side_effect=RuntimeError("quebrou")):
                    self.assertEqual(self.hook(event), {})
        self.assertIn(accounts._short(COMPANY), accounts._state(self.store)["gasto"])

    def test_parallel_chats_add_up_and_warn_once(self):
        self.track()
        self.reading("claude-empresa", 100)
        code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import yabook_hook; from tasks_runtime import accounts; "
                "accounts.notify = lambda text, title='': print('AVISO ' + text) or True; accounts.ask = lambda: None; "
                "accounts.after_reply(yabook_hook.config(), sys.argv[2])")
        chats = [self.chat.with_name("c%d.jsonl" % n) for n in range(6)]
        for number, path in enumerate(chats):
            self.write(reply("repetida", self.now - 60, 4), reply("p%d" % number, self.now - 50, 2), path=path)
        running = [subprocess.Popen([sys.executable, "-c", code, str(SCRIPTS), str(path)], stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True) for path in chats]
        results = [process.communicate(timeout=60) for process in running]
        self.assertEqual([error for _, error in results if error], [])
        self.assertEqual(sum(output.count("AVISO") for output, _ in results), 1)
        spent = accounts._state(self.store)["gasto"][accounts._short(COMPANY)]
        self.assertAlmostEqual(sum(spent.values()), 4 + 6 * 2)


if __name__ == "__main__":
    unittest.main()
