import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
import yabook_tasks
from tasks_runtime import agents, capture, rounds
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV

TZ = datetime.timezone(datetime.timedelta(hours=-3))
WHEN = datetime.datetime(2026, 12, 10, 18, 40, tzinfo=TZ)
ANSWER = "Implementei o registro de rodadas.\n\n**Próxima etapa:** rodar a suíte completa."


def claude_line(role, text):
    return json.dumps(dict(type=role, message=dict(role=role, content=[dict(type="text", text=text)])))


def codex_line(role, text):
    kind = "output_text" if role == "assistant" else "input_text"
    return json.dumps(dict(type="response_item", payload=dict(type="message", role=role, content=[dict(type=kind, text=text)])))


class RoundsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        env = patch.dict(os.environ, GIT_ENV)
        env.start(); self.addCleanup(env.stop)
        self.root = self.base / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root)
        self.tasks = Tasks(self.store, dict(machine="casa"))
        self.task = self.tasks.add("tarefa", "Retomar entre agentes", coluna="pronto")["id"]
        self.cfg = dict(tasks=dict(root=str(self.root), machine="casa"))
        self.tasks.start(self.task, self.root / "local" / "ativa.json")
        for session in ("s1", "s3", "codex-sessao", "claude-sessao"):
            capture.set_active(self.store, session, self.task)

    def test_summarize_takes_first_line_and_next_step(self):
        self.assertEqual(rounds.summarize(ANSWER), ("Implementei o registro de rodadas.", "rodar a suíte completa."))
        self.assertEqual(rounds.summarize("Feito.\n\nPróxima etapa:\nabrir o PR"), ("Feito.", "abrir o PR"))

    def test_transcripts_of_both_agents_are_read_without_injected_context(self):
        claude = self.base / "claude.jsonl"
        claude.write_text("\n".join([claude_line("user", "<system-reminder>regras</system-reminder>"),
                                     claude_line("user", "corrija o filtro"), claude_line("assistant", ANSWER)]), encoding="utf-8")
        codex = self.base / "codex.jsonl"
        codex.write_text("\n".join([codex_line("user", "<environment_context>x</environment_context>"),
                                    codex_line("user", "continue a @230"), codex_line("assistant", "Pronto.")]), encoding="utf-8")
        self.assertEqual(rounds.messages(claude), [("user", "corrija o filtro"), ("assistant", ANSWER)])
        self.assertEqual(rounds.messages(codex), [("user", "continue a @230"), ("assistant", "Pronto.")])
        self.assertEqual(rounds.last_assistant(codex), "Pronto.")

    def test_round_is_recorded_once_per_answer(self):
        for _ in range(2):  # Stop repetido no mesmo turno
            capture.record_round(self.cfg, "s1", "claude", "conversa-1", "", ANSWER, WHEN)
        records = rounds.history(self.store, self.task)
        self.assertEqual(len(records), 1)
        self.assertEqual((records[0]["agente"], records[0]["maquina"], records[0]["proxima_etapa"]),
                         ("claude", "casa", "rodar a suíte completa."))
        self.assertTrue((self.root / "rodadas" / self.task / "casa.jsonl").is_file())

    def test_round_reads_answer_from_transcript_when_event_lacks_it(self):
        transcript = self.base / "codex.jsonl"
        transcript.write_text(codex_line("assistant", ANSWER) + "\n", encoding="utf-8")
        capture.record_round(self.cfg, "s1", "codex", "conversa-2", str(transcript), "", WHEN)
        self.assertEqual(rounds.latest(self.store, self.task)["transcricao"], str(transcript))

    def test_switch_of_agent_notifies_once_and_same_conversation_never(self):
        capture.record_round(self.cfg, "codex-sessao", "codex", "conversa-codex", "", ANSWER, WHEN)
        self.assertNotIn("outra conversa", capture.prompt(self.cfg, "codex-sessao", WHEN, "siga", "codex", "conversa-codex"))
        first = capture.prompt(self.cfg, "claude-sessao", WHEN, "continue", "claude", "conversa-claude")
        self.assertIn("teve rodada em outra conversa (codex, casa, 10/12 18:40)", first)
        self.assertIn("próxima etapa: rodar a suíte completa.", first)
        self.assertIn("task retomar @", first)
        self.assertNotIn("outra conversa", capture.prompt(self.cfg, "claude-sessao", WHEN, "e agora?", "claude", "conversa-claude"))
        # Nova rodada no Codex volta a avisar o Claude uma vez.
        capture.record_round(self.cfg, "codex-sessao", "codex", "conversa-codex", "", "Ajustei os testes.", WHEN)
        self.assertIn("Ajustei os testes.", capture.prompt(self.cfg, "claude-sessao", WHEN, "e agora?", "claude", "conversa-claude"))

    def test_own_round_does_not_notify(self):
        capture.record_round(self.cfg, "claude-sessao", "claude", "conversa-claude", "", ANSWER, WHEN)
        self.assertNotIn("outra conversa", capture.prompt(self.cfg, "claude-sessao", WHEN, "continue", "claude", "conversa-claude"))

    def test_latest_spans_machines(self):
        rounds.record(self.store, "casa", self.task, "claude", "a", "", "Primeiro.", WHEN)
        rounds.record(self.store, "trabalho", self.task, "codex", "b", "", "Depois.", WHEN + datetime.timedelta(hours=1))
        self.assertEqual(rounds.latest(self.store, self.task)["maquina"], "trabalho")

    def test_history_keeps_old_chat_and_deduplicates_on_resume(self):
        rounds.record(self.store, "casa", self.task, "claude", "antiga", "", "Primeiro.", WHEN)
        for offset in range(1, 5):
            rounds.record(self.store, "casa", self.task, "codex", "outra", "", "Outra.",
                          WHEN + datetime.timedelta(minutes=offset))
        now = WHEN + datetime.timedelta(days=8)
        self.assertEqual(rounds.chats(self.store, now=now), [])
        history = rounds.chats(self.store, now=now, hours=0)
        self.assertEqual({chat["conversa"] for chat in history}, {"antiga", "outra"})
        rounds.record(self.store, "trabalho", self.task, "claude", "antiga", "", "Retomei.", now)
        history = rounds.chats(self.store, now=now, hours=0)
        self.assertEqual([chat["conversa"] for chat in history], ["antiga", "outra"])
        self.assertEqual(history[0]["ts"], now.isoformat())

    def test_closed_task_chat_recovers_recent_claude_reply_without_a_round(self):
        transcript = self.root / "chat.jsonl"
        later = WHEN + datetime.timedelta(hours=20)
        reply = json.loads(claude_line("assistant", "Voltei a conversar."))
        reply["timestamp"] = later.astimezone(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        transcript.write_text(json.dumps(reply) + "\n", encoding="utf-8")
        os.utime(transcript, (later.timestamp(), later.timestamp()))
        rounds.record(self.store, "casa", self.task, "claude", "chat", str(transcript), ANSWER, WHEN)
        closed = next(c["id"] for c in self.store.columns() if c["papel"] == "concluido")
        self.tasks.edit(self.task, dict(coluna=closed))
        chat, = rounds.chats(self.store, later)
        self.assertEqual((chat["tarefa"], chat["estado"], rounds._moment(chat["ts"])), (self.task, "terminou", later))
        self.assertEqual(chat["resultado"], "")
        self.assertEqual(len(rounds.history(self.store, self.task)), 1)
        self.assertEqual(self.store.get(self.task)["data"]["coluna"], closed)
        self.assertEqual(rounds.chats(self.store, later + datetime.timedelta(hours=13)), [])

    def test_chats_show_three_conversations_with_task_and_state(self):
        other = self.tasks.add("tarefa", "Outra tarefa", coluna="pronto")["id"]
        self.tasks.ask("Qual o prazo?", other)
        rounds.record(self.store, "casa", self.task, "claude", "chat-a", "", ANSWER, WHEN)
        rounds.record(self.store, "casa", other, "claude", "chat-b", "", "Analisei a outra.", WHEN)
        rounds.record(self.store, "casa", self.task, "codex", "chat-c", "", "Codex terminou.", WHEN)
        # chat-c começa novo turno depois da última rodada e fica "trabalhando"
        later = WHEN + datetime.timedelta(minutes=5)
        capture.prompt(self.cfg, "s3", later, "continue a tarefa", "codex", "chat-c")
        chats = rounds.chats(self.store, WHEN + datetime.timedelta(minutes=10))
        by = {(c["agente"], c["conversa"]): c for c in chats}
        self.assertEqual(len(chats), 3)
        self.assertEqual(by[("claude", "chat-a")]["estado"], "terminou")
        self.assertEqual(by[("claude", "chat-b")]["estado"], "precisa de voce")
        self.assertEqual(by[("codex", "chat-c")]["estado"], "trabalhando")
        self.assertEqual(by[("claude", "chat-a")]["titulo"], "Retomar entre agentes")
        self.assertEqual(by[("claude", "chat-a")]["proxima_etapa"], "rodar a suíte completa.")
        # fim do turno limpa o marcador
        capture.record_round(self.cfg, "s3", "codex", "chat-c", "", "Fechei.", later + datetime.timedelta(minutes=1))
        again = {(c["agente"], c["conversa"]): c for c in rounds.chats(self.store, WHEN + datetime.timedelta(minutes=10))}
        self.assertEqual(again[("codex", "chat-c")]["estado"], "terminou")

    def test_conversation_distinguishes_external_wait_from_user_question(self):
        rounds.record(self.store, "casa", self.task, "claude", "chat", "", ANSWER, WHEN)

        def status():
            chat = rounds.chats(self.store, WHEN)[0]
            return chat["estado"], chat["aguardando"]

        self.assertEqual(status(), ("terminou", None))
        self.tasks.edit(self.task, dict(aguardando="Pacote da Infra"))
        self.assertEqual(status(), ("aguardando", "Pacote da Infra"))
        other = self.tasks.ask("Qual a janela?", self.task, recipient="Infra")["id"]
        self.assertEqual(status(), ("aguardando", "Infra"))
        own = self.tasks.ask("Podemos seguir?", self.task)["id"]
        self.assertEqual(status(), ("precisa de voce", None))
        self.tasks.answer(own, "Sim")
        self.tasks.answer(other, "Amanhã")
        self.assertEqual(status(), ("aguardando", "Pacote da Infra"))
        capture.prompt(self.cfg, "s1", WHEN, "siga", "claude", "chat")
        self.assertEqual(status(), ("trabalhando", None))

    def test_session_does_not_record_round_against_machine_task(self):
        capture.prompt(self.cfg, "independente", WHEN, "oi", "claude", "nova")
        capture.record_round(self.cfg, "independente", "claude", "nova", "", ANSWER, WHEN)
        self.assertEqual(rounds.history(self.store, self.task), [])

    def test_epic_displays_its_only_active_child_only_after_the_chat_worked_on_it(self):
        epic = self.tasks.add("tarefa", "Épico", nivel="epico")["id"]
        child = self.tasks.add("tarefa", "História", pai=epic, coluna="andamento")["id"]
        transcript = self.base / "claude.jsonl"
        transcript.write_text(json.dumps(dict(type="custom-title", customTitle="Chat do projeto")) + "\n", encoding="utf-8")
        capture.set_active(self.store, "projeto", epic)
        capture.prompt(self.cfg, "projeto", WHEN, "vamos conversar", "claude", "chat", str(transcript))
        current = rounds.chats(self.store, WHEN)[0]
        self.assertEqual((current["tarefa"], current["titulo"], current["titulo_chat"]), (epic, "Épico", "Chat do projeto"))
        capture.record_round(self.cfg, "projeto", "claude", "chat", str(transcript), ANSWER, WHEN)
        self.assertEqual(len(rounds.history(self.store, epic)), 1)
        self.assertEqual(rounds.history(self.store, child), [])
        rounds.record(self.store, "casa", child, "codex", "outra-conversa", "", ANSWER, WHEN)
        by = {c["conversa"]: c["tarefa"] for c in rounds.chats(self.store, WHEN)}
        self.assertEqual(by["chat"], epic)  # o trabalho de outra conversa na filha não conta
        self.assertNotIn("chat", [c["conversa"] for c in rounds.by_task(self.store, WHEN).get(child, [])])
        later = WHEN + datetime.timedelta(minutes=1)
        capture.prompt(self.cfg, "projeto", later, "siga", "claude", "chat")
        capture.set_active(self.store, "projeto", child)
        self.assertEqual(next(c for c in rounds.chats(self.store, later) if c["conversa"] == "chat")["tarefa"], child)
        capture.record_round(self.cfg, "projeto", "claude", "chat", "", "Validei a entrega.", later)
        own = next(item for item in rounds.history(self.store, child) if item["conversa"] == "chat")
        self.assertEqual(own["epico"], epic)
        capture.set_active(self.store, "projeto", epic)
        last = later + datetime.timedelta(minutes=1)
        capture.record_round(self.cfg, "projeto", "claude", "chat", "", "Voltei ao épico.", last)
        self.assertEqual(next(c for c in rounds.chats(self.store, last) if c["conversa"] == "chat")["tarefa"], child)

    def _two_epics(self):
        first = self.tasks.add("tarefa", "Épico A", nivel="epico", coluna="andamento")["id"]
        second = self.tasks.add("tarefa", "Épico B", nivel="epico", coluna="andamento")["id"]
        work = [self.tasks.add("tarefa", "Tarefa B%d" % n, pai=second, coluna="andamento")["id"] for n in (1, 2)]
        return first, second, work

    def _session(self):
        return capture._read(capture._session_file(self.store, "volta"), {})

    def _close(self, identifier):
        self.tasks.edit(identifier, dict(coluna=self.tasks.first_column("concluido")))

    def test_conclusion_returns_to_the_epic_the_chat_was_in(self):
        first, second, work = self._two_epics()
        capture.set_active(self.store, "volta", first)
        for task in work:  # passa por duas tarefas de B antes de concluir
            capture.set_active(self.store, "volta", task)
        self._close(work[1])
        self.assertIn("de volta ao épico", capture.return_to_epic(self.cfg, "volta"))
        self.assertEqual(self._session().get("epico"), first)
        self.assertNotIn("epico_anterior", self._session())
        capture.record_round(self.cfg, "volta", "claude", "chat", "", ANSWER, WHEN)
        self.assertEqual((len(rounds.history(self.store, first)), rounds.history(self.store, second)), (1, []))

    def test_conclusion_returns_to_the_previous_epic_even_from_a_task_without_epic(self):
        first, _, _ = self._two_epics()
        capture.set_active(self.store, "volta", first)
        capture.set_active(self.store, "volta", self.task)
        self._close(self.task)
        capture.return_to_epic(self.cfg, "volta")
        self.assertEqual(self._session().get("epico"), first)

    def test_conclusion_follows_the_task_epic_when_the_previous_one_is_closed(self):
        first, second, work = self._two_epics()
        capture.set_active(self.store, "volta", first)
        capture.set_active(self.store, "volta", work[0])
        self._close(first)
        self._close(work[0])
        capture.return_to_epic(self.cfg, "volta")
        self.assertEqual(self._session().get("epico"), second)

    def test_conclusion_follows_the_task_epic_without_a_previous_one(self):
        _, second, work = self._two_epics()
        capture.set_active(self.store, "volta", work[0])
        self._close(work[0])
        capture.return_to_epic(self.cfg, "volta")
        self.assertEqual(self._session().get("epico"), second)

    def test_epic_chosen_by_the_person_replaces_the_previous_one(self):
        first, second, work = self._two_epics()
        for identifier in (first, work[0], second, work[1]):
            capture.set_active(self.store, "volta", identifier)
        self._close(work[1])
        capture.return_to_epic(self.cfg, "volta")
        self.assertEqual(self._session().get("epico"), second)

    def test_codex_history_closes_stale_marker_but_keeps_new_turn(self):
        path = self.base / "codex.jsonl"
        def event(kind, when):
            return json.dumps(dict(type="event_msg", timestamp=when.isoformat(), payload=dict(type=kind))) + "\n"

        capture.prompt(self.cfg, "s1", WHEN, "siga", "codex", "chat-c", str(path))
        path.write_text(event("task_started", WHEN), encoding="utf-8")
        end = WHEN + datetime.timedelta(minutes=1)
        self.assertEqual(rounds.chats(self.store, end)[0]["estado"], "trabalhando")
        for kind in ("task_complete", "turn_aborted"):
            with self.subTest(kind=kind):
                path.write_text(event("task_started", WHEN) + event(kind, end), encoding="utf-8")
                self.assertEqual(rounds.chats(self.store, end)[0]["estado"], "terminou")
        later = end + datetime.timedelta(minutes=1)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(event("task_started", later))
        self.assertEqual(rounds.chats(self.store, later)[0]["estado"], "trabalhando")

    def _state(self, now, conversation="chat"):
        chat = next(c for c in rounds.chats(self.store, now, hours=0) if c["conversa"] == conversation)
        return chat["estado"], chat["aguardando"], rounds._moment(chat["ts"])

    def test_claude_turn_stopped_by_usage_limit_waits_until_a_new_attempt(self):
        path = self.base / "claude.jsonl"

        def reply(when, **fields):
            line = json.loads(claude_line("assistant", "texto sintético"))
            return json.dumps(dict(line, timestamp=when.isoformat(), **fields)) + "\n"

        def limit(when, **fields):
            return reply(when, isApiErrorMessage=True, error="rate_limit", **fields)

        self.tasks.edit(self.task, dict(aguardando="Pacote da Infra"))
        rounds.record(self.store, "casa", self.task, "claude", "chat", str(path), ANSWER, WHEN - datetime.timedelta(hours=1))
        capture.prompt(self.cfg, "s1", WHEN, "siga", "claude", "chat", str(path))
        hit = WHEN + datetime.timedelta(minutes=2)
        path.write_text(reply(WHEN + datetime.timedelta(minutes=1)) + limit(hit), encoding="utf-8")
        self.assertEqual(self._state(hit), ("aguardando", "limite de uso", hit))
        # O turno parado continua visível depois do prazo do turno, sem virar conclusão.
        self.assertEqual(self._state(WHEN + datetime.timedelta(hours=3)), ("aguardando", "limite de uso", hit))
        with path.open("a", encoding="utf-8") as handle:  # subagente e outro erro não decidem o turno
            handle.write(reply(hit + datetime.timedelta(seconds=30), isSidechain=True))
        self.assertEqual(self._state(hit)[1], "limite de uso")
        path.write_text(reply(hit, isApiErrorMessage=True, error="authentication_failed"), encoding="utf-8")
        self.assertEqual(self._state(hit)[0], "trabalhando")
        path.write_text(limit(hit), encoding="utf-8")
        retry = hit + datetime.timedelta(hours=2)
        capture.prompt(self.cfg, "s1", retry, "tente de novo", "claude", "chat", str(path))
        self.assertEqual(self._state(retry), ("trabalhando", None, retry))
        again = retry + datetime.timedelta(minutes=1)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(limit(again))
        self.assertEqual(self._state(again), ("aguardando", "limite de uso", again))
        capture.prompt(self.cfg, "s1", again + datetime.timedelta(minutes=1), "siga", "claude", "chat", str(path))
        done = again + datetime.timedelta(minutes=2)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(reply(done))
        capture.record_round(self.cfg, "s1", "claude", "chat", str(path), "Concluí depois do limite.", done)
        self.assertEqual(self._state(done), ("aguardando", "Pacote da Infra", done))
        self.tasks.edit(self.task, dict(aguardando=""))
        self.assertEqual(self._state(done)[:2], ("terminou", None))

    def test_claude_chat_lists_recent_subagents_by_state(self):
        path = self.base / "claude.jsonl"
        path.write_text(claude_line("assistant", ANSWER), encoding="utf-8")
        folder = self.base / "claude" / "subagents"
        folder.mkdir(parents=True)

        def add(name, minutes, content, stop="tool_use", meta=None):
            lines = [dict(type="assistant", message=dict(stop_reason=stop, content=content)),
                     dict(type="attachment", attachment=dict(type="hook_success"))]
            file = folder / ("agent-%s.jsonl" % name)
            file.write_text("\n".join(map(json.dumps, lines)), encoding="utf-8")
            info = file.with_suffix(".meta.json")
            info.write_text(json.dumps(meta or dict(description=name, model="opus")), encoding="utf-8")
            moment = (WHEN - datetime.timedelta(minutes=minutes)).timestamp()
            os.utime(file, (moment, moment)); os.utime(info, (moment - 60, moment - 60))

        tool = [dict(type="tool_use", name="Bash")]
        add("trabalhando", 14, tool)
        add("entregou", 1, [dict(type="tool_use", name="SubagentHandback")])
        add("respondeu", 5, [dict(type="text", text="Pronto.")], stop="end_turn", meta=dict(agentType="Explore"))
        add("interrompido", 16, tool)
        add("antigo", 121, tool)
        (folder / "agent-sem-meta.jsonl").write_text("{}", encoding="utf-8")
        rounds.record(self.store, "casa", self.task, "claude", "chat", str(path), ANSWER, WHEN)
        rounds.record(self.store, "casa", self.task, "codex", "outro", str(path), ANSWER, WHEN)
        chats = {chat["agente"]: chat for chat in rounds.chats(self.store, WHEN)}
        found = chats["claude"]["subagentes"]
        self.assertEqual([(item["id"], item["estado"]) for item in found],
                         [("trabalhando", "trabalhando"), ("entregou", "terminou"), ("respondeu", "terminou"), ("interrompido", "parado")])
        self.assertEqual(found[2]["descricao"], "Explore")
        self.assertEqual(rounds._moment(found[0]["desde"]), WHEN - datetime.timedelta(minutes=15))
        self.assertEqual(chats["claude"]["estado"], "terminou")
        self.assertEqual(chats["codex"]["subagentes"], [])

    def test_codex_turn_ended_by_usage_limit_waits_until_a_new_attempt(self):
        path = self.base / "codex.jsonl"

        def event(kind, when, **payload):
            return json.dumps(dict(type="event_msg", timestamp=when.isoformat(), payload=dict(payload, type=kind))) + "\n"

        def usage(percent):
            window = dict(used_percent=percent, window_minutes=300, resets_at=0)
            return event("token_count", WHEN, rate_limits=dict(limit_id="codex", primary=window, secondary=None,
                                                               rate_limit_reached_type=None))

        rounds.record(self.store, "casa", self.task, "codex", "chat", str(path), ANSWER, WHEN - datetime.timedelta(hours=1))
        capture.prompt(self.cfg, "s1", WHEN, "siga", "codex", "chat", str(path))
        end = WHEN + datetime.timedelta(minutes=1)
        cases = {
            "erro": (usage(99), dict(error=dict(message="texto sintético", codex_error_info="usage_limit_exceeded"),
                                     last_agent_message=None), ("aguardando", "limite de uso")),
            "sem erro, limites no teto": (usage(100), dict(last_agent_message=None), ("aguardando", "limite de uso")),
            "sem erro, abaixo do teto": (usage(95), dict(last_agent_message=None), ("terminou", None)),
            "outro erro": (usage(100), dict(error=dict(message="texto sintético", codex_error_info="server_overloaded"),
                                            last_agent_message=None), ("terminou", None)),
            "conclusão normal": (usage(100), dict(last_agent_message="texto sintético"), ("terminou", None)),
        }
        for name, (reading, payload, expected) in cases.items():
            with self.subTest(name):
                path.write_text(event("task_started", WHEN) + reading + event("task_complete", end, **payload), encoding="utf-8")
                self.assertEqual(self._state(end), expected + (end,))
                self.assertEqual(self._state(WHEN + datetime.timedelta(hours=3))[:2], expected)
        path.write_text(event("task_started", WHEN) + event("turn_aborted", end, reason="interrupted"), encoding="utf-8")
        self.assertEqual(self._state(end)[:2], ("terminou", None))
        path.write_text(event("task_started", WHEN) + usage(99) + event("task_complete", end, last_agent_message=None,
                        error=dict(message="texto sintético", codex_error_info="usage_limit_exceeded")), encoding="utf-8")
        # Sem o marcador (o Stop rodou no fim do turno), o histórico do Codex ainda mostra a espera.
        capture.record_round(self.cfg, "s1", "codex", "chat", str(path), "", end)
        self.assertFalse(list((self.root / "local" / "turnos").glob("*.json")))
        self.assertEqual(self._state(end), ("aguardando", "limite de uso", end))
        retry = end + datetime.timedelta(hours=2)
        capture.prompt(self.cfg, "s1", retry, "tente de novo", "codex", "chat", str(path))
        with path.open("a", encoding="utf-8") as handle:
            handle.write(event("task_started", retry))
        self.assertEqual(self._state(retry), ("trabalhando", None, retry))

    def test_chats_follow_the_latest_activity_including_the_start_of_a_running_turn(self):
        rounds.record(self.store, "casa", self.task, "claude", "chat-a", "", ANSWER, WHEN)
        rounds.record(self.store, "casa", self.task, "claude", "chat-b", "", ANSWER, WHEN + datetime.timedelta(minutes=10))
        rounds.record(self.store, "casa", self.task, "codex", "chat-c", "", ANSWER, WHEN + datetime.timedelta(minutes=5))
        start = WHEN + datetime.timedelta(minutes=20)
        capture.prompt(self.cfg, "s1", start, "siga", "claude", "chat-a")
        chats = rounds.chats(self.store, start)
        self.assertEqual([(c["conversa"], c["estado"]) for c in chats],
                         [("chat-a", "trabalhando"), ("chat-b", "terminou"), ("chat-c", "terminou")])
        self.assertEqual((rounds._moment(chats[0]["ts"]), chats[0]["turno_desde"]), (start, start.isoformat(timespec="seconds")))

    def test_codex_chat_resumes_from_history_without_writing_to_closed_task(self):
        home = self.base / "codex"
        conversation = "12345678-1234-1234-1234-123456789abc"
        path = home / "sessions" / f"rollout-2026-12-10T18-40-00-{conversation}.jsonl"
        path.parent.mkdir(parents=True)
        environment = patch.dict(os.environ, CODEX_HOME=str(home))
        environment.start()
        self.addCleanup(environment.stop)
        later = WHEN + datetime.timedelta(days=8)
        rounds.record(self.store, "casa", self.task, "codex", conversation, "", ANSWER, WHEN)
        closed = next(c["id"] for c in self.store.columns() if c["papel"] == "concluido")
        self.tasks.edit(self.task, dict(coluna=closed))
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(rounds.chats(self.store, later), [])
        self.assertEqual(rounds._moment(rounds.chats(self.store, later, hours=0)[0]["ts"]), WHEN)
        records = [
            dict(type="event_msg", timestamp=later.isoformat(), payload=dict(type="user_message")),
            dict(type="event_msg", timestamp=(later + datetime.timedelta(minutes=1)).isoformat(),
                 payload=dict(type="token_count")),
        ]
        path.write_text("\n".join(map(json.dumps, records)) + "\n{", encoding="utf-8")
        chat, = rounds.chats(self.store, later + datetime.timedelta(minutes=1))
        self.assertEqual((chat["tarefa"], chat["estado"], rounds._moment(chat["ts"])), (self.task, "terminou", later))
        self.assertEqual(chat["resultado"], "")
        self.assertEqual({p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}, before)

    def test_local_chats_keep_local_activity_when_same_chat_has_a_newer_remote_round(self):
        later = WHEN + datetime.timedelta(minutes=5)
        demand = self.tasks.add("demanda", "Chamado de teste", demanda="111222", nivel="epico")["id"]
        child = self.tasks.add("tarefa", "Validação do chamado", pai=demand, nivel="historia")["id"]
        rounds.record(self.store, "casa", child, "claude", "compartilhada", "", ANSWER, WHEN)
        rounds.record(self.store, "trabalho", child, "claude", "compartilhada", "", ANSWER, later)
        rounds.record(self.store, "trabalho", child, "codex", "remota", "", ANSWER, later)
        chat, = rounds.chats(self.store, later, hours=0, machine="casa")
        self.assertEqual((chat["conversa"], chat["maquina"], chat["demanda"]), ("compartilhada", "casa", "111222"))
        self.assertEqual(rounds._moment(chat["ts"]), WHEN)
        self.assertEqual(len(rounds.chats(self.store, later, hours=0)), 2)

    def test_local_chats_show_the_machine_only_when_the_number_repeats_among_them(self):
        home = agents.create(self.store, "claude", "casa", "chat-casa", self.task, WHEN)
        work = {**home, "_arquivo": "trabalho-1.json", "maquina": "trabalho",
                "chats": [dict(provedor="claude", conversa="chat-trabalho")]}
        agents.save(self.store, work)
        rounds.record(self.store, "casa", self.task, "claude", "chat-casa", "", ANSWER, WHEN)
        rounds.record(self.store, "trabalho", self.task, "claude", "chat-trabalho", "", ANSWER, WHEN)

        def labels(**options):
            return {chat["conversa"]: (chat["agente_id"], chat["agente_rotulo"])
                    for chat in rounds.chats(self.store, WHEN, hours=0, **options)}
        self.assertEqual(labels(machine="trabalho"), {"chat-trabalho": (1, None)})
        self.assertEqual(labels(), {"chat-casa": (1, "$1@casa"), "chat-trabalho": (1, "$1@trabalho")})
        rounds.record(self.store, "trabalho", self.task, "claude", "chat-casa", "", ANSWER, WHEN)
        self.assertEqual(labels(machine="trabalho"),
                         {"chat-casa": (1, "$1@casa"), "chat-trabalho": (1, "$1@trabalho")})

    def test_chat_opened_for_a_ticket_is_labeled_with_the_code_and_keeps_its_number(self):
        ticket = self.tasks.add("demanda", "Chamado de teste", demanda="111222")["id"]
        for conversation, front in (("chamado", ticket), ("equipe", self.task)):  # quem já tinha frente segue com o número
            agents.create(self.store, "claude", "casa", conversation, front, WHEN)
            rounds.record(self.store, "casa", ticket, "claude", conversation, "", ANSWER, WHEN)
        self.assertEqual({chat["conversa"]: (chat["agente_id"], chat["agente_rotulo"]) for chat in rounds.chats(self.store, WHEN, hours=0)},
                         {"chamado": (1, "111222"), "equipe": (2, None)})

    def test_recent_chat_stays_listed_after_several_rounds_of_another_one(self):
        rounds.record(self.store, "casa", self.task, "claude", "chat-b", "", ANSWER, WHEN)
        for minute in range(1, 4):
            rounds.record(self.store, "casa", self.task, "claude", "chat-a", "", ANSWER, WHEN + datetime.timedelta(minutes=minute))
        chats = rounds.chats(self.store, WHEN + datetime.timedelta(minutes=9))
        self.assertEqual([chat["conversa"] for chat in chats], ["chat-a", "chat-b"])

    def test_message_with_unicode_line_separator_is_read_whole(self):
        chat = self.base / "separador.jsonl"
        chat.write_text(json.dumps(json.loads(claude_line("assistant", "Pronto.\u2028Fim.")), ensure_ascii=False) + "\n", encoding="utf-8")
        self.assertEqual(rounds.last_assistant(chat), "Pronto.\u2028Fim.")

    def test_chats_ignore_old_rounds_and_stale_turns(self):
        rounds.record(self.store, "casa", self.task, "claude", "velha", "", ANSWER, WHEN)
        self.assertEqual(rounds.chats(self.store, WHEN + datetime.timedelta(hours=20)), [])
        capture.prompt(self.cfg, "s9", WHEN, "oi", "claude", "esquecida")
        self.assertEqual([c["estado"] for c in rounds.chats(self.store, WHEN + datetime.timedelta(hours=2), hours=1)], [])

    def test_retomar_command_returns_rounds_and_local_messages(self):
        transcript = self.base / "codex.jsonl"
        transcript.write_text("\n".join([codex_line("user", "faça a fase 1"), codex_line("assistant", ANSWER)]), encoding="utf-8")
        rounds.record(self.store, "casa", self.task, "codex", "conversa-codex", str(transcript), ANSWER, WHEN)
        rounds.record(self.store, "trabalho", self.task, "claude", "remota", "/outra/maquina.jsonl", "Analisei.", WHEN)
        config = self.base / "config.json"
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.root), machine="casa"))), encoding="utf-8")
        with patch("tasks_runtime.sync_worker.schedule"), patch("sys.stdout") as out:
            yabook_tasks.main(["--config", str(config), "retomar", "@1"])
        result = json.loads("".join(call.args[0] for call in out.write.call_args_list))
        self.assertEqual(result["tarefa"]["id"], self.task)
        self.assertEqual(len(result["rodadas"]), 2)
        local = next(chat for chat in result["conversas"] if chat["agente"] == "codex")
        self.assertTrue(local["disponivel"])
        self.assertEqual(local["mensagens"][0], dict(papel="user", texto="faça a fase 1"))
        remote = next(chat for chat in result["conversas"] if chat["agente"] == "claude")
        self.assertFalse(remote["disponivel"])

    def test_board_activity_groups_chats_and_rounds_by_task(self):
        other = self.tasks.add("tarefa", "Outra frente", coluna="andamento")["id"]
        rounds.record(self.store, "casa", self.task, "claude", "chat-a", "", "Primeira.", WHEN)
        rounds.record(self.store, "casa", self.task, "claude", "chat-a", "", ANSWER, WHEN + datetime.timedelta(minutes=2))
        rounds.record(self.store, "casa", self.task, "codex", "chat-b", "", "Codex revisou.", WHEN + datetime.timedelta(minutes=3))
        rounds.record(self.store, "casa", other, "claude", "chat-c", "", "Outra.", WHEN)
        before = rounds.signature(self.store)
        capture.prompt(self.cfg, "s1", WHEN + datetime.timedelta(minutes=5), "siga", "claude", "chat-a")
        self.assertNotEqual(rounds.signature(self.store), before)
        grouped = rounds.by_task(self.store, WHEN + datetime.timedelta(minutes=6))
        self.assertEqual([(c["conversa"], c["estado"]) for c in grouped[self.task]],
                         [("chat-a", "trabalhando"), ("chat-b", "terminou")])
        self.assertEqual([c["conversa"] for c in grouped[other]], ["chat-c"])
        history = rounds.task_conversations(self.store, self.task, per_conversation=1)
        self.assertEqual([c["conversa"] for c in history], ["chat-b", "chat-a"])
        self.assertEqual(history[1]["rodadas"], [dict(ts=(WHEN + datetime.timedelta(minutes=2)).isoformat(timespec="seconds"),
                                                      resultado="Implementei o registro de rodadas.",
                                                      proxima_etapa="rodar a suíte completa.", modelo=None, tokens=None)])

    def test_resume_text_carries_card_rounds_and_local_messages(self):
        transcript = self.base / "claude.jsonl"
        transcript.write_text("\n".join([claude_line("user", "faça a fase 1"), claude_line("assistant", ANSWER)]), encoding="utf-8")
        self.tasks.edit(self.task, dict(proximo_passo="Abrir o PR"))
        rounds.record(self.store, "casa", self.task, "claude", "chat", str(transcript), ANSWER, WHEN)
        text = rounds.resume_text(self.store, self.store.get(self.task)["data"])
        self.assertTrue(text.startswith("# Retomar @1 Retomar entre agentes\n"))
        self.assertIn("- Próximo passo: Abrir o PR", text)
        self.assertIn("Claude (casa): Implementei o registro de rodadas. Próxima etapa: rodar a suíte completa.", text)
        self.assertIn("**Pessoa:** faça a fase 1", text)


