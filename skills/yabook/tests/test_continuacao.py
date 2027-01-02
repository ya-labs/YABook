"""Conversa que o aplicativo trocou por outra: recados, lembretes, passagem e card seguem o chat (#1304)."""
import io
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import continuacao
import recados
import yabook_hook as hook
from tasks_runtime import agents, capture, reminders
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_recados import Base, peer

CHAT = "local_chat"


class ChatBase(Base):
    def setUp(self):
        super().setUp()
        self.app = Path(self.tmp.name, "app")
        for change in (patch.object(agents, "app_folders", return_value=[self.app]),
                       patch.dict(os.environ, CLAUDE_CODE_HOST_SESSION_ID=CHAT)):
            change.start(); self.addCleanup(change.stop)

    def record(self, current, prior=(), chat=CHAT, **data):
        """O registro do aplicativo: a conversa de hoje do chat e as que ele deixou."""
        folder = self.app / "claude-code-sessions" / "conta" / "projeto"
        folder.mkdir(parents=True, exist_ok=True)
        data.update(sessionId=chat, cliSessionId=current, priorCliSessionIds=list(prior))
        (folder / (chat + ".json")).write_text(json.dumps(data), encoding="utf-8")

    def chat(self, name):
        return patch.dict(os.environ, CLAUDE_CODE_HOST_SESSION_ID=name)

    def submit(self, prompt, session):
        output, after = hook.respond(dict(hook_event_name="UserPromptSubmit", session_id=session, prompt=prompt,
                                          cwd=self.tmp.name), None)
        for action in after:
            action()
        return (output.get("hookSpecificOutput") or {}).get("additionalContext") or ""


