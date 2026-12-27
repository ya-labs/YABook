"""Chat parado esperando a pessoa (#995): o que a tela de Decisões mostra e quando o sistema avisa."""
import datetime
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "scripts"), str(Path(__file__).resolve().parent)]

from tasks_runtime import accounts, agents, decision_alert, decisions, fronts, rounds, waiting  # noqa: E402
import test_tasks_decisions as base  # noqa: E402

A, B = base.CHAT % 1, base.CHAT % 2
QUESTION = "Pronto.\n\n**Você decide:** nada.\n\n**Espera você:** aprovar a cor azul."
STOP = "[Request interrupted by user]"


def ago(minutes):
    return datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes)


class Scene(unittest.TestCase):
    setUp = base.DecisionsTest.setUp
    found = base.DecisionsTest.found
    app = base.DecisionsTest.app

    def line(self, kind, content, minutes, chat=A, entry="claude-desktop", **extra):
        path = self.home / ".claude/projects/p" / (chat + ".jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        message = dict(role=kind, content=content)
        if kind == "assistant" and content[0]["type"] == "text":
            message["stop_reason"] = "end_turn"
        item = dict(type=kind, timestamp=ago(minutes).isoformat().replace("+00:00", "Z"), message=message, entrypoint=entry, **extra)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(item, separators=(",", ":"), ensure_ascii=False) + "\n")

    def person(self, text, minutes, **extra):
        self.line("user", text, minutes, origin=dict(kind="human"), **extra)

    def answer(self, text, minutes, **extra):
        self.line("assistant", [dict(type="text", text=text)], minutes, **extra)

    def use(self, name, minutes, ident="u1", **extra):
        self.line("assistant", [dict(type="tool_use", name=name, id=ident, input={})], minutes, **extra)

    def result(self, minutes, ident="u1", **extra):
        self.line("user", [dict(type="tool_result", tool_use_id=ident, content="x")], minutes, **extra)

    def halt(self, minutes, chat=A, tool="Bash"):
        waiting.halted(self.store, "claude", chat, tool, when=ago(minutes))

    def waits(self):
        return [item.get("espera") or "pergunta" for item in self.found() if item["origem"] == "chat"]

    def watcher(self):
        watch, warned = decision_alert.Watch(self.store, self.cfg, "http://127.0.0.1/"), []
        patcher = patch.object(accounts, "notify", lambda *args: warned.append(args))
        patcher.start()
        self.addCleanup(patcher.stop)

        def run(times=3):
            for _ in range(times):
                watch.tick()
            return len(warned)

        run(1)  # a primeira volta só registra o que já existia
        return run