class HookRoundsTest(unittest.TestCase):
    def setUp(self):
        offline = patch("tasks_runtime.merge_check.can_conclude", return_value=True)
        offline.start(); self.addCleanup(offline.stop)
        # Sem processo em segundo plano (sync, espelho e conferência de merges) usando local/ durante a limpeza da pasta.
        for name in ("tasks_runtime.sync_worker.schedule", "tasks_runtime.capture.launch", "yabook_hook.spawn_background"):
            background = patch(name)
            background.start(); self.addCleanup(background.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        env = patch.dict(os.environ, dict(GIT_ENV, YABOOK_CONFIG=str(self.base / "config.json"),
                                          YABOOK_STATE=str(self.base / "sessions"), YABOOK_QUEUE=str(self.base / "queue")))
        env.start(); self.addCleanup(env.stop)
        self.root = self.base / "dados"
        scaffold(self.root)
        subprocess.run(["git", "-C", str(self.root), "init", "-q", "-b", "main"], check=True)
        hook.write_json(hook.config_path(), dict(tasks=dict(root=str(self.root), machine="casa")))
        tasks = Tasks(TaskStore(self.root), dict(machine="casa"))
        self.task = tasks.add("tarefa", "Implementar", coluna="pronto")["id"]
        tasks.start(self.task, self.root / "local" / "ativa.json")

    def test_shell_variable_start_binds_epic_and_task_and_returns_after_conclusion(self):
        store = TaskStore(self.root)
        tasks = Tasks(store, dict(machine="casa"))
        epic = tasks.add("tarefa", "Épico", coluna="pronto", nivel="epico")["id"]
        tasks.edit(self.task, {"pai": epic})
        event = dict(session_id="claude-epic", cwd=self.tmp.name, hook_event_name="PostToolUse",
                     tool_name="Bash", tool_input={"command": 'python3 yabook_tasks.py start "$ID"'})
        session = hook.state_path(event).stem
        marker = self.root / "local" / "ativa.json"

        def start(identifier):
            response = tasks.start(identifier, marker)
            return hook.run(dict(event, tool_response={"stdout": json.dumps(response)}))

        start(epic)
        self.assertEqual(capture._read(capture._session_file(store, session), {})["epico"], epic)
        start(self.task)
        self.assertEqual(capture.chosen(store, session), self.task)
        closed = tasks.first_column("concluido")
        tasks.edit(self.task, {"coluna": closed})
        result = hook.run(dict(event, tool_input={"command": "python3 yabook_tasks.py edit @1 --coluna concluido"}))
        self.assertEqual(result, {})  # a volta ao épico é registrada sem texto ao agente (#841)
        self.assertIsNone(capture.chosen(store, session))
        self.assertEqual(capture._read(capture._session_file(store, session), {})["epico"], epic)
        self.assertEqual(store.get(self.task)["data"]["coluna"], closed)

    def test_unconfirmed_variable_start_warns(self):
        event = dict(session_id="missing-start", cwd=self.tmp.name, hook_event_name="PostToolUse",
                     tool_name="Bash", tool_input={"command": 'python3 yabook_tasks.py start "$ID"'},
                     tool_response={"stdout": "saída truncada"})
        result = hook.run(event)
        self.assertIn("não foi possível confirmar o vínculo", result["hookSpecificOutput"]["additionalContext"])

    def test_stop_records_round_and_other_agent_prompt_sees_it(self):
        event = dict(session_id="codex-1", cwd=self.tmp.name, hook_event_name="Stop", last_assistant_message=ANSWER)
        capture.set_active(TaskStore(self.root), hook.state_path(event).stem, self.task)
        with patch.object(hook, "host", return_value="codex"):
            hook.run(event)
        self.assertEqual(rounds.latest(TaskStore(self.root), self.task)["agente"], "codex")
        with patch.object(hook, "host", return_value="claude"):
            result = hook.run(dict(session_id="claude-1", cwd=self.tmp.name, hook_event_name="UserPromptSubmit", prompt="continue"))
        self.assertIn("teve rodada em outra conversa (codex", result["hookSpecificOutput"]["additionalContext"])


if __name__ == "__main__":
    unittest.main()