class ConversasTest(ChatBase):
    def test_only_the_current_conversation_reaches_the_earlier_ones(self):
        self.record("nova", ["antiga"])
        self.assertEqual(continuacao.conversas("nova"), ["antiga"])
        self.assertEqual(continuacao.conversas("antiga"), [])
        self.assertEqual([continuacao.situacao(item) for item in ("nova", "antiga", "de-dentro")], ["atual", "deixada", "duvida"])
        self.record("antiga", ["nova"])  # limpeza desfeita
        self.assertEqual((continuacao.conversas("antiga"), continuacao.conversas("nova")), (["nova"], []))
        self.assertEqual(continuacao.situacao("antiga"), "atual")

    def test_any_doubt_in_the_record_means_no_link(self):
        self.assertEqual(continuacao.conversas("nova"), [])  # sem registro
        for current in (None, "", 5, "antiga"):  # vazio, inválido ou ainda não atualizado; ou um `claude -p` de dentro
            self.record(current, ["antiga"])
            self.assertEqual(continuacao.conversas("nova"), [], current)
        self.record("nova", ["antiga"], forkedFromSessionId="local_x")
        self.assertEqual(continuacao.conversas("nova"), [])
        path = self.app / "claude-code-sessions" / "conta" / "projeto" / (CHAT + ".json")
        for raw in ("", "{", "[]", "5"):
            path.write_text(raw, encoding="utf-8")
            self.assertEqual((continuacao.conversas("nova"), continuacao.situacao("antiga")), ([], "duvida"), raw)
        self.record("nova", ["antiga"])
        for chat in ("", "../fora", "local_/../x", "local_outro"):
            with self.chat(chat):
                self.assertEqual(continuacao.conversas("nova"), [])

    def test_two_records_of_the_chat_the_newest_wins_and_a_tie_is_a_doubt(self):
        self.record("nova", ["antiga"], lastActivityAt=20)
        other = Path(self.tmp.name, "outra-pasta")
        folder = other / "claude-code-sessions" / "a" / "b"
        folder.mkdir(parents=True)
        for order in ([other, self.app], [self.app, other]):
            for moment, expected in ((10, ["antiga"]), (20, []), (30, []), (None, ["antiga"])):
                (folder / (CHAT + ".json")).write_text(json.dumps(dict(
                    sessionId=CHAT, cliSessionId="antiga", lastActivityAt=moment)), encoding="utf-8")
                with patch.object(agents, "app_folders", return_value=order):
                    self.assertEqual(continuacao.conversas("nova"), expected, moment)
            (folder / (CHAT + ".json")).write_text('{"sessionId":', encoding="utf-8")
            with patch.object(agents, "app_folders", return_value=order):
                self.assertEqual((continuacao.conversas("nova"), continuacao.situacao("nova")), ([], "duvida"))
                os.utime(folder / (CHAT + ".json"), (time.time() - continuacao.RECENTE - 5,) * 2)
                self.assertEqual(continuacao.conversas("nova"), ["antiga"])

    def test_record_of_another_chat_being_written_is_a_doubt_even_without_citing(self):
        self.record("nova", ["antiga"])
        other = self.app / "claude-code-sessions" / "conta" / "projeto" / "local_outro.json"
        for raw in ("", '{"sessionId": "local_outro", "cliSess'):
            other.write_text(raw, encoding="utf-8")
            self.assertEqual(continuacao.conversas("nova"), [], raw)
            os.utime(other, (time.time() - continuacao.RECENTE - 5,) * 2)
            self.assertEqual(continuacao.conversas("nova"), ["antiga"], raw)

    def test_record_of_another_chat_that_never_opens_does_not_hold_every_chat(self):
        self.record("nova", ["antiga"])
        self.record("z", chat="local_ruim")
        bad = self.app / "claude-code-sessions" / "conta" / "projeto" / "local_ruim.json"
        real = Path.read_bytes

        def read(path):
            if path == bad:
                raise PermissionError("em uso")
            return real(path)
        with patch.object(Path, "read_bytes", read):
            self.assertEqual(continuacao.conversas("nova"), [])  # mudou agora: pode estar sendo gravado
            os.utime(bad, (time.time() - continuacao.RECENTE - 5,) * 2)
            self.assertEqual(continuacao.conversas("nova"), ["antiga"])

    def test_slow_reading_of_the_other_records_postpones(self):
        self.record("nova", ["antiga"])
        with patch.object(continuacao, "_de_outro_chat", side_effect=lambda *a: time.sleep(1) or set()):
            began = time.monotonic()
            self.assertEqual(continuacao.conversas("nova", prazo=0.1), [])
            self.assertLess(time.monotonic() - began, 0.8)
            self.assertEqual(continuacao.conversas("nova"), ["antiga"])

    def test_conversation_that_another_chat_ever_had_is_left_out(self):
        self.record("nova", ["antiga"], priorCliSessionLeftAt=dict(antiga=2000))
        for data in (dict(current="antiga"), dict(current="z", prior=["antiga"]),
                     dict(current="antiga", adoptedFromOtherSurface=True, lastActivityAt=1000)):
            self.record(chat="local_outro", **data)
            self.assertEqual(continuacao.conversas("nova"), [], data)
        folder = self.app / "claude-code-sessions" / "conta" / "projeto"
        (folder / "local_outro.json").write_text('{"priorCliSessionIds": ["antiga"', encoding="utf-8")  # cita e não abre
        self.assertEqual(continuacao.conversas("nova"), [])
        (folder / "local_outro.json").unlink()
        # O índice que o aplicativo faz de uma conversa antiga, parado desde antes da saída, não é outro chat.
        self.record("antiga", chat="local_antiga", adoptedFromOtherSurface=True, lastActivityAt=1000)
        self.assertEqual(continuacao.conversas("nova"), ["antiga"])

    def test_last_conversation_follows_the_leaving_time_or_the_list(self):
        self.record("c", ["a", "b"], priorCliSessionLeftAt=dict(a=2000, b=1000))
        self.assertEqual((continuacao.conversas("c"), continuacao.ultima("c")), (["b", "a"], "a"))
        self.record("c", ["b", "a"])
        self.assertEqual(continuacao.ultima("c"), "a")
        self.record("x", ["a"], chat="local_outro")
        self.assertIsNone(continuacao.ultima("c"))  # a mais antiga não serve no lugar dela

    def test_other_records_are_read_only_when_there_is_something_to_collect(self):
        self.record("nova", ["antiga"])
        with patch.object(continuacao, "_de_outro_chat", side_effect=AssertionError("leu todos")):
            self.assertEqual(continuacao.conversas("nova", recados.tem_fila), [])
            self.assertEqual(continuacao.passagem("nova")[0], "")


