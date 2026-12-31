"""Conversa que o aplicativo trocou por outra: recados, lembretes, passagem e card seguem o chat (#1304)."""
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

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
    def test_new_conversation_finds_the_earlier_ones_and_looks_only_once(self):
        self.record("nova", ["antiga"])
        self.assertEqual(continuacao.conversas("nova"), ["antiga"])
        with patch.object(continuacao, "registro", side_effect=AssertionError("procurou de novo")), \
                patch.object(agents, "app_records", side_effect=AssertionError("procurou de novo")):
            self.assertEqual(continuacao.conversas("nova"), ["antiga"])
            self.assertEqual(continuacao.conversas("antiga"), ["nova"])  # limpeza desfeita

    def test_known_conversations_dispense_the_search_in_every_record(self):
        self.record("antiga")
        self.assertEqual(continuacao.conversas("antiga"), [])
        self.record("nova", ["antiga"])
        with patch.object(agents, "app_records", side_effect=AssertionError("leu todos")):
            self.assertEqual(continuacao.conversas("nova"), ["antiga"])

    def test_record_not_yet_updated_with_the_new_id_still_links(self):
        self.record(None, ["antiga"])
        self.assertEqual(continuacao.conversas("nova"), ["antiga"])

    def test_without_the_link_nothing_changes(self):
        self.assertEqual(continuacao.conversas("nova"), [])  # sem registro
        self.record("nova", ["antiga"], forkedFromSessionId="local_x")
        self.assertEqual(continuacao.conversas("nova"), [])  # ramo é outro chat
        for chat in ("", "../fora", "local_/../x"):
            with self.chat(chat):
                self.assertEqual(continuacao.conversas("nova"), [])
        folder = self.app / "claude-code-sessions" / "conta" / "projeto"
        (folder / "local_ruim.json").write_text("{", encoding="utf-8")
        with self.chat("local_ruim"):
            self.assertEqual(continuacao.conversas("nova"), [])

    def test_conversation_started_inside_the_chat_is_not_the_chat(self):
        self.record("principal", ["antiga"])
        self.assertEqual(continuacao.conversas("de-dentro"), [])  # `claude -p` herda o endereço, mas não é o chat
        self.assertEqual(continuacao.conversas("principal"), ["antiga"])

    def test_conversation_that_went_to_another_chat_leaves_the_first(self):
        self.record("antiga")
        continuacao.conversas("antiga")
        self.record("nova", ["antiga"])
        continuacao.conversas("nova")
        self.record("antiga", chat="local_outro")
        with self.chat("local_outro"):
            self.assertEqual(continuacao.conversas("antiga"), [])
        self.assertEqual(continuacao.conversas("nova"), [])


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

    def test_reservation_of_a_cancelled_hook_goes_to_the_new_conversation(self):
        now = time.time()
        self.hold("[recado] cancelado no meio", "antiga", agora=now)
        recados.tomar("antiga", agora=now)  # sem confirmar
        self.record("nova", ["antiga"])
        self.assertEqual(recados.tomar("nova", outras=["antiga"], agora=now + 5)[0], "")  # o hook antigo pode estar vivo
        self.assertIn("cancelado no meio", recados.tomar("nova", outras=["antiga"], agora=now + recados.ORFAO + 5)[0])

    def test_interrupted_move_does_not_duplicate(self):
        self.hold("[recado] uma vez", "antiga")
        with patch.object(recados, "_apagar"):  # caiu depois de gravar na nova e antes de apagar da antiga
            with recados.fila("nova") as path:
                recados._recolher(path, ["antiga"], time.time())
        self.assertEqual(recados.tomar("nova", outras=["antiga"])[0].count("uma vez"), 1)

    def test_busy_or_unreadable_old_queue_waits_without_loss(self):
        self.hold("[recado] espera a trava", "antiga")
        with patch.object(recados, "_ler", return_value=[]):
            self.assertEqual(recados.tomar("nova", outras=["antiga"])[0], "")
        real = recados.fila
        with patch.object(recados, "fila", side_effect=lambda name, **k: real(name, **k) if name == "nova" else (_ for _ in ()).throw(BlockingIOError())):
            self.assertEqual(recados.tomar("nova", outras=["antiga"])[0], "")
        self.assertIn("espera a trava", recados.tomar("nova", outras=["antiga"])[0])

    def test_old_waiter_does_not_deliver_to_a_conversation_already_left(self):
        self.record("antiga")
        self.hold("[junta] não se perca", "antiga")
        for current in (None, "nova"):  # limpa e ainda sem conversa nova; e com ela
            self.record(current, ["antiga"])
            self.assertEqual(self.wake("[junta] não se perca", "antiga")[0], 0)
        self.assertIn("não se perca", self.submit("oi", "nova"))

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
        self.note = Path(self.tmp.name, "passagem do chat.md")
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
        self.assertIn("passagem do chat.md", self.submit("oi", "nova"))
        self.record("antiga", ["nova"])  # limpeza desfeita
        self.assertEqual(self.submit("oi", "antiga"), "")

    def test_cancelled_hook_delivers_it_again(self):
        self.register()
        self.record("nova", ["antiga"])
        event = dict(hook_event_name="UserPromptSubmit", session_id="nova", prompt="oi", cwd=self.tmp.name)
        hook.respond(event, None)  # a saída não chegou: nada foi confirmado
        self.assertIn("passagem do chat.md", self.submit("oi", "nova"))

    def test_held_message_does_not_spend_it_and_the_wake_carries_it(self):
        self.register()
        self.record("nova", ["antiga"])
        self.hold("[junta] revise", "nova")
        code, text, confirm = recados.acordar(self.event("[junta] revise", "nova"), espera=0, dormir=lambda s: None,
                                              procurar=0.3)
        self.assertEqual(code, 2)
        self.assertIn("passagem do chat.md", text)
        self.assertIn("revise", text)
        self.assertLessEqual(len(text), recados.LIMITE)
        confirm()
        self.assertEqual(self.submit("oi", "nova"), "")

    def test_expired_missing_or_foreign_note_stays_out(self):
        self.register(agora=time.time() - continuacao.VALIDADE - 1)
        self.record("nova", ["antiga"])
        self.assertEqual(self.submit("oi", "nova"), "")
        self.register()
        self.note.rename(self.note.with_name("saiu.md"))
        self.assertEqual(self.submit("oi", "nova"), "")
        self.note.with_name("saiu.md").rename(self.note)
        self.record("outra", chat="local_outro")
        with self.chat("local_outro"):
            self.assertEqual(self.submit("oi", "outra"), "")

    def test_newer_note_replaces_the_older_one_and_survives_its_confirmation(self):
        self.register(agora=time.time() - 60)
        self.record("nova", ["antiga"])
        continuacao.conversas("nova")
        confirm = continuacao.passagem("nova")[1]
        newer = self.note.with_name("outra.md")
        newer.write_text("x", encoding="utf-8")
        self.register("nova", newer)
        confirm()
        self.record("terceira", ["antiga", "nova"])
        self.assertIn("outra.md", self.submit("oi", "terceira"))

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
        self.assertIn("passagem do chat.md", self.submit("oi", "nova"))


class CardDoChatTest(ChatBase):
    def setUp(self):
        super().setUp()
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


if __name__ == "__main__":
    unittest.main()
