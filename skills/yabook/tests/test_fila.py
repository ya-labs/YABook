"""Fila da frente e avisos (#1328): próxima tarefa, limpar a frente, assumir por chat novo, gatilhos e eventos."""
import io
import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fila
import troca
import yabook_hook as hook
from tasks_runtime import agents, capture, conversations, fronts, role_sheet
from tasks_runtime.commands import Tasks
from test_troca import PARTE, TrocaBase


class FilaBase(TrocaBase):
    def setUp(self):
        super().setUp()
        self.tasks = Tasks(self.store, self.cfg["tasks"])
        self.boss = agents.create(self.store, "claude", "casa", "coord", None)
        fronts.define(self.store, "+Vendas", agent=agents.reference(self.boss), cares="pedidos")
        self.cards = [self.card(name) for name in ("Um", "Dois", "Três", "Quatro")]
        self.devs = {}
        for name in ("dev1", "dev2", "dev3"):
            self.devs[name] = self.dev(name)
        no_projects = patch.object(conversations, "_files", return_value={})
        no_projects.start(); self.addCleanup(no_projects.stop)
        claude = patch.object(hook, "host", lambda event=None: "claude")  # o CI não tem as variáveis do Claude Code
        claude.start(); self.addCleanup(claude.stop)

    def card(self, title):
        found = self.tasks.add("tarefa", title, size=1)["id"]
        fronts.include(self.store, "+Vendas", found)
        return found

    def dev(self, name):
        data = agents.create(self.store, "claude", "casa", name, None)
        front = fronts.find(self.store, "+Vendas")["id"]
        agents.save(self.store, dict(data, equipe=dict(frente=front, cargo="desenvolvedor")))
        return agents.reference(data)

    def turn_on(self, *chats):
        fila.ligar("+Vendas")
        for chat in chats or ("coord", "dev1"):
            self.assertTrue(troca.situacao(dict(conversa=chat))["ligado"])

    def cli(self, chat, *args, code=0):
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID=chat), patch("sys.stdout", new_callable=io.StringIO) as out, \
                patch("sys.stderr", new_callable=io.StringIO) as err:
            found = fila.main([*args, "--repo-dir", str(self.repo)] if args[0] in ("entregar", "evento") else list(args))
        self.assertEqual(found, code, out.getvalue() + err.getvalue())
        return out.getvalue() + err.getvalue()

    def n(self, card):
        return "@%d" % self.store.get(card)["data"]["numero"]

    def data(self, card):
        return self.store.get(card)["data"]

    def role(self, card):
        return self.tasks.roles()[self.data(card)["coluna"]]

    def owner(self, card):
        return (self.data(card).get("fila") or {}).get("agente")

    def notes(self, kind=None):
        return [item for item in troca._ler(fila.pasta() / "vendas.json").get("avisos") or [] if kind in (None, item["tipo"])]

    def mod(self, chat, new=None, **change):
        """O que o mod faz com o chat parado; devolve (o que fez, texto do turno que abriu)."""
        done = troca.proximo(self.facts(conversa=chat, **change))
        if done["acao"] == "limpar":
            done = troca.retomar(dict(self.facts(conversa=new), id=done["id"]))
        if done["acao"] == "enviar":
            troca.comecou(dict(conversa=new or chat, id=done["id"]))
            return "enviar", done["texto"]
        return done["acao"], done.get("motivo", "")

    def rotina(self, chat, **change):
        self.assertEqual(fila.rotina(dict(dict(conversa=chat, parou=False), **change)), {})

    def later(self, seconds):
        """Faz de conta que o tempo passou para os avisos."""
        path = fila.pasta() / "vendas.json"
        dados = troca._ler(path)
        for item in dados["avisos"]:
            item["tentar"] -= seconds
            item["ts"] -= seconds
        troca._gravar(path, dados)

    def first(self, chat="dev1"):
        """O desenvolvedor pega a primeira tarefa e a entrega."""
        self.cli(chat, "proxima")
        return self.cli(chat, "entregar", self.n(self.cards[0]), "--texto", "Pronto.")