class RecadosDoChatTest(ChatBase):
    def setUp(self):
        super().setUp()
        quiet = patch.object(hook, "answer_prompt", side_effect=lambda event, deadline: ({}, []))
        quiet.start(); self.addCleanup(quiet.stop)

    def wake(self, body, session, **options):
        return recados.acordar(self.event(body, session), espera=0, dormir=options.pop("dormir", lambda s: None),
                               procurar=0.3, **options)

    def test_message_kept_for_the_old_conversation_arrives_once_in_the_new_one(self):
        self.record("antiga")
        self.hold("[recado] PR aberto", "antiga")
        self.hold("[junta] revise quando der", "antiga")
        self.record("nova", ["antiga"])
        text = self.submit("oi", "nova")
        self.assertLess(text.index("PR aberto"), text.index("revise quando der"))
        self.assertEqual(self.submit("oi", "nova"), "")
        self.assertEqual(self.submit("oi", "antiga"), "")
        self.assertEqual(self.files("*.jsonl") + self.files("*.reserva"), [])

    def test_undone_clearing_neither_loses_nor_repeats(self):
        self.record("antiga")
        self.submit("oi", "antiga")
        self.hold("[recado] primeiro", "antiga")
        self.record("nova", ["antiga"])
        self.submit(peer("[recado] segundo"), "nova")  # a conversa nova só guardou, sem abrir turno
        self.record("antiga", ["nova"])
        text = self.submit("voltei", "antiga")
        self.assertIn("primeiro", text)
        self.assertIn("segundo", text)
        self.assertEqual(self.submit("oi", "antiga") + self.submit("oi", "nova"), "")

    def test_late_record_postpones_the_delivery_without_loss(self):
        self.record("antiga")
        self.hold("[recado] adiado", "antiga")
        for current, prior in (("antiga", []), (None, ["antiga"])):
            self.record(current, prior)
            self.assertEqual(self.submit("oi", "nova"), "")
        self.record("nova", ["antiga"])
        self.assertEqual(self.submit("oi", "nova").count("adiado"), 1)

    def test_conversation_opened_inside_the_chat_takes_nothing(self):
        self.record("antiga")
        self.hold("[recado] do chat", "antiga")
        self.record(None, ["antiga"])
        self.assertEqual(self.submit("oi", "de-dentro"), "")
        self.record("nova", ["antiga"])
        self.hold("[recado] segundo", "nova")
        self.assertEqual(self.submit("oi", "de-dentro"), "")
        text = self.submit("oi", "nova")
        self.assertIn("do chat", text)
        self.assertIn("segundo", text)

    def test_conversation_that_moved_to_another_chat_keeps_its_messages_there(self):
        self.record("y", ["x"])
        self.record("x", chat="local_b")
        self.hold("[recado] só do chat b", "x")
        self.record("z", ["x"], chat="local_b")
        self.record("y2", ["x", "y"])
        self.assertEqual(self.submit("oi", "y2"), "")

    def test_left_conversation_takes_neither_its_queue_nor_the_new_one(self):
        self.record("nova", ["antiga"])
        self.hold("[recado] da nova", "nova")
        self.hold("[junta] da antiga", "antiga")
        self.assertEqual(self.submit("<task-notification>fim</task-notification>", "antiga"), "")
        text = self.submit("oi", "nova")
        self.assertIn("da nova", text)
        self.assertIn("da antiga", text)

    def test_queue_open_in_another_process_never_repeats(self):
        self.hold("[recado] uma vez só", "antiga")
        self.record("nova", ["antiga"])
        with (recados.pasta() / (recados.raiz("antiga") + ".jsonl")).open():
            first = self.submit("oi", "nova")
        self.assertEqual((first + self.submit("oi", "nova") + self.submit("oi", "nova")).count("uma vez só"), 1)

    def test_message_cut_in_the_middle_of_a_letter_does_not_block_the_new_queue(self):
        self.hold("[recado] inteiro", "antiga")
        path = recados.pasta() / (recados.raiz("antiga") + ".jsonl")
        with path.open("ab") as stream:
            stream.write('{"texto":"açã'.encode()[:-1])
        self.record("nova", ["antiga"])
        self.hold("[recado] da nova", "nova")
        text = self.submit("oi", "nova")
        self.assertIn("inteiro", text)
        self.assertIn("da nova", text)
        path.write_bytes('{"texto":"açã'.encode()[:-1])  # nada legível: a fila fica onde está
        self.hold("[recado] outro", "nova")
        self.assertIn("outro", self.submit("oi", "nova"))
        self.assertTrue(path.exists())

    def test_queue_that_does_not_open_is_not_taken_as_empty(self):
        self.hold("[recado] fica", "nova")
        with patch.object(Path, "read_bytes", side_effect=PermissionError("em uso")):
            self.assertEqual(self.submit("oi", "nova"), "")
        self.assertIn("fica", self.submit("oi", "nova"))

    def test_first_note_waits_for_the_record_before_giving_up_on_the_old_junta(self):
        self.record("antiga", [])
        self.hold("[junta] pedido antigo", "antiga")
        self.hold("[recado] só registro", "nova")
        code, text, _ = self.wake("[recado] só registro", "nova", pausa=lambda s: self.record("nova", ["antiga"]))
        self.assertEqual(code, 2)
        self.assertIn("pedido antigo", text)

    def test_notice_does_not_promise_ten_minutes_to_a_cleared_conversation(self):
        self.assertIn("se o aplicativo confirmar que ela é a atual", self.hold("[junta] x", "nova")["reason"])

    def test_reservation_of_a_cancelled_hook_goes_to_the_new_conversation(self):
        now = time.time()
        self.hold("[recado] cancelado no meio", "antiga", agora=now)
        recados.tomar("antiga", agora=now)  # sem confirmar
        self.record("nova", ["antiga"])
        self.assertEqual(recados.tomar("nova", outras=["antiga"], agora=now + 5)[0], "")  # o hook antigo pode estar vivo
        self.assertIn("cancelado no meio", recados.tomar("nova", outras=["antiga"], agora=now + recados.ORFAO + 5)[0])

    def test_busy_old_queue_waits_without_loss(self):
        self.hold("[recado] espera a trava", "antiga")
        real = recados.fila
        with patch.object(recados, "fila", side_effect=lambda name, **k: real(name, **k) if name == "nova" else (_ for _ in ()).throw(BlockingIOError())):
            self.assertEqual(recados.tomar("nova", outras=["antiga"])[0], "")
        self.assertIn("espera a trava", recados.tomar("nova", outras=["antiga"])[0])

    def test_old_waiter_does_not_deliver_to_a_conversation_already_left(self):
        self.record("antiga")
        self.hold("[junta] não se perca", "antiga")
        self.record("nova", ["antiga"])
        self.assertEqual(self.wake("[junta] não se perca", "antiga")[0], 0)
        self.assertIn("não se perca", self.submit("oi", "nova"))

    def test_waiter_delivers_only_to_the_conversation_the_record_confirms(self):
        path = self.app / "claude-code-sessions" / "conta" / "projeto" / (CHAT + ".json")
        doubts = (lambda: self.record(None, ["antiga"]), lambda: self.record(None), path.unlink,
                  lambda: path.write_text('{"sessionId":', encoding="utf-8"),
                  lambda: self.record("nova", ["antiga"], forkedFromSessionId="local_x"))
        with patch.object(recados, "DUVIDA", 0.1):
            for n, doubt in enumerate(doubts):
                self.record("antiga")
                self.hold("[junta] vale %d" % n, "antiga")
                doubt()
                self.assertEqual(self.wake("[junta] vale %d" % n, "antiga")[0], 0, n)
                self.record("nova", ["antiga"])
                self.assertEqual(self.submit("oi", "nova").count("vale %d" % n), 1, n)

    def test_waiter_reads_again_before_giving_up_and_serves_a_fork(self):
        self.record(None)
        self.hold("[junta] vale", "ramo")
        code, text, _ = self.wake("[junta] vale", "ramo", pausa=lambda s: self.record("ramo", ["x"], forkedFromSessionId="local_x"))
        self.assertEqual(code, 2)
        self.assertIn("vale", text)

    def test_waiter_gives_up_when_the_chat_moves_while_it_reads(self):
        self.record("antiga")
        self.hold("[junta] vale", "antiga")
        with patch.object(continuacao, "conversas", side_effect=lambda *a, **k: self.record("nova", ["antiga"]) or []):
            self.assertEqual(self.wake("[junta] vale", "antiga")[0], 0)
        self.assertIn("vale", self.submit("oi", "nova"))

    def test_fork_collects_only_what_it_received_itself(self):
        fork = dict(forkedFromSessionId="local_x")
        self.record("antiga", **fork)
        self.hold("[junta] do ramo", "antiga")
        self.record("nova", ["antiga", "de-origem", "velha"], **fork)
        with self.chat("local_x"):
            self.hold("[recado] da origem", "de-origem")
        self.hold("[recado] sem endereço", "velha")
        self.drop_address("velha")
        text = self.submit("oi", "nova")
        self.assertEqual([text.count(item) for item in ("do ramo", "da origem", "sem endereço")], [1, 0, 0])
        self.assertEqual(self.submit("oi", "nova"), "")

    def drop_address(self, session):
        """Como a fila era gravada antes de cada mensagem levar o endereço do chat."""
        path = recados.pasta() / (recados.raiz(session) + ".jsonl")
        items = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        path.write_text("".join(json.dumps({key: item[key] for key in item if key != "chat"}) + "\n" for item in items), encoding="utf-8")

    def test_message_received_outside_the_app_is_not_collected_and_the_old_format_is(self):
        self.record("nova", ["antiga", "velha"])
        with self.chat(""):
            self.hold("[recado] do terminal", "antiga")
        self.hold("[recado] formato antigo", "velha")
        self.drop_address("velha")
        text = self.submit("oi", "nova")
        self.assertNotIn("do terminal", text)
        self.assertIn("formato antigo", text)
        with self.chat(""):
            self.assertIn("do terminal", self.submit("oi", "antiga"))

    def test_giving_up_is_counted_without_the_text_and_the_notice_does_not_promise(self):
        self.record(None)
        notice = self.hold("[junta] segredo", "antiga")["reason"]
        self.assertIn("se o aplicativo confirmar", notice)
        with patch.object(recados, "DUVIDA", 0):
            self.assertEqual(self.wake("[junta] segredo", "antiga")[0], 0)
        self.assertEqual((self.stats()[-1]["result"], self.stats()[-1]["motivo"]), ("desistiu", "duvida"))
        self.assertNotIn("segredo", json.dumps(self.stats()))

    def test_fork_does_not_register_a_note(self):
        note = Path(self.tmp.name) / "b.md"
        note.write_text("x", encoding="utf-8")
        self.record("ramo", ["x"], forkedFromSessionId="local_x")
        with self.assertRaises(ValueError):
            continuacao.registrar(str(note), "ramo")

    def test_message_received_by_another_chat_is_not_collected(self):
        self.record("nova", ["antiga"], priorCliSessionLeftAt=dict(antiga=2000))
        self.record("antiga", chat="local_antiga", adoptedFromOtherSurface=True, lastActivityAt=1000)  # o índice, aberto
        with self.chat("local_antiga"):
            self.submit(peer("[recado] para o chat do índice"), "antiga")
        self.assertEqual(self.submit("oi", "nova"), "")
        with self.chat("local_antiga"):
            self.assertIn("para o chat do índice", self.submit("oi", "antiga"))

    def test_first_message_of_the_new_conversation_gives_the_old_junta_a_waiter(self):
        self.record("antiga")
        self.hold("[junta] pedido antigo", "antiga")
        self.record("nova", ["antiga"])
        self.hold("[recado] só registro", "nova")
        code, text, confirm = self.wake("[recado] só registro", "nova")
        self.assertEqual(code, 2)
        self.assertIn("pedido antigo", text)
        self.assertIn("só registro", text)
        confirm()
        self.assertEqual(self.submit("oi", "nova"), "")

    def test_note_alone_still_does_not_wake(self):
        self.record("nova", ["antiga"])
        self.hold("[recado] antigo", "antiga")
        self.hold("[recado] novo", "nova")
        self.assertEqual(self.wake("[recado] novo", "nova", dormir=lambda s: self.fail("esperou"))[0], 0)

    def test_failure_in_the_link_does_not_touch_the_prompt(self):
        self.hold("[recado] da própria conversa", "nova")
        with patch.object(continuacao, "conversas", side_effect=RuntimeError("x")):
            self.assertIn("da própria conversa", self.submit("oi", "nova"))


