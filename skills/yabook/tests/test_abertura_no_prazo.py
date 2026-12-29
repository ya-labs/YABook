"""Abertura com prazo (#998): as regras chegam mesmo com o PC cheio, e o próximo pedido entrega o que faltou."""
import contextlib
import datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import yabook_hook as hook
from background import read_many, run_apart
from memory_runtime.core import Vault
from tasks_runtime import capture, issueflow
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

RULES, TASKS, MEMORY = "YABook ativo. Aplique", "YABook Tasks:", "Use index/retrieve"
# A parte lenta segura a trava dos cards por muito mais tempo que o prazo.
STUCK = """
import sys, time
import yabook_hook as hook
from tasks_runtime import capture
def stuck(cfg, *_args):
    with capture.open_store(cfg)[0].lock():
        time.sleep(60)
capture.session_start = stuck
hook.OPENING_LIMIT = 1.5
sys.exit(hook.main())
"""


class AberturaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        env = patch.dict(os.environ, dict(HOME=str(self.home), USERPROFILE=str(self.home), PYTHONIOENCODING="utf-8",
                                          YABOOK_CONFIG=str(self.home / "config.json"),
                                          YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue")))
        env.start(); self.addCleanup(env.stop)
        self.repo = self.home / "repo"; (self.repo / ".git").mkdir(parents=True)
        for name in ("HEAD", "config"):  # raiz conhecida sem abrir o Git a cada hook
            (self.repo / ".git" / name).write_text("", encoding="utf-8")
        scaffold(self.home / "dados")
        self.store = TaskStore(self.home / "dados")
        Vault(self.home / "memoria").bootstrap("demo")
        hook.write_json(hook.config_path(), dict(memory_root=str(self.home / "memoria"),
                                                 tasks=dict(root=str(self.store.root), machine="casa")))
        background = patch.object(hook, "spawn_background"); background.start(); self.addCleanup(background.stop)
        for name in ("OPENING_LIMIT", "PROMPT_TIME"):
            limit = patch.object(hook, name, 60.0); limit.start(); self.addCleanup(limit.stop)

    def event(self, name, session="s1", **fields):
        return dict(session_id=session, cwd=str(self.repo), hook_event_name=name, **fields)

    def main(self, event, **options):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(hook.main([], io.StringIO(json.dumps(event)), **options), 0)
        return json.loads(output.getvalue())

    def text(self, event, **options):
        return self.main(event, **options).get("hookSpecificOutput", {}).get("additionalContext", "")

    def start(self, source="startup", **fields):
        return self.event("SessionStart", source=source, **fields)

    def prompt(self, **fields):
        return self.event("UserPromptSubmit", prompt="ok", **fields)

    def mark(self, session="s1"):
        return hook.opening_mark(dict(session_id=session))

    def stats(self, name):
        path = self.home / "hook-stats.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        return [row for row in rows if row["event"] == name]

    def assert_parts(self, text, *expected):
        self.assertEqual([part for part in (RULES, TASKS, MEMORY) if part in text], list(expected), text)

    def test_opening_on_time_is_the_same_and_leaves_nothing_pending(self):
        self.assertEqual(self.main(self.start()), hook.run(self.start(session="outra")))
        self.assertFalse(self.mark().exists())
        self.assertNotIn("abertura", self.stats("SessionStart")[0])
        self.assertTrue(self.text(self.prompt()).startswith("Modo Direto ligado"))  # só a primeira mensagem as leva
        self.assertEqual(self.text(self.prompt()), hook.run(self.prompt(session="outra")).get(
            "hookSpecificOutput", {}).get("additionalContext", ""))
        self.assertEqual(self.stats("Abertura"), [])

    def test_late_opening_delivers_the_rules_leaves_and_the_next_prompt_brings_the_rest(self):
        result = subprocess.run([sys.executable, "-c", STUCK], input=json.dumps(self.start()), cwd=str(SCRIPTS),
                                capture_output=True, text=True, encoding="utf-8", timeout=45)  # não espera os 60 s
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        text = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]  # um JSON só
        self.assertIn(RULES, text)
        self.assertIn("Política de aprendizado: manual.", text)
        self.assertIn("Tasks e memória vêm no próximo pedido", text)
        row = self.stats("SessionStart")[0]
        self.assertEqual((row["abertura"], "tarefas" in row["faltou"]), ("incompleta", True))
        self.assert_parts(self.text(self.prompt()), TASKS, MEMORY)
        row = self.stats("Abertura")[0]
        self.assertEqual((row["result"], row["causa"], row["origem"]), ("completada", "prazo", "startup"))
        self.assertFalse(self.mark().exists())
        self.assert_parts(self.text(self.prompt()))

    def test_time_spent_before_the_hook_counts(self):
        with patch.object(hook, "run", side_effect=AssertionError("começou sem tempo")):
            text = self.text(self.start(), age=lambda: 100)
        self.assert_parts(text, RULES)
        self.assert_parts(self.text(self.prompt()), TASKS, MEMORY)
        age = subprocess.run([sys.executable, "-c", "import time, yabook_hook as h; time.sleep(.2); print(h.process_age())"],
                             cwd=str(SCRIPTS), capture_output=True, text=True, check=True).stdout
        if os.name == "nt" or Path("/proc/self/stat").exists():
            self.assertGreater(float(age), 0.1)
        self.assertLess(float(age), 60)

    def cards_in_use(self):
        """Outro processo segura a trava dos cards até o fim do bloco."""
        @contextlib.contextmanager
        def held():
            code = ("import sys; from tasks_runtime.store import data_lock\n"
                    "with data_lock(sys.argv[1]): print('pronto', flush=True); sys.stdin.read()")
            holder = subprocess.Popen([sys.executable, "-c", code, str(self.store.root)], cwd=str(SCRIPTS),
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(holder.stdout.readline().strip(), "pronto")
                yield
            finally:
                holder.communicate("")
        return held()

    def test_prompt_that_hangs_still_delivers_the_rules_and_leaves(self):
        code = STUCK.replace("capture.session_start = stuck\nhook.OPENING_LIMIT", "capture.prompt = stuck\nhook.PROMPT_TIME")
        for session, expected in (("s1", [RULES]), ("s2", [])):
            if not expected:  # abertura já completa: o prazo vale do mesmo jeito
                hook.write_json(hook.state_path(self.event("Stop", session)), dict(project="outro"))
            result = subprocess.run([sys.executable, "-c", code], input=json.dumps(self.prompt(session=session)),
                                    cwd=str(SCRIPTS), capture_output=True, text=True, encoding="utf-8", timeout=45)
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            text = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assert_parts(text, *expected)
            self.assertIn(hook.LATE_PROMPT, text)
            self.assertTrue(self.late(session).exists())
            self.assertNotIn(hook.LATE_ROLE, text)

    def test_role_not_confirmed_in_time_asks_to_repeat(self):
        code = STUCK.replace("capture.session_start = stuck\nhook.OPENING_LIMIT", "capture.prompt = stuck\nhook.PROMPT_TIME")
        result = subprocess.run([sys.executable, "-c", code], input=json.dumps(self.event("UserPromptSubmit", prompt="YABook assume desenvolvedor")),
                                cwd=str(SCRIPTS), capture_output=True, text=True, encoding="utf-8", timeout=45)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        text = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn(hook.LATE_ROLE, text)
        self.assertIn(RULES, text)  # o aviso não tira as regras da abertura atrasada

    def test_role_already_answered_does_not_ask_to_repeat(self):
        hook.write_json(hook.state_path(self.event("Stop")), dict(project="outro"))
        ready = dict(pedido="YABook: o chat agora é desenvolvedor.", registrado=True)
        with patch.object(hook, "within", return_value=ready):
            output, _ = hook.answer_prompt(self.event("UserPromptSubmit", prompt="YABook assume desenvolvedor"), 0)
        text = output["hookSpecificOutput"]["additionalContext"]
        self.assertIn("agora é desenvolvedor", text)
        self.assertNotIn(hook.LATE_ROLE, text)

    def test_role_saved_after_the_deadline_never_reads_as_refused(self):
        """O cargo pode ter sido gravado e só a resposta ter atrasado: o aviso não nega, e repetir dá no mesmo."""
        with patch.object(hook, "within", return_value={}):
            output, _ = hook.answer_prompt(self.event("UserPromptSubmit", prompt="YABook assume desenvolvedor"), 0)
        self.assertIn(hook.LATE_ROLE, output["hookSpecificOutput"]["additionalContext"])
        self.assertNotIn("não foi", hook.LATE_ROLE)
        first, again = (self.text(self.event("UserPromptSubmit", prompt="YABook assume desenvolvedor")) for _ in range(2))
        self.assertIn("desenvolvedor", first)
        self.assertNotIn("não mudou", again)
        agents = [data for data in (json.loads(path.read_text(encoding="utf-8")) for path in self.store.root.rglob("*.json")
                                    if "agentes" in path.parts) if isinstance(data, dict) and data.get("equipe")]
        self.assertEqual([len(agent.get("historico_equipe", [])) for agent in agents], [1])

    def test_late_notice_recognizes_the_same_command(self):
        from tasks_runtime import team
        for prompt in ("YABook assume desenvolvedor", "$yabook assuma coordenador do +X", "  yabook ASSUME", "YABook assume\ndetalhe",
                       "YABook\nassume desenvolvedor", "YABook assumé x", "yabook ássume x", "ＹＡＢｏｏｋ assume x", "yabook\u00a0assume x",
                       "YABook assumido", "o YABook assume isso", "YABook, assume", "corrija o texto", ""):
            self.assertEqual(hook.asks_role(prompt), team.command(prompt) is not None, prompt)

    def late(self, session="s1"):
        return capture._late_file(self.store, self.stem(session))

    def stem(self, session="s1"):
        return hook.state_path(self.event("Stop", session)).stem

    def chat(self, session="s1"):
        return capture._read(capture._session_file(self.store, self.stem(session)), {})

    def card(self, title):
        found = Tasks(self.store, dict(machine="casa")).add("tarefa", title, coluna="andamento")["id"]
        return found, "corrija @%d" % self.store.get(found)["data"]["numero"]

    def ask(self, text, busy=False, session="s1"):
        """Pedido; `busy`: a trava dos cards não veio no prazo."""
        real = hook.tasks_capture
        with patch.object(hook, "tasks_capture", side_effect=lambda name, *a: None if busy and name == "prompt" else real(name, *a)):
            return self.text(self.event("UserPromptSubmit", session, prompt=text))

    def stop(self):
        with patch.object(hook, "tasks_schedule_moves"), patch.object(capture, "stop"):
            self.main(self.event("Stop", last_assistant_message="Pronto."))

    def test_postponed_prompts_are_registered_in_order_by_the_next_one(self):
        (alfa, ask_alfa), (beta, ask_beta) = self.card("Alfa"), self.card("Beta")
        self.main(self.start())
        capture.set_active(self.store, self.stem(), alfa)
        self.ask(ask_beta, busy=True)
        self.ask(ask_alfa + " senha do cliente", busy=True)
        self.assertNotIn("senha", self.late().read_text(encoding="utf-8"))  # só as referências ficam guardadas
        self.assertEqual(self.chat()["ativa"], alfa)
        text = self.ask("ok")
        self.assertEqual((self.chat()["ativa"], self.late().exists()), (alfa, False))
        self.assertLess(text.index("alterada para " + beta), text.index("alterada para " + alfa))  # nenhum aviso some
        self.assertNotIn("alterada para", self.ask("ok"))
        self.ask(ask_beta, busy=True)
        capture.set_active(self.store, self.stem(), alfa)  # escolhida depois do pedido: ele não a desfaz
        self.ask("ok")
        self.assertEqual(self.chat()["ativa"], alfa)

    def test_prompt_postponed_until_the_end_of_the_answer_does_not_reopen_the_turn(self):
        (alfa, _), (beta, ask_beta) = self.card("Alfa"), self.card("Beta")
        self.main(self.start())
        capture.set_active(self.store, self.stem(), alfa)
        self.ask(ask_beta, busy=True)
        self.stop()
        self.assertEqual((self.chat()["ativa"], self.late().exists()), (beta, False))
        self.assertFalse(capture._turn_file(self.store, self.stem()).exists())
        self.assertNotIn("turno_trabalho", self.chat())
        self.assertIn("alterada para " + beta, self.ask("ok"))

    def test_change_of_card_registered_after_the_time_is_up_is_still_told(self):
        (alfa, ask_alfa), (beta, ask_beta) = self.card("Alfa"), self.card("Beta")
        self.main(self.start())
        capture.set_active(self.store, self.stem(), alfa)
        real = capture._prompt

        def finished(*args):  # registrou, mas o texto não chegou ao hook a tempo
            real(*args)
            raise BlockingIOError("prazo")

        def halfway(*args):  # saiu logo depois da troca do card
            with patch.object(capture, "active", side_effect=BlockingIOError("prazo")), \
                    patch.object(capture, "mark", side_effect=BlockingIOError("prazo")):
                real(*args)
        for cut, card, ask in ((finished, beta, ask_beta), (halfway, alfa, ask_alfa)):
            with patch.object(capture, "_prompt", side_effect=cut):
                self.assertNotIn("alterada para", self.ask(ask))
            self.assertEqual(self.chat()["ativa"], card)
            self.assertEqual(self.ask("ok").count("alterada para " + card), 1)
            self.assertNotIn("alterada para", self.ask("ok"))

    def turn(self, session, first, ask, late=True):
        """Conversa com `first` ativo e um pedido às 10:05, adiado ou não."""
        moment = datetime.datetime(2026, 12, 10, 10, 5).astimezone()
        capture.set_active(self.store, session, first, when=moment - datetime.timedelta(hours=1))
        (capture.postpone if late else capture.prompt)(hook.config(), session, moment, ask, "claude", session)
        return moment

    def hours(self, card):
        rows = [json.loads(line) for path in (self.store.root / "horas").glob("*.jsonl")
                for line in path.read_text(encoding="utf-8").splitlines()]
        return [row["janela"] for row in rows if row["tarefa"] == card]

    def test_work_of_a_postponed_prompt_counts_the_same_hours_in_its_card(self):
        found = []
        for session, late in (("normal", False), ("adiado", True)):
            (old, _), (card, ask) = self.card("Antes " + session), self.card("Pedido " + session)
            moment = self.turn(session, old, ask, late)
            for minutes in (20, 40, 70):
                capture.work(hook.config(), session, moment + datetime.timedelta(minutes=minutes))
            capture.record_round(hook.config(), session, "claude", session, "", "Pronto.")
            found.append((self.hours(old), self.hours(card)))
        self.assertEqual(found[0], found[1])
        self.assertGreater(len(found[1][1]), 1)

    def test_hours_of_a_postponed_prompt_stay_in_the_card_of_that_time(self):
        (alfa, _), (beta, _) = self.card("Alfa"), self.card("Beta")
        moment = self.turn("s", alfa, "ajuste o relatorio")
        capture.set_active(self.store, "s", beta, when=moment + datetime.timedelta(minutes=1))
        capture.record_round(hook.config(), "s", "claude", "s", "", "Pronto.")
        self.assertEqual((len(self.hours(alfa)), self.hours(beta)), (1, []))
        self.assertEqual(capture.chosen(self.store, "s"), beta)

    def test_prompt_postponed_during_the_registration_is_not_lost(self):
        (alfa, ask_alfa), (beta, ask_beta) = self.card("Alfa"), self.card("Beta")
        moment, real, more = self.turn("s", alfa, ask_beta), capture._register, []

        def meanwhile(*args, **kwargs):
            if not more:
                more.append(capture.postpone(hook.config(), "s", moment + datetime.timedelta(minutes=1), ask_alfa, "claude", "s"))
            return real(*args, **kwargs)
        with patch.object(capture, "_register", side_effect=meanwhile):
            capture.work(hook.config(), "s", moment)
        self.assertEqual(capture.chosen(self.store, "s"), alfa)
        self.assertEqual(list(capture._late_file(self.store, "s").parent.glob("*.pedidos")), [])

    def test_registration_cut_in_the_middle_goes_on_in_the_next_hook(self):
        (alfa, ask_alfa), (beta, ask_beta) = self.card("Alfa"), self.card("Beta")
        moment = self.turn("s", alfa, ask_beta)
        left = lambda: list(capture._late_file(self.store, "s").parent.glob("*.pedidos"))
        with patch.object(capture, "_register", side_effect=OSError("disco")):
            capture.work(hook.config(), "s", moment)
        self.assertEqual((len(left()), capture.chosen(self.store, "s")), (1, alfa))  # erro de disco não apaga
        capture.postpone(hook.config(), "s", moment + datetime.timedelta(minutes=1), ask_alfa, "claude", "s")
        capture.work(hook.config(), "s", moment + datetime.timedelta(minutes=2))
        self.assertEqual((left(), capture.chosen(self.store, "s")), ([], alfa))
        self.assertEqual(len(self.hours(beta)), 1)  # a sobra veio antes do pedido mais novo

    def test_damaged_line_does_not_stop_the_others(self):
        (alfa, _), (beta, ask_beta) = self.card("Alfa"), self.card("Beta")
        moment = self.turn("s", alfa, ask_beta)
        path = capture._late_file(self.store, "s")
        path.write_bytes(b'5\n[]\n\xff\xfe\x80\n{"quando": "20\n' + b"\0" * 8 + b"\n" + path.read_bytes())
        capture.work(hook.config(), "s", moment)
        self.assertEqual((capture.chosen(self.store, "s"), path.exists()), (beta, False))

    def used(self, command, **fields):
        return self.main(self.event("PostToolUse", tool_name="Bash", tool_input=dict(command=command), **fields))

    def test_work_of_a_subagent_after_a_postponed_prompt_counts(self):
        (alfa, _), (beta, _) = self.card("Alfa"), self.card("Beta")
        self.main(self.start())
        capture.set_active(self.store, self.stem(), alfa)
        self.ask("ajuste o relatorio", busy=True)
        with patch.object(issueflow, "ref_from_branch", return_value="o/r#5"), \
                patch.object(issueflow, "find", return_value=self.store.get(beta)):
            self.used("pytest", agent_id="sub")
        self.assertEqual((len(self.hours(alfa)), len(self.hours(beta))), (1, 1))

    def test_issue_created_after_a_postponed_prompt_goes_to_its_card(self):
        (alfa, _), (beta, ask_beta) = self.card("Alfa"), self.card("Beta")
        self.main(self.start())
        capture.set_active(self.store, self.stem(), alfa)
        self.ask(ask_beta, busy=True)
        with patch.object(issueflow, "create_from_issue", return_value=None) as create:
            self.used("gh issue create -t x", tool_response=dict(stdout="https://github.com/o/r/issues/5"))
        self.assertEqual(create.call_args.kwargs["active"], beta)

    def test_postponed_prompt_waits_for_the_next_tool_when_the_cards_are_in_use(self):
        self.main(self.start())
        self.ask("ok", busy=True)
        with patch.object(hook, "CATCH_UP_WAIT", 0.2), self.cards_in_use():
            self.used("ls")
            self.assertTrue(self.late().exists())
        self.used("ls")
        self.assertFalse(self.late().exists())

    def test_tool_without_a_postponed_prompt_does_not_load_the_tasks(self):
        code = ("import json, sys, yabook_hook as hook; hook.register_postponed(json.loads(sys.argv[1])); "
                "print([name for name in sys.modules if name.startswith('tasks_runtime')])")
        result = subprocess.run([sys.executable, "-c", code, json.dumps(self.event("PostToolUse"))], cwd=str(SCRIPTS),
                                capture_output=True, text=True, encoding="utf-8", timeout=45)
        self.assertEqual((result.stdout.strip(), result.stderr), ("[]", ""))

    def test_opening_removes_what_a_closed_conversation_left(self):
        self.main(self.start())
        for session in ("velha", "nova", "outra"):
            self.ask("ok", busy=True, session=session)
        old = time.time() - 2 * 86400
        for session in ("velha", "outra"):
            os.utime(self.late(session), (old, old))
        self.main(self.start(session="outra"))
        self.assertEqual([self.late(name).exists() for name in ("velha", "nova", "outra")], [False, True, True])

    def test_prompt_out_of_time_still_opens_the_round_of_the_copies(self):
        self.main(self.start())
        self.main(self.prompt())
        path, free = hook.state_path(self.event("Stop")), threading.Event()
        before = hook.read_json(path)
        hook.write_json(path, dict(before, diff_avisos=dict(rodada=before["diff_round"]["chave"], dados=["SnapshotFailed"])))
        with patch.object(hook.diff_capture, "chat_titles", side_effect=lambda *a: free.wait(20)), patch.object(hook, "leave"):
            self.main(self.prompt(), age=lambda: 100)
            now = hook.read_json(path)
            free.set()
            for thread in threading.enumerate():
                if thread.name == hook.OPENING_THREAD:
                    thread.join(20)
        self.assertNotEqual(now["diff_round"]["chave"], before["diff_round"]["chave"])
        self.assertEqual({key for key in now if now[key] != before.get(key)}, {"diff_round", "diff_avisos"})

    def test_failure_after_the_delivery_does_not_skip_the_rest(self):
        with patch.object(hook, "write_mark", side_effect=ValueError("preso")):
            self.ask("ok", busy=True)
        self.assertTrue(self.late().exists())
        self.assertIn("preso", self.stats("Entrega")[0]["error"])

    def test_late_compaction_cleans_the_state_once_before_the_search(self):
        self.main(self.start())
        path = hook.state_path(self.event("Stop"))
        hook.write_json(path, dict(hook.read_json(path), delivered={"kn-velho": ["knowledge"]}, avisos_dados=["titulos"]))
        self.main(self.start("compact"), age=lambda: 100)
        self.assertIn("kn-velho", hook.read_json(path)["delivered"])  # o prazo acabou antes da limpeza
        seen = []
        real = hook.tasks_capture

        def look(name, *args):
            if name == "prompt":
                seen.append(sorted(hook.read_json(path).get("delivered", {})) + hook.read_json(path).get("avisos_dados", []))
            return None if name == "session_start" else real(name, *args)
        with patch.object(hook, "tasks_capture", side_effect=look):
            self.main(self.prompt())
            hook.write_json(path, dict(hook.read_json(path), delivered={"kn-novo": ["knowledge"]}))
            self.main(self.prompt())  # ainda pendente: o que já foi limpo não é limpo de novo
        self.assertEqual(seen, [[], ["kn-novo"]])

    def test_memory_that_did_not_fit_after_a_resume_is_not_taken_as_delivered(self):
        full = self.text(self.start())
        transcript = self.home / "conversa.jsonl"
        transcript.write_text(json.dumps(dict(attachment=dict(
            type="hook_additional_context", hookEvent="SessionStart", content=[full])), ensure_ascii=False) + "\n", encoding="utf-8")
        self.main(self.start("resume", transcript_path=str(transcript)), age=lambda: 100)
        path = hook.state_path(self.event("Stop"))
        state = hook.read_json(path)
        hook.write_json(path, dict(state, abertura=dict(state["abertura"], memoria="de antes")))  # a memória mudou
        with patch.object(hook, "run", return_value=dict(hookSpecificOutput=dict(additionalContext="p" * 9700))):
            self.assert_parts(self.text(self.prompt(transcript_path=str(transcript))))
        self.assert_parts(self.text(self.prompt(transcript_path=str(transcript))), TASKS, MEMORY)

    def test_notice_is_not_consumed_after_the_time_is_up(self):
        queue = self.home / "queue"; queue.mkdir(mode=0o700)
        log = queue / "results.jsonl"
        state = self.home / "memoria/.yabook-local/gravacao.json"
        cfg = dict(hook.config(), gravacao=dict(ligada=True))
        hook.write_json(hook.config_path(), cfg)
        for ended in (True, False):
            log.write_text(json.dumps(dict(status="failed", workspace=None, topic="AVISO-X", error="e")) + "\n", encoding="utf-8")
            hook.write_json(state, dict(aviso=dict(motivo="AVISO-Y")))
            ready = dict(fim=True) if ended else {}
            with patch("memory_runtime.autosave.schedule"):
                hook.run(self.start(), ready)
            self.assertIn("AVISO-X", ready["avisos"])
            self.assertIn("AVISO-Y", ready["inicio"])
            self.assertEqual((log.exists(), hook.read_json(state)["aviso"] is not None), (ended, ended))

    def test_clue_is_not_marked_as_delivered_after_the_time_is_up(self):
        self.main(self.start())
        found = dict(knowledge=[dict(id="kn-x", content="x")], topics=[], already_delivered=0, strength=9)
        for ended in (True, False):
            with patch("memory_runtime.retrieval.retrieve", side_effect=lambda *a, **k: dict(found)), \
                    patch("memory_runtime.retrieval.delivered_levels", return_value={"kn-x": ["knowledge"]}), \
                    patch("memory_runtime.views.clue_text", return_value="pista"), patch.object(hook, "task_clue"):
                hook.run(self.event("UserPromptSubmit", prompt="ajustar relatório de comissão"), dict(fim=True) if ended else {})
            delivered = hook.read_json(hook.state_path(self.event("Stop"))).get("delivered", {})
            self.assertEqual("kn-x" in delivered, not ended)

    def test_many_files_are_read_together_in_the_same_order(self):
        threads = set()

        def read(value):
            threads.add(threading.get_ident())
            time.sleep(0.002)
            return value * 2
        self.assertEqual(list(read_many(range(100), read)), [value * 2 for value in range(100)])
        self.assertGreater(len(threads), 1)

    def test_canceled_opening_is_completed_with_or_without_the_mark(self):
        self.assert_parts(self.text(self.prompt()), RULES, TASKS, MEMORY)  # cancelada antes de gravar qualquer coisa
        self.assert_parts(self.text(self.prompt()))
        hook.write_mark(self.mark("s2"), "startup", ())  # cancelada no meio
        self.assert_parts(self.text(self.prompt(session="s2")), RULES, TASKS, MEMORY)
        self.assertEqual([(row["result"], row["causa"]) for row in self.stats("Abertura")], [("completada", "cancelada")] * 2)

    def test_automatic_notice_that_opens_the_conversation_also_gets_the_rules(self):
        notice = self.event("UserPromptSubmit", prompt="<task-notification>fim</task-notification>")
        self.assert_parts(self.text(notice), RULES, TASKS, MEMORY)

    def test_old_session_and_subagent_stay_as_they_are(self):
        hook.write_json(hook.state_path(self.event("Stop")), dict(project="outro"))  # de antes desta versão
        self.assert_parts(self.text(self.prompt()))
        hook.write_mark(self.mark("s2"), "startup", ())
        self.assert_parts(self.text(self.prompt(session="s2", agent_id="a1")))
        self.assertEqual(hook.pending_opening(self.prompt(session="s2"))["entregue"], [])
        self.main(self.start(session="s2", agent_id="a1"))
        self.assertTrue(self.mark("s2").exists())  # a abertura do subagente não conclui a da conversa

    def test_compaction_without_the_opening_starts_the_delivery_again(self):
        self.main(self.start())
        path = hook.state_path(self.event("Stop"))
        hook.write_json(path, dict(hook.read_json(path), delivered={"kn-velho": ["knowledge"]}))
        hook.write_mark(self.mark(), "compact", (), True)
        self.assert_parts(self.text(self.prompt()), RULES, TASKS, MEMORY)
        self.assertNotIn("kn-velho", hook.read_json(path).get("delivered", {}))
        self.assertEqual(self.stats("Abertura")[0]["origem"], "compact")

    def test_resume_only_trusts_what_reached_the_conversation(self):
        same = dict(regras="r", memoria="m")
        state = {}
        hook.repeated_parts({}, state, same)
        with patch.object(hook, "opening_in_conversation", return_value=True):
            event = dict(source="resume", abertura_entregue=["regras"])
            self.assertEqual(hook.repeated_parts(event, state, same), {"regras"})
            self.assertEqual(hook.repeated_parts(dict(source="resume"), state, same), {"regras", "memoria"})

    def test_what_does_not_fit_waits_for_the_following_prompt(self):
        busy = dict(hookSpecificOutput=dict(hookEventName="UserPromptSubmit", additionalContext="p" * 6000))
        with patch.object(hook, "run", return_value=busy), \
                patch.object(hook, "opening", side_effect=lambda *a, **k: a[4].update(
                    inicio="", tarefas="\n" + TASKS, avisos="", memoria=MEMORY + "m" * 4000)):
            text = self.text(self.prompt())
        self.assertLessEqual(len(text), 10_000)
        self.assert_parts(text, RULES, TASKS)
        self.assertIn("memória vem no próximo pedido", text)
        self.assert_parts(self.text(self.prompt()), MEMORY)

    def test_busy_cards_do_not_hold_the_opening(self):
        cfg = hook.config()
        with patch.object(hook, "TASKS_WAIT", 0.2):
            with self.cards_in_use():
                with self.assertRaises(BlockingIOError):
                    capture.session_start(cfg, "s1", wait=0.1)
                text = self.text(self.start())
        self.assert_parts(text, RULES, MEMORY)
        self.assertIn("Tasks vem no próximo pedido", text)
        self.assert_parts(self.text(self.prompt()), TASKS)

    def test_what_writes_in_steps_survives_the_hook(self):
        done = self.home / "gravou"
        child = "import sys, time, pathlib; time.sleep(1); pathlib.Path(sys.argv[1]).write_text('ok')"
        code = ("import os, sys, threading, time; from background import run_apart\n"
                "threading.Thread(target=run_apart, args=([sys.executable, '-c', sys.argv[1], sys.argv[2]],), daemon=True).start()\n"
                "time.sleep(.5); os._exit(0)")
        subprocess.run([sys.executable, "-c", code, child, str(done)], cwd=str(SCRIPTS), check=True)
        limit = time.monotonic() + 20
        while not done.exists() and time.monotonic() < limit:
            time.sleep(0.05)
        self.assertTrue(done.exists())
        self.assertIsNone(run_apart([sys.executable, "-c", "import time; time.sleep(1)"], 0.05))

    def test_queued_learning_is_applied_in_its_own_process(self):
        with patch.object(hook, "run_apart") as apart:
            hook.apply_learning_queue(apart=True)
            apart.assert_not_called()  # fila vazia não abre processo
        queue = self.home / "queue"; queue.mkdir(mode=0o700)
        lot = queue / "lote.json"
        lot.write_text("{}", encoding="utf-8"); lot.chmod(0o600)
        hook.apply_learning_queue(apart=True)
        self.assertFalse(lot.exists())
        self.assertIn('"failed"', (queue / "results.jsonl").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