class ProximaTest(FilaBase):
    def test_delivery_reserves_the_next_and_the_new_conversation_starts_on_it(self):
        self.turn_on()
        self.assertIn(self.n(self.cards[0]), self.cli("dev1", "proxima"))
        self.assertEqual(self.role(self.cards[0]), "ativo")
        said = self.cli("dev1", "entregar", self.n(self.cards[0]), "--texto", "Pronto.")
        self.assertIn("A próxima é " + self.n(self.cards[1]), said)
        self.assertEqual((self.role(self.cards[0]), self.data(self.cards[0])["fila"]["estado"]), ("validacao", "entregue"))
        self.assertEqual(self.owner(self.cards[1]), self.devs["dev1"])
        did, text = self.mod("dev1", "dev1-b")
        self.assertEqual(did, "enviar")
        self.assertIn("reservada pela fila só para você: %s Dois" % self.n(self.cards[1]), text)
        self.assertIn("bilhete", text)
        self.assertEqual(capture.chosen(self.store, self.key("dev1-b")), self.cards[1])
        self.assertEqual(self.role(self.cards[1]), "ativo")
        self.rotina("dev1-b")
        self.assertEqual([item["estado"] for item in self.notes("proxima")], ["feito", "feito"])
        self.assertEqual(self.mod("dev1-b"), ("nada", ""))
        self.assertIn("A próxima é " + self.n(self.cards[2]), self.cli("dev1-b", "entregar", self.n(self.cards[1]), "--texto", "Pronto."))
        self.assertEqual(self.mod("dev1-b", "dev1-c")[0], "enviar")  # o intervalo de 30 minutos não vale para tarefa nova

    def test_the_closing_words_do_not_hold_a_delivered_task(self):
        self.turn_on()
        self.first()
        self.write([self.person("Vai"), dict(type="assistant", message=dict(content=[dict(type="text", text="Entregue.\n\n**Você decide:** nada pendente.")]))])
        self.assertEqual(self.mod("dev1", "dev1-b")[0], "enviar")

    def test_repeating_the_command_after_a_fall_reserves_nothing_else(self):
        self.turn_on()
        self.cli("dev1", "proxima")
        with patch.object(fila.Fila, "marcar", side_effect=RuntimeError("caiu")), self.assertRaises(RuntimeError):
            self.cli("dev1", "entregar", self.n(self.cards[0]), "--texto", "Pronto.")
        with patch.object(troca, "pedir", side_effect=RuntimeError("caiu")), self.assertRaises(RuntimeError):
            self.cli("dev1", "entregar", self.n(self.cards[0]), "--texto", "Pronto.")
        self.assertEqual(self.owner(self.cards[1]), self.devs["dev1"])
        for _ in range(2):
            self.assertIn(self.n(self.cards[1]), self.cli("dev1", "entregar", self.n(self.cards[0]), "--texto", "Pronto."))
        self.assertEqual(len(troca.pedidos("dev1")), 1)
        self.assertIsNone(self.owner(self.cards[2]))

    def test_fall_between_reserving_and_the_notice_is_repaired_by_the_routine(self):
        self.turn_on()
        fila.Fila("+Vendas").reservar(self.devs["dev1"])
        self.assertEqual(self.notes(), [])
        self.rotina("dev1"); self.rotina("coord")
        self.assertEqual([(item["tipo"], item["estado"]) for item in self.notes()], [("proxima", "caixa")])
        self.assertEqual(len(troca.pedidos("dev1")), 1)

    def test_fall_between_the_box_and_the_file_does_not_repeat(self):
        self.turn_on()
        front = fila.Fila("+Vendas")
        dados = front.ler()
        front.dar(dados, self.devs["dev1"])
        front.gravar(dados)
        front.entregar(dados)  # o pedido entrou na caixa e a gravação seguinte não aconteceu
        self.rotina("dev1")
        self.assertEqual(len(troca.pedidos("dev1")), 1)

    def test_three_developers_at_once_never_get_the_same_card(self):
        self.turn_on("coord", "dev1", "dev2", "dev3")
        got, lock = {}, threading.Barrier(3)

        def take(name):
            front = fila.Fila("+Vendas")
            lock.wait()
            for _ in range(2):
                got.setdefault(name, []).append(front.reservar(self.devs[name])["id"])
        threads = [threading.Thread(target=take, args=(name,)) for name in self.devs]
        [item.start() for item in threads]; [item.join() for item in threads]
        self.assertEqual([len(set(cards)) for cards in got.values()], [1, 1, 1])  # quem já tem recebe o seu
        self.assertEqual(len({cards[0] for cards in got.values()}), 3)

    def test_card_of_another_or_already_running_is_not_given(self):
        self.turn_on("coord", "dev1", "dev2")
        self.tasks.edit(self.cards[0], dict(coluna="andamento"))  # alguém fora da fila trabalha nele
        self.assertIn(self.n(self.cards[1]), self.cli("dev1", "proxima"))
        self.assertIn(self.n(self.cards[2]), self.cli("dev2", "proxima"))
        self.assertIn("reservado para $", self.cli("dev2", "entregar", self.n(self.cards[1]), "--texto", "x", code=2))

    def test_changed_file_holds_the_delivery_before_anything_is_recorded(self):
        self.turn_on()
        self.cli("dev1", "proxima")
        (self.repo / "a.txt").write_text("x")
        self.git("add", "a.txt")
        self.assertIn("Faça o commit", self.cli("dev1", "entregar", self.n(self.cards[0]), "--texto", "x", code=2))
        self.assertEqual(self.role(self.cards[0]), "ativo")

    def test_refused_swap_tries_again_and_tells_the_coordinator_once_after_three(self):
        self.turn_on()
        self.first()
        for count in range(1, 5):
            self.assertEqual(self.mod("dev1", rodando=["teste"])[0], "avisar")
            self.rotina("dev1")
            self.assertEqual(troca.pedidos("dev1"), [])  # não insiste antes da hora
            self.later(fila.DE_NOVO)
            self.rotina("dev1")
            self.assertEqual(len(troca.pedidos("dev1")), 1)
            self.assertEqual(len(self.notes("nao_trocou")), int(count >= 3))
        self.assertIn("segundo plano", self.notes("nao_trocou")[0]["texto"])
        self.assertEqual(self.mod("dev1", "dev1-b")[0], "enviar")  # o motivo passou
        self.assertEqual(self.owner(self.cards[1]), self.devs["dev1"])

    def test_one_hour_busy_also_tells_the_coordinator_once(self):
        self.turn_on()
        self.first()
        self.later(fila.PRAZO + 1)
        self.rotina("coord"); self.rotina("coord")
        self.assertEqual(len(self.notes("nao_trocou")), 1)

    def test_lost_chat_keeps_the_card_and_the_coordinator_can_release_it(self):
        self.turn_on()
        self.cli("dev1", "proxima")
        self.rotina("dev1"); self.rotina("coord")
        clock = time.time()
        for minutes in range(5, 35, 5):
            with patch.object(fila.time, "time", return_value=clock + minutes * 60):
                self.rotina("coord")
        self.assertEqual(len(self.notes("sumiu")), 1)
        self.assertEqual(self.owner(self.cards[0]), self.devs["dev1"])
        self.cli("coord", "soltar", self.n(self.cards[0]))
        self.assertEqual((self.owner(self.cards[0]), self.role(self.cards[0])), (None, "pronto"))

    def test_developer_that_stops_without_delivering_is_told_once(self):
        self.turn_on()
        self.cli("dev1", "proxima")
        self.rotina("dev1", livre=(time.time() - 60) * 1000); self.rotina("coord")
        self.assertEqual(self.notes("sem_entrega"), [])
        since = (time.time() - 700) * 1000
        for _ in range(2):
            self.rotina("dev1", livre=since); self.rotina("coord")
        self.assertEqual(len(self.notes("sem_entrega")), 1)
        self.assertIn(self.n(self.cards[0]), self.mod("coord")[1])

    def test_suspended_computer_is_not_a_lost_chat(self):
        self.turn_on()
        self.cli("dev1", "proxima")
        self.rotina("dev1"); self.rotina("coord")
        clock = time.time()
        for minutes in (600, 605):
            with patch.object(fila.time, "time", return_value=clock + minutes * 60):
                self.rotina("coord")
        self.assertEqual(self.notes("sumiu"), [])

    def test_two_chats_with_the_number_wait_with_the_reason(self):
        self.turn_on()
        self.first()
        dados = troca._ler(fila.pasta() / "vendas.json")
        dados["quem"], dados["avisos"][-1]["estado"] = {}, "espera"
        troca._tirar("dev1", troca.pedidos("dev1")[0], "recusou")
        dados["avisos"][-1]["n"] += 1
        with patch.object(troca, "conversa_de", side_effect=ValueError("$2 tem dois chats ligados; diga a conversa")):
            fila.Fila("+Vendas").entregar(dados)
        self.assertEqual((dados["avisos"][-1]["estado"], dados["avisos"][-1]["motivo"]), ("espera", "$2 tem dois chats ligados; diga a conversa"))


