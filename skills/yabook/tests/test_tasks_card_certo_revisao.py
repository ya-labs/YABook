"""Revisão do card certo e das horas com a base ocupada (#978, #979)."""
import datetime
import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "scripts"), str(Path(__file__).resolve().parent)]

import yabook_hook as hook  # noqa: E402
from tasks_runtime import capture, issueflow, rounds  # noqa: E402
import test_tasks_issueflow as base  # noqa: E402

ANSWER = "Feito.\n\n**Resultado:** ok, entrega.\n\n**Próxima etapa:** publicar."


class ReviewTest(unittest.TestCase):
    setUp = base.IssueFlowTest.setUp
    tearDown = base.IssueFlowTest.tearDown

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def stem(self, session):
        return hook.state_path(dict(session_id=session)).stem

    def event(self, name, session="A", **extra):
        return dict(extra, session_id=session, cwd=str(self.repo), hook_event_name=name)

    def command(self, text, session="A", action=lambda: None):
        payload = dict(tool_name="Bash", tool_input=dict(command=text), tool_use_id=text)
        hook.run(self.event("PreToolUse", session, **payload))
        action()
        hook.run(self.event("PostToolUse", session, tool_response=dict(stdout=""), **payload))

    def cards(self):
        other = self.tasks.add("issue", "Outro", issue=["org/app#13"], coluna="pronto")["id"]
        mine = self.tasks.add("tarefa", "Meu", coluna="andamento")["id"]
        return other, mine

    def hold(self):
        """A base presa por outro trabalho até `release()`."""
        holding, release = threading.Event(), threading.Event()

        def run():
            with self.store.lock():
                holding.set()
                release.wait(60)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        holding.wait(5)

        def done():
            release.set()
            thread.join(10)

        self.addCleanup(done)
        return done

    def prompt(self, session="A", text="implemente a tela nova"):
        capture.prompt(dict(tasks=self.cfg), self.stem(session), text=text, agent="claude", conversation=session)

    def windows(self):
        folder = self.root / "horas"
        return [json.loads(line) for path in folder.glob("*.jsonl") for line in path.read_text(encoding="utf-8").splitlines()] \
            if folder.is_dir() else []

    def test_978_1_the_card_only_changes_when_the_branch_changed(self):
        other, mine = self.cards()
        self.git("switch", "-q", "-c", "13-b")
        capture.set_active(self.store, self.stem("A"), mine, self.cfg)
        for text in ("git checkout .", "git checkout src/", "git checkout *.txt", "git switch nao-existe",
                     'bash -lc "git log --grep checkout"'):
            self.command(text)
            self.assertEqual(capture.chosen(self.store, self.stem("A")), mine, text)
        self.git("switch", "-q", "main")
        self.command("git switch 13-b", action=lambda: self.git("switch", "-q", "13-b"))
        self.assertEqual(capture.chosen(self.store, self.stem("A")), other)

    def test_978_1_only_the_chat_that_ran_the_command_changes(self):
        other, mine = self.cards()
        for session in "AB":
            capture.set_active(self.store, self.stem(session), mine, self.cfg)
        self.command("git switch -c 13-b", "B", lambda: self.git("switch", "-q", "-c", "13-b"))
        self.command("git checkout .", "A")
        self.assertEqual(capture.chosen(self.store, self.stem("A")), mine)
        self.assertEqual(capture.chosen(self.store, self.stem("B")), other)

    def test_978_2_a_repeated_stop_does_not_write_the_round_in_the_epic(self):
        epic = self.tasks.add("issue", "Épico", nivel="epico")["id"]
        card = self.tasks.add("tarefa", "Entrega", pai=epic, coluna="andamento")["id"]
        session = self.stem("A")
        capture.set_active(self.store, session, epic, self.cfg)
        capture.set_active(self.store, session, card, self.cfg)
        self.prompt(text="conclua")
        self.tasks.edit(card, dict(coluna="concluido"))
        hook.run(self.event("PostToolUse", tool_name="Bash", tool_input=dict(command="x"), tool_response={}))
        for _ in range(2):
            capture.record_round(dict(tasks=self.cfg), session, "claude", "A", "", ANSWER)
        self.assertEqual((len(rounds.history(self.store, card)), len(rounds.history(self.store, epic))), (1, 0))

    def test_978_3_a_mark_of_another_chat_is_refused(self):
        card = self.tasks.add("tarefa", "DaOutra", coluna="pronto")["id"]
        hook.write_json(self.root / "local" / "ativa.json", dict(id=card, desde="x", sessao="outra"))
        for text in ("grep start skills/yabook/scripts/yabook_tasks.py", '"$T" start x'):
            self.assertEqual(hook.tasks_bind(text, dict(tasks_marks=[0, 0]), self.stem("B")), "", text)
        self.assertIsNone(capture.chosen(self.store, self.stem("B")))

    def test_978_4_a_failure_finding_the_subagent_card_is_logged(self):
        self.git("switch", "-q", "-c", "13-b")
        logged = []
        with patch.object(issueflow, "find", side_effect=OSError("x")), \
                patch.object(hook, "record_stats", lambda name, *a, **k: logged.append((name, k.get("result")))):
            self.assertIsNone(hook.subagent_card(self.event("PostToolUse", tool_input=dict(file_path=str(self.repo / "a"))),
                                                 "", self.stem("A")))
        self.assertIn(("tasks.subagent_card", "erro"), logged)

    def hook_event(self, **event):
        import io
        out = io.StringIO()
        with patch.object(hook.sys, "stdout", out), patch.object(hook, "leave"), patch.object(hook, "spawn_background"):
            hook.main([], io.StringIO(json.dumps(dict(event, session_id="A", cwd=str(self.repo)))))

    def test_979_1_a_busy_store_on_the_prompt_keeps_the_hours_of_the_turn(self):
        card = self.tasks.add("tarefa", "Hora", coluna="andamento")["id"]
        capture.set_active(self.store, self.stem("A"), card, self.cfg)
        release = self.hold()
        with patch.object(hook, "TASKS_WAIT", 0.2):
            self.hook_event(hook_event_name="UserPromptSubmit", prompt="implemente a tela nova")
        release()
        self.assertEqual(self.windows(), [])
        (self.repo / "a.txt").write_text("a", encoding="utf-8")
        self.hook_event(hook_event_name="PostToolUse", tool_name="Edit", tool_input=dict(file_path=str(self.repo / "a.txt")),
                        tool_response={})
        self.assertEqual({row["tarefa"] for row in self.windows()}, {card})

    def test_two_rows_of_one_window_do_not_double_the_total(self):
        from tasks_runtime import metrics
        day = "2026-03-02"
        (self.root / "horas").mkdir(exist_ok=True)
        row = json.dumps(dict(tipo="janela", data=day, janela="09:00", minutos=capture.WINDOW_MINUTES, tarefa="issue-agenda"))
        (self.root / "horas" / "2026-03-casa.jsonl").write_text(row + "\n" + row + "\n", encoding="utf-8")
        self.assertEqual(metrics._tasks(self.root, "casa", day)["minutos"], capture.WINDOW_MINUTES)

    def test_979_1_the_round_of_a_busy_store_is_written_later(self):
        card = self.tasks.add("tarefa", "Hora", coluna="andamento")["id"]
        session = self.stem("A")
        capture.set_active(self.store, session, card, self.cfg)
        self.prompt()
        release = self.hold()
        with self.assertRaises(BlockingIOError):
            capture.record_round(dict(tasks=self.cfg), session, "claude", "A", "", ANSWER, wait=0.2)
        release()
        self.assertEqual(rounds.history(self.store, card), [])
        self.prompt(text="continue")
        self.assertEqual(len(rounds.history(self.store, card)), 1)

    def test_979_2_card_and_chat_change_together_or_not_at_all(self):
        from tasks_runtime import commands
        other, mine = self.cards()
        capture.set_active(self.store, self.stem("A"), mine, self.cfg)
        self.git("switch", "-q", "-c", "13-b")
        real, release = commands.Tasks.edit, threading.Event()
        self.addCleanup(release.set)

        def edit(tasks, *args, **kwargs):
            """Outro processo tenta pegar a base logo depois que o card mudou de coluna."""
            result = real(tasks, *args, **kwargs)
            holding = threading.Event()

            def hold():
                with self.store.lock():
                    holding.set()
                    release.wait(30)

            threading.Thread(target=hold, daemon=True).start()
            holding.wait(1)
            return result

        with patch.object(commands.Tasks, "edit", edit):
            try:
                issueflow.advance(self.store, self.cfg, "org/app#13", "inicio", branch="13-b", session=self.stem("A"),
                                  automatic=True, activate=True, wait=0.5)
            except BlockingIOError:
                pass
        release.set()
        moved = self.store.get(other)["data"]["coluna"] != "pronto"
        self.assertEqual(moved, capture.chosen(self.store, self.stem("A")) == other)

    def transcript(self):
        path = self.root.parent / "transcript.jsonl"
        path.write_text("", encoding="utf-8")

        def reply(identifier, size):
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(dict(type="assistant", message=dict(
                    id=identifier, model="m", usage=dict(input_tokens=size, output_tokens=size)))) + "\n")
        return str(path), reply

    def spent(self):
        return [json.loads(line)["saida"] for path in (self.root / "tokens").glob("*.jsonl")
                for line in path.read_text(encoding="utf-8").splitlines()]

    def results(self, card):
        return [item.get("resultado") for item in rounds.history(self.store, card)]

    def working(self, title="Hora"):
        card = self.tasks.add("tarefa", title, coluna="andamento")["id"]
        capture.set_active(self.store, self.stem("A"), card, self.cfg)
        return card

    def record(self, transcript="", message=ANSWER, wait=None):
        return capture.record_round(dict(tasks=self.cfg), self.stem("A"), "claude", "A", transcript, message, wait=wait)

    def late(self, *args):
        with self.assertRaises(BlockingIOError):
            self.record(*args, wait=0.2)

    def turn(self, transcript="", text="implemente a tela nova"):
        capture.prompt(dict(tasks=self.cfg), self.stem("A"), text=text, agent="claude", conversation="A", transcript=transcript)

    def test_979_the_deferred_round_keeps_its_card_and_its_tokens(self):
        first = self.working()
        path, reply = self.transcript()
        self.turn(path)
        reply("a", 100)
        release = self.hold()
        self.late(path)
        release()
        second = self.working("Dois")  # a conversa troca de card antes de a fila ser lida
        reply("b", 1000)
        self.turn(path, "segundo pedido aqui")
        self.assertEqual((len(self.results(first)), self.results(second), self.spent()), (1, [], [100]))

    def test_979_the_same_answer_in_two_cards_is_two_rounds(self):
        cards = []
        for title, moment in (("Um", "09"), ("Dois", "10")):
            cards.append(self.working(title))
            capture.prompt(dict(tasks=self.cfg), self.stem("A"), text="implemente a tela nova", agent="claude",
                           conversation="A", when=datetime.datetime.fromisoformat("2026-03-02T%s:00:00-03:00" % moment))
            self.record()
        self.record()  # o Stop repetido continua sem segunda rodada
        self.assertEqual([len(self.results(card)) for card in cards], [1, 1])

    def test_979_prompt_and_stop_on_a_busy_store_lose_nothing(self):
        card = self.working()
        path, reply = self.transcript()
        release = self.hold()
        capture.postpone(dict(tasks=self.cfg), self.stem("A"), datetime.datetime.now().astimezone(),
                         "implemente a tela nova", "claude", "A", path)
        reply("a", 100)
        self.late(path)
        release()
        self.turn(path, "segundo pedido aqui")
        self.assertEqual((len(self.results(card)), self.spent()), (1, [100]))
        self.assertTrue(self.windows())

    def test_979_reading_the_queue_again_or_after_a_cut_line_is_safe(self):
        card = self.working()
        path, reply = self.transcript()
        queue = capture._late_file(self.store, self.stem("A"))
        queue.parent.mkdir(parents=True, exist_ok=True)
        queue.write_bytes(b'{"rodada": {"cortada')  # queda no meio de uma linha
        for name, size in (("um", 100), ("dois", 200)):
            self.turn(path)
            reply(name, size)
            release = self.hold()
            self.late(path, "%s.\n\n**Próxima etapa:** seguir." % name)
            release()
            if name == "um":
                saved = queue.read_bytes()
            else:
                saved += queue.read_bytes()
            queue.unlink()
        for _ in range(2):  # caiu depois de gravar e antes de apagar a fila: a mesma fila é lida de novo
            queue.write_bytes(saved)
            capture.catch_up(dict(tasks=self.cfg), self.stem("A"), 1)
        self.assertEqual((self.results(card), sorted(self.spent())), (["um.", "dois."], [100, 200]))

    def test_979_the_whole_stop_does_not_wait_past_the_hook_limit(self):
        import time
        from tasks_runtime import accounts
        self.working()
        path, reply = self.transcript()
        self.turn(path)
        reply("a", 100)
        release = self.hold()
        started = time.monotonic()
        with patch.object(hook, "host", return_value="claude"), patch.object(accounts, "current_identity", return_value="x"):
            self.hook_event(hook_event_name="Stop", last_assistant_message=ANSWER, transcript_path=path)
        elapsed = time.monotonic() - started
        release()
        self.assertLess(elapsed, 10)


if __name__ == "__main__":
    unittest.main()
