"""Decisão gravada em campos curtos (#1079): comando, tela, aviso do hook e resposta inteira."""
import datetime
import io
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "scripts"), str(Path(__file__).resolve().parent)]

import yabook_hook as hook  # noqa: E402
import yabook_tasks as cli  # noqa: E402
from tasks_runtime import agents, decisions, fronts, recorded, server  # noqa: E402
import test_tasks_decisions as base  # noqa: E402

A, B = base.CHAT % 1, base.CHAT % 2
GOOD = dict(pergunta="Publico o guia novo hoje?", sobre="O guia de instalação, já revisado.", recomendacao="Publicar hoje.",
            se_sim="O guia entra no site em uma hora.")


class RecordedTest(unittest.TestCase):
    chat, app = base.DecisionsTest.chat, base.DecisionsTest.app

    def setUp(self):
        base.DecisionsTest.setUp(self)
        isolated = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"), YABOOK_STATE=str(self.home / "sessoes"),
                              YABOOK_QUEUE=str(self.home / "fila"), CLAUDE_CODE_SESSION_ID=A)
        folders = patch.object(agents, "app_folders", return_value=[self.home / "app"])
        for item in (isolated, folders):
            item.start()
            self.addCleanup(item.stop)
        recorded._spoke.clear()
        for number, name in ((1, "+Tasks"), (2, "+Docs")):
            agent = agents.ensure(self.store, "claude", "casa", base.CHAT % number, None)
            fronts.define(self.store, name, agent=agents.reference(agent), machine="casa")
            self.app(number)
        self.turn_on("+Tasks")
        self.chat(1, "P: arrume o guia")

    def turn_on(self, *names):
        self.cfg["decisoes_gravadas"] = list(names)
        (self.home / "config.json").write_text(json.dumps(dict(tasks=dict(self.cfg, root=str(self.store.root)))), encoding="utf-8")

    def command(self, *args, code=0, **fields):
        for key, value in fields.items():
            args += ("--" + key.replace("_", "-"), value)
        output = io.StringIO()
        with patch("tasks_runtime.sync_worker.schedule") as sync, redirect_stdout(output):
            self.assertEqual(cli.main(["--config", str(self.home / "config.json"), "decisao", *args]), code, output.getvalue())
        sync.assert_not_called()  # nada vai ao repositório de tarefas
        return json.loads(output.getvalue())

    def record(self, *args, **fields):
        return self.command("gravar", *args, **dict(GOOD, **fields))["gravada"]

    def say(self, row, conversation=A, kind="human"):
        """Acrescenta uma linha à conversa, agora: da pessoa, de outra origem, sem origem ("") ou do agente (None)."""
        if kind is None:
            item = dict(type="assistant", message=dict(role="assistant", stop_reason="end_turn", content=[dict(type="text", text=row)]))
        else:
            item = dict(type="user", message=dict(role="user", content=row), isMeta=kind not in ("human", ""), **(dict(origin=dict(kind=kind)) if kind else {}))
        stamp = datetime.datetime.now().astimezone().isoformat()
        with (self.home / ".claude/projects/p" / (conversation + ".jsonl")).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(item, timestamp=stamp), separators=(",", ":"), ensure_ascii=False) + "\n")

    def found(self):
        return decisions.overview(self.store, self.cfg, entregas=False)["decisoes"]

    # Comando

    def test_the_recorded_decision_reaches_the_screen_with_its_fields(self):
        key = self.record(se_nao="O guia antigo continua no site.", prazo="2027-01-10")
        item, = self.found()
        self.assertEqual(item["chave"], key)
        self.assertEqual(item["campos"], dict(GOOD, se_nao="O guia antigo continua no site.", prazo="2027-01-10"))
        self.assertEqual((item["texto"], item["recomendacao"], item["prazo"], item["origem"]),
                         (GOOD["pergunta"], GOOD["recomendacao"], "2027-01-10", "chat"))
        self.assertIn("local_1", item["link"])

    def test_every_problem_comes_in_one_refusal(self):
        error = self.command("gravar", code=1, pergunta="Publico? Ou espero a lista abaixo?", sobre="x" * 201, se_sim="Fecha a @12.",
                             prazo="amanhã", tarefa="@999")["error"]
        for part in ("--pergunta é uma frase só", '--pergunta diz "abaixo"', "--sobre tem 201 caracteres, e o limite é 200",
                     "falta --recomendacao", "--se-sim cita um código sem o nome", "--prazo é AAAA-MM-DD", "--tarefa não existe"):
            self.assertIn(part, error)
        self.assertEqual(self.found(), [])

    def test_named_code_and_a_limit_in_numbers_are_accepted(self):
        self.record(sobre="Fecha a chave nova (@12) e deixa o gasto abaixo de 2%.")

    def test_only_the_listed_fronts_record(self):
        self.chat(2, "P: oi")
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID=B):
            self.assertIn("desligado", self.command("gravar", code=1, **GOOD)["error"])
        self.record()
        self.say("**Você decide:** " + GOOD["pergunta"], kind=None)
        self.turn_on()
        item, = self.found()  # desligado, volta a leitura do chat
        self.assertNotIn("campos", item)

    def test_count_has_no_text(self):
        self.record()
        self.command("gravar", code=1, pergunta="Guia?")
        counts = self.command("contagem")
        self.assertEqual({key: counts[key] for key in ("gravadas", "recusadas", "avisos")}, dict(gravadas=1, recusadas=1, avisos=0))
        self.assertEqual(sum(day["gravadas"] for day in counts["dias"].values()), 1)
        self.assertNotIn("uia", json.dumps(counts))

    # Tela

    def test_the_same_question_in_the_chat_appears_once(self):
        self.record()
        self.say("Revisei tudo.\n\n**Você decide:** se o guia sai hoje. Recomendo que sim.", kind=None)  # outras palavras, mesma rodada
        self.assertEqual(len(self.found()), 1)
        self.say("Terminei minha parte.", kind="peer")
        self.say("Recebi.\n\n**Você decide:** " + GOOD["pergunta"], kind=None)  # outra rodada, mesmo texto
        item, = self.found()
        self.assertIn("campos", item)

    def test_another_question_of_a_later_turn_is_not_hidden(self):
        self.record()
        self.say("Pronto.\n\n**Você decide:** " + GOOD["pergunta"], kind=None)
        self.say("Terminei minha parte.", kind="peer")
        self.say("Recebi.\n\nTroco também a cor do botão?", kind=None)
        self.assertEqual(sorted(item["texto"] for item in self.found()), [GOOD["pergunta"], "Troco também a cor do botão?"])

    def test_a_record_of_a_later_turn_does_not_hide_the_earlier_question(self):
        self.say("Pronto.\n\nTroco a cor do botão?", kind=None)
        self.say("Terminei minha parte.", kind="peer")
        self.record()
        self.say("Gravei a decisão.", kind=None)
        self.assertEqual(sorted(item["texto"] for item in self.found()), [GOOD["pergunta"], "Troco a cor do botão?"])

    def test_only_the_person_closes_it(self):
        self.record()
        self.say("Pode publicar.", kind="peer")
        self.say("<task-notification>fim</task-notification>", kind="task-notification")
        self.assertEqual(len(self.found()), 1)
        self.say("texto sem origem", kind="")
        self.assertEqual(len(self.found()), 1)
        self.say("pode")
        self.assertEqual(self.found(), [])

    def maybe(self, now=None):
        return decisions.overview(self.store, self.cfg, now, entregas=False)["talvez_resolvidas"]

    def test_an_answer_about_one_decision_does_not_lose_the_other(self):
        first, second = self.record(), self.record(pergunta="Troco a cor do botão?")
        self.assertEqual(self.maybe(), [])
        self.say("pode publicar o guia")
        self.assertEqual(self.found(), [])
        kept = {item["chave"]: item for item in self.maybe()}
        self.assertEqual(set(kept), {first, second})
        self.assertEqual(kept[second]["campos"]["pergunta"], "Troco a cor do botão?")
        self.assertIsNotNone(decisions.rounds._moment(kept[second]["mensagem_em"]))
        self.command("retirar", first)
        self.say("Publiquei.\n\n**Você decide:** Troco a cor do botão?", kind=None)  # só no chat: continua uma vez só
        self.assertEqual(([item["texto"] for item in self.found()], self.maybe()), (["Troco a cor do botão?"], []))
        self.assertEqual(self.stop("**Você decide:** Troco a cor do botão?"), "")  # o hook não cobra a regravação
        self.assertEqual(self.record(pergunta="Troco a cor do botão?"), second)
        self.assertEqual(([item["chave"] for item in self.found()], self.maybe()), ([second], []))

    def test_what_may_be_solved_leaves_when_replaced_marked_or_after_three_days(self):
        first, second = self.record(), self.record(pergunta="Troco a cor do botão?")
        self.say("pode")
        now = datetime.datetime.now().astimezone()
        self.assertEqual(len(self.maybe(now + datetime.timedelta(days=2))), 2)
        self.assertEqual(self.maybe(now + datetime.timedelta(days=3, minutes=1)), [])
        self.record("--no-lugar", first, pergunta="Publico o guia novo amanhã?")
        self.assertEqual([item["chave"] for item in self.maybe()], [second])
        decisions.handle(self.store, dict(chave=second, marca="resolvida"))
        self.assertEqual(self.maybe(), [])

    def test_withdrawn_or_replaced_leaves_and_does_not_return_from_the_chat(self):
        first = self.record()
        self.say("Pronto.\n\n**Você decide:** " + GOOD["pergunta"], kind=None)
        second = self.record("--no-lugar", first, pergunta="Publico o guia novo amanhã?")
        self.assertEqual([item["chave"] for item in self.found()], [second])
        self.command("retirar", second)
        self.assertEqual(self.found(), [])

    def test_the_app_changing_the_conversation_id_keeps_one_decision(self):
        first, other = self.record(), self.record(pergunta="Troco a cor do botão?")
        new = base.CHAT % 3
        self.chat(3, "P: arrume o guia")
        self.app(1, sessionId="local_1", cliSessionId=new, priorCliSessionIds=[A])
        self.assertEqual({item["chave"] for item in self.found()}, {first, other})
        self.assertEqual(self.stop("**Você decide:** " + GOOD["pergunta"], chat=new), "")
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID=new):
            again = self.record()
        self.assertEqual({item["chave"]: item["chat"]["conversa"] for item in self.found()}, {again: new, other: new})
        self.command("retirar", again)
        self.assertEqual([item["chave"] for item in self.found()], [other])
        self.say("pode", conversation=new)
        self.assertEqual((self.found(), [item["chave"] for item in self.maybe()]), ([], [other]))

    def test_recording_again_a_discarded_question_opens_it_only_after_the_person_speaks(self):
        key = self.record()
        decisions.handle(self.store, dict(chave=key, marca="descartada"), machine="casa")
        self.say("Terminei minha parte.", kind="peer")
        self.assertEqual(self.record(), key)
        self.assertEqual([item["marca"] for item in self.found()], ["descartada"])
        self.say("faça o próximo")
        self.assertEqual(self.record(), key)
        self.assertEqual([(item["chave"], item["marca"]) for item in self.found()], [(key, None)])

    def test_an_answer_given_before_the_id_changed_still_counts(self):
        key = self.record()
        self.say("pode")
        self.chat(3, "P: arrume o guia")
        self.app(1, sessionId="local_1", cliSessionId=base.CHAT % 3, priorCliSessionIds=[A])
        self.assertEqual((self.found(), [item["chave"] for item in self.maybe()]), ([], [key]))

    def test_the_same_decision_recorded_before_the_app_told_the_new_id_is_one(self):
        self.record()
        self.chat(3, "P: arrume o guia")
        new, agent = base.CHAT % 3, agents.find_chat(self.store, "claude", A)
        agent["chats"].append(dict(agent["chats"][0], conversa=new))
        agents.save(self.store, agent)
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID=new):
            again = self.record()
        self.app(1, sessionId="local_1", cliSessionId=new, priorCliSessionIds=[A])
        self.assertEqual([item["chave"] for item in self.found()], [again])
        self.command("retirar", again)
        self.assertEqual(self.found(), [])

    def test_two_real_chats_keep_the_same_question_apart(self):
        self.turn_on("+Tasks", "+Docs")
        self.chat(2, "P: oi")
        first = self.record()
        self.app(1, sessionId="local_1")
        self.app(2, sessionId="local_2", priorCliSessionIds=[A])  # o aplicativo cita como anterior a conversa que é de outro chat
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID=B):
            second = self.record()
        self.assertEqual({item["chave"] for item in self.found()}, {first, second})
        self.command("retirar", second)
        self.assertEqual([item["chave"] for item in self.found()], [first])

    def test_withdrawing_brings_back_the_other_question_of_the_same_answer(self):
        for text in ("Troco a cor do botão?", "**Você decide:** " + GOOD["pergunta"] + "\n\nTroco a cor do botão?"):
            self.chat(1, "P: arrume o guia")
            self.say("Continue.", kind="peer")
            key = self.record()
            self.say("Pronto.\n\n" + text, kind=None)
            self.assertEqual([item["chave"] for item in self.found()], [key])
            self.command("retirar", key)
            self.assertEqual([item["texto"] for item in self.found()], ["Troco a cor do botão?"], text)

    def test_a_broken_item_does_not_stop_the_reading(self):
        key = self.record()
        path = self.store.root / recorded.PATH
        data = json.loads(path.read_text(encoding="utf-8"))
        good = data["itens"][0]
        data["itens"] = ["texto", None, {k: v for k, v in good.items() if k != "conversa"}, dict(good, gravada="ontem"), dict(good, posicao=None),
                         dict(good, encerrada=5), good]
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual([item["chave"] for item in self.found()], [key])
        self.command("retirar", key)
        self.assertEqual(self.found(), [])

    def test_the_recorded_decision_belongs_to_the_person_and_not_to_a_coordinator(self):
        self.record()
        with patch("tasks_runtime.waiting.coordinators", return_value=lambda *_: "$9@casa · +Docs"):
            self.assertNotIn("coordenador", self.found()[0])

    # Hook

    def stop(self, message, chat=A, **extra):
        payload = dict(session_id=chat, cwd=str(self.home), hook_event_name="Stop", last_assistant_message=message, **extra)
        with patch.object(hook, "host", return_value="claude"), patch.object(hook, "tasks_schedule_moves"), \
                patch("tasks_runtime.capture.stop"), patch.object(hook, "publish_automatic"):
            return hook.run(payload).get("hookSpecificOutput", {}).get("additionalContext", "")

    def test_the_filled_field_without_a_record_is_warned_once_per_turn(self):
        asks = "Pronto.\n\n**Você decide:** se publico o guia.\n\n**Próxima etapa:** esperar."
        self.assertIn("decisao gravar", self.stop(asks))
        self.assertEqual(self.stop(asks, stop_hook_active=True), "")  # sem laço
        self.assertIn("decisao gravar", self.stop(asks))  # outra rodada
        self.assertEqual(self.command("contagem")["avisos"], 2)
        self.record()
        self.assertEqual(self.stop(asks), "")
        self.assertIn("decisao gravar", self.stop(asks))  # a gravação é da rodada anterior e a pergunta é outra
        self.assertEqual(self.stop("**Você decide:** " + GOOD["pergunta"]), "")  # segue aberta: não pede de novo

    def test_only_the_explicit_field_of_a_listed_front_warns(self):
        for message in ("Pronto.\n\nPosso publicar?", "**Você decide:** nada por agora.", "**Espera você:** aprovar a cor.", "Você decide se publico."):
            self.assertEqual(self.stop(message), "", message)
        self.assertEqual(self.stop("**Você decide:** se publico.", chat=B), "")
        self.turn_on()
        self.assertEqual(self.stop("**Você decide:** se publico."), "")

    # Resposta inteira

    def test_the_whole_answer_needs_the_token_and_respects_the_company_rule(self):
        key = self.record()
        whole = "Revisei tudo.\n\n" + "Detalhe. " * 300 + "\n\n**Você decide:** " + GOOD["pergunta"]
        self.say(whole, kind=None)
        self.say("Terminei minha parte.", kind="peer")
        self.say("Recebi.", kind=None)
        srv = server.make_server(self.store, self.cfg, port=0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def get(token, key=key):
            request = urllib.request.Request("http://127.0.0.1:%d/api/decisoes/%s" % (srv.server_address[1], key), headers={"X-YABook-Token": token})
            try:
                with urllib.request.urlopen(request) as response:
                    return response.status, json.load(response)
            except urllib.error.HTTPError as error:
                error.close()
                return error.code, {}

        token = srv.RequestHandlerClass.token
        self.assertEqual(get("errado")[0], 403)
        since = next(item for item in decisions.overview(self.store, self.cfg)["decisoes"] if item["chave"] == key)["espera_desde"]
        self.assertEqual(get(token), (200, dict(chave=key, texto=whole.strip(), espera_desde=since)))
        self.assertEqual(get(token, "0" * 16)[0], 404)
        self.store.terms = ["Detalhe"]
        self.assertEqual(get(token)[0], 404)
        self.cfg["machine"] = "trabalho"
        self.assertEqual(get(token)[0], 200)


if __name__ == "__main__":
    unittest.main()