class LimparTest(FilaBase):
    def test_untracked_file_goes_in_the_note_and_does_not_hold_the_swap(self):
        self.turn_on()
        self.cli("dev1", "proxima")
        (self.repo / "rascunho.txt").write_text("x")
        self.cli("coord", "limpar", "--espera", "0")
        self.assertEqual(self.mod("dev1", "dev1-b")[0], "enviar")
        note = next((troca.pasta() / "bilhetes").glob("*.md")).read_text(encoding="utf-8")
        self.assertIn("- **Arquivos não rastreados:** 1\n  - `rascunho.txt`", note)

    def test_each_one_only_clears_when_it_can_and_the_number_stays(self):
        self.turn_on("coord", "dev1", "dev2")
        for chat, card in (("dev1", self.cards[0]), ("dev2", self.cards[1])):
            self.assertIn(self.n(card), self.cli(chat, "proxima"))
        said = self.cli("coord", "limpar", "--espera", "0")
        self.assertEqual(said.count(": ainda não:"), 2)
        self.assertIn("não limpou", said)  # dev3 nunca abriu
        self.assertEqual(self.mod("dev1", "dev1-b")[0], "enviar")
        self.assertEqual(self.mod("dev2", rodando=["teste"])[0], "avisar")
        said = self.cli("coord", "limpar", "--ver")
        self.assertIn("- $2: limpou", said)
        self.assertRegex(said, r"- \$3: não limpou: .*segundo plano")
        self.assertEqual(agents.find_chat(self.store, "claude", "dev1-b")["numero"], 2)
        self.assertEqual(capture.chosen(self.store, self.key("dev1-b"), include_epic=True) or self.cards[0], self.cards[0])
        self.assertEqual([item for item in self.notes() if item["tipo"] != "proxima"], [])


