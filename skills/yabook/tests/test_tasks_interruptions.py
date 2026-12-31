"""Quem foi interrompido na tela Agentes: gravações inventadas no formato que o Claude e o Codex gravam."""
import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import agents, agents_screen, decisions, fronts, interruptions, rounds
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

CHAT = "11111111-2222-4333-8444-%012d"
NOW = datetime.datetime.now().astimezone().replace(microsecond=0)
RENEWS = int(NOW.timestamp()) + 3600
STOP = "[Request interrupted by user]"


def ago(minutes):
    return (NOW - datetime.timedelta(minutes=minutes)).isoformat()


def said(text, minutes, **extra):
    return dict(type="user", timestamp=ago(minutes), message=dict(role="user", content=[dict(type="text", text=text)]), **extra)


def asked(minutes, text="Conferir a vitrine"):
    return said(text, minutes, origin=dict(kind="human"))


def answer(minutes, stop="end_turn", text="Pronto.", **extra):
    return dict(type="assistant", timestamp=ago(minutes), message=dict(role="assistant", stop_reason=stop, content=[dict(type="text", text=text)]), **extra)


def tool(minutes, name="Bash", ident="t1"):
    return dict(type="assistant", timestamp=ago(minutes),
                message=dict(role="assistant", stop_reason="tool_use", content=[dict(type="tool_use", id=ident, name=name, input={})]))


def began(minutes, ident="t1"):
    return dict(type="call-started", timestamp=ago(minutes), toolUseId=ident, name="Bash", input={})


def result(minutes, ident="t1"):
    return dict(type="user", timestamp=ago(minutes), message=dict(role="user", content=[dict(type="tool_result", tool_use_id=ident, content="ok")]))


def refused(minutes, error="rate_limit", quota=True):
    limits = dict(status="rejected", resetsAt=RENEWS, rateLimitType="five_hour")
    return answer(minutes, "stop_sequence", "Recusado.", isApiErrorMessage=True, error=error, quotaLimits=limits if quota else None)


def event(kind, minutes, **extra):
    return dict(type="event_msg", timestamp=ago(minutes), payload=dict(type=kind, **extra))


def item(kind, minutes, **extra):
    return dict(type="response_item", timestamp=ago(minutes), payload=dict(type=kind, **extra))


class InterruptionsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for change in (patch.object(Path, "home", return_value=self.home),
                       patch.dict(os.environ, dict(CLAUDE_CONFIG_DIR=str(self.home / ".claude"), CODEX_HOME=str(self.home / ".codex"))),
                       patch.object(decisions, "_app_folders", return_value=[self.home / "app"])):
            change.start()
            self.addCleanup(change.stop)
        for name in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID"):
            os.environ.pop(name, None)
        scaffold(self.home / "dados")
        self.store, self.cfg = TaskStore(self.home / "dados"), dict(machine="casa")
        self.projects, self.sessions = self.home / ".claude/projects/p", self.home / ".codex/sessions/2026"
        self.projects.mkdir(parents=True)
        self.sessions.mkdir(parents=True)
        for known in (decisions._found, agents_screen._lists, agents_screen._messages, interruptions._endings):
            known.clear()

    def write(self, path, rows, minutes=0):
        """`minutes`: há quanto tempo o arquivo não muda. Recém-gravado, o chat conta como em turno e nenhuma marca é conferida."""
        path.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows), encoding="utf-8")
        if minutes:
            old = (NOW - datetime.timedelta(minutes=minutes)).timestamp()
            os.utime(path, (old, old))
        agents_screen._lists.clear()

    def agent(self, number, chats, provider="claude"):
        agents.save(self.store, dict(numero=number, maquina="casa", estado="ativo", frente=None, tarefas=[], atualizado=ago(1),
                                     chats=[dict(provedor=provider, conversa=CHAT % chat, ultimo=ago(1)) for chat in chats]))

    def record(self, chat, **extra):
        path = self.home / ("app/claude-code-sessions/a/b/local_%d.json" % chat)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(cliSessionId=CHAT % chat, title="Chat", originCwd=str(self.home / "YABook"), **extra)), encoding="utf-8")
        agents_screen._lists.clear()

    def loose(self):
        person, = agents_screen.cards(self.store, self.cfg, NOW)["outros"]
        return person["interrompido"]

    def claude(self, *rows):
        self.write(self.projects / (CHAT % 1 + ".jsonl"), rows, 30)
        self.agent(1, [1])
        return self.loose()

    def codex(self, *rows):
        self.write(self.sessions / ("rollout-%s.jsonl" % (CHAT % 1)), rows, 30)
        self.agent(1, [1], "codex")
        return self.loose()

    def mark(self, minutes, reason, back=None):
        return dict(em=ago(minutes), motivo=reason, volta=back)

    # Claude: cada motivo
    def test_the_stop_button(self):
        for text in (STOP, "[Request interrupted by user for tool use]"):
            self.assertEqual(self.claude(asked(9), tool(8), result(7), said(text, 7)), self.mark(7, "pessoa"))

    def test_the_usage_limit_brings_the_hour_it_renews_when_the_recording_has_it(self):
        back = datetime.datetime.fromtimestamp(RENEWS).astimezone().isoformat(timespec="seconds")
        self.assertEqual(self.claude(asked(9), refused(8)), self.mark(8, "limite", back))
        self.assertEqual(self.claude(asked(9), refused(8, quota=False)), self.mark(8, "limite"))

    def test_a_service_error_shows_at_once_and_the_chat_is_not_working(self):
        self.assertEqual(self.claude(asked(2), refused(1, "server_error", False)), self.mark(1, "erro"))
        found = agents_screen._Board(self.store, self.cfg, NOW)
        self.assertEqual(found.running, {})

    def test_a_turn_that_never_ended_and_went_silent(self):
        old = (NOW - datetime.timedelta(minutes=90)).timestamp()
        for rows, minutes in (((asked(95), tool(92), began(92), result(90)), 90), ((asked(90),), 90), ((asked(95), tool(90), began(90)), 90),
                              ((asked(95), answer(90, "tool_use"), said("Resumo", 80, isCompactSummary=True)), 90)):
            path = self.projects / (CHAT % 1 + ".jsonl")
            self.write(path, rows)
            os.utime(path, (old, old))
            self.agent(1, [1])
            self.assertEqual(self.loose(), self.mark(minutes, "fechou"))

    # Claude: nunca marcar
    def test_what_is_never_marked(self):
        notice = said("<task-notification>x</task-notification>", 60, origin=dict(kind="task-notification"))
        cases = dict(
            terminou=(asked(95), answer(90)),
            terminou_depois_de_parado=(asked(99), said(STOP, 98), asked(95), answer(90)),
            pergunta=(asked(95), tool(90, "AskUserQuestion")),
            plano=(asked(95), tool(90, "ExitPlanMode")),
            permissao=(asked(95), tool(90)),
            permissao_ao_lado_de_outra=(asked(95), tool(91), tool(90, ident="t2"), began(90), result(89)),
            ferramenta_demorada=(asked(45), tool(40), began(40)),
            pensando=(asked(12),),
            aviso_sem_resposta=(asked(95), answer(90), notice),
            comando_do_programa=(asked(95), answer(90), said("<command-name>/model</command-name>", 60)),
            sem_pessoa=(dict(asked(95), entrypoint="sdk-cli"), dict(tool(90), entrypoint="sdk-cli"), began(90), dict(result(89), entrypoint="sdk-cli")),
            outro_fim=(asked(95), answer(90, "max_tokens")),
            so_resultados=(result(90),),
        )
        for name, rows in cases.items():
            with self.subTest(name):
                self.assertIsNone(self.claude(*rows))

    def test_the_mark_leaves_when_the_chat_works_again(self):
        self.assertIsNotNone(self.claude(asked(9), said(STOP, 8)))
        self.assertIsNone(self.claude(asked(9), said(STOP, 8), asked(2), tool(1), began(1)))
        self.assertIsNone(self.claude(asked(9), refused(8), asked(2), answer(1)))

    def test_a_helper_still_working_holds_the_mark(self):
        folder = self.projects / (CHAT % 1) / "subagents"
        folder.mkdir(parents=True)
        (folder / "agent-a.meta.json").write_text(json.dumps(dict(agentType="pesquisador", description="Achar o preço")), encoding="utf-8")
        (folder / "agent-a.jsonl").write_text("{}\n", encoding="utf-8")
        self.assertIsNone(self.claude(asked(95), tool(90, "Agent"), began(90)))
        self.assertIsNone(self.claude(asked(9), said(STOP, 8)))

    def test_an_archived_chat_and_a_chat_of_another_computer(self):
        self.record(1)
        self.assertIsNotNone(self.claude(asked(9), said(STOP, 8)))
        self.record(1, isArchived=True)
        self.assertIsNone(self.loose())
        self.agent(1, [77])  # sem gravação aqui
        self.assertIsNone(self.loose())

    def test_only_the_chat_used_last_counts(self):
        self.write(self.projects / (CHAT % 2 + ".jsonl"), [asked(9), said(STOP, 8)])
        self.write(self.projects / (CHAT % 3 + ".jsonl"), [asked(6), answer(5)])
        self.agent(1, [2, 3])
        self.assertIsNone(self.loose())
        self.write(self.projects / (CHAT % 2 + ".jsonl"), [asked(4), said(STOP, 3)])
        self.assertEqual(self.loose(), self.mark(3, "pessoa"))

    def test_a_newer_archived_chat_counts_even_without_its_recording(self):
        old, new = self.projects / (CHAT % 2 + ".jsonl"), self.projects / (CHAT % 3 + ".jsonl")
        self.write(old, [asked(95), said(STOP, 90)], 90)
        self.record(3, isArchived=True)
        self.agent(1, [2, 3])
        for rows in ([asked(41), answer(40)], [asked(41), said(STOP, 40)]):
            self.write(new, rows, 40)
            self.assertIsNone(self.loose())
        self.write(new, [asked(99), answer(98)], 98)  # o arquivado é o antigo: a marca é do chat de agora
        self.assertEqual(self.loose(), self.mark(90, "pessoa"))
        new.unlink()
        agents_screen._lists.clear()
        self.assertIsNone(self.loose())  # vale a hora do cadastro, de 1 minuto atrás

    def test_a_field_of_an_unexpected_type_opens_the_screen_without_the_mark(self):
        limits = lambda **window: event("token_count", 90, rate_limits=dict(primary=dict(dict(used_percent=100, resets_at=RENEWS), **window), secondary=dict(used_percent=100, resets_at=RENEWS)))
        over = event("task_complete", 90, error=dict(codex_error_info="usage_limit_exceeded"))
        for rows in ([asked(95), result(90, ["t1"])], [asked(95), tool(92, ident=["t1"]), began(92), result(90)], [asked(95), tool(92), began(92, ["t1"]), result(90)],
                     [dict(asked(95), timestamp=7), dict(said(STOP, 90), timestamp=7)], [asked(95), dict(answer(90), message=dict(role="assistant", content=[dict(type="text", text=7)], stop_reason=["x"]))]):
            with self.subTest(rows=rows):
                self.assertIsNone(self.claude(*rows))
        for path in self.projects.glob("*"):
            path.unlink()
        for rows in ([event("task_started", 95), limits(used_percent="100"), over], [event("task_started", 95), limits(resets_at="cedo"), over],
                     [event("task_started", 95), item("function_call_output", 90, call_id=["c1"])], [event("task_started", 95), dict(event("turn_aborted", 90, reason="interrupted"), timestamp=[1])]):
            with self.subTest(rows=rows):
                self.assertIsNone(self.codex(*rows))

    def test_the_reason_is_a_code_of_the_program_and_a_restricted_term_does_not_erase_it(self):
        self.store.terms = ["pessoa", "limite", "erro", "fechou"]
        self.assertEqual(self.claude(asked(95), said(STOP, 90)), self.mark(90, "pessoa"))
        self.assertEqual(self.claude(asked(95), refused(90, "outro", False)), self.mark(90, "erro"))

    # Codex
    def test_codex_reasons(self):
        begin, windows = event("task_started", 95), dict(primary=dict(used_percent=14, resets_at=RENEWS - 60), secondary=dict(used_percent=100, resets_at=RENEWS))
        usage = (event("token_count", 90, rate_limits=windows), event("token_count", 90, rate_limits=dict(primary=None, secondary=None)))
        back = datetime.datetime.fromtimestamp(RENEWS).astimezone().isoformat(timespec="seconds")
        self.assertEqual(self.codex(begin, event("turn_aborted", 90, reason="interrupted")), self.mark(90, "pessoa"))
        self.assertEqual(self.codex(begin, event("turn_aborted", 90, reason="outro")), self.mark(90, None))
        self.assertEqual(self.codex(begin, *usage, event("task_complete", 90, error=dict(codex_error_info="usage_limit_exceeded"))), self.mark(90, "limite", back))
        self.assertEqual(self.codex(begin, *usage, event("task_complete", 90, last_agent_message=None)), self.mark(90, "limite", back))
        self.assertEqual(self.codex(begin, event("task_complete", 90, error=dict(codex_error_info="other"))), self.mark(90, "erro"))
        self.assertEqual(self.codex(begin, item("custom_tool_call", 91, call_id="c1"), item("custom_tool_call_output", 90, call_id="c1")), self.mark(90, "fechou"))

    def test_codex_is_not_marked_when_it_ended_waits_or_works(self):
        begin = event("task_started", 95)
        for rows in ((begin, event("task_complete", 90, last_agent_message="Pronto.")), (begin, item("function_call", 90, call_id="c1")),
                     (begin, event("task_complete", 90, last_agent_message=None)), (event("task_started", 5), item("message", 4)),
                     (begin, event("turn_aborted", 90, reason="interrupted"), event("task_started", 3))):
            self.assertIsNone(self.codex(*rows))

    # Tela
    def test_the_coordinator_and_the_crew_have_the_field_and_the_counts_stay_the_same(self):
        self.write(self.projects / (CHAT % 1 + ".jsonl"), [asked(9), said(STOP, 8)])
        self.write(self.projects / (CHAT % 2 + ".jsonl"), [asked(9), refused(7)])
        self.agent(1, [1])
        self.agent(2, [2])
        card = Tasks(self.store, self.cfg).add("tarefa", "Trocar a vitrine")["id"]
        fronts.define(self.store, "+Loja", agent="$1")
        fronts.include(self.store, "+Loja", card)
        fronts.create_plan(self.store, "+Loja", "$2: vitrine")
        front, = agents_screen.cards(self.store, self.cfg, NOW)["coordenadores"]
        self.assertEqual((front["agente"]["interrompido"]["motivo"], [person["interrompido"]["motivo"] for person in front["desenvolvedores"]]),
                         ("pessoa", ["limite"]))
        waits = agents_screen.waiting_for_you(self.store, self.cfg, NOW)
        self.assertEqual((len(waits["esperas"]) + waits["com_coordenadores"]),
                         len(decisions.overview(self.store, self.cfg, NOW, wait=False, entregas=False)["decisoes"]))

    def test_an_unchanged_recording_is_not_opened_again(self):
        self.write(self.sessions / ("rollout-%s.jsonl" % (CHAT % 2)), [event("task_started", 95), event("turn_aborted", 90, reason="interrupted")])
        self.agent(2, [2], "codex")
        self.write(self.projects / (CHAT % 1 + ".jsonl"), [asked(95), said(STOP, 90)])
        old = (NOW - datetime.timedelta(minutes=90)).timestamp()
        os.utime(self.projects / (CHAT % 1 + ".jsonl"), (old, old))
        self.agent(1, [1])
        first = agents_screen.cards(self.store, self.cfg, NOW)
        with patch.object(rounds, "_lines", side_effect=AssertionError("abriu a gravação de novo")):
            self.assertEqual(agents_screen.cards(self.store, self.cfg, NOW), first)


if __name__ == "__main__":
    unittest.main()