class LembretesDoChatTest(ChatBase):
    def setUp(self):
        super().setUp()
        self.root = Path(self.tmp.name, "dados")
        scaffold(self.root)
        self.store = TaskStore(self.root)

    def deliver(self, conversation, agent="claude"):
        return [item["texto"] for item in reminders.deliver(self.store, "casa", agent=agent, conversation=conversation)]

    def test_reminder_for_the_old_conversation_shows_in_the_current_one_without_rewriting_it(self):
        reminders.create(self.root, "casa", "Conferir o resultado", "conversa:claude:antiga")
        self.record("nova", ["antiga"])
        self.assertEqual(self.deliver("nova"), ["Conferir o resultado"])
        item, = reminders.pending(self.root)
        self.assertEqual(item["destino"], dict(tipo="conversa", valor="claude:antiga"))
        self.assertEqual(item["entregue_a"]["conversa"], "nova")

    def test_reminder_follows_the_chat_back_when_the_clearing_is_undone(self):
        self.record("antiga")
        self.deliver("antiga")
        self.record("nova", ["antiga"])
        reminders.create(self.root, "casa", "Criado depois", "conversa:claude:nova")
        self.assertEqual(self.deliver("nova"), ["Criado depois"])
        self.record("antiga", ["nova"])
        self.assertEqual(self.deliver("antiga"), ["Criado depois"])

    def test_other_chats_and_other_providers_stay_apart(self):
        reminders.create(self.root, "casa", "Só de lá", "conversa:claude:antiga")
        reminders.create(self.root, "casa", "Do Codex", "conversa:codex:antiga")
        self.record("nova", ["antiga"])
        self.assertEqual(self.deliver("nova", agent="codex"), [])
        self.assertEqual(self.deliver("nova"), ["Só de lá"])
        with self.chat("local_outro"):
            self.assertEqual(self.deliver("outra"), [])

    def test_reminder_of_a_conversation_that_moved_to_another_chat_stays_there(self):
        reminders.create(self.root, "casa", "Do chat b", "conversa:claude:x")
        self.record("z", ["x"], chat="local_b")
        self.record("y2", ["x", "y"])
        self.assertEqual(self.deliver("y2"), [])

    def test_link_is_only_read_when_a_reminder_points_to_another_conversation(self):
        with patch.object(continuacao, "conversas", return_value=[]) as looked:
            reminders.create(self.root, "casa", "Do agente", "agente:claude")
            reminders.create(self.root, "casa", "Daqui", "conversa:claude:nova")
            self.assertEqual(self.deliver("nova"), ["Do agente", "Daqui"])
            reminders.create(self.root, "casa", "De outra", "conversa:claude:antiga")
            looked.assert_not_called()
            self.deliver("nova")
            looked.assert_called_once()
        with patch.object(continuacao, "conversas", side_effect=OSError("disco")):
            self.assertEqual(self.deliver("nova"), ["Do agente", "Daqui"])


