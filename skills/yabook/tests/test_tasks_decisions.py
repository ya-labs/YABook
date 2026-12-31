"""Caixa de decisões: o que sai do fim dos chats, dos cards e da fila, com histórico e aplicativo falsos."""
import datetime
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks as cli
from tasks_runtime import agents as cli_agents, capture, decisions, events, fronts
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

CHAT = "11111111-2222-4333-8444-%012d"
NOW = datetime.datetime.now().astimezone()


class DecisionTextTest(unittest.TestCase):
    def test_reads_the_field_and_the_closing_question(self):
        card = "Pronto.\n\n- **Resultado:** feito.\n- **Você decide:** se publico hoje. Recomendo que sim.\n- **Próxima etapa:** esperar."
        self.assertEqual(decisions.decision(card), dict(texto="Se publico hoje.", recomendacao="Recomendo que sim."))
        self.assertEqual(decisions.decision("Terminei.\n\nRecomendo publicar.\n\nPosso **publicar** a versão?"),
                         dict(texto="Posso publicar a versão?", recomendacao="Recomendo publicar."))

    def test_the_closing_question_is_shown_alone_and_the_key_does_not_change(self):
        card = ("Terminei a revisão.\n\n- **Andando:** a medição de outro assunto.\n- **Espera você:** a pergunta abaixo. "
                "Recomendo que sim.\n\nPosso publicar o guia novo?")
        found = decisions.decision(card)
        self.assertEqual((found["texto"], found["recomendacao"]), ("Posso publicar o guia novo?", "Recomendo que sim."))
        self.assertIn("A pergunta abaixo.", found["antes"])
        twice = "**Você decide:** se troco a cor do botão.\n\nTroco a cor do botão?"
        self.assertEqual(decisions.decision(twice)["texto"], "Troco a cor do botão?")

    def test_without_a_question_paragraph_the_field_stays_as_it_is(self):
        card = "**Você decide:** se escrevo o roteiro na segunda e se abro a sala.\n\n**Próxima etapa:** fim."
        self.assertEqual(decisions.decision(card),
                         dict(texto="Se escrevo o roteiro na segunda e se abro a sala.", recomendacao=""))

    def test_nothing_to_decide(self):
        for text in ("Pronto. Quer ver?\n\nEstá tudo salvo.", "**Você decide:** nada por agora.\n\n**Próxima etapa:** fim.", "", None):
            self.assertIsNone(decisions.decision(text), text)

    def test_a_recommendation_about_something_else_is_not_used(self):
        text = "Recomendo trocar o índice.\n\nMedi os três jeitos.\n\nPosso rodar o teste?"
        self.assertEqual(decisions.decision(text)["recomendacao"], "")

    def test_card_shows_the_question_in_one_sentence(self):
        self.assertEqual(decisions._short("O teste gasta 1% da semana.\nQuer que eu rode agora?"), "Quer que eu rode agora?")
        self.assertEqual(decisions._short("Se corrijo as antigas. Falta ver o prazo."), "Se corrijo as antigas.")
        self.assertLessEqual(len(decisions._short("palavra " * 60)), decisions.SHORT + 1)

    def test_several_questions_stay_whole(self):
        text = "1) Troco a cor? Recomendo que sim. 2) Apago o antigo?"
        self.assertEqual(decisions.decision(text), dict(texto=text, recomendacao=""))


    def test_both_fields_and_a_table_are_read(self):
        table = "**Espera você:**\n\n| Item | Escolha |\n|---|---|\n| Cor | azul ou verde |\n\n**Próxima etapa:** fim."
        self.assertEqual(decisions.decision(table)["texto"], "Cor: azul ou verde")


class DecisionsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for item in (patch.object(Path, "home", return_value=self.home),
                     patch.dict(os.environ, dict(CLAUDE_CONFIG_DIR=str(self.home / ".claude"), CODEX_HOME=str(self.home / ".codex"))),
                     patch.object(decisions, "_app_folders", return_value=[self.home / "app"]),
                     patch.object(cli_agents, "app_folders", return_value=[self.home / "app"])):
            item.start()
            self.addCleanup(item.stop)
        for name in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID"):  # o chat que roda o teste não é autor de nada
            os.environ.pop(name, None)  # o patch.dict acima devolve no fim
        scaffold(self.home / "dados")
        self.store = TaskStore(self.home / "dados")
        self.cfg = dict(machine="casa", fila=str(self.home / "fila"))
        self.tasks = Tasks(self.store, self.cfg)
        decisions._found.clear()
        decisions._kinds.clear()

    def chat(self, number, *rows, entry="claude-desktop", days=0):
        """`rows`: "P: texto" da pessoa, "O: texto" de outra sessão e o resto do agente."""
        conversation, lines = CHAT % number, []
        for position, row in enumerate(rows):
            stamp = (NOW - datetime.timedelta(days=days, minutes=len(rows) - position)).isoformat()
            if row[:3] in ("P: ", "O: "):
                item = dict(type="user", origin=dict(kind="human" if row[0] == "P" else "peer"), message=dict(role="user", content=row[3:]),
                            isMeta=row[0] == "O")  # é assim que o Claude Code grava o recado de outra sessão
            else:
                item = dict(type="assistant", message=dict(role="assistant", stop_reason="end_turn", content=[dict(type="text", text=row)]))
            lines.append(json.dumps(dict(item, entrypoint=entry, timestamp=stamp), separators=(",", ":"), ensure_ascii=False))
        path = self.home / ".claude/projects/p" / (conversation + ".jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return conversation

    def app(self, number, **extra):
        path = self.home / ("app/claude-code-sessions/a/b/local_%d.json" % number)
        path.parent.mkdir(parents=True, exist_ok=True)
        record = dict(dict(cliSessionId=CHAT % number, title="Chat %d" % number), **extra)
        path.write_text(json.dumps(record), encoding="utf-8")

    def found(self):
        return decisions.overview(self.store, self.cfg)["decisoes"]

    def test_only_chats_of_a_front_the_orchestrator_and_front_cards_are_from_the_team(self):
        ours, loose = (self.tasks.add("issue", name)["id"] for name in ("Trocar o piso", "Lavar o carro"))
        agent = lambda number, card=None: cli_agents.reference(cli_agents.create(self.store, "claude", "casa", CHAT % number, card))
        coordinator, developer = agent(1), agent(2)
        fronts.define(self.store, "+Obra", agent=coordinator, developer=developer, plan=dict(cards=[ours]))
        agent(3, ours)  # sem nome na frente: entra pelo card em que trabalha
        agent(4, loose)
        titles = {6: cli_agents.ORCHESTRATOR_MARK + " Orquestrador"}
        for number, name in enumerate(("coordenador", "desenvolvedor", "pelo card", "agente sem frente", "avulso", "orquestrador"), 1):
            self.app(number, title=titles.get(number, name))
            self.chat(number, "P: oi", "Pronto.\n\nPosso seguir com %s?" % name)
        # o chat avulso trabalha num card da frente, e mesmo assim não é dela
        capture._session_file(self.store, CHAT % 5).parent.mkdir(parents=True, exist_ok=True)
        capture._session_file(self.store, CHAT % 5).write_text(json.dumps(dict(ativa=ours)), encoding="utf-8")
        for card, question in ((ours, "Qual piso?"), (loose, "Qual cera?")):
            self.tasks.edit(card, dict(aguardando="Você", proximo_passo=question))

        items = self.found()
        team = {item["chat"]["conversa"][-1]: item["equipe"] for item in items if item["chat"]}
        self.assertEqual(team, {"1": True, "2": True, "3": True, "4": False, "5": False, "6": True})
        self.assertEqual({item["texto"]: item["equipe"] for item in items if not item["chat"]}, {"Qual piso?": True, "Qual cera?": False})
        self.assertEqual(next(item["tarefa"] for item in items if item["chat"] and item["chat"]["conversa"] == CHAT % 5), ours)

    def test_a_card_question_and_the_front_of_the_card_it_is_about(self):
        card = self.tasks.add("issue", "Pintar o muro")["id"]
        fronts.define(self.store, "+Obra", plan=dict(cards=[card]))
        self.tasks.ask("Qual cor?", card)
        item, = self.found()
        self.assertEqual((item["texto"], item["equipe"], item["frente"]["nome"]), ("Qual cor?", True, "+Obra"))

    def test_a_card_wait_asked_by_a_loose_chat_and_the_repeated_one_keep_the_team(self):
        card = self.tasks.add("issue", "Pintar o muro")["id"]
        fronts.define(self.store, "+Obra", plan=dict(cards=[card]))
        self.app(1)
        self.chat(1, "P: oi", "Pronto.\n\nPosso pintar o muro?")
        capture._session_file(self.store, CHAT % 1).parent.mkdir(parents=True, exist_ok=True)
        capture._session_file(self.store, CHAT % 1).write_text(json.dumps(dict(ativa=card)), encoding="utf-8")
        item, = self.found()
        self.assertFalse(item["equipe"])
        self.tasks.edit(card, dict(aguardando="Você", proximo_passo="Posso pintar o muro?"))
        item, = self.found()  # a do card repete a do chat e sai: a que fica é da equipe
        self.assertEqual((item["origem"], item["equipe"], item["frente"]["nome"]), ("chat", True, "+Obra"))
        self.tasks.edit(card, dict(perguntado_por=dict(provedor="claude", conversa=CHAT % 2), proximo_passo="Qual tinta?"))
        self.assertEqual({item["texto"]: item["equipe"] for item in self.found()}, {"Posso pintar o muro?": False, "Qual tinta?": True})

    def test_the_coordinator_chat_that_changed_id_is_still_from_the_team(self):
        fronts.define(self.store, "+Obra", agent=cli_agents.reference(cli_agents.create(self.store, "claude", "casa", CHAT % 1, None)))
        self.app(1, cliSessionId=CHAT % 2, priorCliSessionIds=[CHAT % 1])
        self.chat(2, "P: oi", "Pronto.\n\nPosso publicar?")
        item, = self.found()
        self.assertTrue(item["equipe"])

    def test_the_same_question_asked_again_is_open_and_warns_again(self):
        self.app(1)
        watch, shown = self.watch()
        watch.tick()
        self.chat(1, "P: oi", "Pronto.\n\nPosso publicar?")
        watch.tick(), watch.tick()
        key = self.found()[0]["chave"]
        decisions.handle(self.store, dict(chave=key, marca="resolvida"))
        saved = decisions.state(self.store)
        saved[key]["quando"] = (NOW - datetime.timedelta(days=1)).isoformat()  # marcada antes da pergunta nova
        decisions.save_state(self.store, saved)
        item, = self.found()
        self.assertEqual((item["chave"], item["marca"]), (key, None))
        watch.tick(), watch.tick()
        self.assertEqual(len(shown), 2)

    def test_two_chats_without_card_keep_the_same_question_apart(self):
        for number in (1, 2):
            self.chat(number, "P: oi", "Pronto.\n\nPosso publicar?")
            self.app(number)
        with patch.object(decisions.authors, "find", return_value=None):
            self.assertEqual(sorted(item["nome"] for item in self.found()), ["Chat 1", "Chat 2"])

    def test_card_question_says_which_chat_asked(self):
        self.app(1)
        agent = cli_agents.ensure(self.store, "claude", "casa", CHAT % 1, None)
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID=CHAT % 1):
            self.ask("Cores", "Qual cor usar?")
        self.ask("Datas", "Qual dia?")
        found = {item["tarefa_titulo"]: item for item in self.found()}
        asked, unknown = found["Cores"], found["Datas"]
        self.assertEqual((asked["chat"]["conversa"], asked["autor"]), (CHAT % 1, cli_agents.reference(agent)))
        self.assertIn("local_1", asked["link"])
        self.assertEqual((unknown["chat"], unknown["autor"], unknown["link"]), (None, None, None))
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID=CHAT % 1):
            board = Tasks(self.store, self.cfg["tasks"] if "tasks" in self.cfg else self.cfg, origem="quadro")
            board.edit(asked["tarefa"], dict(proximo_passo="Qual cor, afinal?"))
        self.assertEqual(self.store.get(asked["tarefa"])["data"]["perguntado_por"]["conversa"], CHAT % 1)

    def test_the_pr_of_one_branch_does_not_hide_the_delivery_of_another(self):
        started = "Desenvolvimento iniciado na branch 12-menu-a.\nDesenvolvimento iniciado na branch 12-menu-b.\n"
        merged = "- 2099-01-01 10:00 — Integrado no PR org/loja#7.\n"
        self.assertFalse(decisions._integrated("12-menu-b", 0, [started + merged]))
        self.assertTrue(decisions._integrated("12-menu-a", 0, ["Desenvolvimento iniciado na branch 12-menu-a.\n" + merged]))
        named = started + "- 2099-01-01 10:00 — Integrado no PR org/loja#7 (branch 12-menu-a).\n"
        self.assertEqual((decisions._integrated("12-menu-a", 0, [named]), decisions._integrated("12-menu-b", 0, [named])), (True, False))

    def test_delivery_is_not_linked_to_a_card_of_another_repository(self):
        index = dict(c=dict(id="c", numero=12, coluna="andamento", issue=["org/loja#12"]))
        self.assertEqual(decisions._task_of("12-menu", index, {"site"}), {})
        self.assertEqual(decisions._task_of("12-menu", index, {"loja", "copia"})["id"], "c")

    def test_marking_before_the_first_round_does_not_warn_the_old_ones(self):
        self.ask("Antiga", "Qual cor usar?")
        self.ask("Antiga 2", "Qual dia?")
        watch, shown = self.watch()
        decisions.handle(self.store, dict(chave=self.found()[0]["chave"], marca="depois"))
        watch.tick(), watch.tick()
        self.assertEqual(shown, [])
        self.ask("Nova", "Qual nome?")
        watch.tick(), watch.tick()
        self.assertEqual(len(shown), 1)

    def test_one_search_at_a_time_and_a_retry_reads_only_what_changed(self):
        from tasks_runtime import authors
        authors._known.clear()
        started, release = [], threading.Event()

        def slow(words, until, skip=(), since=0):
            started.append((words[0], since))
            release.wait(5)

        with patch.object(authors, "search", slow):
            authors.find(["um"], 1000), authors.find(["dois"], 1000)
            time.sleep(0.2)
            self.assertEqual([word for word, _ in started], ["um"])
            release.set()
            time.sleep(0.2)
            with patch.object(authors, "RETRY", 0):
                authors.find(["um"], 1000)
                time.sleep(0.2)
        self.assertEqual(started[-1][0], "um")
        self.assertGreater(started[-1][1], 0)

    def test_failing_to_read_the_marks_does_not_erase_them(self):
        self.ask("Antiga", "Qual cor usar?")
        watch, shown = self.watch()
        watch.tick()
        key = self.found()[0]["chave"]
        decisions.handle(self.store, dict(chave=key, marca="depois"))
        file, real = self.store.root / decisions.STATE, Path.read_text
        before = real(file, encoding="utf-8")

        def locked(path, *args, **kwargs):
            if path == file:
                raise PermissionError("em uso")
            return real(path, *args, **kwargs)

        with patch.object(Path, "read_text", locked):
            self.assertEqual(len(self.found()), 1)
            with self.assertRaises(OSError):
                watch.tick()
            with self.assertRaises(OSError):
                decisions.handle(self.store, dict(chave=key, marca=None))
        self.assertEqual(real(file, encoding="utf-8"), before)

    def test_chat_waits_until_it_has_a_new_turn(self):
        self.chat(1, "P: arrume", "Pronto.\n\nPosso publicar?")
        self.app(1)
        item, = self.found()
        self.assertEqual((item["origem"], item["texto"], item["nome"], item["link"]),
                         ("chat", "Posso publicar?", "Chat 1", "claude://code/continue?session=local_1"))
        for turn in (("P: pode",), ("P: pode", "Publicado."), ("**Espera você:** nada.",)):
            self.chat(1, "P: arrume", "Pronto.\n\nPosso publicar?", *turn)  # com o turno aberto, já não espera
            self.assertEqual(self.found(), [], turn)
        # Recado de outra sessão, aviso automático e resposta sem campo não tiram a pergunta.
        for turn in (("O: a pessoa liberou",), ("O: a pessoa liberou", "Anotado."), ("Terminei os testes.",)):
            self.chat(1, "P: arrume", "Pronto.\n\nPosso publicar?", *turn)
            self.assertEqual([item["texto"] for item in self.found()], ["Posso publicar?"], turn)
        self.chat(1, "P: arrume", "Pronto.\n\nPosso publicar?", "O: mude a cor", "Mudei.\n\nPosso publicar agora?")
        self.assertEqual([item["texto"] for item in self.found()], ["Posso publicar agora?"])

    def test_a_reminder_keeps_the_question_that_was_first_asked(self):
        self.chat(1, "P: arrume", "Posso publicar?", "O: e a\u00ed?", "**Espera voc\u00ea:** a publica\u00e7\u00e3o de antes.")
        self.app(1)
        item, = self.found()
        self.assertEqual((item["texto"], item["original"]["texto"]), ("A publica\u00e7\u00e3o de antes.", "Posso publicar?"))
        self.chat(1, "P: arrume", "Posso publicar?", "P: depois", "**Espera voc\u00ea:** escolher a cor.")
        self.assertNotIn("original", self.found()[0])

    def test_automatic_archived_fork_and_old_chats_stay_out(self):
        self.chat(1, "P: rode", "Posso seguir?", entry="sdk-cli")
        self.chat(2, "P: rode", "Posso seguir?")
        self.app(2, isArchived=True)
        self.chat(3, "P: rode", "Posso seguir?", days=30)
        self.app(3)
        self.chat(4, "P: rode", "Posso seguir?")
        self.app(4, forkedFromSessionId="local_9")
        self.chat(5, "P: rode", "Posso seguir?")  # histórico que o chat 6 deixou para trás
        self.app(6, priorCliSessionIds=[CHAT % 5])
        self.chat(7, "P: rode", "Posso seguir?")  # apagado no aplicativo
        self.assertEqual(self.found(), [])

    def test_cards_and_queue_enter_once_and_leave_when_solved(self):
        task = self.add("Trocar a vitrine")
        self.tasks.edit(task, dict(aguardando="Você", proximo_passo="Qual cor usar? Recomendo azul."))
        other = self.add("Entregar a loja")
        self.tasks.edit(other, dict(aguardando="Transportadora"))
        folder = self.home / "fila"
        folder.mkdir()
        number = self.store.get(task)["data"]["numero"]
        jobs = [dict(id="a", titulo="Vitrine", card=number, situacao="espera ok", detalhe="Qual cor usar? Recomendo azul."),
                dict(id="b", titulo="Solto", situacao="espera ok", detalhe="Posso repetir?")]
        (folder / "situacao.json").write_text(json.dumps(dict(trabalhos=jobs)), encoding="utf-8")
        found = {item["origem"]: item for item in self.found()}
        self.assertEqual(len(self.found()), 2)  # a mesma pergunta do card não se repete na fila
        self.assertEqual((found["card"]["texto"], found["card"]["recomendacao"], found["card"]["tarefa"]), ("Qual cor usar?", "Recomendo azul.", task))
        self.assertEqual((found["fila"]["texto"], found["fila"]["nome"]), ("Posso repetir?", "Solto"))
        self.tasks.edit(task, dict(aguardando=None))
        (folder / "situacao.json").write_text(json.dumps(dict(trabalhos=[])), encoding="utf-8")
        self.assertEqual(self.found(), [])

    def watch(self):
        from tasks_runtime import accounts, decision_alert, waiting
        shown = []
        overview = decisions.overview
        for item in (patch.object(accounts, "notify", lambda text, title, link: shown.append((title, text, link)) or True),
                     patch.object(waiting, "young", return_value=False),  # os 10 minutos são provados em test_tasks_waiting
                     patch.object(decisions, "overview", lambda store, cfg: overview(store, cfg, NOW))):
            item.start()
            self.addCleanup(item.stop)
        return decision_alert.Watch(self.store, self.cfg, "http://127.0.0.1:1/"), shown

    def ask(self, title, question):
        task = self.add(title)
        self.tasks.edit(task, dict(aguardando="Você", proximo_passo=question))
        return task

    def test_alert_only_for_new_decisions_and_never_twice(self):
        self.ask("Antiga", "Qual cor usar?")
        watch, shown = self.watch()
        watch.tick(), watch.tick()
        self.assertEqual(shown, [])  # já existia quando o aviso foi ligado
        self.app(1)
        self.chat(1, "P: arrume", "Pronto.\n\nPosso publicar?")
        before = watch.mark
        watch.tick()
        self.assertNotEqual(watch.mark, before)  # o número do menu muda já
        self.assertEqual(shown, [])
        watch.tick()
        key = next(item["chave"] for item in decisions.overview(self.store, self.cfg)["decisoes"] if item["origem"] == "chat")
        self.assertEqual(shown, [("Decisão: Chat 1", "Posso publicar?", "http://127.0.0.1:1/?decisao=%s#perguntas" % key)])
        watch.tick()
        again = type(watch)(self.store, self.cfg, watch.url)  # quadro reiniciado
        again.tick(), again.tick()
        self.assertEqual(len(shown), 1)

    def whole(self):
        found = self.found()
        return decisions.answer(self.store, self.cfg, found, found[0]["chave"])

    def test_the_same_question_asked_again_makes_the_screen_read_again(self):
        self.app(1)
        self.chat(1, "P: arrume", "Texto velho.\n\nPosso publicar?", days=1)
        self.assertEqual(self.whole()["texto"], "Texto velho.\n\nPosso publicar?")
        before = self.whole()["espera_desde"]
        watch, shown = self.watch()
        reads = []
        watch.changed = lambda: reads.append(1)
        watch.tick(), watch.tick()
        key = self.found()[0]["chave"]
        self.assertEqual(reads, [])
        self.chat(1, "P: ainda não", "Texto novo.\n\nPosso publicar?")
        watch.tick(), watch.tick()
        self.assertEqual(self.found()[0]["chave"], key)  # a chave se repete: só a hora mostra que é outra
        self.assertNotEqual(self.whole()["espera_desde"], before)  # é por aqui que o painel sabe que a resposta é de outra
        self.assertEqual(reads, [1])
        self.assertEqual(shown, [])

    def test_alert_joins_decisions_and_skips_the_answered_one(self):
        watch, shown = self.watch()
        watch.tick()
        first = self.ask("Vitrine", "Qual cor usar?")
        watch.tick()
        self.ask("Loja", "Qual dia abrir?")
        watch.tick()
        self.assertEqual([(title, sorted(text.split("\n"))) for title, text, _ in shown], [("2 decisões esperam por você", ["Loja", "Vitrine"])])
        third = self.ask("Rápida", "Posso seguir?")
        watch.tick()
        self.tasks.edit(third, dict(aguardando=None))  # respondida antes do aviso
        watch.tick(), watch.tick()
        self.assertEqual(len(shown), 1)
        self.cfg["avisar_decisoes"] = False
        self.tasks.edit(first, dict(proximo_passo="Outra pergunta?"))
        watch.tick(), watch.tick()
        self.assertEqual(len(shown), 1)

    def test_finished_work_not_published_becomes_a_card(self):
        self.app(1, originCwd="C:/loja", workedBranches=["vitrine"], lastActivityAt=10 ** 13)
        item = dict(repositorio="loja", nomes=["vitrine"], assunto="feat(site): trocar a vitrine", em=int(NOW.timestamp()))
        with patch.object(decisions.unpublished, "overview", return_value=[item]), patch.object(decisions.authors, "find", return_value=None):
            found, = self.found()
            self.assertEqual((found["origem"], found["resumo"], found["nome"]), ("entrega", "Trocar a vitrine", "Chat 1"))
            self.assertTrue(found["link"].endswith("local_1"), found["link"])
            watch, shown = self.watch()
            watch.tick()
            item["nomes"] = ["nova-vitrine"]
            task = self.add("Vitrine nova")
            self.tasks.edit(task, dict(proximo_passo="Conferir a branch nova-vitrine.", prazo="2026-12-28"))
            watch.tick(), watch.tick()
            self.assertEqual(shown, [])  # trabalho local não avisa
            found, = self.found()
            self.assertEqual((found["tarefa"], found["tarefa_titulo"], found["prazo"]), (task, "Vitrine nova", "2026-12-28"))

    def test_answered_elsewhere_leaves_with_who_and_when_and_comes_back(self):
        self.chat(1, "P: arrume", "Pronto.\n\nPosso publicar?")
        self.app(1)
        item, = self.found()
        decisions.handle(self.store, dict(chave=item["chave"], marca="resolvida"), by="$1@casa")
        entry = decisions.state(self.store)[item["chave"]]
        self.assertEqual((self.found()[0]["marca"], entry["por"]), ("resolvida", "$1@casa"))
        self.assertIn("quando", entry)
        decisions.handle(self.store, dict(chave=item["chave"], marca=None))
        self.assertIsNone(self.found()[0]["marca"])
        self.assertNotIn("por", decisions.state(self.store)[item["chave"]])

    def test_answer_command_lists_marks_and_undoes(self):
        self.chat(1, "P: arrume", "Pronto.\n\nPosso publicar?")
        self.app(1)
        config = self.home / "config.json"
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.store.root), machine="casa", fila=self.cfg["fila"]))), encoding="utf-8")

        def run(*args):
            output = io.StringIO()
            with patch("tasks_runtime.sync_worker.schedule"), patch.object(cli_agents, "caller", return_value={}), redirect_stdout(output):
                self.assertEqual(cli.main(["--config", str(config), "answer", *args]), 0, output.getvalue())
            return output.getvalue()

        key = self.found()[0]["chave"]
        self.assertIn(key, run())
        run(key)
        self.assertEqual(self.found()[0]["marca"], "resolvida")
        run(key, "--desfazer")
        self.assertIsNone(self.found()[0]["marca"])

    def test_delivery_with_merged_pull_request_after_the_last_commit_leaves(self):
        item = dict(repositorio="loja", nomes=["9-vitrine"], assunto="feat: vitrine", em=int(NOW.timestamp()) - 3600)
        task = self.add("Vitrine")
        path = self.store.root / "tarefas" / (task + ".md")
        with patch.object(decisions.unpublished, "overview", return_value=[item]), patch.object(decisions.authors, "find", return_value=None):
            text = path.read_text(encoding="utf-8")
            for line, waiting in (("Branch 9-vitrine.\n- 2000-01-01 10:00 — Integrado no PR #9.", 1),  # PR antigo, de outro trabalho
                                  ("- 2099-01-01 10:00 — Integrado no PR #10.", 1),  # o card não cita esta branch
                                  ("Branch 9-vitrine.\n- 2099-01-01 10:00 — Integrado no PR #11.", 0)):
                path.write_text(text + "\n" + line + "\n", encoding="utf-8")
                self.assertEqual(len(self.found()), waiting, line)

    def test_branch_number_points_to_the_issue_and_then_to_the_open_card(self):
        by_card, by_issue = self.add("Pelo número"), self.add("Pela issue")
        index = {task: self.store.get(task)["data"] for task in (by_card, by_issue)}
        number = index[by_card]["numero"]
        branch = "claude/%d-cores" % number
        self.assertEqual(decisions._task_of(branch, index)["id"], by_card)
        index[by_issue]["issue"] = ["dono/repo#%d" % number]
        self.assertEqual(decisions._task_of(branch, index)["id"], by_issue)
        index[by_issue].pop("issue")
        index[by_card]["coluna"] = "concluido"
        self.assertEqual(decisions._task_of(branch, index), {})

    def test_prototype_and_draft_branches_are_not_deliveries(self):
        items = [dict(repositorio="loja", nomes=[name], assunto="feat: " + name, em=int(NOW.timestamp()) - 3600)
                 for name in ("9-prototipo-tela", "claude/rascunho-da-tela", "rascunhos-salvos")]
        with patch.object(decisions.unpublished, "overview", return_value=items), patch.object(decisions.authors, "find", return_value=None):
            self.assertEqual([item["texto"].splitlines()[1] for item in self.found()], ["Branch rascunhos-salvos."])

    def test_answers_at_once_while_deliveries_are_being_checked(self):
        self.chat(1, "P: arrume", "Pronto.\n\nPosso publicar?")
        self.app(1)
        with patch.object(decisions.unpublished, "overview", return_value=None):
            found = decisions.overview(self.store, self.cfg, wait=False)
        self.assertEqual((found["conferindo"], [item["origem"] for item in found["decisoes"]]), (True, ["chat"]))

    def test_archived_card_is_neither_a_decision_nor_the_card_of_a_branch(self):
        task = self.add("Guardada")
        self.tasks.edit(task, dict(aguardando="Você", proximo_passo="Escolha a cor."))
        self.assertEqual([item["origem"] for item in self.found()], ["card"])
        index = {task: dict(self.store.get(task)["data"], coluna="arquivado")}
        self.assertEqual(list(decisions._cards(index, {})), [])
        self.assertEqual(decisions._task_of("%d-cores" % index[task]["numero"], index), {})

    def test_author_is_the_chat_that_ran_the_commit(self):
        from tasks_runtime import authors
        command = 'git commit -m "feat: trocar \\"a\\" vitrine"'.replace('\\"', '"')
        for number, minute, text in ((1, 5, "git log"), (2, 3, command), (3, 9, command), (4, 1, command)):
            self.chat(number, "P: faça")
            row = dict(type="assistant", timestamp="2026-12-25T10:%02d:00Z" % minute, message=dict(content=[dict(type="tool_use", input=dict(command=text))]))
            with (self.home / ".claude/projects/p" / (CHAT % number + ".jsonl")).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n")
        words, made = ('feat: trocar "a" vitrine', " commit"), decisions.rounds._moment("2026-12-25T10:04:00Z").timestamp()
        self.assertEqual(authors.search(words, made, skip=[CHAT % 4]), CHAT % 2)  # o último antes do commit, não quem repetiu depois
        self.assertIsNone(authors.search(words, made + 9000))
        self.assertIsNone(authors.search(("feat: outra coisa", " commit"), made))

    def test_old_history_points_to_the_chat_of_today_and_the_compass_marks_the_orchestrator(self):
        from tasks_runtime import authors
        app = {"velho": dict(fora=True, atual="novo"), "copia": dict(fora=True, fork=True), "novo": dict(titulo="\U0001F9ED $6")}
        with patch.object(authors, "find", return_value="velho") as find:
            self.assertEqual(authors.chat(app, ("a",), 1), "novo")
            self.assertEqual(find.call_args[0][2], ["copia"])
        for agent in (dict(numero=6), None):  # sem agente no Tasks, vale o número do nome
            found = authors.identity({}, agent, app["novo"])
            self.assertEqual((found["papel"], found["numero"]), ("orquestrador", 6))
        self.assertIsNone(authors.identity({}, None, app["copia"]))

    def test_decision_of_a_chat_without_agent_carries_the_orchestrator_label(self):
        self.chat(1, "P: planeje", "Posso publicar?")
        self.app(1, title="\U0001F9ED $6 Orquestrador")
        item, = self.found()
        self.assertEqual((item["frente"]["papel"], item["frente"]["numero"], item["nome"]), ("orquestrador", 6, "$6 Orquestrador"))

        self.chat(2, "P: planeje", "Posso apagar?", entry="cli")  # terminal ou VS Code: o título só está no histórico
        with (self.home / ".claude/projects/p" / (CHAT % 2 + ".jsonl")).open("a", encoding="utf-8") as history:
            history.write('{"type":"custom-title","customTitle":"\\ud83e\\udded $7 Orquestrador"}\n')
        labels = {item["nome"]: item["frente"]["papel"] for item in self.found()}
        self.assertEqual(labels, {"$6 Orquestrador": "orquestrador", "$7 Orquestrador": "orquestrador"})

    def test_heart_ball_and_compass_marks_leave_the_chat_name(self):
        from chat_title import plain_title
        marks = "\U0001F499 \U0001F49A \U0001FA77 \U0001F49C \U0001FA75 \u2764 \U0001FA76 \U0001F90D \U0001F90E \U0001F534 \U0001F9ED".split()
        for mark in marks:
            for variant in (mark, mark + "\uFE0F"):
                self.assertEqual(plain_title(variant + " $58 Tasks"), "$58 Tasks", ascii(variant))
        self.assertEqual(plain_title("\U0001F49C"), "\U0001F49C")

    def test_any_front_emoji_before_the_number_leaves_the_chat_name(self):
        from chat_title import plain_title
        for mark in ("\U0001F4CA", "\u2699\ufe0f", "\u2139\ufe0f", "1\ufe0f\u20e3", "\U0001F1E7\U0001F1F7", "\U0001F44D\U0001F3FD",
                     "\U0001F469\u200d\U0001F4BB", "\u2764\ufe0f \U0001F4CA"):
            for name in ("%96 · +Métricas", ">3 · Orquestrador"):
                self.assertEqual(plain_title(mark + " " + name), name, ascii(mark))
        for name in ("\U0001F4CA Relatório", "\U0001F4B0 $500 de comissao", "\U0001F525 %50 off", "\u27a1\ufe0f >3 dias sem resposta",
                     "\u2192 $5 de desconto", "\U0001F4CA $88 Desenhista de telas", "\U0001F4CA %96", "- $5 de desconto", "12 $5",
                     "+Métricas %96", "%96 · +Métricas"):
            self.assertEqual(plain_title(name), name)  # fora da forma que o YABook gera, o emoji é do nome da pessoa
        self.assertEqual(plain_title("\U0001F7E3 $58 Tasks"), "$58 Tasks")  # as marcas antigas continuam saindo antes de `$n`
        started = time.monotonic()
        plain_title("\U0001F44D\U0001F3FD\U0001F1E7" * 500 + "x")
        self.assertLess(time.monotonic() - started, 1)

    def test_left_for_later_keeps_the_first_date_and_never_alerts(self):
        watch, shown = self.watch()
        watch.tick()
        task = self.ask("Vitrine", "Qual cor usar?")
        first, = self.found()
        decisions.handle(self.store, dict(chave=first["chave"], marca="depois"))
        watch.tick(), watch.tick()
        self.assertEqual(shown, [])
        self.assertEqual(self.found()[0]["marca"], "depois")
        data = decisions.state(self.store)
        data[first["chave"]]["visto"] = "2026-12-01T10:00:00-03:00"
        decisions.save_state(self.store, data)
        self.tasks.edit(task, dict(prazo="2026-12-28"))  # editar o card não muda a data da decisão
        self.assertEqual((self.found()[0]["em"], self.found()[0]["prazo"]), ("2026-12-01T10:00:00-03:00", "2026-12-28"))
        decisions.handle(self.store, dict(chave=first["chave"], marca=None))
        self.assertEqual((self.found()[0]["marca"], self.found()[0]["em"]), (None, "2026-12-01T10:00:00-03:00"))
        self.tasks.edit(task, dict(proximo_passo="Qual tamanho usar?"))  # pergunta nova volta a esperar
        self.assertIsNone(self.found()[0]["marca"])
        for body in (None, {}, dict(chave="../x", marca="depois"), dict(chave=first["chave"], marca="apagar")):
            with self.assertRaises(ValueError):
                decisions.handle(self.store, body)

    # Descartar (#1237)
    def mark(self, marca, *keys, machine="casa"):
        return decisions.handle(self.store, dict(chaves=list(keys), marca=marca), machine=machine)

    def marks(self):
        return {item["texto"]: item["marca"] for item in self.found()}

    def line(self, key, minutes, marca="descartada", machine="casa"):
        """Uma linha gravada `minutes` depois de agora (negativo: antes)."""
        when = (NOW + datetime.timedelta(minutes=minutes)).isoformat(timespec="microseconds")
        events._append(self.store.root / decisions.DISCARDS / (machine + ".jsonl"), dict(ts=when, chave=key, marca=marca))

    def lines(self, machine="casa"):
        return (self.store.root / decisions.DISCARDS / (machine + ".jsonl")).read_text(encoding="utf-8").splitlines()

    def test_the_discarded_question_does_not_return_and_a_new_one_of_the_same_chat_does(self):
        self.app(1)
        ask = "Pronto.\n\nPosso juntar?"
        self.chat(1, "P: arrume", ask)
        watch, shown = self.watch()
        watch.tick()
        old, = self.found()
        self.line(old["chave"], -2.5)  # entre a segunda e a terceira das quatro falas
        # O chat só repetiu: recado de outra sessão, aviso automático e retorno de ferramenta não são a pessoa.
        path = self.home / ".claude/projects/p" / (CHAT % 1 + ".jsonl")
        notice = dict(type="user", origin=dict(kind="task-notification"), message=dict(role="user", content="<task-notification>fim</task-notification>"))
        tool = dict(type="user", message=dict(role="user", content=[dict(type="tool_result", tool_use_id="t1", content="ok")]))
        for between in (None, notice, tool):
            self.chat(1, "P: arrume", ask, "O: terminei a parte 20", ask)
            if between:
                rows = path.read_text(encoding="utf-8").splitlines()
                rows[2] = json.dumps(dict(between, timestamp=json.loads(rows[2])["timestamp"]), separators=(",", ":"))
                path.write_text("\n".join(rows) + "\n", encoding="utf-8")
            decisions._found.clear()
            same, = self.found()
            self.assertEqual((same["chave"], same["marca"]), (old["chave"], "descartada"), between)
        watch.tick(), watch.tick()
        self.assertEqual((shown, len(self.lines())), ([], 1))
        # A pessoa falou depois do descarte e a pergunta veio depois: é outra, mesmo com o texto igual.
        self.chat(1, "P: arrume", ask, "P: faça o PR 20", ask)
        decisions._found.clear()
        same, = self.found()
        self.assertEqual((same["chave"], same["marca"]), (old["chave"], None))
        watch.tick(), watch.tick(), watch.tick()
        self.assertEqual((len(shown), len(self.lines())), (1, 2))
        self.chat(1, "P: arrume", ask, "P: espere", "Certo.\n\nPosso apagar o antigo?")
        decisions._found.clear()
        new, = self.found()
        self.assertNotEqual(new["chave"], old["chave"])
        self.assertIsNone(new["marca"])

    def test_what_the_person_said_before_discarding_does_not_bring_it_back(self):
        ask = "Pronto.\n\nPosso juntar?"
        self.app(1)
        self.chat(1, "P: arrume", ask, "P: e agora", ask, "O: lembrete", ask)
        self.line(self.found()[0]["chave"], -2.5)
        self.assertEqual(self.marks(), {"Posso juntar?": "descartada"})

    def test_when_the_history_read_begins_after_the_discard_the_question_appears(self):
        ask = "Pronto.\n\nPosso juntar?"
        self.app(1)
        self.chat(1, "P: arrume", ask, "O: " + "x" * 3000, "O: lembrete", ask)
        self.line(self.found()[0]["chave"], -3.5)
        self.assertEqual(self.marks(), {"Posso juntar?": "descartada"})
        decisions._found.clear()
        with patch.object(decisions, "TAIL", 1500):
            self.assertEqual(self.marks(), {"Posso juntar?": None})

    def test_a_clock_ahead_in_the_other_computer_does_not_swallow_the_mark(self):
        key = (self.ask("Vitrine", "Qual cor usar?"), self.found()[0]["chave"])[1]
        self.line(key, 60, machine="trabalho")
        self.mark(None, key)
        self.assertEqual(self.marks(), {"Qual cor usar?": None})
        self.mark("descartada", key)
        self.assertEqual(self.marks(), {"Qual cor usar?": "descartada"})
        # A hora do descarte é a daqui, não a adiantada: a pergunta feita daqui a pouco não fica escondida.
        self.assertLess(decisions.rounds._moment(decisions.discarded(self.store)[key]), NOW + datetime.timedelta(minutes=30))

    def test_a_return_after_a_discard_with_the_clock_ahead_is_written_once(self):
        item = dict(repositorio="loja", nomes=["vitrine"], assunto="feat: trocar a vitrine", em=int(NOW.timestamp()) + 7200)
        with patch.object(decisions.unpublished, "overview", return_value=[item]), patch.object(decisions.authors, "find", return_value=None):
            self.line(self.found()[0]["chave"], 60, machine="trabalho")
            for _ in range(3):
                self.assertIsNone(self.found()[0]["marca"])
        self.assertEqual(len(self.lines()), 1)

    def test_the_app_changing_the_conversation_id_keeps_it_discarded(self):
        ask = "Pronto.\n\nPosso juntar?"
        self.app(1)
        self.chat(1, "P: arrume", ask, "O: lembrete", ask)
        watch, shown = self.watch()
        watch.tick()
        key = self.found()[0]["chave"]
        self.line(key, -2.5)
        self.app(1, sessionId="local_1", cliSessionId=CHAT % 2, priorCliSessionIds=[CHAT % 1])
        self.chat(2, "P: arrume", ask, "O: lembrete", ask)
        self.assertEqual(self.marks(), {"Posso juntar?": "descartada"})
        watch.tick(), watch.tick()
        self.assertEqual(shown, [])
        self.mark(None, self.found()[0]["chave"])
        self.assertEqual(self.marks(), {"Posso juntar?": None})
        watch.tick(), watch.tick()
        self.assertEqual(shown, [])  # trazer de volta não avisa
        self.mark("descartada", self.found()[0]["chave"])
        self.assertEqual(self.marks(), {"Posso juntar?": "descartada"})

    def test_a_cut_line_does_not_swallow_the_next_discard(self):
        self.ask("Vitrine", "Qual cor usar?")
        path = self.store.root / decisions.DISCARDS / "casa.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'{"ts":"2026-12-01T10:00:00-03:00","cha')
        self.mark("descartada", self.found()[0]["chave"])
        self.assertEqual(self.marks(), {"Qual cor usar?": "descartada"})

    def test_a_line_whose_key_is_not_text_is_ignored(self):
        self.ask("Vitrine", "Qual cor usar?")
        for key in (["a"], dict(a=1), None, 7):
            self.line(key, 0)
        self.mark("descartada", self.found()[0]["chave"])
        self.assertEqual(self.marks(), {"Qual cor usar?": "descartada"})

    def test_a_failure_while_discarding_many_leaves_none(self):
        for title in ("A", "B", "C"):
            self.ask(title, "Cor de %s?" % title)
        first, *others = [item["chave"] for item in self.found()]
        self.mark("descartada", first)
        path, calls = self.store.root / decisions.DISCARDS / "casa.jsonl", []
        before = path.read_bytes()

        def fail(_):
            calls.append(1)
            raise OSError("sem disco")
        with patch.object(decisions, "save_state"), patch.object(events.os, "fsync", fail), self.assertRaises(OSError):
            self.mark("descartada", *others)
        self.assertEqual((path.read_bytes(), len(calls)), (before, 1))
        self.assertEqual(set(decisions.discarded(self.store)), {first})
        with patch.object(decisions, "save_state"), patch.object(events.os, "fsync") as disk:
            self.mark("descartada", *others)
        self.assertEqual(disk.call_count, 1)  # uma escrita só

    def test_discard_reaches_the_other_computer_without_alert_text_or_conflict(self):
        card = self.ask("Vitrine secreta", "Qual cor usar?")
        key = self.found()[0]["chave"]
        self.mark("descartada", key, machine="trabalho")
        (self.store.root / decisions.STATE).unlink()  # aqui é o outro PC: só chegou o que sincroniza
        self.mark("descartada", key)  # os dois marcam: cada um só escreve no próprio arquivo
        decisions._discard(self.store, "casa", [key], "descartada")
        files = sorted((self.store.root / decisions.DISCARDS).iterdir())
        self.assertEqual([path.name for path in files], ["casa.jsonl", "trabalho.jsonl"])
        for path in files:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("Vitrine", text), self.assertNotIn("cor", text.replace("descartada", "")), self.assertNotIn(card, text)
            self.assertEqual(set(json.loads(text.splitlines()[0])), {"ts", "chave", "marca"})
        self.assertEqual(self.marks(), {"Qual cor usar?": "descartada"})
        self.mark(None, key)  # a linha mais nova vale, de qualquer máquina
        self.assertEqual(self.marks(), {"Qual cor usar?": None})

    def test_a_question_discarded_elsewhere_never_alerts_here(self):
        watch, shown = self.watch()
        watch.tick()
        self.ask("Vitrine", "Qual cor usar?")
        decisions._discard(self.store, "trabalho", [self.found()[0]["chave"]], "descartada")
        watch.tick(), watch.tick()
        self.assertEqual(shown, [])

    def test_bringing_back_restores_the_mark_it_had(self):
        for title in ("A", "B"):
            self.ask(title, "Cor de %s?" % title)
        keys = {item["texto"]: item["chave"] for item in self.found()}
        self.mark("depois", keys["Cor de A?"])
        answer = self.mark("descartada", *keys.values())
        self.assertEqual(set(answer["marcas"].values()), {"descartada"})
        self.assertEqual(set(self.marks().values()), {"descartada"})
        answer = self.mark(None, *keys.values())
        self.assertEqual(answer["marcas"], {keys["Cor de A?"]: "depois", keys["Cor de B?"]: None})
        self.assertEqual(self.marks(), {"Cor de A?": "depois", "Cor de B?": None})
        for keys in ([], ["../x"], "0" * 16, None):
            with self.assertRaises(ValueError):
                decisions.handle(self.store, dict(chaves=keys, marca="descartada"))

    def test_discarded_delivery_returns_only_with_a_new_commit(self):
        item = dict(repositorio="loja", nomes=["vitrine"], assunto="feat: trocar a vitrine", em=int(NOW.timestamp()) - 60)
        with patch.object(decisions.unpublished, "overview", return_value=[item]), patch.object(decisions.authors, "find", return_value=None):
            self.mark("descartada", self.found()[0]["chave"])
            self.assertEqual(self.found()[0]["marca"], "descartada")
            item["em"] = int(time.time()) + 60
            self.assertIsNone(self.found()[0]["marca"])
            size = (self.store.root / decisions.DISCARDS / "casa.jsonl").stat().st_size
            self.found()  # a volta é gravada uma vez só
            self.assertEqual((self.store.root / decisions.DISCARDS / "casa.jsonl").stat().st_size, size)

    def add(self, title):
        return self.tasks.add("tarefa", title)["id"]


if __name__ == "__main__":
    unittest.main()