class ReadingTest(Scene):
    def test_the_question_comes_from_the_conversation_and_warns_after_ten_minutes(self):
        run = self.watcher()
        self.app(1)
        self.person("faça", 6)
        self.answer(QUESTION, 5)
        self.assertEqual((self.waits(), run()), (["pergunta"], 0))
        self.person("outra coisa", 13)  # outro chat, parado há mais de 10 minutos
        self.app(2)
        self.person("faça", 14, chat=B)
        self.answer(QUESTION, 11, chat=B)
        self.assertEqual(run(), 1)

    def test_an_answered_question_does_not_come_back(self):
        self.app(1)
        self.person("faça", 30)
        self.answer(QUESTION, 20)
        self.person("pode ser azul", 19)
        self.answer("Feito.\n\n**Espera você:** nada.", 18)
        self.assertEqual(self.waits(), [])

    def test_a_new_request_restarts_the_time_and_stays_open(self):
        self.app(1)
        self.person("faça", 30)
        self.use("Bash", 21)
        self.halt(20)
        self.result(19)
        self.use("Bash", 16, "u2")
        self.halt(15)
        self.assertEqual(self.waits(), ["permissao"])

    def test_only_the_asked_tool_or_the_person_closes_a_permission(self):
        self.app(1)
        self.person("faça", 30)
        self.use("Bash", 21)
        self.use("Read", 21, "r1")
        self.halt(20)
        self.result(19, "r1")  # outra ferramenta terminou com o botão aberto
        self.assertEqual(self.waits(), ["permissao"])
        self.result(18)
        self.assertEqual(self.waits(), [])
        self.halt(17, tool="ferramenta que a conversa não mostra")
        self.assertEqual(self.waits(), ["permissao"])
        self.answer("Segui sem ela.", 16)
        self.assertEqual(self.waits(), [])
        self.use("Write", 15, "w1")
        self.halt(14, tool="Write")
        self.person("deixa para lá", 13)
        self.assertEqual(self.waits(), [])

    def test_a_use_answered_before_the_request_does_not_close_it(self):
        self.app(1)
        self.person("faça", 30)
        self.use("Bash", 22)
        self.result(21)
        self.halt(20)  # o `tool_use` deste pedido ainda não está no histórico
        self.assertEqual(self.waits(), ["permissao"])

    def test_a_permission_follows_the_same_filters_as_the_chats(self):
        cases = dict(arquivado=dict(isArchived=True), fork=dict(forkedFromSessionId="x"),
                     trocado=dict(cliSessionId=B, priorCliSessionIds=[A]), apagado=None, sem_pessoa=None)
        run = self.watcher()
        for name, record in cases.items():
            with self.subTest(name):
                for path in (self.home / "app").rglob("*.json"):
                    path.unlink()
                (self.home / ".claude/projects/p" / (A + ".jsonl")).unlink(missing_ok=True)
                decisions._kinds.clear()
                if record is not None:
                    self.app(1, **record)
                self.person("faça", 30, entry="sdk-cli" if name == "sem_pessoa" else "claude-desktop")
                self.halt(15)
                self.assertEqual((self.waits(), run()), ([], 0))

    def test_each_interruption_of_the_same_chat_warns(self):
        run = self.watcher()
        self.app(1)
        self.person("faça", 40)
        self.person(STOP, 30)
        self.assertEqual(run(), 1)
        self.person("siga", 25)
        self.answer("Feito.", 24)
        self.assertEqual((self.waits(), run()), ([], 1))
        self.person("mais", 20)
        self.person(STOP, 15)
        self.assertEqual(run(), 2)

    def test_an_unchanged_conversation_is_not_read_again(self):
        self.app(1)
        self.person("faça", 30)
        self.use("Bash", 21)
        self.halt(20)
        self.found()
        with patch.object(rounds, "_lines", wraps=rounds._lines) as reading:
            self.assertEqual(self.waits(), ["permissao"])
        self.assertEqual(reading.call_count, 0)

    def test_an_unexpected_file_is_ignored_and_leaves_by_its_date(self):
        folder = self.store.root / "local/esperas"
        folder.mkdir(parents=True)
        bad = ["", "\x00\x01", "[]", '{"conversa": "a"', json.dumps(dict(conversa=A)), json.dumps(dict(conversa=A, ferramenta="x", desde="x")),
               json.dumps(dict(conversa=A, parada="x")), json.dumps(dict(conversa=A, ferramenta="x", desde="2026-01-01T10:00:00"))]
        for number, content in enumerate(bad):
            (folder / ("%d.json" % number)).write_text(content, encoding="utf-8")
        self.assertEqual(self.waits(), [])
        self.assertEqual(len(list(folder.glob("*.json"))), len(bad))
        old = ago(60 * 24 * (decisions.DAYS + 1)).timestamp()
        for path in folder.glob("*.json"):
            os.utime(path, (old, old))
        self.assertEqual(self.waits(), [])
        self.assertEqual(list(folder.glob("*.json")), [])


class CoordinatorTest(Scene):
    def warned(self, record):
        task = self.tasks.add("tarefa", "Loja")["id"]
        owner = agents.create(self.store, "claude", "casa", A, task)
        fronts.define(self.store, "+Loja", agent=agents.reference(owner))
        agents.create(self.store, "claude", "casa", B, task)  # desenvolvedor do card da frente
        fronts.include(self.store, "+Loja", task)
        run = self.watcher()
        record()
        return run(), [item for item in self.found() if item["origem"] == "chat"]

    def asked(self, number, chat):
        self.app(number)
        self.person("faça", 30, chat=chat)
        self.answer(QUESTION, 20, chat=chat)

    def test_a_question_from_a_chat_with_a_coordinator_shows_the_name_and_does_not_warn(self):
        warned, items = self.warned(lambda: self.asked(2, B))
        self.assertEqual(warned, 0)
        self.assertIn("Loja", items[0]["coordenador"])

    def test_a_question_from_a_chat_without_coordinator_warns(self):
        warned, _ = self.warned(lambda: self.asked(3, base.CHAT % 3))
        self.assertEqual(warned, 1)

    def test_permission_and_interruption_warn_even_with_a_coordinator(self):
        def record():
            self.app(2)
            self.person("faça", 30, chat=B)
            self.halt(15, chat=B)
        self.assertEqual(self.warned(record)[0], 1)
        self.person(STOP, 12, chat=B)
        self.assertEqual(self.waits(), ["interrompido"])


class FieldsTest(unittest.TestCase):
    def test_both_fields_filled_show_both(self):
        left = decisions.decision("**Você decide:** a cor.\n\n**Espera você:** o ok do merge.")
        self.assertIn("a cor", left["texto"].lower())
        self.assertIn("ok do merge", left["texto"])


if __name__ == "__main__":
    unittest.main()