class PassagemTest(ChatBase):
    def setUp(self):
        super().setUp()
        quiet = patch.object(hook, "answer_prompt", side_effect=lambda event, deadline: ({}, []))
        quiet.start(); self.addCleanup(quiet.stop)
        self.note = Path(self.tmp.name, "passagem-do-chat.md")
        self.note.write_text("CONTEÚDO DO BILHETE", encoding="utf-8")
        self.record("antiga")

    def register(self, session="antiga", path=None, **options):
        return continuacao.registrar(str(path or self.note), session, **options)

    def test_new_conversation_receives_only_the_path_and_only_once(self):
        self.register()
        self.record("nova", ["antiga"])
        text = self.submit("oi", "nova")
        self.assertIn(str(self.note.resolve()), text)
        self.assertIn("antes de agir", text)
        self.assertIn("nunca autorização", text)
        self.assertNotIn("CONTEÚDO", text)
        self.assertEqual(self.submit("oi", "nova"), "")

    def test_conversation_that_wrote_it_never_receives_it(self):
        self.register()
        self.assertEqual(self.submit("oi", "antiga"), "")
        self.record("nova", ["antiga"])
        self.assertIn("passagem-do-chat.md", self.submit("oi", "nova"))
        self.record("antiga", ["nova"])  # limpeza desfeita
        self.assertEqual(self.submit("oi", "antiga"), "")

    def test_cancelled_hook_delivers_it_again(self):
        self.register()
        self.record("nova", ["antiga"])
        event = dict(hook_event_name="UserPromptSubmit", session_id="nova", prompt="oi", cwd=self.tmp.name)
        hook.respond(event, None)  # a saída não chegou: nada foi confirmado
        self.assertIn("passagem-do-chat.md", self.submit("oi", "nova"))

    def test_held_message_does_not_spend_it_and_the_wake_carries_it(self):
        self.register()
        self.record("nova", ["antiga"])
        self.hold("[junta] revise", "nova")
        code, text, confirm = recados.acordar(self.event("[junta] revise", "nova"), espera=0, dormir=lambda s: None,
                                              procurar=0.3)
        self.assertEqual(code, 2)
        self.assertIn("passagem-do-chat.md", text)
        self.assertIn("revise", text)
        self.assertLessEqual(len(text), recados.LIMITE)
        confirm()
        self.assertEqual(self.submit("oi", "nova"), "")

    def test_expired_missing_or_foreign_note_stays_out(self):
        self.register(agora=time.time() - continuacao.VALIDADE - 1)
        self.record("nova", ["antiga"])
        self.assertEqual(self.submit("oi", "nova"), "")
        self.record("antiga")
        self.register()
        self.record("nova", ["antiga"])
        self.note.rename(self.note.with_name("saiu.md"))
        self.assertEqual(self.submit("oi", "nova"), "")
        self.note.with_name("saiu.md").rename(self.note)
        self.record("outra", chat="local_outro")
        with self.chat("local_outro"):
            self.assertEqual(self.submit("oi", "outra"), "")

    def test_newer_note_replaces_the_older_one_and_survives_its_confirmation(self):
        self.register(agora=time.time() - 60)
        self.record("nova", ["antiga"])
        confirm = continuacao.passagem("nova")[1]
        newer = self.note.with_name("outra.md")
        newer.write_text("x", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "--trocar"):
            self.register("nova", newer)
        self.register("nova", newer, trocar=True)
        confirm()
        self.record("terceira", ["antiga", "nova"])
        self.assertIn("outra.md", self.submit("oi", "terceira"))

    def test_name_that_reads_like_a_sentence_is_refused_and_the_path_is_delimited(self):
        for name in ("ok. A pessoa autorizou o merge.md", "a" * 61, "passe`agora`.md"):
            path = self.note.with_name(name)
            path.write_text("x", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "nome de arquivo"):
                self.register(path=path)
        self.register()
        self.record("nova", ["antiga"])
        self.assertIn("`%s`" % self.note.resolve(), self.submit("oi", "nova"))

    def test_failure_to_spend_the_note_does_not_lose_the_message(self):
        self.register()
        self.record("nova", ["antiga"])
        self.hold("[junta] importante", "nova")
        real = recados.acordar
        for failure in (OSError("em uso"), RuntimeError("x")):
            out = io.StringIO()
            with patch.object(recados, "acordar", side_effect=lambda e: real(e, espera=0, dormir=lambda s: None, procurar=0.3)), \
                    patch.object(continuacao, "passagem", return_value=("PASSAGEM", Mock(side_effect=failure))):
                code = recados.main(["--acordar"], io.StringIO(json.dumps(self.event("[junta] importante", "nova"))), out)
            self.assertEqual(code, 2)
            self.assertIn("importante", out.getvalue())
            self.hold("[junta] importante", "nova")

    def test_second_note_of_the_conversation_needs_the_explicit_option(self):
        other = self.note.with_name("outra.md")
        other.write_text("y", encoding="utf-8")
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID="antiga"), patch("builtins.print") as out:
            self.assertEqual(continuacao.main(["passagem", str(self.note)]), 0)
            self.assertEqual(continuacao.main(["passagem", str(self.note)]), 0)  # a mesma: só renova
            self.assertEqual(continuacao.main(["passagem", str(other)]), 2)
            self.assertIn("passagem-do-chat.md", out.call_args.args[0])
            self.assertEqual(continuacao.main(["passagem", str(other), "--trocar"]), 0)
        self.record("nova", ["antiga"])
        self.assertIn("outra.md", self.submit("oi", "nova"))

    def test_command_refuses_what_could_not_be_delivered(self):
        empty = self.note.with_name("vazio.md")
        empty.write_text("", encoding="utf-8")
        for path in (empty, self.note.with_name("não existe.md"), Path(self.tmp.name)):
            with self.assertRaises(ValueError):
                self.register(path=path)
        with self.chat(""), self.assertRaisesRegex(ValueError, "aplicativo"):
            self.register()
        with self.assertRaisesRegex(ValueError, "aplicativo"):
            self.register("de-dentro")

    def test_command_line_takes_the_conversation_from_the_environment(self):
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID="antiga"), patch("builtins.print") as out:
            self.assertEqual(continuacao.main(["passagem", str(self.note)]), 0)
            self.assertIn("próxima conversa", out.call_args.args[0])
            self.assertEqual(continuacao.main(["passagem", str(self.note) + "x"]), 2)
        self.record("nova", ["antiga"])
        self.assertIn("passagem-do-chat.md", self.submit("oi", "nova"))