class AssumirTest(FilaBase):
    def assume(self, chat="novo", text="yabook assume coordenador do +Vendas"):
        return self.submit(text, chat)

    def test_off_the_front_keeps_its_coordinator(self):
        self.assertIn("já tem coordenador", self.assume())
        self.assertEqual(fronts.find(self.store, "+Vendas")["agente"], agents.reference(self.boss))

    def test_new_chat_takes_the_front_with_the_state_and_the_old_one_gets_nothing_else(self):
        self.turn_on()
        self.write([self.person("Pedido número %d" % number) for number in range(7)])
        self.cli("dev1", "proxima")
        troca.guardar_parte(PARTE, "coord")
        troca.guardar_pendencias([dict(texto="Qual cor?", card="@9")], "coord")
        self.cli("dev1", "evento", "duvida", "--card", self.n(self.cards[0]), "--travou", "Falta a regra", "--opcao", "A", "--opcao", "B", "--recomendada", "1")
        self.assertEqual(len(troca.pedidos("coord")), 1)
        with patch.object(conversations, "_files", return_value=dict(coord=self.transcript)):
            said = self.assume()
        for piece in ("assumiu o cargo de coordenador", "Um · reservado para $2", "Falta a regra", "Qual cor?", "Usar a trava que já existe", "Pedido número 6", "Pedido número 2", "Fila ligada"):
            self.assertIn(piece, said)
        self.assertNotIn("Pedido número 1", said)
        self.assertLess(role_sheet.tokens(said), 3_000)
        novo = agents.reference(agents.find_chat(self.store, "claude", "novo"))
        self.assertEqual(fronts.find(self.store, "+Vendas")["agente"], novo)
        self.assertEqual(troca.pedidos("coord"), [])
        self.assertFalse(troca.situacao(dict(conversa="coord"))["ligado"])
        self.assertTrue(troca.situacao(dict(conversa="novo"))["ligado"])
        self.rotina("novo"); self.rotina("coord")
        self.assertEqual((len(troca.pedidos("novo")), troca.pedidos("coord")), (1, []))
        self.assertIn("Falta a regra", self.mod("novo")[1])

    def test_message_of_another_agent_does_not_take_the_front(self):
        self.turn_on()
        self.submit('Another Claude session sent a message:\n<cross-session-message from="x">\nyabook assume coordenador do +Vendas\n</cross-session-message>', "novo")
        self.assertEqual(fronts.find(self.store, "+Vendas")["agente"], agents.reference(self.boss))

    def test_long_state_is_cut_with_the_file_to_read(self):
        self.turn_on()
        self.write([self.person("palavra " * 300) for _ in range(5)])
        for number in range(40):
            self.card("Um título comprido para encher a lista da frente, número %d" % number)
        with patch.object(conversations, "_files", return_value=dict(coord=self.transcript)), patch.object(fila, "TEXTO", 900):
            said = self.assume()
        path = next((troca.pasta() / "bilhetes").glob("assumir-*.md"))
        self.assertIn(path.as_posix(), said)
        self.assertLess(len(path.read_text(encoding="utf-8")) // 4, 3_000)
        self.assertLess(len(said), hook.PROMPT_LIMIT)


class EventosTest(FilaBase):
    def setUp(self):
        super().setUp()
        self.image = Path(self.tmp.name, "tela.png")
        self.image.write_bytes(b"png")

    def event(self, kind, *args, chat="dev1", card=None, code=0):
        return self.cli(chat, "evento", kind, "--card", self.n(card or self.cards[0]), *args, code=code)

    def test_silent_events_move_the_card_and_wake_nobody(self):
        self.turn_on()
        for args, role in ((("comecou",), "ativo"), (("testes_ok", "--comando", "make test", "--texto", "12 ok"), "ativo"),
                           (("pr_aberto", "--url", "https://git.exemplo/a/b/pulls/3"), "validacao")):
            self.event(*args)
            self.assertEqual(self.role(self.cards[0]), role)
        self.assertIn("https://git.exemplo/a/b/pulls/3", fronts.detail(self.store, self.cards[0], {})["pr"])
        self.assertEqual((self.notes(), troca.pedidos("coord"), troca.pedidos("dev1")), ([], [], []))

    def test_merged_needs_the_proof_of_the_local_git(self):
        self.turn_on()
        self.git("branch", "dev")
        self.git("checkout", "-qb", "77-um")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "feat: um")
        self.tasks.edit(self.cards[0], dict(entrega=dict(branch="77-um"), coluna="testes"))
        self.assertIn("ficou onde está", self.event("juntado"))
        self.assertEqual(self.role(self.cards[0]), "validacao")
        self.git("branch", "-f", "dev", "77-um")
        self.event("juntado", "--texto", "agora sim")
        self.assertEqual(self.role(self.cards[0]), "concluido")

    def test_failure_and_review_wake_the_developer_of_the_card(self):
        self.turn_on()
        self.first()
        self.mod("dev1", "dev1-b")
        self.event("revisao_pediu", "--texto", "Falta o teste", chat="coord")
        self.assertEqual(self.role(self.cards[0]), "ativo")
        did, text = self.mod("dev1-b")
        self.assertEqual(did, "enviar")
        self.assertIn("Falta o teste", text)
        self.assertIn("não vale como ok", text)
        self.assertEqual(capture.chosen(self.store, self.key("dev1-b")), self.cards[0])
        self.assertIn("Volte a " + self.n(self.cards[1]), self.cli("dev1-b", "entregar", self.n(self.cards[0]), "--texto", "Ajustado."))
        self.assertEqual(capture.chosen(self.store, self.key("dev1-b")), self.cards[1])
        self.assertIn("conserte", self.event("teste_falhou", "--texto", "quebrou", chat="dev1-b", card=self.cards[1]))
        self.assertEqual(troca.pedidos("dev1"), [])

    def test_question_wakes_the_coordinator_and_the_answer_the_developer(self):
        self.turn_on()
        self.cli("dev1", "proxima")
        args = ("duvida", "--travou", "Falta a regra", "--opcao", "Usar A", "--opcao", "Usar B", "--recomendada", "2")
        self.event("duvida", "--travou", "x", "--opcao", "A", "--recomendada", "1", code=2)
        self.event(*args)
        self.assertIn("há pouco", self.event(*args))  # o comando repetido não vira outro aviso
        did, text = self.mod("coord")
        for piece in ("O que travou: Falta a regra", "Opção 2 (recomendada): Usar B", "Dá para seguir: não"):
            self.assertIn(piece, text)
        self.cli("coord", "avisos")
        self.assertEqual(self.mod("coord"), ("nada", ""))
        self.assertIn("falta a resposta", fila.Fila("+Vendas").leitura().reason(self.data(self.cards[0])))
        self.cli("coord", "responder", self.n(self.cards[0]), "--texto", "Use A.")
        self.assertIn("Use A.", self.mod("dev1")[1])
        self.assertIsNone(fila.Fila("+Vendas").leitura().reason(self.data(self.cards[0])))
        self.assertIn("Nada espera", self.cli("coord", "responder", self.n(self.cards[0]), "--texto", "De novo", code=2))

    def test_question_that_can_go_on_leaves_the_card_in_the_queue(self):
        self.turn_on()
        self.cli("dev1", "proxima")
        self.assertIn("Siga com a recomendada: B", self.event("conflito", "--travou", "Duas versões", "--opcao", "A", "--opcao", "B", "--recomendada", "2", "--segue"))
        self.assertIn("Dá para seguir: sim", self.mod("coord")[1])
        self.assertIsNone(fila.Fila("+Vendas").leitura().reason(self.data(self.cards[0])))
        self.assertIn("Seguiu com a recomendada: B", self.store.get(self.cards[0])["body"])

    def test_screens_come_one_at_a_time_and_the_answer_is_the_first_of_the_queue(self):
        self.turn_on()
        self.cli("dev1", "proxima")
        for question in ("Está bom assim?", "E o celular?"):
            self.assertIn("Siga o trabalho", self.event("tela", "--imagem", str(self.image), "--pergunta", question))
        self.image.unlink()
        text = self.mod("coord")[1]
        self.assertIn("Está bom assim?", text)
        self.assertNotIn("E o celular?", text)
        self.rotina("coord")
        self.assertEqual(self.mod("coord"), ("nada", ""))
        first = self.notes("tela")[0]
        self.assertTrue(Path(first["imagem"]).is_file())
        self.assertEqual([item["aberta"] for item in troca._pendencias("coord")], [True, False])
        self.cli("coord", "responder", first["id"], "--texto", "O botão ficou pequeno")
        self.assertIn("E o celular?", self.mod("coord")[1])
        cards = [item["tarefa"] for item in fronts.find(self.store, "+Vendas")["cards"]]
        body = self.store.get(cards[0])
        self.assertIn("O botão ficou pequeno", body["data"]["descricao"])
        self.assertIn(first["imagem"], body["body"])
        self.cli("coord", "responder", self.n(self.cards[0]), "--texto", "Ficou bom", "--aprovada")
        self.assertEqual(len(fronts.find(self.store, "+Vendas")["cards"]), 5)
        self.assertEqual(troca._pendencias("coord"), [])
        self.assertIn("A próxima é " + self.n(cards[0]), self.cli("dev1", "entregar", self.n(self.cards[0]), "--texto", "Pronto."))

    def test_summary_with_five_or_an_empty_queue_once(self):
        self.cards += [self.card(name) for name in ("Cinco", "Seis")]
        self.turn_on()
        self.cli("dev1", "proxima")
        for number, card in enumerate(self.cards, 1):
            self.cli("dev1", "entregar", self.n(card), "--texto", "Pronto.")
            troca._tirar("dev1", troca.pedidos("dev1")[0], "trocou") if number < 6 else None
            self.assertEqual(len(self.notes("resumo")), 0 if number < 5 else number - 4)
        self.assertIn("A fila está vazia", self.notes("resumo")[-1]["texto"])
        self.cli("dev1", "entregar", self.n(self.cards[-1]), "--texto", "Pronto.")
        self.assertEqual(len(self.notes("resumo")), 2)
        new = self.card("Sete")
        self.assertIn(self.n(new), self.cli("coord", "distribuir"))  # o livre é chamado sem ninguém entrar no chat dele
        self.assertEqual(self.owner(new), self.devs["dev1"])

    def test_off_records_everything_and_wakes_nobody(self):
        self.event("comecou")
        self.event("tela", "--imagem", str(self.image), "--pergunta", "Está bom?")
        self.event("duvida", "--travou", "x", "--opcao", "A", "--opcao", "B", "--recomendada", "1")
        self.assertIn("desligada", self.cli("dev1", "entregar", self.n(self.cards[0]), "--texto", "Pronto."))
        self.assertEqual({item["estado"] for item in self.notes()}, {"desligado"})
        self.assertFalse(troca._marca_geral().exists())
        self.assertFalse((troca.pasta() / "pedidos").exists())
        self.assertFalse((fila.pasta() / "pendente").exists())
        self.assertEqual([self.owner(card) for card in self.cards[1:]], [None] * 3)
        self.assertNotIn("Fila ligada", self.submit("yabook assume desenvolvedor do +Vendas", "dev1"))

    def test_turning_off_empties_the_boxes_and_turning_on_keeps_the_reserved_card(self):
        self.turn_on()
        self.first()
        self.assertTrue((fila.pasta() / "pendente").exists())
        self.cli("coord", "desligar")
        self.assertEqual((troca.pedidos("dev1"), troca._marca_geral().exists(), (fila.pasta() / "pendente").exists()), ([], False, False))
        self.turn_on()
        self.rotina("dev1")
        self.assertEqual(len(troca.pedidos("dev1")), 1)
        self.assertIn(self.n(self.cards[1]), self.mod("dev1", "dev1-b")[1])

    def test_cut_answer_is_unlocked_without_anyone(self):
        self.turn_on()
        self.first()
        self.mod("dev1", rodando=None)
        self.rotina("dev1", cortado=True)
        self.assertIn("responda só ok", self.mod("dev1", rodando=None)[1])
        self.assertEqual(self.mod("dev1", "dev1-b")[0], "enviar")
        self.rotina("dev1-b")
        self.assertEqual(self.notes("parado"), [])

    def test_chat_off_on_purpose_stays_off_when_the_front_is_turned_on(self):
        troca.mudar_chave(True, chat="dev1")
        troca.mudar_chave(False, chat="dev1")
        fila.ligar("+Vendas")
        self.assertFalse(troca.situacao(dict(conversa="dev1"))["ligado"])
        self.assertTrue(troca.situacao(dict(conversa="dev2"))["ligado"])
        troca.mudar_chave(True, chat="dev1")
        fila.desligar()
        self.assertFalse(troca._marca_geral().exists())
        self.turn_on("dev1")

    def test_old_coordinator_that_assumes_again_is_heard_again(self):
        self.turn_on()
        self.submit("yabook assume coordenador do +Vendas", "novo")
        self.assertFalse(troca.situacao(dict(conversa="coord"))["ligado"])
        self.submit("yabook assume coordenador do +Vendas", "coord")
        self.assertTrue(troca.situacao(dict(conversa="coord"))["ligado"])
        self.assertFalse(troca.situacao(dict(conversa="novo"))["ligado"])

    def test_stop_is_shown_and_told_once(self):
        self.turn_on()
        self.first()
        self.assertEqual(self.mod("dev1", parou=True)[0], "avisar")
        for _ in range(3):
            self.rotina("dev1", parou=True)
        said = self.cli("coord", "avisos")
        self.assertIn("$2 está parado pelo Stop", said)
        self.assertRegex(said, r"\$2 · proxima @\d+ · na caixa: a pessoa apertou Stop")
        self.assertEqual(len(self.notes("parado")), 1)
        self.assertIn("apertou Stop", self.mod("coord")[1])
        self.rotina("dev1")
        self.assertEqual(self.mod("dev1", "dev1-b")[0], "enviar")
        self.assertRegex(self.cli("coord", "avisos"), r"\$2 · proxima @\d+ · acordado")

    def test_answer_cut_by_an_error_is_told_once_even_after_the_order_expires(self):
        self.turn_on()
        self.first()
        self.assertEqual(self.mod("dev1", rodando=None)[0], "avisar")
        for _ in range(3):
            self.rotina("dev1", cortado=True)
        self.assertEqual((self.notes("parado"), len(troca.pedidos("dev1"))), ([], 2))
        did, text = self.mod("dev1", rodando=None)  # um turno curto para destravar, que também é cortado
        self.assertIn("responda só ok", text)
        self.rotina("dev1", cortado=True)
        self.assertEqual(self.mod("dev1", rodando=None)[0], "avisar")
        path = fila.pasta() / "vendas.json"
        dados = troca._ler(path)
        dados["avisos"][-1]["destravar"] -= fila.DE_NOVO
        troca._gravar(path, dados)
        self.rotina("dev1", cortado=True)
        clock = time.time()
        with patch.object(troca.time, "time", return_value=clock + troca.VALIDADE + 60):
            self.assertEqual(self.mod("dev1", rodando=None)[0], "avisar")  # venceu: o motor solta a caixa
            self.rotina("dev1", cortado=True)
        self.later(2 * fila.PRAZO)
        self.rotina("dev1", cortado=True); self.rotina("dev1", cortado=True)
        self.assertEqual(([item["tipo"] for item in self.notes() if item["para"] == "coordenador"], len(troca.pedidos("dev1"))), (["parado"], 1))
        self.assertIn("por erro ou limite", self.mod("coord")[1])
        self.rotina("dev1")
        self.assertEqual(self.mod("dev1", "dev1-b")[0], "enviar")
        self.assertEqual(self.owner(self.cards[1]), self.devs["dev1"])

    def test_commands_go_only_to_who_has_the_role_with_it_on(self):
        self.turn_on()
        self.assertIn("entregar @n", self.submit("yabook assume desenvolvedor do +Vendas", "dev1"))
        self.assertIn("responder", role_sheet.text(self.store, "casa", self.key("coord"), "claude", "coord")[0])
        self.assertNotIn("Fila ligada", self.submit("yabook assume desenhista do +Vendas", "outro"))
        self.assertIn("Só o desenvolvedor", self.cli("coord", "proxima", code=2))
        self.assertIn("Só o coordenador", self.cli("dev1", "responder", "@1", "--texto", "x", code=2))


