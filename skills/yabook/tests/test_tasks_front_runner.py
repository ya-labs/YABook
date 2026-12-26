"""Desenvolvedor da frente sozinho, com um agente falso no lugar do `claude` e um `gh` falso. Nenhum modelo, push, PR ou merge."""
import datetime
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import agents, front_queue, front_runner, fronts
import test_tasks_fronts as base

FAKE = Path(__file__).with_name("agente_falso.py")
DONE = dict(escrever="feito.txt", teste="git --version", devolver=["conferir", "Feito"])
ALWAYS = "00:00-00:00"


def front_runner_tasks(test):
    from tasks_runtime.commands import Tasks
    return Tasks(test.store, dict(test.cfg["tasks"], machine="casa"))


def outside():
    """Faixa de uma hora que não contém agora."""
    start = datetime.datetime.now() + datetime.timedelta(hours=3)
    return "%s-%s" % (start.strftime("%H:%M"), (start + datetime.timedelta(hours=1)).strftime("%H:%M"))


class FrontRunnerTest(unittest.TestCase):
    setUp_base = base.FrontsTest.setUp
    data, plan, run_cli = base.FrontsTest.data, base.FrontsTest.plan, base.FrontsTest.run_cli

    def setUp(self):
        fsync = patch("os.fsync")  # com o disco ocupado, cada gravação pode parar por meio minuto
        fsync.start()
        self.addCleanup(fsync.stop)
        self.setUp_base()
        home = Path(self.tmp.name)
        self.repo, self.fake = home / "repo", home / "falso"
        self.repo.mkdir(), self.fake.mkdir()
        self.git("init", "-q", "-b", "dev")
        self.git("commit", "-q", "--allow-empty", "-m", "chore: base")
        fronts.define(self.store, "+Tasks", developer="novo", machine="casa")
        self.cards(1)  # cada sessão custa segundos; só pede mais cards o teste que precisa
        self.own = self.cfg["tasks"]["desenvolvedor"] = dict(
            horario=ALWAYS, programa=[sys.executable, str(FAKE)], pasta=str(home / "pastas"),
            frentes={"+Tasks": dict(repositorio=str(self.repo))})
        for item in (patch.dict(os.environ, FALSO=str(self.fake), CLAUDE_CODE_ORGANIZATION_UUID="conta"),
                     patch.multiple(front_runner, POLL=0.05, RETRY=0)):
            item.start()
            self.addCleanup(item.stop)

    def cards(self, total):
        fronts.define(self.store, "+Tasks", plan=self.plan(cards=[dict(card=number) for number in self.numbers[:total]]))

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, encoding="utf-8").stdout.strip()

    def script(self, *steps):
        (self.fake / "roteiro.json").write_text(json.dumps(dict(dados=str(self.root), passos=steps)), encoding="utf-8")

    def go(self, code=0):
        got, result, _ = self.run_cli("frente", "rodar", "+Tasks")
        self.assertEqual(got, code, result)
        return result["error"] if code else result

    def calls(self):
        path = self.fake / "chamadas.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def usage(self, used, renews=3600):
        front_runner.Runner(self.tasks, "+Tasks", command="").write_usage(used, time.time() + renews)

    def body(self, position):
        return self.store.get(self.ids[position])["body"]

    def state(self):
        path = self.root / "local/desenvolvedor/tasks.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else dict(atual=None)

    def paused(self):
        return fronts.find(self.store, "+Tasks")["pausada"]

    # Quando não abre
    def test_off_until_the_person_sets_the_front_and_the_hours(self):
        self.script(DONE)
        for change, text in ((dict(horario=None), "horário"), (dict(horario="22h-6h"), "inválido"), (dict(frentes={}), "não está em"),
                             (dict(abre_ate=80), "Limites"), (dict(limite=1), "desconhecida")):
            with self.subTest(text=text), patch.dict(self.own, change):
                self.assertIn(text, self.go(1))
        with patch.dict(self.own, entregar=True, frentes={"+Tasks": dict(repositorio=str(self.repo), base="main")}):
            self.assertIn("não vai para a main", self.go(1))
        with patch.dict(self.cfg["tasks"], machine="trabalho"):
            self.assertIn("outro computador", self.go(1))
        del self.cfg["tasks"]["desenvolvedor"]
        self.assertIn("desligado", self.go(1))
        self.assertEqual(self.calls(), [])

    def test_empty_paused_late_or_limited_queue_never_calls_the_model(self):
        self.script(DONE)
        with patch.dict(self.own, horario=outside()):
            self.assertEqual(self.go()["parou"], "fora do horário")
        fronts.pause(self.store, "+Tasks", True)
        self.assertEqual(self.go()["parou"], "a fila está pausada")
        fronts.pause(self.store, "+Tasks", False)
        self.usage(70)
        self.assertIn("70%", self.go()["parou"])
        self.usage(99, renews=-1)  # janela já renovada não conta
        self.tasks.edit(self.ids[0], dict(coluna="testes"))
        self.assertIn("nenhuma task", self.go()["parou"])
        self.assertEqual((self.calls(), self.git("worktree", "list").count("\n")), ([], 0))

    def test_hours_can_cross_midnight(self):
        spans = front_runner._spans(["22:00-06:30", "12:00-13:00"])
        for clock, expected in (("21:59", 0), ("22:00", 1), ("03:00", 1), ("06:29", 1), ("06:30", 0), ("12:30", 1), ("13:00", 0)):
            with self.subTest(clock=clock):
                self.assertEqual(front_runner.inside(spans, datetime.datetime.strptime(clock, "%H:%M")), bool(expected))

    # Fila
    def test_one_new_session_per_task_and_the_blocked_one_does_not_stop_the_queue(self):
        self.cards(3)
        self.script(DONE, dict(devolver=["bloqueada", "Qual o texto?"]), DONE)
        result = self.go()
        self.assertEqual([item["estado"] for item in result["tasks"]], ["conferir", "bloqueada", "conferir"])
        calls = self.calls()
        self.assertEqual([call["modo"] for call in calls], ["--session-id"] * 3)
        self.assertEqual(len({call["conversa"] for call in calls}), 3)
        self.assertEqual(len({call["pasta"] for call in calls}), 3)
        self.assertIn("Item 1", calls[0]["texto"])
        self.assertNotIn("Item 2", calls[0]["texto"])
        self.assertIn("Bash(git push:*)", calls[0]["args"])
        card = self.data(self.ids[0])
        self.assertEqual((card["entrega"]["branch"], card["coluna"]), ("101-item-1", "testes"))
        self.assertEqual(self.git("log", "-1", "--format=%s", "101-item-1"), "feat: item 1")
        self.assertEqual(self.git("branch", "--show-current"), "dev")
        self.assertEqual([chat["conversa"] for chat in agents.get(self.store, 2)["chats"]], [call["conversa"] for call in calls])
        self.assertEqual(front_queue.inbox(self.store, "+Tasks")["total"], 3)

    def test_card_that_never_comes_back_is_blocked_after_three_tries(self):
        self.script({})
        self.assertEqual([item["estado"] for item in self.go()["tasks"]], ["bloqueada"])
        self.assertEqual([call["modo"] for call in self.calls()], ["--session-id", "--resume", "--resume"])
        self.assertIn("ainda não foi devolvido", self.calls()[1]["texto"])

    def test_repeated_error_pauses_the_front_and_keeps_the_card(self):
        self.script(dict(mudo=True), dict(erro="API Error"))
        self.assertIn("pausada", self.go()["parou"])
        self.assertEqual(len(self.calls()), 3)
        self.assertIn("falhou 3 vezes", self.body(0))
        self.assertEqual(self.calls()[1]["modo"], "--session-id")  # morreu antes de a conversa existir
        self.assertEqual(front_queue.inbox(self.store, "+Tasks")["total"], 0)

    def test_task_whose_folder_cannot_be_prepared_goes_to_the_inbox(self):
        self.git("branch", "101-item-1")
        self.cards(2)
        self.script(DONE)
        self.assertEqual([item["estado"] for item in self.go()["tasks"]], ["bloqueada", "conferir"])
        self.assertEqual(len(self.calls()), 1)

    # Limite
    def test_seventy_percent_lets_the_current_task_finish_and_opens_no_other(self):
        self.cards(2)
        self.script(dict(DONE, uso=0.72))
        result = self.go()
        self.assertEqual([item["estado"] for item in result["tasks"]], ["conferir"])
        self.assertIn("72%", result["parou"])
        self.assertEqual((len(self.calls()), self.paused()), (1, False))

    def test_seventy_five_percent_suspends_until_the_person_resumes_the_same_conversation(self):
        agents.create(self.store, "claude", "casa", "outra", None)
        fronts.define(self.store, "+Docs", agent="$3", developer="novo", machine="casa")
        self.own["frentes"]["+Docs"] = dict(repositorio=str(self.repo))
        self.script(dict(escrever="feito.txt", uso=0.76, esperar=60), DONE)
        started = time.monotonic()
        self.assertEqual(self.go()["parou"], "a fila está pausada")
        self.assertLess(time.monotonic() - started, 30)
        self.assertTrue(fronts.find(self.store, "+Docs")["pausada"])
        self.assertRegex(self.body(0), r"em 76%\. Parou na branch 101-item-1, commit \w{10}, com 1 arquivo\(s\) sem commit")
        self.assertEqual(self.data(self.ids[0])["conversas"][0]["conversa"], self.calls()[0]["conversa"])
        self.assertIsNone(front_runner._born(self.calls()[0]["pid"]))
        self.usage(1)  # o limite renovou, e nada volta sozinho
        self.assertEqual((self.go()["parou"], len(self.calls())), ("a fila está pausada", 1))
        self.run_cli("frente", "retomar", "+Tasks")
        self.assertEqual(len(self.go()["tasks"]), 1)
        first, second = self.calls()[:2]
        self.assertEqual((second["modo"], second["conversa"], second["pasta"]), ("--resume", first["conversa"], first["pasta"]))

    def test_network_program_really_stops_at_the_limit(self):
        child = "import subprocess, sys; subprocess.run([sys.executable, '-c', 'import time; time.sleep(30)'])"
        begun = time.monotonic()
        with self.assertRaisesRegex(ValueError, "não respondeu"):
            front_runner._run([sys.executable, "-c", child], self.repo, timeout=1)
        self.assertLess(time.monotonic() - begun, 15)

    def test_front_removed_elsewhere_does_not_end_the_continuous_program(self):
        class Stop(Exception):
            pass
        with patch.object(front_runner.Runner, "turn", side_effect=[KeyError("frente"), Stop]) as turn, \
                patch.object(front_runner.time, "sleep"), self.assertRaises(Stop):
            front_runner.run(front_runner_tasks(self), "+Tasks", command="tasks", continuous=True)
        self.assertEqual(turn.call_count, 2)

    def test_powershell_has_the_same_forbidden_commands(self):
        for tool in ("Bash", "PowerShell"):
            for command in ("git push", "gh pr merge", "gh api"):
                self.assertIn("%s(%s:*)" % (tool, command), front_runner.FORBIDDEN)

    def test_reading_of_the_window_and_of_a_refusal(self):
        runner, renews = front_runner.Runner(self.tasks, "+Tasks", command=""), time.time() + 600
        for used, status, expected in ((0.01, "allowed", 1), (0.7, "allowed", 70), (1.05, "allowed", 105), (0.2, "rejected", 100)):
            with self.subTest(used=used, status=status):
                runner.note_usage(dict(rate_limit_info=dict(status=status, resetsAt=renews, unifiedWindows=dict(
                    five_hour=dict(utilization=used, resetsAt=renews, status="allowed")))))
                self.assertEqual(runner.used(), expected)
        with patch.dict(os.environ, CLAUDE_CODE_ORGANIZATION_UUID="outra"):  # o limite é de cada conta
            self.assertEqual(runner.used(), 0)

    def test_refusal_that_comes_only_as_text_also_suspends(self):
        self.script(dict(erro="You've hit your session limit"))
        self.assertEqual((self.go()["parou"], self.paused(), len(self.calls())), ("a fila está pausada", True, 1))

    def test_end_of_the_hours_stops_and_the_next_day_continues(self):
        self.script(dict(esperar=60), DONE)
        with patch.object(front_runner, "inside", side_effect=lambda *_: not (self.state()["atual"] or {}).get("iniciada")):
            self.assertEqual(self.go()["parou"], "fora do horário")
        self.assertFalse(self.paused())
        self.go()
        first, second = self.calls()
        self.assertEqual((second["modo"], second["conversa"]), ("--resume", first["conversa"]))

    def test_limit_seen_between_sessions_also_suspends_the_open_task(self):
        """A leitura pode passar de 75% com a task aberta e nenhuma sessão rodando, como depois de uma queda."""
        self.script({}, DONE)
        with patch.object(front_runner.Runner, "used", lambda runner, everywhere=False: 80 if everywhere and self.calls() else 0):
            self.go()  # a leitura dos outros chats só é vista antes de abrir
        total = len(self.calls())
        self.assertTrue(self.state()["atual"])
        self.assertTrue(self.paused())  # senão, voltaria sozinha com a renovação
        self.assertIn("Suspensa com a janela", self.body(0))
        self.run_cli("frente", "retomar", "+Tasks")
        self.usage(80)  # retomada antes de renovar: espera a janela, sem pedir a ordem de novo
        self.assertIn("80%", self.go()["parou"])
        self.assertEqual((self.paused(), self.body(0).count("Suspensa com")), (False, 1))
        self.usage(1)
        self.assertEqual(len(self.go()["tasks"]), 1)
        self.assertEqual(self.calls()[total]["conversa"], self.calls()[0]["conversa"])

    def test_pause_while_the_folder_is_prepared_opens_no_session(self):
        self.script(DONE)
        original = front_runner.Runner.base

        def base(runner):  # o fetch demora, e a pessoa pausa nesse meio-tempo
            fronts.pause(self.store, "+Tasks", True)
            return original(runner)

        with patch.object(front_runner.Runner, "base", base):
            self.assertEqual(self.go()["parou"], "a fila está pausada")
        self.assertEqual(self.calls(), [])
        fronts.pause(self.store, "+Tasks", False)
        self.assertEqual([item["estado"] for item in self.go()["tasks"]], ["conferir"])

    def test_session_text_never_brings_another_task(self):
        self.cards(2)
        fronts.pause(self.store, "+Tasks", True)
        self.assertEqual(front_queue.assignment(self.store, "+Tasks", "casa", self.ids[1])["atual"]["numero"], self.data(self.ids[1])["numero"])
        fronts.pause(self.store, "+Tasks", False)
        self.tasks.edit(self.ids[0], dict(coluna="testes"))
        self.assertEqual(front_queue.assignment(self.store, "+Tasks", "casa", self.ids[0])["atual"]["numero"], self.data(self.ids[0])["numero"])

    def test_text_refusal_keeps_the_known_renewal(self):
        self.usage(72, renews=600)
        runner = front_runner.Runner(self.tasks, "+Tasks", command="")
        runner.write_usage(100)
        self.assertEqual(runner.used(), 100)
        with patch.object(front_runner.time, "time", return_value=time.time() + 700):
            self.assertEqual(runner.used(), 0)

    def test_continuous_program_survives_a_passing_error(self):
        turns = [ValueError("git falhou"), dict(parou="x"), KeyboardInterrupt()]
        with patch.object(front_runner.Runner, "turn", side_effect=turns) as turn, patch.object(front_runner, "IDLE", 0):
            with self.assertRaises(KeyboardInterrupt):
                front_runner.run(self.tasks, "+Tasks", command="", continuous=True)
        self.assertEqual(turn.call_count, 3)
        self.assertIn("git falhou", (self.root / "local/desenvolvedor/tasks.log").read_text(encoding="utf-8"))

    def test_deleted_folder_sends_the_task_to_the_inbox_instead_of_stopping_the_queue(self):
        self.cards(2)
        self.script(dict(mudo=True), DONE)
        with patch.object(front_runner.Runner, "failed", side_effect=ValueError("queda")):
            self.go(1)
        os.rename(self.state()["atual"]["pasta"], Path(self.tmp.name) / "fora")
        self.assertEqual([item["estado"] for item in self.go()["tasks"]], ["bloqueada", "conferir"])

    def test_push_from_the_session_never_reaches_the_remote(self):
        home = Path(self.tmp.name)
        for name in ("leitura.git", "escrita.git"):
            subprocess.run(["git", "init", "-q", "--bare", str(home / name)], check=True)
        self.git("remote", "add", "origin", str(home / "leitura.git"))
        for own in (False, True):
            if own:
                self.git("remote", "set-url", "--push", "origin", str(home / "escrita.git"))
            with self.subTest(pushurl=own):
                env = front_runner._environment(self.repo)
                run = lambda *args: subprocess.run(["git", "-C", str(self.repo), *args], env=env, capture_output=True).returncode
                self.assertNotEqual(run("push", "origin", "dev"), 0)
                self.assertEqual(run("fetch", "origin"), 0)

    # Uma por vez e queda
    def test_program_opened_twice_runs_one_session(self):
        self.script(dict(DONE, esperar=1.5), DONE)
        other = threading.Thread(target=lambda: front_runner.run(self.tasks, "+Tasks", command=""))
        other.start()
        limit = time.monotonic() + 20
        while not self.calls() and time.monotonic() < limit:
            time.sleep(0.05)
        self.assertIn("já está rodando", self.go()["parou"])
        self.assertEqual(len(self.calls()), 1)
        other.join()
        self.assertEqual((len(self.calls()), self.data(self.ids[0])["coluna"]), (1, "testes"))

    def test_after_a_crash_the_leftover_session_is_closed_and_the_conversation_continues(self):
        self.script(dict(esperar=60), DONE)
        code = ("import sys;sys.path[:0]=[%r];from tasks_runtime import front_runner as f;from tasks_runtime.commands import Tasks;"
                "from tasks_runtime.store import TaskStore;import json;c=json.loads(sys.argv[1]);"
                "f.run(Tasks(TaskStore(c['root'],[]),c),'+Tasks',command='')") % str(FAKE.parents[1] / "scripts")
        program = subprocess.Popen([sys.executable, "-c", code, json.dumps(self.cfg["tasks"])])
        limit = time.monotonic() + 30
        while time.monotonic() < limit and not (self.calls() and (self.state()["atual"] or {}).get("iniciada")):
            time.sleep(0.05)
        program.kill()  # só o programa, como numa queda: a sessão dele continua viva
        program.wait()
        left = self.calls()[0]["pid"]
        self.assertIsNotNone(front_runner._born(left))
        self.assertEqual(len(self.go()["tasks"]), 1)
        self.assertIsNone(front_runner._born(left))
        first, second = self.calls()[:2]
        self.assertEqual((second["modo"], second["conversa"]), ("--resume", first["conversa"]))

    # PR e merge
    def deliver(self, *checks):
        """Uma volta com a entrega já conferida e um `gh` falso em memória; devolve os comandos que ele recebeu."""
        log, pulls, folder = [], [], Path(self.tmp.name) / "pasta"
        self.git("worktree", "add", "-q", "-b", "101-item-1", str(folder))
        subprocess.run(["git", "-C", str(folder), "commit", "-q", "--allow-empty", "-m", "feat: item 1"], check=True)
        head = self.git("rev-parse", "101-item-1")
        self.tasks.edit(self.ids[0], dict(coluna="testes", entrega=dict(teste="git --version", branch="101-item-1", conferido=head[:10])),
                        append="Pra conferir: Feito")
        path = self.root / "local/desenvolvedor/tasks.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(atual=None, entregas={self.ids[0]: dict(pasta=str(folder), branch="101-item-1", desde=time.time())})),
                        encoding="utf-8")

        def gh(runner, folder, *args, text=None):
            log.append(args[1])
            if args[1] == "list":
                return json.dumps(pulls)
            if args[1] == "create":
                self.assertEqual(args[args.index("--base") + 1], "dev")
                self.assertIn("## Prova real", text)
                self.assertNotIn("Feito", text)
                pulls.append(dict(number=7, url="https://example.com/pull/7", state="OPEN", headRefOid=head))
                return pulls[0]["url"] + "\n"
            if args[1] == "merge":
                self.assertEqual(args[-1], pulls[0]["headRefOid"])
                pulls[0]["state"] = "MERGED"
                return ""
            return json.dumps(dict(pulls[0], statusCheckRollup=[
                dict(name="teste %d" % number, status="COMPLETED", conclusion=value) for number, value in enumerate(checks)]))

        with patch.object(front_runner.Runner, "gh", gh), patch.object(front_runner, "_push") as push, \
                patch.object(front_runner, "CHECKS_START", 0):
            self.result = self.go()
            self.pushed = push.call_count
        return log

    def test_delivered_task_waits_for_the_merge_only_when_it_is_on(self):
        self.script(DONE)
        for on in (False, True):
            self.own["entregar"] = on
            with self.subTest(on=on), patch.object(front_runner.Runner, "deliver", return_value=None):
                runner = front_runner.Runner(self.tasks, "+Tasks", command="")
                current = dict(tarefa=self.ids[0], pasta="p", branch="b")
                self.tasks.edit(self.ids[0], dict(coluna="testes", entrega=dict(conferido="a" * 10)))
                runner.finish(current)
                self.assertEqual(list(runner.load()["entregas"]), self.ids[:1] if on else [])

    def test_pull_request_and_merge_are_off_by_default(self):
        self.assertEqual((self.deliver("SUCCESS"), self.pushed), ([], 0))

    def test_merges_into_dev_only_with_green_checks(self):
        self.own["entregar"] = True
        self.assertEqual(self.deliver("SUCCESS", "SKIPPED"), ["list", "create", "view", "merge", "view"])
        self.assertEqual(self.pushed, 1)
        self.assertIn("PR aberto: https://example.com/pull/7.", self.body(0))
        self.assertIn("PR integrado na dev", self.body(0))
        self.assertEqual((self.data(self.ids[0])["coluna"], self.state()["entregas"]), ("testes", {}))

    def test_failed_missing_or_running_checks_do_not_merge(self):
        self.own["entregar"] = True
        self.assertNotIn("merge", self.deliver("SUCCESS", "FAILURE"))
        self.assertIn("um teste do GitHub falhou", self.body(0))
        for rollup, expected in (([], None), ([dict(status="IN_PROGRESS", conclusion="")], "rodando"), ([dict(state="ERROR")], "falhou"),
                                 ([dict(status="COMPLETED", conclusion="SKIPPED")], None), ([dict(state="SUCCESS")], "verde")):
            with self.subTest(rollup=rollup):
                self.assertEqual(front_runner._checks(rollup), expected)

    def test_replaced_check_does_not_count_but_a_twin_job_does(self):
        row = lambda run, result, start: dict(workflowName="Testes", name="unidade", status="COMPLETED", conclusion=result,
                                              startedAt=start, detailsUrl="https://github.com/o/r/actions/runs/%d/job/1" % run)
        old, new = row(1, "CANCELLED", "2026-01-01T00:00:00Z"), row(2, "SUCCESS", "2026-01-01T00:01:00Z")
        self.assertEqual(front_runner._checks(front_runner.latest([new, old])), "verde")
        self.assertEqual(front_runner._checks(front_runner.latest([row(2, "FAILURE", "2026-01-01T00:00:30Z"), new])), "falhou")

    def test_card_the_coordinator_already_moved_is_left_alone(self):
        self.own["entregar"] = True
        with patch.object(front_queue._Reading, "state", return_value="plano"):
            self.assertEqual(self.deliver("SUCCESS"), [])
        self.assertEqual(self.state()["entregas"], {})

    def test_without_checks_the_pull_request_waits(self):
        self.own["entregar"] = True
        self.assertNotIn("merge", self.deliver())
        self.assertEqual(self.result["prs_em_espera"], 1)


if __name__ == "__main__":
    unittest.main()