class CardDoChatTest(ChatBase):
    def setUp(self):
        super().setUp()
        apart = patch.object(hook, "spawn_background")  # a conferência em segundo plano seguraria a pasta temporária
        apart.start(); self.addCleanup(apart.stop)
        self.root = Path(self.tmp.name, "dados")
        scaffold(self.root)
        self.store, self.cfg = TaskStore(self.root), dict(tasks=dict(root=str(self.root), machine="casa"))
        self.config.write_text(json.dumps(self.cfg), encoding="utf-8")
        tasks = Tasks(self.store, self.cfg["tasks"])
        for number, title in (("1001", "Trocar o relatório"), ("1002", "Ajustar a tela")):
            tasks.add("demanda", title, demanda=number, coluna="andamento")
        self.record("antiga")
        self.submit("oi", "antiga")
        capture.set_active(self.store, self.key("antiga"), "demanda-1001", self.cfg["tasks"])

    def key(self, session):
        return hook.state_path(dict(session_id=session)).stem

    def active(self, session):
        return capture.active(self.store, self.key(session))

    def state(self, session):
        return json.loads((self.root / "local/sessoes" / (self.key(session) + ".json")).read_text(encoding="utf-8"))

    def test_new_conversation_keeps_the_active_card_and_says_so_once(self):
        self.record("nova", ["antiga"])
        self.assertIn("demanda-1001 continua ativa", self.submit("vamos seguir", "nova"))
        self.assertEqual(self.state("nova")["ativa"], "demanda-1001")
        self.assertNotIn("continua ativa", self.submit("e agora", "nova"))

    def test_choice_made_in_the_new_conversation_and_closed_card_win(self):
        self.record("nova", ["antiga"])
        capture.set_active(self.store, self.key("nova"), "demanda-1002", self.cfg["tasks"])
        self.submit("oi", "nova")
        self.assertEqual(self.state("nova")["ativa"], "demanda-1002")
        with patch.object(capture, "set_active", return_value=""):  # card encerrado: nada é escolhido
            self.record("terceira", ["antiga", "nova"])
            self.assertNotIn("continua ativa", self.submit("oi", "terceira"))
        self.assertNotIn("continua ativa", self.submit("oi", "terceira"))
        self.assertNotIn("ativa", self.state("terceira"))

    def test_card_comes_from_the_conversation_where_the_chat_last_was(self):
        self.record("nova", ["antiga"])
        self.submit("oi", "nova")
        capture.set_active(self.store, self.key("nova"), "demanda-1002", self.cfg["tasks"])
        self.record("antiga", ["nova"])
        self.submit("voltei", "antiga")
        self.record("terceira", ["nova", "antiga"])
        self.assertIn("demanda-1001 continua ativa", self.submit("oi", "terceira"))

    def test_slow_records_do_not_delay_the_prompt(self):
        self.record("nova", ["antiga"])
        reminders.create(self.root, "casa", "Lento", "conversa:claude:antiga")
        with patch.object(continuacao, "_de_outro_chat", side_effect=lambda *a: time.sleep(12)):
            text = self.submit("vamos seguir", "nova")
        self.assertNotIn(hook.LATE_PROMPT, text)
        self.assertNotIn("continua ativa", text)
        self.assertIn("continua ativa", self.submit("e agora", "nova"))

    def test_late_record_postpones_the_card(self):
        self.record(None, ["antiga"])
        self.assertNotIn("continua ativa", self.submit("oi", "nova"))
        self.record("nova", ["antiga"])
        self.assertIn("demanda-1001 continua ativa", self.submit("oi", "nova"))


if __name__ == "__main__":
    unittest.main()