class GatilhoTest(FilaBase):
    def size(self, tokens):
        with self.transcript.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(type="assistant", message=dict(content=[dict(type="text", text="Feito.")], usage=dict(
                input_tokens=tokens, cache_read_input_tokens=0, cache_creation_input_tokens=0))), separators=(",", ":")) + "\n")

    def trigger(self, chat, reason):
        return troca.gatilho(self.facts(conversa=chat, motivo=reason))["pediu"]

    def test_developer_with_card_goes_straight_and_the_limits_differ(self):
        self.turn_on()
        self.cli("dev1", "proxima")
        self.size(100_000)
        self.assertFalse(self.trigger("dev1", "frio"))
        self.size(200_000)
        self.assertFalse(self.trigger("dev1", "etapa"))
        self.assertTrue(self.trigger("dev1", "frio"))
        self.assertFalse(self.trigger("dev1", "frio"))
        self.assertEqual([item["tipo"] for item in troca.pedidos("dev1")], ["trocar"])

    def test_coordinator_writes_the_part_first(self):
        self.turn_on()
        self.size(260_000)
        self.assertTrue(self.trigger("coord", "etapa"))
        self.assertIn("## Próximo passo", self.mod("coord")[1])
        troca.guardar_parte(PARTE, "coord")
        self.assertEqual(self.mod("coord", "coord-b")[0], "enviar")

    def test_open_screen_spends_no_turn(self):
        self.turn_on()
        self.size(260_000)
        troca.guardar_pendencias([dict(texto="Está bom?", aberta=True)], "coord")
        self.assertFalse(self.trigger("coord", "etapa"))
        self.assertEqual(troca.pedidos("coord"), [])

    def test_stage_mark_exists_only_with_it_on(self):
        self.cli("dev1", "evento", "comecou", "--card", self.n(self.cards[0]))
        self.assertFalse((troca.pasta() / "pedidos").exists())
        self.turn_on()
        self.cli("dev1", "evento", "testes_ok", "--card", self.n(self.cards[0]), "--comando", "t", "--texto", "ok")
        mark = Path(str(troca._sinal("dev1")) + ".etapa")
        self.assertTrue(mark.exists())
        self.trigger("dev1", "etapa")
        self.assertFalse(mark.exists())


del TrocaBase
if __name__ == "__main__":
    unittest.main()
