"""Tela Agentes: frentes, quem trabalha, recados e planos, com histórico, aplicativo e Docs inventados."""
import datetime
import hashlib
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import agents, agents_screen, company as company_rule, agents_talks, conversations, decisions, fronts, participations, rounds, server
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

CHAT = "11111111-2222-4333-8444-%012d"
NOW = datetime.datetime.now().astimezone()


class AgentsScreenTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for item in (patch.object(Path, "home", return_value=self.home),
                     patch.dict(os.environ, dict(CLAUDE_CONFIG_DIR=str(self.home / ".claude"), CODEX_HOME=str(self.home / ".codex"))),
                     patch.object(decisions, "_app_folders", return_value=[self.home / "app"])):
            item.start()
            self.addCleanup(item.stop)
        for name in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID"):
            os.environ.pop(name, None)
        scaffold(self.home / "dados")
        self.store = TaskStore(self.home / "dados")
        self.cfg = dict(machine="casa", fila=str(self.home / "fila"), plano=dict(docs=str(self.home / "docs")))
        self.tasks = Tasks(self.store, self.cfg)
        decisions._found.clear()
        decisions._kinds.clear()
        agents_screen._lists.clear()

    def card(self, title, **extra):
        identifier = self.tasks.add("tarefa", title)["id"]
        if extra:
            self.tasks.edit(identifier, extra)
        return identifier

    def chat(self, number, *answers, title=None, task=None, folder="YABook", stop="end_turn"):
        """Um chat do aplicativo, ligado ao agente `$number`, com as respostas dele."""
        conversation = CHAT % number
        rows = [json.dumps(dict(type="assistant", timestamp=(NOW - datetime.timedelta(minutes=5)).isoformat(),
                                message=dict(role="assistant", stop_reason=stop, content=content if isinstance(content, list)
                                             else [dict(type="text", text=content)])), separators=(",", ":"), ensure_ascii=False)
                for content in answers]
        path = self.home / ".claude/projects/p" / (conversation + ".jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        record = self.home / ("app/claude-code-sessions/a/b/local_%d.json" % number)
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps(dict(cliSessionId=conversation, title=title or "Chat %d" % number,
                                          originCwd=str(self.home / folder)), ensure_ascii=False), encoding="utf-8")
        agents.save(self.store, dict(numero=number, maquina="casa", estado="ativo", frente=task, tarefas=[task] if task else [],
                                     atualizado=NOW.isoformat(timespec="seconds"),
                                     chats=[dict(provedor="claude", conversa=conversation, ultimo=NOW.isoformat(timespec="seconds"))]))

    def send(self, to, text, identifier="t1"):
        return [dict(type="tool_use", id=identifier, name="SendMessage", input=dict(to=to, message=text))]

    def test_every_front_has_a_card_even_without_a_task_and_the_orchestrator_is_found_by_its_chat(self):
        self.chat(1, "Organizei o dia.\n\n**Resultado:** ordem pronta.", title="\U0001F9ED $1 · Orquestrador de casa")
        self.chat(2, "Terminei o rascunho.")
        fronts.define(self.store, "+Guia", agent="$2")
        found = agents_screen.cards(self.store, self.cfg)
        self.assertEqual([(boss["nome"], boss["numero"], boss["frase"]) for boss in found["orquestradores"]],
                         [("Orquestrador de casa", 1, "ordem pronta.")])
        self.assertEqual([(item["frente"], item["numero"], item["agente"]["frase"]) for item in found["coordenadores"]],
                         [("+Guia", 2, "Terminei o rascunho.")])

    def test_the_plan_named_after_an_agent_puts_it_in_the_team_with_its_role_and_queue(self):
        for number in (1, 4, 8, 9):
            self.chat(number, "Pronto.")
        shop, sign, spare = self.card("Trocar a vitrine"), self.card("Pintar a placa"), self.card("Varrer")
        fronts.define(self.store, "+Loja", agent="$1")
        fronts.include(self.store, "+Loja", shop)
        fronts.change_plan(self.store, "+Loja", 1, title="$4: vitrine")
        for title in ("$8: telas", "$9: especialista em testes", "Para quem terminar primeiro", "$77: some"):
            fronts.create_plan(self.store, "+Loja", title)
        fronts.link(self.store, "+Loja", 2, sign)
        fronts.link(self.store, "+Loja", 4, spare)
        found = agents_screen.cards(self.store, self.cfg)
        front, = found["coordenadores"]
        self.assertEqual({person["numero"]: (person["area"], [card["titulo"] for card in person["fila"]]) for person in front["desenvolvedores"]},
                         {4: ("vitrine", ["Trocar a vitrine"]), 8: ("telas", ["Pintar a placa"]), 9: ("especialista em testes", [])})
        self.assertEqual((front["fila"], [(plan["titulo"], len(plan["fila"])) for plan in front["filas_livres"]]), ([], [("Para quem terminar primeiro", 1)]))
        self.assertEqual(found["outros"], [])
        self.store.terms = ["telas"]  # o título do plano não sai do PC do trabalho
        self.assertNotIn("telas", json.dumps(agents_screen.cards(self.store, self.cfg), ensure_ascii=False))

    def test_helpers_at_work_say_their_kind_and_do_not_count_as_the_chat_itself(self):
        self.chat(2, "Terminei.")
        fronts.define(self.store, "+Guia", agent="$2")
        folder = self.home / ".claude/projects/p" / (CHAT % 2) / "subagents"
        folder.mkdir(parents=True)
        (folder / "agent-a.meta.json").write_text(json.dumps(dict(agentType="yabook:pesquisador", description="Achar o preço")), encoding="utf-8")
        (folder / "agent-a.jsonl").write_text("{}\n", encoding="utf-8")
        person = agents_screen.cards(self.store, self.cfg)["coordenadores"][0]["agente"]
        self.assertTrue(person["ajudantes"][0].pop("desde"))
        self.assertEqual((person["turno"], person["proprio"], person["ajudantes"]), (True, False, [dict(tipo="yabook:pesquisador", descricao="Achar o preço", cargo="Pesquisador")]))

    def test_the_role_of_a_helper_comes_from_its_kind_or_from_the_action_and_is_never_guessed(self):
        for kind, action, role in (("yabook:revisor-as-cegas", None, "Revisor"), ("yabook:desenhista", None, "Desenhista de telas"), ("general-purpose", "programar", "Desenvolvedor"),
                                   ("", "revisar", "Revisor"), ("claude", "revisao", "Revisor"), ("Explore", None, "Pesquisador"), ("Plan", None, ""), ("general-purpose", None, ""),
                                   ("general-purpose", "não sei", ""), ("fork", "edicao", ""), ("general-purpose", "decidir", ""), ("obra:mestre-de-obras", None, "Mestre de obras")):
            with self.subTest(kind=kind, action=action):
                self.assertEqual(participations.role_of(kind, action), role)

    def test_a_developer_of_the_front_shows_up_even_working_on_a_card_outside_the_plans(self):
        """O cargo "desenvolvedor do +X" e o card de agora contam; antes só valia o primeiro card do chat."""
        first, planned, loose = self.card("Primeiro"), self.card("Do plano"), self.card("Solto")
        self.chat(2, "Coordeno."), self.chat(7, "Faço."), self.chat(8, "Faço."), self.chat(9, "Faço.")
        fronts.define(self.store, "+Guia", agent="$2")
        fronts.include(self.store, "+Guia", planned)
        for number, changes in ((7, dict(equipe=dict(cargo="desenvolvedor", frente="guia"))), (8, dict(frente=first, tarefas=[first, planned])), (9, dict(frente=loose, tarefas=[loose]))):
            agents.save(self.store, dict(agents.get(self.store, number), **changes))
        found = agents_screen.cards(self.store, self.cfg)
        self.assertEqual([sorted(person["numero"] for person in people) for people in (found["coordenadores"][0]["desenvolvedores"], found["outros"])], [[7, 8], [9]])

    def crews(self):
        found = agents_screen.cards(self.store, self.cfg)
        return dict({item["frente"]: sorted(person["numero"] for person in item["desenvolvedores"]) for item in found["coordenadores"]}, outros=sorted(person["numero"] for person in found["outros"]))

    def test_each_developer_is_in_one_team_by_role_current_card_opener_and_first_card(self):
        """Nesta ordem: o cargo gravado com frente, o card de agora, quem abriu o chat e o primeiro card."""
        guide, work, loose = self.card("Do Guia"), self.card("Da Obra"), self.card("Solto")
        for number in (2, 3, *range(7, 16)):
            self.chat(number, "Faço.")
        fronts.define(self.store, "+Guia", agent="$2"), fronts.define(self.store, "+Obra", agent="$3")
        fronts.include(self.store, "+Guia", guide), fronts.include(self.store, "+Obra", work)
        role = lambda front: dict(equipe=dict(cargo="desenvolvedor", frente=front))
        for number, changes in {7: dict(frente=guide, tarefas=[guide, work]), 8: dict(frente=guide, tarefas=[guide], **role("obra")), 9: dict(frente=loose, tarefas=[loose, work]),
                                10: dict(frente=loose, tarefas=[loose], **role("obra")), 11: dict(frente=guide, tarefas=[]), 12: dict(frente=guide, tarefas=[guide]),
                                13: dict(frente=loose, tarefas=[loose]), 14: dict(frente=loose, tarefas=[loose], **role("sumiu")), 15: dict(frente=work, tarefas=[work], **role("guia"))}.items():
            agents.save(self.store, dict(agents.get(self.store, number), **changes))
        self.assertEqual(self.crews(), {"+Guia": [11, 12, 15], "+Obra": [7, 8, 9, 10], "outros": [13, 14]})
        opened = {"$%d@casa" % number: "$2@casa" for number in (7, 8, 13)} | {"$12@casa": "$3@casa", "$11@casa": "$3@casa"}
        with patch.object(agents_screen, "_opened", return_value=opened):
            self.assertEqual(self.crews(), {"+Guia": [12, 13, 15], "+Obra": [7, 8, 9, 10, 11], "outros": [14]})

    def test_the_team_says_the_plan_of_each_card_and_who_worked_on_the_current_ones(self):
        self.chat(2, "Coordeno."), self.chat(7, "Faço.")
        shop, sign, wait, held, other, loose = (self.card(title) for title in ("Trocar a vitrine", "Pintar a placa", "Esperar a tinta", "Lixar", "Varrer", "Solto"))
        fronts.define(self.store, "+Loja", agent="$2")
        for card in (shop, sign, wait, held):
            fronts.include(self.store, "+Loja", card)
        fronts.create_plan(self.store, "+Loja", "Depois")
        fronts.link(self.store, "+Loja", 2, other)
        self.tasks.move(shop, "ativo")
        self.tasks.edit(wait, dict(aguardando="Fornecedor")), self.tasks.edit(held, dict(dependencias=[sign]))
        agents.save(self.store, dict(agents.get(self.store, 7), frente=shop, tarefas=[shop, loose]))
        front, = agents_screen.cards(self.store, self.cfg)["coordenadores"]
        self.assertEqual(front["planos"][1]["titulo"], "Depois")
        first, second = (plan["chave"] for plan in front["planos"])
        self.assertEqual({card["titulo"]: (card["plano"], card.get("espera", False), card.get("quem")) for card in front["fila"] + front["avulsos"]},
                         {"Trocar a vitrine": (first, False, ["$7@casa"]), "Pintar a placa": (first, False, None), "Esperar a tinta": (first, True, None), "Lixar": (first, True, None), "Varrer": (second, False, None)})
        self.store.terms = ["pintar"]  # a dependência que a tela não mostra não é dita
        front, = agents_screen.cards(self.store, self.cfg)["coordenadores"]
        self.assertNotIn("espera", next(card for card in front["fila"] if card["titulo"] == "Lixar"))

    # Concluídas ------------------------------------------------------
    def finish(self, title, *numbers, hour=0, planned=True, **extra):
        """Card concluído há `hour` horas, com a rodada de cada chat e no plano da frente +Guia."""
        card = self.card(title, **extra)
        if planned:
            fronts.include(self.store, "+Guia", card)
        for number in numbers:
            rounds.record(self.store, "casa", card, "claude", CHAT % number, "", "**Resultado:** pronto.", NOW)
        self.tasks.edit(card, dict(relatorio_conclusao="Feito."))
        self.tasks.move(card, "concluido")
        path, = (self.store.root / "eventos").glob("*.jsonl")
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        for row in rows:
            if row.get("tarefa") == card and row["acao"] in ("criar", "mover"):
                row["ts"] = (NOW - datetime.timedelta(hours=hour)).isoformat()
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        return card

    def helped(self, card, key, kind, action=None, session="x"):
        row = dict(tarefa=card, origem_card="pedido", tool_use_id=key, turno=1, agent_type=kind, cargo=participations.ROLES.get(kind, "sem cargo"), acao=action, origem_acao=action and "campo",
                   sessao=hashlib.sha256(session.encode()).hexdigest(), comeco=NOW.isoformat(), fim=NOW.isoformat())
        path = self.store.root / "participacoes/2026-01-casa.jsonl"
        path.parent.mkdir(exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")

    def groups(self, **cfg):
        found = agents_screen.done(self.store, dict(self.cfg, **cfg), "$2@casa")
        return found["total"], [(item["tipo"], item.get("numero") or item.get("cargo") or "", [card["titulo"] for card in item["cards"]]) for item in found["grupos"]]

    def team(self):
        self.chat(2, "Coordeno."), self.chat(7, "Faço."), self.chat(8, "Faço.")
        fronts.define(self.store, "+Guia", agent="$2")
        agents.save(self.store, dict(agents.get(self.store, 7), equipe=dict(cargo="desenvolvedor", frente="guia")))

    def test_finished_cards_are_grouped_by_who_worked_and_each_counts_once(self):
        self.team()
        old, both, alone = self.finish("Antigo", 7, hour=5), self.finish("De dois", 2, 7, hour=1), self.finish("Sem ninguém", hour=2)
        self.tasks.edit(self.finish("Cancelado", 7), dict(motivo_conclusao="cancelada"))
        self.helped(both, "um", "general-purpose", "programar")
        self.helped(both, "dois", "general-purpose", "programar")
        self.helped(old, "tres", "yabook:revisor-as-cegas")
        self.helped(old, "quatro", "general-purpose")
        self.finish("De outra equipe", 8, planned=False)
        self.card("Aberto")
        self.assertEqual(self.groups(), (3, [("coordenador", 2, ["De dois"]), ("desenvolvedor", 7, ["De dois", "Antigo"]), ("subagente", "Desenvolvedor", ["De dois"]),
                                             ("subagente", "", ["Antigo"]), ("subagente", "Revisor", ["Antigo"]), ("sem", "", ["Sem ninguém"])]))
        self.tasks.move(old, "arquivado")  # a faxina arquiva o concluído antigo: ele continua feito
        self.assertEqual(self.groups()[0], 3)
        self.tasks.move(alone, "ativo")
        self.assertEqual(self.groups()[0], 2)
        with self.assertRaises(KeyError):
            agents_screen.done(self.store, self.cfg, "$77@casa")

    def test_a_finished_card_without_front_belongs_to_the_team_that_worked_on_it(self):
        self.team()
        mine, helped = self.finish("Solto", planned=False), self.finish("Do ajudante", planned=False, hour=1)
        agents.save(self.store, dict(agents.get(self.store, 7), tarefas=[mine]))
        self.helped(helped, "um", "Explore", session=CHAT % 7)
        self.assertEqual(self.groups(), (2, [("desenvolvedor", 7, ["Solto"]), ("subagente", "Pesquisador", ["Do ajudante"])]))

    def test_what_the_panel_hides_is_neither_listed_nor_counted_among_the_finished(self):
        self.team()
        self.finish("Livre", 7)
        self.finish("Relatório da Loja Alfa", 7, demanda="998877")
        self.finish("Citar a loja-beta", 7)
        self.finish("Só do oculto", 8)
        agents.save(self.store, dict(agents.get(self.store, 8), tarefas=[self.card("Da empresa", demanda="887766")]))
        self.store.terms = ["loja-beta"]
        self.assertEqual(self.groups(), (1, [("desenvolvedor", 7, ["Livre"])]))
        self.assertNotRegex(json.dumps(agents_screen.done(self.store, self.cfg, "$2@casa"), ensure_ascii=False), "9988|beta|Alfa|oculto")
        self.assertEqual(self.groups(machine="trabalho")[0], 4)

    def test_who_began_on_a_company_card_keeps_the_card_and_loses_the_text_in_the_team_and_in_the_finished(self):
        self.team()
        away, now, ready = self.card("Ajustar o caixa", demanda="998877"), self.tasks.add("tarefa", "Escrever o guia", coluna="andamento")["id"], self.finish("Pintar o portão", 7)
        self.chat(7, [dict(type="text", text="Corrigi o fiscal."), dict(type="tool_use", id="t9", name="Agent", input=dict(description="Conferir o fiscal"))], title="$7 · Relatório fiscal", stop="tool_use")
        agents.save(self.store, dict(agents.get(self.store, 7), frente=away, tarefas=[away, ready, now], equipe=dict(cargo="desenvolvedor", frente="guia")))
        folder = self.home / ".claude/projects/p" / (CHAT % 7) / "subagents"
        folder.mkdir(parents=True)
        (folder / "agent-a.meta.json").write_text(json.dumps(dict(agentType="fiscal", description="Conferir o fiscal")), encoding="utf-8")
        (folder / "agent-a.jsonl").write_text("{}\n", encoding="utf-8")
        agents_screen._lists.clear()
        front, = agents_screen.cards(self.store, self.cfg)["coordenadores"]
        person, = [item for item in front["desenvolvedores"] if item["numero"] == 7]
        self.assertEqual((person["turno"], person["card"]["titulo"], [person[key] for key in ("titulo", "frase", "passo", "chamado")]), (True, "Escrever o guia", ["", "", "", None]))
        self.assertEqual([card["titulo"] for card in front["avulsos"]], ["Escrever o guia"])
        self.assertEqual(self.groups(), (1, [("desenvolvedor", 7, ["Pintar o portão"])]))
        found = agents_screen.done(self.store, self.cfg, "$2@casa")
        self.assertIsNone(found["grupos"][0]["chamado"])
        self.assertNotRegex(json.dumps([front, found], ensure_ascii=False), "fiscal|caixa|9988")
        self.assertIn("fiscal", json.dumps(agents_screen.cards(self.store, dict(self.cfg, machine="trabalho")), ensure_ascii=False))

    def test_each_plan_counts_the_finished_and_the_open_the_screen_shows(self):
        self.team()
        self.finish("Livre", 7), self.finish("Citar a loja-beta", 7), self.finish("Relatório da Loja Alfa", 7, demanda="998877")
        for title in ("Aberto", "Aberto da loja-beta"):
            fronts.include(self.store, "+Guia", self.card(title))
        self.store.terms = ["loja-beta"]
        self.assertEqual(agents_screen.done(self.store, self.cfg, "$2@casa")["planos"], [dict(chave="1", prontas=1, total=2)])

    def test_the_ready_ones_of_each_plan_are_the_same_the_list_shows(self):
        self.team()
        self.finish("Livre", 7), self.finish("Só do oculto", 8)
        agents.save(self.store, dict(agents.get(self.store, 8), tarefas=[self.card("Da empresa", demanda="887766")]))
        fronts.include(self.store, "+Guia", self.card("Aberto"))
        fronts.create_plan(self.store, "+Guia", "Só oculto")
        fronts.link(self.store, "+Guia", 2, self.finish("Outro do oculto", 8, planned=False))
        agents.save(self.store, dict(agents.get(self.store, 8), tarefas=[self.card("Da empresa", demanda="887766")]))
        found = agents_screen.done(self.store, self.cfg, "$2@casa")
        self.assertEqual((found["total"], found["planos"]), (1, [dict(chave="1", prontas=1, total=2)]))

    def test_a_plan_without_any_card_the_screen_shows_stays_out_of_both_routes(self):
        self.team()
        for number, title, extra in ((2, "Migrar o portal", dict(demanda="887766")), (3, "Vazio", None), (4, "Pintura", {})):
            fronts.create_plan(self.store, "+Guia", title)
            if extra is not None:
                fronts.link(self.store, "+Guia", number, self.card("Coisa", **extra))
        front, = agents_screen.cards(self.store, self.cfg)["coordenadores"]
        found = agents_screen.done(self.store, self.cfg, "$2@casa")["planos"]
        self.assertEqual([plan["titulo"] for plan in front["planos"]], ["Pintura"])
        self.assertEqual(found, [dict(chave=front["planos"][0]["chave"], prontas=0, total=1)])

    def test_a_question_the_screen_hides_does_not_mark_the_card_as_waiting(self):
        self.team()
        card = self.card("Livre")
        fronts.include(self.store, "+Guia", card)
        self.tasks.ask("Pergunta da loja-beta?", about=card)
        waits = lambda: agents_screen.cards(self.store, self.cfg)["coordenadores"][0]["fila"][0].get("espera", False)
        self.assertTrue(waits())
        self.store.terms = ["loja-beta"]
        self.assertFalse(waits())

    def test_a_card_in_progress_outside_every_plan_stays_when_the_person_stops(self):
        self.team()
        loose, mine, other = (self.tasks.add("tarefa", title, coluna="andamento")["id"] for title in ("Fora", "Do coordenador", "Da outra frente"))
        fronts.define(self.store, "+Outra")
        fronts.include(self.store, "+Outra", other)
        self.chat(9, "Faço.")
        for number, card in ((7, loose), (2, mine), (9, other)):
            agents.save(self.store, dict(agents.get(self.store, number), tarefas=[card], **(dict(equipe=dict(cargo="desenvolvedor", frente="guia")) if number != 2 else {})))
        front, = agents_screen.cards(self.store, self.cfg)["coordenadores"]
        self.assertFalse(any(person["turno"] for person in (front["agente"], *front["desenvolvedores"])))
        self.assertEqual(sorted((card["titulo"], card["fazendo"]) for card in front["avulsos"]), [("Do coordenador", True), ("Fora", True)])

    def test_the_same_barrier_applies_to_the_role_in_the_queue_and_in_the_finished(self):
        self.team()
        card = self.finish("Livre")
        self.helped(card, "um", "obra:loja-beta"), self.helped(card, "dois", "obra:casa-gama")
        self.store.terms = ["loja-beta", "casa gama"]
        self.assertEqual(self.groups(), (1, [("subagente", "", ["Livre"])]))
        self.assertNotRegex(json.dumps(agents_screen.done(self.store, self.cfg, "$2@casa"), ensure_ascii=False).lower(), "beta|gama")
        turn = dict(desde=NOW.isoformat(), passo="", subagentes=[dict(tipo=kind, descricao="Pintar") for kind in ("obra:loja-beta", "obra:casa-gama", "Explore")])
        with patch.object(rounds, "running", return_value={CHAT % 7: turn}):
            person = agents_screen._Board(self.store, dict(self.cfg)).person("$7@casa")
        self.assertEqual([helper["cargo"] for helper in person["ajudantes"]], ["", "", "Pesquisador"])
        self.assertNotRegex(json.dumps(person["ajudantes"]).lower(), "beta|gama")

    def test_the_same_barrier_applies_to_the_count(self):
        self.team()
        self.finish("Livre", 7)
        self.tasks.edit(self.finish("Visita alfa", 7), dict(titulo="Visita"))
        personal, company = self.card("Pessoal"), self.card("Da empresa", demanda="887766")
        self.finish("Do oito", 8)
        agents.save(self.store, dict(agents.get(self.store, 8), frente=company, tarefas=[company, personal]))
        self.store.terms = ["alfa"]
        found = agents_screen.done(self.store, self.cfg, "$2@casa")
        self.assertEqual((found["total"], len({card["id"] for group in found["grupos"] for card in group["cards"]})), (2, 2))
        self.assertEqual([(group["numero"], group["chamado"], [card["titulo"] for card in group["cards"]]) for group in found["grupos"]], [(7, None, ["Livre"]), (8, None, ["Do oito"])])
        self.assertNotRegex(json.dumps(found), "887766|alfa")

    def test_fronts_whose_coordinators_have_the_same_number_keep_their_own_finished(self):
        self.chat(2, "Coordeno.")
        other = {key: value for key, value in agents.get(self.store, 2).items() if key != "_arquivo"}
        agents.save(self.store, dict(other, maquina="trabalho", chats=[]))
        fronts.define(self.store, "+Guia", agent="$2@casa"), fronts.define(self.store, "+Obra", agent="$2@trabalho")
        for front in ("+Guia", "+Obra"):
            card = self.finish("Da " + front[1:], planned=False)
            fronts.include(self.store, front, card)
        found = {item["frente"]: item["referencia"] for item in agents_screen.cards(self.store, self.cfg)["coordenadores"]}
        self.assertEqual({front: [card["titulo"] for group in agents_screen.done(self.store, self.cfg, ref)["grupos"] for card in group["cards"]] for front, ref in found.items()},
                         {"+Guia": ["Da Guia"], "+Obra": ["Da Obra"]})

    def test_the_conclusion_follows_the_instant_and_not_the_text_of_the_hour(self):
        self.team()
        card = self.finish("Fuso", 7)
        path, = (self.store.root / "eventos").glob("*.jsonl")
        rows = [row for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if row.get("tarefa") != card]
        for index, (stamp, before, after) in enumerate((("2026-01-30T20:00:00-03:00", "ativo", "concluido"), ("2026-01-31T01:00:00+00:00", "concluido", "ativo"), ("2026-01-30T23:30:00-03:00", "ativo", "concluido"))):
            rows.append(dict(id="ev-x-%d" % index, ts=stamp, acao="mover", tarefa=card, de=before, para=after))
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        self.assertEqual(agents_screen.done(self.store, self.cfg, "$2@casa")["grupos"][0]["cards"][0]["em"], "2026-01-30T23:30:00-03:00")

    def test_the_finished_come_from_the_latest_to_the_oldest_and_without_the_hour_at_the_end(self):
        self.team()
        for hour in (50, 2, 26):
            self.finish("Oito %d" % hour, 8, hour=hour)
        lost = self.finish("Sem hora", 7)
        for hour in (30, 1, 70, 5):
            self.finish("Sete %d" % hour, 7, hour=hour)
        self.finish("De ninguém", hour=0)
        path, = (self.store.root / "eventos").glob("*.jsonl")
        path.write_text("".join(json.dumps(row) + "\n" for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if row.get("tarefa") != lost), encoding="utf-8")
        self.assertEqual(self.groups()[1], [("desenvolvedor", 7, ["Sete 1", "Sete 5", "Sete 30", "Sete 70", "Sem hora"]), ("fora", 8, ["Oito 2", "Oito 26", "Oito 50"]), ("sem", "", ["De ninguém"])])

    def test_the_finished_section_reads_no_conversation(self):
        self.team()
        self.finish("Livre", 7)
        with patch.object(rounds, "running", side_effect=AssertionError), patch.object(agents_screen, "_read", side_effect=AssertionError):
            self.assertEqual(self.groups()[0], 1)

    def test_the_map_hides_the_same_company_cards_outside_the_work_computer(self):
        own, company = self.card("Guia"), self.card("Outro", pessoal=False)
        planned = [dict(id="um", titulo="Telas", cards=[dict(id=own), dict(id=company)]), dict(id="um:2", titulo="Loja Alfa", cards=[])]
        with patch.object(self.store, "terms", ["loja alfa"]):
            self.assertEqual(company_rule.hidden(self.store, self.cfg, self.store.list(), planned), sorted([company, "um:2"]))
            self.assertEqual(company_rule.hidden(self.store, dict(self.cfg, machine="trabalho"), self.store.list(), planned), [])

    def test_company_work_stays_out_of_the_home_screen(self):
        company = self.card("Ajustar o relatório da Loja Alfa", demanda="998877")
        self.chat(3, "Conferi o relatório.", task=company)
        self.chat(4, "A demanda 998877 já passou nos testes.")
        self.chat(5, "Revisei o guia.")
        home = agents_screen.cards(self.store, self.cfg)
        self.assertEqual({person["numero"]: person["frase"] for person in home["outros"]}, {4: "", 5: "Revisei o guia."})
        self.assertNotIn("998877", json.dumps(home, ensure_ascii=False))
        with self.assertRaises(KeyError):
            agents_screen.detail(self.store, self.cfg, "$3")
        work = agents_screen.cards(self.store, dict(self.cfg, machine="trabalho"))
        self.assertIn(3, [person["numero"] for person in work["outros"]])

    def test_a_front_left_out_says_why_and_the_hidden_one_is_only_counted(self):
        screen = lambda machine="casa": agents_screen.cards(self.store, dict(self.cfg, machine=machine))
        left = lambda found: (sorted((item["nome"] or "", str(item["motivo"])) for item in found["puladas"]), found["escondidas"])
        self.store.terms = ["Loja Álfa", "arquivo"]  # o motivo é código do programa: o termo igual não o apaga
        self.chat(2, "Pronto.")
        fronts.define(self.store, "+Guia", agent="$2")
        self.assertEqual(left(screen()), ([], 0))
        fronts.define(self.store, "+Horta")
        folder = self.store.root / "frentes"
        (folder / "jardim.json").write_text("{", encoding="utf-8")
        self.assertEqual(left(screen()), ([("", "arquivo"), ("+Horta", "sem_coordenador")], 0))
        self.assertEqual(left(screen("trabalho")), ([("+Horta", "sem_coordenador"), ("jardim", "arquivo")], 0))
        (folder / "loja-alfa.json").write_text("[]", encoding="utf-8")  # pelo nome do arquivo
        fronts.define(self.store, "+Telhado")
        fronts.include(self.store, "+Telhado", self.card("Medir", demanda="998877"))  # pelo card
        self.chat(3, "Pronto."), fronts.define(self.store, "+Porta", agent="$3")
        path = folder / "porta.json"  # com coordenador e o nome de antes da lista: sumia sem aviso
        path.write_text(json.dumps(dict(json.loads(path.read_text(encoding="utf-8")), nome="+Loja Álfa")), encoding="utf-8")
        found = screen()
        self.assertEqual((left(found)[0], [item["frente"] for item in found["coordenadores"]]), ([("", "arquivo"), ("+Horta", "sem_coordenador")], ["+Guia"]))
        self.assertEqual(found["escondidas"], 3)
        text = json.dumps(found, ensure_ascii=False).lower()
        for name in ("loja", "telhado", "jardim"):
            self.assertNotIn(name, text)
        self.store.terms = None  # sem lista configurada, vale o mesmo que para a frente com coordenador
        self.assertEqual({item["nome"] for item in screen()["puladas"]}, {None, "+Horta"})
        self.cfg["terms"] = str(self.home / "termos.txt")  # configurada e não lida: só os motivos
        self.assertEqual({item["nome"] for item in screen()["puladas"]}, {None})

    def test_a_front_without_coordinator_shows_when_one_with_a_coordinator_would(self):
        company, own = self.card("Medir", demanda="998877"), self.card("Pintar")
        for name, cards in (("+Mista", [company, own]), ("+Toda", [self.card("Cobrar", demanda="998877")]), ("+Apagada", [])):
            fronts.define(self.store, name)
            for card in cards:
                fronts.include(self.store, name, card)
        path = self.store.root / "frentes/apagada.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text(encoding="utf-8")), cards=[dict(tarefa="nao-existe")])), encoding="utf-8")
        found = agents_screen.cards(self.store, self.cfg)
        self.assertEqual((sorted(item["nome"] for item in found["puladas"]), {str(item["motivo"]) for item in found["puladas"]}, found["escondidas"]), (["+Apagada", "+Mista"], {"sem_coordenador"}, 1))

    def test_a_front_file_with_a_field_of_another_type_counts_as_unread(self):
        fronts.define(self.store, "+Horta")
        path = self.store.root / "frentes/horta.json"
        good = json.loads(path.read_text(encoding="utf-8"))
        for field, value in (("agente", 7), ("nome", 5), ("nome", ""), ("cards", {})):
            with self.subTest(field=field, value=value):
                path.write_text(json.dumps(dict(good, **{field: value})), encoding="utf-8")
                self.assertEqual(agents_screen.cards(self.store, self.cfg)["puladas"], [dict(nome=None, motivo="arquivo")])
        for field, value in (("desenvolvedor", ["$2"]), ("nomes_antigos", 7), ("documentos", 7), ("cuida", 7), ("assunto", ["a"])):
            with self.subTest(field=field, value=value):
                path.write_text(json.dumps(dict(good, **{field: value})), encoding="utf-8")
                self.assertEqual(agents_screen.cards(self.store, self.cfg)["puladas"], [dict(nome="+Horta", motivo="sem_coordenador")])

    def test_who_started_on_a_company_card_and_moved_on_stays_without_the_ticket(self):
        first, own = self.card("Ajustar o relatório", demanda="998877"), self.card("Escrever o guia")
        self.chat(2, "Coordeno."), self.chat(7, "Faço."), self.chat(8, "Faço.")
        fronts.define(self.store, "+Guia", agent="$2")
        fronts.include(self.store, "+Guia", own)
        loose = self.card("Solto")
        for number, now in ((7, own), (8, loose)):
            agents.save(self.store, dict(agents.get(self.store, number), frente=first, tarefas=[first, now]))
        found = agents_screen.cards(self.store, self.cfg)
        self.assertEqual([[(person["numero"], person["chamado"]) for person in people] for people in (found["coordenadores"][0]["desenvolvedores"], found["outros"])], [[(7, None)], [(8, None)]])
        work = agents_screen.cards(self.store, dict(self.cfg, machine="trabalho"))
        self.assertEqual((work["outros"][0]["chamado"], work["outros"][0]["frase"]), ("998877", "Faço."))

    def test_the_text_of_a_chat_that_began_on_a_company_card_or_has_its_title_does_not_leave(self):
        own = self.tasks.add("tarefa", "Escrever o guia", coluna="andamento")["id"]
        helper = [dict(type="text", text="Corrigi o fiscal."), dict(type="tool_use", id="t9", name="Agent", input=dict(description="Conferir o fiscal"))]
        for number, first, title in ((7, self.card("Ajustar", demanda="998877"), "$7 · Relatório fiscal"), (8, self.card("Ajustar", projeto="556677"), "$8 · Relatório fiscal"),
                                     (9, own, "998877 · Relatório fiscal")):
            self.chat(number, helper, title=title, stop="tool_use")
            agents.save(self.store, dict(agents.get(self.store, number), frente=first, tarefas=[first, own]))
            folder = self.home / ".claude/projects/p" / (CHAT % number) / "subagents"
            folder.mkdir(parents=True)
            (folder / "agent-a.meta.json").write_text(json.dumps(dict(agentType="fiscal", description="Conferir o fiscal")), encoding="utf-8")
            (folder / "agent-a.jsonl").write_text("{}\n", encoding="utf-8")
        agents_screen._lists.clear()
        found = agents_screen.cards(self.store, self.cfg)
        self.assertEqual({person["numero"]: (person["titulo"], person["frase"], person["passo"], person["card"]["titulo"], person["turno"]) for person in found["outros"]},
                         {number: ("", "", "", "Escrever o guia", True) for number in (7, 8, 9)})
        details = [agents_screen.detail(self.store, self.cfg, "$%d@casa" % number) for number in (7, 8, 9)]
        self.assertNotIn("fiscal", json.dumps([found, details], ensure_ascii=False))
        self.assertIn("fiscal", json.dumps(agents_screen.cards(self.store, dict(self.cfg, machine="trabalho")), ensure_ascii=False))

    def test_who_has_no_text_has_no_talk_and_the_orchestrator_gets_a_neutral_name(self):
        first, own = self.card("Ajustar", demanda="998877"), self.card("Escrever o guia")
        self.chat(6, "Certo.")
        for role, title in (("solto", "$7 · Relatório fiscal"), ("coordenador", "$7 · Relatório fiscal"), ("orquestrador", "\U0001F9ED $7 · Orquestrador fiscal")):
            with self.subTest(role=role):
                self.chat(7, self.send("local_6", "Pode revisar?"), title=title)
                agents.save(self.store, dict(agents.get(self.store, 7), frente=first, tarefas=[first, own]))
                if role == "coordenador":
                    fronts.define(self.store, "+Guia", agent="$7")
                agents_screen._lists.clear()
                found = agents_talks.listing(self.store, self.cfg)
                self.assertEqual((found["conversas"], found["contagem"]["empresa"]), ([], 1))
                screen = agents_screen.cards(self.store, self.cfg)
                self.assertNotIn("fiscal", json.dumps(screen, ensure_ascii=False))
                self.assertEqual([(boss["nome"], boss["numero"]) for boss in screen["orquestradores"]], [("Orquestrador", 7)] if role == "orquestrador" else [])

    def test_a_restricted_term_hides_the_card_and_the_text_that_cite_it(self):
        hidden = self.card("Ligar o fluxo no loja-beta")
        self.chat(3, "Comecei.", task=hidden)
        self.chat(5, "Revisei o loja-beta.")
        self.store.terms = ["loja-beta"]  # o card é anterior à lista
        home = agents_screen.cards(self.store, self.cfg)
        self.assertNotIn("loja-beta", json.dumps(home, ensure_ascii=False))
        self.assertEqual([person["numero"] for person in home["outros"]], [5])

    def test_a_chat_without_card_outside_the_yabook_folder_shows_no_text(self):
        self.chat(5, "Revisei o relatório.", folder="outra-pasta")
        found = agents_screen.cards(self.store, self.cfg)["outros"]
        self.assertEqual([(person["numero"], person["frase"], person["titulo"]) for person in found], [(5, "", "")])

    def test_a_chat_woken_by_another_counts_as_working_without_an_open_turn(self):
        self.chat(2, "Começo pelo guia.", stop="tool_use")
        fronts.define(self.store, "+Guia", agent="$2")
        person = agents_screen.cards(self.store, self.cfg)["coordenadores"][0]["agente"]
        self.assertEqual((person["turno"], person["passo"]), (True, "Começo pelo guia."))

    def test_the_summary_copies_the_fields_the_agent_wrote(self):
        text = "Feito.\n\n- **Resultado:** tela no ar, ver [aqui](x.md).\n- **Próxima etapa:** testar."
        self.assertEqual(agents_screen.summary(text), [["Resultado", "tela no ar, ver aqui."], ["Próxima etapa", "testar."]])

    def test_messages_between_chats_are_one_card_per_pair_and_the_count_closes(self):
        card = self.card("Escrever o guia")
        number = self.store.get(card)["data"]["numero"]
        self.chat(6, self.send("local_7", "@%d: pode revisar?" % number, "a"), self.send("local_7", "Outro assunto.", "b"),
                  self.send("a0123456789abcdef", "recado para um subagente", "c"), self.send("Recados", "segue o aviso", "e"))
        self.chat(7, self.send("local_6", "@%d: revisado." % number, "d"))
        found = agents_talks.listing(self.store, self.cfg)
        self.assertEqual(found["contagem"], dict(enviados=5, na_tela=4, empresa=0, subagentes=1, si_mesmo=0, arquivados=0))
        self.assertEqual(sorted(talk["recados"] for talk in found["conversas"]), [1, 3])
        self.assertIn("Recados", [face["nome"] for talk in found["conversas"] for face in talk["entre"]])
        pair = next(talk for talk in found["conversas"] if talk["recados"] == 3)
        subjects = agents_talks.exchange(self.store, self.cfg, pair["chave"])["assuntos"]
        self.assertEqual(sorted((subject["card"] or {}).get("numero", 0) for subject in subjects), [0, number])

    def test_a_talk_with_an_archived_chat_is_left_out_by_its_mark(self):
        self.chat(6, self.send("local_7", "Pode testar?", "a"))
        self.chat(7, "Certo.")
        record = self.home / "app/claude-code-sessions/a/b/local_7.json"
        record.write_text(json.dumps(dict(json.loads(record.read_text(encoding="utf-8")), isArchived=True)), encoding="utf-8")
        found = agents_talks.listing(self.store, self.cfg)
        self.assertEqual((found["conversas"], found["contagem"]["arquivados"]), ([], 1))

    def test_the_orchestrator_of_the_other_computer_shows_only_its_name_and_when_it_was_seen(self):
        self.chat(1, "Ordem pronta.", title="🧭 $1 · Orquestrador de casa")
        agents.save(self.store, dict(numero=1, maquina="trabalho", estado="ativo", chats=[],
                                     atualizado=NOW.isoformat(timespec="seconds")))
        found = agents_screen.cards(self.store, self.cfg)["orquestradores"]
        self.assertEqual([(boss["nome"], boss["frase"]) for boss in found],
                         [("Orquestrador de casa", "Ordem pronta."), ("Orquestrador do trabalho", "")])

    def test_deliveries_stay_hidden_when_the_installed_version_is_unknown(self):
        self.assertEqual(agents_screen.deliveries(self.store, self.cfg), dict(entregas=None))

    def test_a_message_that_quotes_company_work_is_not_listed(self):
        self.card("Ajustar o relatório", demanda="998877")
        self.chat(6, self.send("local_7", "A demanda 998877 entrou.", "a"))
        self.chat(7, "Certo.")
        self.assertEqual(agents_talks.listing(self.store, self.cfg)["conversas"], [])

    def test_one_open_question_per_chat_and_the_same_text_once_with_the_first_time(self):
        def ask(text, moment, chat, key):
            return dict(chave=key, texto=text, em=moment, conversa=chat)
        found = agents_screen._one_per_chat([ask("Posso?", "10:00", "a", 1), ask("Instalo agora?", "11:00", "a", 2),
                                             ask("Junto na dev?", "12:00", "b", 3), ask("junto na  dev?", "09:00", "c", 4)])
        self.assertEqual([(item["texto"], item["em"]) for item in found], [("junto na  dev?", "09:00"), ("Instalo agora?", "11:00")])

    def test_talk_lines_drop_emoji_and_the_sender_prefix(self):
        self.assertEqual(agents_talks._line("\U0001F499 %96, bloqueio: falta o ok"), "Bloqueio: falta o ok")
        self.assertEqual(agents_talks._line("Do %57: \u2705 pronto"), "Pronto")

    def test_the_card_shows_only_the_question_and_counts_the_other_requests(self):
        cases = {
            "Falta: s\u00f3 o %96. A decis\u00e3o dela continua a mesma: posso montar a tabela das 10 regras?":
                ("A decis\u00e3o dela continua a mesma: posso montar a tabela das 10 regras?", 0),
            "\u2022 aprovar no chat do +Plugin a instala\u00e7\u00e3o da 0.64.1;\n\u2022 depois de quarta, decidir se desliga o navegador.":
                ("Aprovar no chat do +Plugin a instala\u00e7\u00e3o da 0.64.1", 1),
            "Se o resumo semanal vale tamb\u00e9m para a Ana. Entendi o seu \"sim\" s\u00f3 para o item 6.":
                ("Se o resumo semanal vale tamb\u00e9m para a Ana. Entendi o seu \"sim\" s\u00f3 para o item 6.", 0),
        }
        for text, expected in cases.items():
            self.assertEqual(agents_screen.asked(text), expected)

    def test_a_talk_without_card_is_named_by_its_first_sentence_without_file_paths(self):
        self.assertEqual(agents_screen.headline("Resumo do estudo (metricas/estudo-da-area.md, hip\u00f3teses). Nada muda."),
                         "Resumo do estudo (hip\u00f3teses).")
        self.assertEqual(agents_screen.headline("Do %57: uma decis\u00e3o dela, com c\u00f3pia para voc\u00ea. O resto segue."),
                         "Uma decis\u00e3o dela, com c\u00f3pia para voc\u00ea.")

    def test_a_talk_line_drops_the_bracket_tags(self):
        self.assertEqual(agents_screen.headline("[recado] [junta] Pode subir. Depois aviso."), "Pode subir.")

    def test_a_record_being_rewritten_keeps_the_chat_on_the_screen(self):
        self.chat(1, "Ordem pronta.", title="\U0001F9ED $1 \u00b7 Orquestrador de casa")
        self.assertEqual(len(decisions.app_chats()), 1)
        (self.home / "app/claude-code-sessions/a/b/local_1.json").write_text("{", encoding="utf-8")
        self.assertEqual(len(decisions.app_chats()), 1)

    def test_a_web_address_is_not_taken_for_a_file_path(self):
        self.assertEqual(agents_screen.headline("Conferido em https://exemplo.test/a/pull/1.html"), "Conferido em https://exemplo.test/a/pull/1.html")

    def test_the_server_rereads_once_at_start_the_screens_already_opened(self):
        board = server.Board(self.store, self.cfg)
        with patch.object(board, "reading", side_effect=lambda name: lambda: dict(tela=name)) as reading:
            board.warm()
            self.assertEqual(reading.call_count, 0)  # nada guardado: o servidor não carrega nada ao ligar
            for name in server.SCREENS:
                board.screens.get(name, lambda: "antiga", dict)
            board.warm()
        self.assertEqual([call.args[0] for call in reading.call_args_list], list(server.SCREENS))
        self.assertEqual(sorted(path.stem for path in (self.store.root / "local" / "telas").glob("*.json")), sorted(server.SCREENS))

    def test_no_text_in_the_answer_cites_a_restricted_term_and_a_new_term_discards_what_was_stored(self):
        self.store.terms = ["Loja Alfa"]
        value, hit = agents_screen.clean(agents_screen.company_of(self.store, self.cfg), dict(
            esperas=[dict(pergunta="Sigo?", recomendacao="Fechar a Loja Alfa", em="2026-01-01T10:00:00"),
                     dict(pergunta="Sigo?", original=dict(texto="Publico a Loja Alfa?")), dict(pergunta="Publico o guia?")], com_coordenadores=1))
        self.assertEqual((hit, [item["pergunta"] for item in value["esperas"]]), (False, ["Publico o guia?"]))
        terms = self.home / "termos.txt"
        terms.write_text("outra\n", encoding="utf-8")
        board = server.Board(TaskStore(self.home / "dados", str(terms)), dict(self.cfg, terms=str(terms)))
        stored = self.home / "dados/local/telas/agentes.json"
        board.screens.get("agentes", lambda: "m", lambda: dict(frase="Loja Alfa"))
        self.assertTrue(stored.exists())
        terms.write_text("outra\nLoja Alfa\n", encoding="utf-8")
        board.fresh_terms()
        self.assertEqual((stored.exists(), board.store.terms), (False, ["outra", "Loja Alfa"]))

    def test_a_chat_stopped_by_the_usage_limit_is_not_working(self):
        self.chat(2, "Começo pelo guia.", stop="tool_use")
        fronts.define(self.store, "+Guia", agent="$2")
        with (self.home / ".claude/projects/p" / (CHAT % 2 + ".jsonl")).open("a", encoding="utf-8") as log:
            log.write(json.dumps(dict(type="assistant", timestamp=NOW.isoformat(), isApiErrorMessage=True, error="rate_limit",
                                      message=dict(role="assistant", content=[dict(type="text", text="Limite atingido")])),
                                 separators=(",", ":")) + "\n")
        self.assertFalse(agents_screen.cards(self.store, self.cfg)["coordenadores"][0]["agente"]["turno"])

    # O que o Claude grava sozinho ao reabrir um chat, no formato real e com texto inventado
    def notice(self, summary="Background shell command didn't finish before the previous session ended", status="stopped", minutes=0):
        return self.row("user", "<task-notification>\n<task-id>b1</task-id>\n<status>%s</status>\n<summary>%s</summary>\n</task-notification>" % (status, summary),
                        minutes, origin=dict(kind="task-notification"), promptSource="system")

    def many(self):
        """Com mais de um que ficou, o Claude grava um aviso só, e o texto continua depois da frase."""
        return (self.notice("3 background shell command tasks didn't finish before the previous session ended. Task ids: a1, b2, c3."),
                self.notice('2 background agents didn\'t finish before the previous session ended: "Revisar" (a1), "Ler <guia>" (b2).'))

    def row(self, role, text, minutes=0, stop=None, **extra):
        message = dict(role=role, content=text if role == "user" else [dict(type="text", text=text)], **(dict(stop_reason=stop) if stop else {}))
        return dict(extra, type=role, timestamp=(NOW - datetime.timedelta(minutes=minutes)).isoformat(), message=message)

    def reopened(self, *rows):
        """O chat 2 com estas linhas, num arquivo que acabou de mudar: a entrada dele em `running`, ou None."""
        self.chat(2, "x")
        path = self.home / ".claude/projects/p" / (CHAT % 2 + ".jsonl")
        path.write_text("".join(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        return rounds.running(self.store, NOW, {CHAT % 2: path}, "casa").get(CHAT % 2)

    def ended(self, minutes=840):
        return self.row("user", "Revise o guia", minutes + 1, origin=dict(kind="human")), self.row("assistant", "Guia revisado.", minutes, "end_turn")

    def test_a_chat_only_reopened_is_not_working(self):
        agent = self.notice("Background agent \"Revisar\" didn't finish before the previous session ended")
        local = [self.row("user", text) for text in ("<command-name>/model</command-name>\n<command-args>x</command-args>", "<local-command-stdout>ok</local-command-stdout>")]
        caveat = self.row("user", "<local-command-caveat>x</local-command-caveat>", isMeta=True)
        automatic = self.row("assistant", "No response requested.", stop="stop_sequence", isApiErrorMessage=False)
        automatic["message"]["model"] = "<synthetic>"
        for name, rows in dict(comando=[self.notice()], ajudante=[agent], ajudante_com_sinal=[self.notice("Background agent \"Ler <b> & \"guia\"\" didn't finish before the previous session ended")],
                               comandos=self.many()[:1], ajudantes=self.many()[1:], varios=[self.notice(), agent, self.notice()], local=[caveat, *local],
                               automatica=[automatic], automatica_e_aviso=[automatic, self.notice()]).items():
            with self.subTest(name):
                self.assertIsNone(self.reopened(*self.ended(), *rows))
                self.assertIsNone(self.reopened(*self.ended(), self.row("user", "[Request interrupted by user]", 800), *rows))

    def test_a_turn_cut_with_the_previous_session_does_not_come_back_as_working(self):
        cut = self.row("assistant", "Vou ler o guia.", 840, "tool_use")
        self.assertIsNone(self.reopened(cut, self.notice()))
        self.assertTrue(self.reopened(dict(cut, timestamp=NOW.isoformat()), self.notice())["proprio"])  # sem o aviso, também estaria

    def test_the_agent_answering_after_the_notice_is_working_since_the_notice(self):
        found = self.reopened(*self.ended(), self.notice(minutes=3), self.row("assistant", "Vou refazer o comando.", 2, "tool_use"))
        self.assertEqual((found["proprio"], found["desde"], found["passo"]), (True, (NOW - datetime.timedelta(minutes=3)).isoformat(), "Vou refazer o comando."))

    def test_a_request_long_after_the_notice_counts_from_the_request(self):
        asked = self.row("user", "Refaça", 1, origin=dict(kind="human"))
        self.assertEqual(self.reopened(*self.ended(), self.notice(minutes=180), asked)["desde"], asked["timestamp"])

    def test_a_common_notice_still_opens_a_turn(self):
        phrase = "didn't finish before the previous session ended"
        for notice in (self.notice('Background command "Achar %s" completed (exit code 0)' % phrase, "completed"), self.notice('Background agent "Achar" %s" was stopped' % phrase),
                       self.notice('Background command "2 background agents %s: a" was stopped' % phrase), self.notice(status="completed"),
                       self.notice("Background command completed", "completed"), self.notice("Background command was stopped"),
                       dict(self.notice(), origin=dict(kind="human"))):  # a pessoa pode colar o mesmo texto
            self.assertTrue(self.reopened(*self.ended(), notice)["proprio"])

    def test_reopening_a_stopped_chat_keeps_it_waiting_for_the_person(self):
        stopped = [*self.ended(), self.row("user", "[Request interrupted by user]", 800)]
        answer = self.row("assistant", "Vou refazer o comando.", stop="tool_use")
        peer = self.row("user", "Siga com o guia", origin=dict(kind="peer"), isMeta=True)  # é assim que o Claude grava
        for name, rows, waits in (("nada depois", [], True), ("aviso de sessão anterior", [self.notice()], True), ("vários avisos", [self.notice(), self.notice()], True),
                                  ("comandos num aviso só", self.many()[:1], True), ("ajudantes num aviso só", self.many()[1:], True),
                                  ("aviso e resposta do agente", [self.notice(), answer], False),
                                  ("comando que terminou", [self.notice("Background command completed", "completed")], False),
                                  ("recado de outro chat, ainda sem resposta", [peer], True), ("recado de outro chat e resposta", [peer, answer], False),
                                  ("mensagem da pessoa", [self.row("user", "Siga", origin=dict(kind="human"))], False)):
            with self.subTest(name):
                self.reopened(*stopped, *rows)
                decisions._found.clear()
                left = decisions._chat(self.home / ".claude/projects/p" / (CHAT % 2 + ".jsonl")) or {}
                self.assertEqual(left.get("espera") == "interrompido", waits)

    def test_a_text_block_that_is_not_text_does_not_break_the_reading(self):
        for strange in (5, dict(a=1), ["x"], True):
            for role, extra in (("user", dict(origin=dict(kind="task-notification"))), ("user", {}), ("assistant", {})):
                odd = self.row(role, "", **extra)
                odd["message"].update(content=[dict(type="text", text=strange)], **(dict(stop_reason="end_turn") if role == "assistant" else {}))
                with self.subTest(strange=strange, role=role, extra=extra):
                    self.reopened(*self.ended(), odd)
                    decisions._found.clear()
                    self.assertIsNone(decisions._chat(self.home / ".claude/projects/p" / (CHAT % 2 + ".jsonl")))

    def test_the_notice_keeps_the_question_and_the_conversation_closed(self):
        path = self.home / ".claude/projects/p" / (CHAT % 2 + ".jsonl")
        question = self.row("assistant", "Terminei.\n\nPosso publicar?", 840, "end_turn")
        self.reopened(self.ended()[0], question, self.notice())
        left = decisions._chat(path)
        self.assertEqual((left["texto"], left.get("espera")), ("Posso publicar?", None))
        self.assertTrue(conversations.read(path)["encerrado"])
        self.reopened(*self.ended(), self.notice())
        self.assertIsNone(decisions._chat(path))  # não cria "Você parou o chat"

    def test_a_valid_line_in_an_unexpected_shape_is_ignored(self):
        self.chat(2, "Terminei o rascunho.", stop="tool_use")
        fronts.define(self.store, "+Guia", agent="$2")
        with (self.home / ".claude/projects/p" / (CHAT % 2 + ".jsonl")).open("a", encoding="utf-8") as log:
            for row in ('{"type":"assistant","message":"texto SendMessage"}', '[{"type":"assistant"},"SendMessage"]',
                        '{"type":"user","message":["SendMessage"]}'):
                log.write(row + "\n")
        self.assertEqual(agents_screen.cards(self.store, self.cfg)["coordenadores"][0]["agente"]["frase"], "Terminei o rascunho.")
        agents_talks.listing(self.store, self.cfg)
        agents_screen.waiting_for_you(self.store, self.cfg)

    def test_a_pair_left_without_messages_and_a_saved_list_in_another_shape_do_not_break_the_talks(self):
        face = lambda name: dict(nome=name, cor=None, numero=None, papel="desenvolvedor")
        talk = lambda key, *texts: dict(chave=key, pares=dict(a=face("Guia"), b=face("Plano")), lados=dict(a=None, b=None),
                                        mensagens=[dict(de="a", em=NOW.isoformat(), texto=text, card=None) for text in texts])
        self.store.terms = ["Loja Alfa"]
        with patch.object(agents_talks, "_collect", return_value=([talk("um", "Visita da Loja Alfa"), talk("dois", "Pode seguir.")], {})):
            found = agents_talks.listing(self.store, self.cfg)["conversas"]
        self.assertEqual([item["chave"] for item in found], ["dois"])
        agents_talks._listed.clear()
        (self.home / "dados/local/telas/pares.json").write_text("[]", encoding="utf-8")
        with self.assertRaises(KeyError):
            agents_talks.exchange(self.store, self.cfg, "dois")

    def test_a_target_given_by_number_reaches_that_agent_and_not_a_chat_without_name(self):
        self.chat(2, self.send("%12", "Pode seguir com o guia."))
        self.chat(12, "Certo.", title="Guia")
        self.chat(30, "Outro.", title="$30")
        talk = agents_talks.listing(self.store, self.cfg)["conversas"]
        self.assertEqual([[side["numero"] for side in item["entre"]] for item in talk], [[2, 12]])

    def test_the_panel_names_a_front_owner_with_the_percent_sign(self):
        self.chat(2, "Terminei.")
        fronts.define(self.store, "+Guia", agent="$2")
        self.chat(5, "Pronto.")
        with patch.object(agents_screen, "_opened", return_value={}), patch.object(agents_screen._Board, "person",
                          return_value=dict(mensagem=None, coordena="$2")):
            self.assertEqual(agents_screen.detail(self.store, self.cfg, "$5")["coordenador"], "%2")

    def test_messages_are_read_in_parts_and_only_the_end_of_a_huge_stretch(self):
        row = lambda text, key: json.dumps(dict(type="assistant", timestamp=NOW.isoformat(),
                                                message=dict(content=self.send("alvo", text, key))), separators=(",", ":"))
        path = self.home / "historico.jsonl"
        path.write_text("\n".join([row("velho", "a"), "x" * 3000, row("novo", "b")]) + "\n" + row("incompleto", "c"), encoding="utf-8")
        with patch.object(agents_talks, "LINE_CAP", 1024):
            self.assertEqual([item[3] for item in agents_talks._envios(path)[0]], ["velho", "novo"])
            agents_talks._sent.clear()
            with patch.object(agents_talks, "SENT_CAP", 700):
                self.assertEqual([item[3] for item in agents_talks._envios(path)[0]], ["novo"])

    def test_the_routes_need_the_page_token(self):
        board = server.make_server(self.store, self.cfg, port=0)
        threading.Thread(target=board.serve_forever, daemon=True).start()
        self.addCleanup(board.server_close)
        self.addCleanup(board.shutdown)
        base = "http://127.0.0.1:%d/api/tela-agentes" % board.server_address[1]
        for path in ("", "/esperas", "/conversas", "/%241"):
            with self.assertRaises(urllib.error.HTTPError) as refused:
                urllib.request.urlopen(base + path)
            self.assertEqual(refused.exception.code, 403, path)
        token = board.RequestHandlerClass.token
        for path in ("", "/esperas", "/conversas"):
            with urllib.request.urlopen(urllib.request.Request(base + path, headers={"X-YABook-Token": token})) as answer:
                self.assertEqual(answer.status, 200, path)


if __name__ == "__main__":
    unittest.main()
