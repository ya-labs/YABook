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
from test_troca import PARTE, TrocaBase, stamp


class FilaBase(TrocaBase):
    def setUp(self):
        super().setUp()
        os.environ["YABOOK_FILA_ENSAIO"] = "1"  # a fila ainda não foi liberada: só os testes a abrem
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

    def event(self, chat, kind, card, *args, code=0):
        return self.cli(chat, "evento", kind, "--card", self.n(card), *args, code=code)

    def doubt(self, chat, card, *args, text="Falta a regra", **options):
        return self.event(chat, "duvida", card, "--travou", text, "--opcao", "Usar A", "--opcao", "Usar B", "--recomendada", "2", *args, **options)

    def automatic(self, text="Faça."):
        """Uma mensagem deste programa, como o Claude Code a grava."""
        return self.person("The yabook plugin sent a message:\n<yabook-pedido id=\"x\">\n%s\n</yabook-pedido>" % text, origin=dict(kind="plugin", name="yabook"))

    def first(self, chat="dev1"):
        """O desenvolvedor pega a primeira tarefa e a entrega."""
        self.cli(chat, "proxima")
        return self.cli(chat, "entregar", self.n(self.cards[0]), "--texto", "Pronto.")


class TrancadaTest(FilaBase):
    """Sem a variável do ensaio a fila não roda, nem com a chave e os avisos que um ensaio deixou."""
    def test_every_command_but_off_and_state_refuses(self):
        del os.environ["YABOOK_FILA_ENSAIO"]
        number = self.n(self.cards[0])
        for args in (("ligar", "+Vendas"), ("avisos",), ("limpar",), ("distribuir",), ("proxima",), ("entregar", number, "--texto", "x"), ("soltar", number),
                     ("responder", number, "--texto", "x"), ("evento", "comecou", "--card", number)):
            with self.subTest(args[0]):
                self.assertEqual(self.cli("dev1", *args, code=2).strip(), "YABook: A fila ainda não foi liberada.")
        self.assertFalse(fila.pasta().exists()); self.assertIsNone(self.owner(self.cards[0]))
        self.cli("coord", "estado"); self.cli("coord", "desligar")

    def test_left_on_by_a_trial_nothing_runs_and_the_chat_still_cleans(self):
        self.turn_on(); self.cli("dev1", "proxima"); self.doubt("dev1", self.cards[0]); self.mod("coord")
        troca.pedir("dev1", "Faça", por="coord", trocar=True, card=self.cards[1])
        face = [dict(papel=papel, nome="+Vendas") for papel in ("coordenador", "desenvolvedor")]
        self.assertTrue(all(map(fila.linhas, face))); self.assertTrue(fila.pendencias("coord"))
        del os.environ["YABOOK_FILA_ENSAIO"]
        before = {path: path.read_bytes() for path in fila.pasta().rglob("*.json")}
        self.assertEqual([fila.ligadas(), *map(fila.linhas, face), fila.pendencias("coord")], [{}, "", "", []])
        for chat in ("coord", "dev1"):
            self.rotina(chat)
        event = dict(session_id="dev1", transcript_path=str(self.transcript), last_assistant_message="Azul ou verde?",
                     tool_input=dict(questions=[dict(question="Azul ou verde?", options=[])]))
        self.write([self.automatic(), self.answer("Azul ou verde?")])
        self.assertEqual(fila.recusar(event), ""); fila.terminou(event)
        fila.comecar("dev1", self.cards[1]); self.assertNotEqual(self.role(self.cards[1]), "ativo")
        self.assertEqual(self.mod("dev1"), ("avisar", fila.TRANCADA))  # o pedido da fila que ficou na caixa
        self.assertEqual({path: path.read_bytes() for path in fila.pasta().rglob("*.json")}, before)
        self.write([self.person("Oi"), self.answer("Feito.")])
        troca.guardar_parte(PARTE, "dev1"); troca.pedir("dev1", por="dev1")
        self.assertEqual(self.mod("dev1", "dev1b")[0], "enviar")
        self.assertEqual(fila.desligar(), 0); self.assertFalse((fila.pasta() / "ligada.json").exists())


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
        return super().event(chat, kind, card or self.cards[0], *args, code=code)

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

    def test_open_question_to_the_person_spends_no_turn_and_is_not_hidden_by_an_automatic_one(self):
        self.turn_on(); self.size(260_000)
        asked = [self.person("oi"), self.answer("Resumo.\n\n**Você decide:** apago a tabela antiga ou guardo?")]
        big = json.loads(self.transcript.read_text(encoding="utf-8").splitlines()[-1])
        asked[1]["message"]["usage"] = big["message"]["usage"]
        self.write(asked)
        for reason in ("frio", "etapa"):
            self.assertFalse(self.trigger("coord", reason))
        self.assertEqual(troca.pedidos("coord"), [])
        self.write([*asked, self.automatic(), self.answer("Bilhete gravado.")])
        troca.guardar_parte(PARTE, "coord"); self.ask_swap()
        self.assertIn("pergunta aberta", self.mod("coord")[1])
        self.write([*asked, dict(self.person("Guarde"), timestamp=stamp(-5)), self.answer("Guardada.")])
        troca.guardar_parte(PARTE, "coord"); self.ask_swap()
        self.assertEqual(self.mod("coord", "coord-b")[0], "enviar")

    def ask_swap(self):
        return troca.pedir("coord", por="coord")

    def test_delivered_question_without_answer_holds_the_coordinator_and_goes_in_the_note(self):
        self.turn_on(); self.cli("dev1", "proxima"); self.doubt("dev1", self.cards[0])
        self.mod("coord"); self.size(260_000)
        self.assertFalse(self.trigger("coord", "frio"))
        troca.guardar_parte(PARTE, "coord"); self.ask_swap()
        self.assertIn("pendência aberta", self.mod("coord")[1])

    def test_question_the_developer_went_on_with_is_one_line_of_the_note(self):
        self.turn_on(); self.cli("dev1", "proxima"); self.doubt("dev1", self.cards[0], "--segue")
        self.mod("coord")
        self.assertEqual([(item["aberta"], "seguiu com a opção 2" in item["texto"]) for item in troca._pendencias("coord")], [(False, True)])
        troca.guardar_parte(PARTE, "coord"); self.ask_swap()
        self.assertEqual(self.mod("coord", "coord-b")[0], "enviar")
        note = next((troca.pasta() / "bilhetes").glob("*.md")).read_text(encoding="utf-8")
        self.assertIn("- Falta a regra; ele seguiu com a opção 2", note)

    def test_what_would_refuse_the_swap_spends_no_turn(self):
        self.turn_on(); self.size(260_000)
        for change in (dict(rodando=["x"]), dict(rodando=None), dict(agendadas=["x"]), dict(ajudantes=1), dict(caixa="rascunho")):
            self.assertFalse(troca.gatilho(self.facts(conversa="coord", motivo="frio", **change))["pediu"], change)
        (self.repo / "a.txt").write_text("x"); self.git("add", "a.txt")
        self.assertFalse(self.trigger("coord", "frio"))
        self.assertEqual(troca.pedidos("coord"), [])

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


class UmaVezTest(FilaBase):
    """O card chega uma vez, a quem é dono dele, e nada fica para trás quando ele muda de mão."""

    def orders(self, chat="dev1"):
        return [item["texto"].splitlines()[0] for item in troca.pedidos(chat)]

    def test_adjustment_asked_while_busy_is_one_turn_and_no_other_card_comes_with_it(self):
        self.turn_on(); self.first(); self.mod("dev1", "dev1-b")
        self.event("coord", "revisao_pediu", self.cards[0], "--texto", "Falta o teste")
        said = self.cli("dev1-b", "entregar", self.n(self.cards[1]), "--texto", "ok")
        self.assertIn("há um ajuste em " + self.n(self.cards[0]), said)
        self.assertEqual(self.orders(), ["A revisão pediu ajuste em %s Um." % self.n(self.cards[0])])
        self.assertIn("Falta o teste", self.mod("dev1-b")[1])
        self.assertIn("A próxima é " + self.n(self.cards[2]), self.cli("dev1-b", "entregar", self.n(self.cards[0]), "--texto", "Ajustado"))
        for _ in range(2):
            self.rotina("dev1-b"); self.later(400)
        self.assertEqual(len(self.orders()), 1)
        self.assertIn(self.n(self.cards[2]) + " Três", self.mod("dev1-b", "dev1-c")[1])
        for _ in range(2):
            self.rotina("dev1-c"); self.later(400)
        self.assertEqual(self.orders(), [])
        self.assertEqual([item["card"] for item in self.notes("proxima")], [self.n(card) for card in self.cards[:3]])

    def test_adjustment_taken_by_command_brings_what_to_fix_and_is_not_sent_again(self):
        self.turn_on(); self.first()
        troca._tirar("dev1", troca.pedidos("dev1")[0], "trocou")
        self.cli("dev1", "entregar", self.n(self.cards[1]), "--texto", "ok")
        self.event("coord", "revisao_pediu", self.cards[1], "--texto", "Falta o teste")
        self.assertIn("Falta o teste", self.cli("dev1", "proxima"))
        self.rotina("dev1"); self.later(400); self.rotina("dev1")
        self.assertEqual(self.notes("revisao_pediu")[0]["estado"], "feito")

    def test_task_taken_by_command_leaves_the_box_for_good(self):
        self.turn_on(); self.first()
        self.assertEqual(len(self.orders()), 1)
        self.assertIn(self.n(self.cards[1]), self.cli("dev1", "proxima"))
        for _ in range(2):
            self.rotina("dev1"); self.later(400)
        self.assertEqual((self.orders(), self.notes("proxima")[-1]["estado"]), ([], "feito"))

    def test_own_failure_does_not_make_the_card_come_again(self):
        self.turn_on(); self.first(); self.mod("dev1", "dev1-b")
        with patch("tasks_runtime.store.now", return_value=stamp(5)):
            self.event("dev1-b", "teste_falhou", self.cards[1], "--texto", "quebrou")
        self.event("coord", "revisao_pediu", self.cards[0], "--texto", "Falta o teste")
        self.mod("dev1-b")
        self.assertIn("Volte a " + self.n(self.cards[1]), self.cli("dev1-b", "entregar", self.n(self.cards[0]), "--texto", "Ajustado"))
        self.assertEqual(self.orders(), [])

    def test_second_adjustment_before_the_first_arrives_goes_with_it(self):
        self.turn_on(); self.first()
        for text in ("Falta o teste", "Nome errado"):
            self.event("coord", "revisao_pediu", self.cards[0], "--texto", text)
        self.assertEqual(sum("ajuste" in line for line in self.orders()), 1)
        texts = [item["texto"] for item in troca.pedidos("dev1") if "ajuste" in item["texto"]]
        self.assertIn("Falta o teste", texts[0]); self.assertIn("Nome errado", texts[0])

    def test_card_delivered_again_counts_once_in_the_summary(self):
        self.turn_on(); self.first()
        self.event("coord", "revisao_pediu", self.cards[0], "--texto", "Falta o teste")
        self.cli("dev1", "entregar", self.n(self.cards[1]), "--texto", "Pronto."); self.mod("dev1")
        self.cli("dev1", "entregar", self.n(self.cards[0]), "--texto", "Com o teste.")
        done = [item["card"] for item in fila.Fila("+Vendas").ler()["entregues"]]
        self.assertEqual(sorted(done), sorted(self.n(card) for card in self.cards[:2]))

    def test_question_tool_goes_through_the_hook_only_in_claude(self):
        root = Path(fila.__file__).resolve().parents[3]
        has = lambda name: "AskUserQuestion" in (root / "hooks" / name).read_text(encoding="utf-8")
        self.assertEqual([has(name) for name in ("claude.json", "hooks.json", "codex.json")], [True, False, False])

    def test_order_of_a_card_that_changed_is_closed_before_and_inside_the_box(self):
        self.turn_on(); self.first()
        self.event("coord", "revisao_pediu", self.cards[0], "--texto", "Falta o teste")
        self.tasks.edit(self.cards[0], unset=("fila",))
        self.rotina("dev1")
        self.assertEqual((self.notes("revisao_pediu")[0]["estado"], [line for line in self.orders() if "ajuste" in line]), ("fechado", []))

    def test_released_card_takes_the_adjustment_and_the_answer_with_it(self):
        self.turn_on("coord", "dev1", "dev2"); self.first()
        self.event("coord", "revisao_pediu", self.cards[0], "--texto", "Falta o teste")
        self.cli("coord", "soltar", self.n(self.cards[0]))
        self.assertIn(self.n(self.cards[0]) + " Um", self.cli("dev2", "proxima"))
        self.rotina("dev1"); self.mod("dev1", "dev1-b")
        self.assertEqual(self.mod("dev1-b"), ("nada", ""))
        self.assertEqual((self.owner(self.cards[0]), capture.chosen(self.store, self.key("dev1-b"))), (self.devs["dev2"], self.cards[1]))
        with self.assertRaisesRegex(ValueError, "reservado para"):
            fila.comecar("dev1-b", self.cards[0])

    def test_answer_of_a_released_card_goes_to_who_has_it_now(self):
        self.turn_on("coord", "dev1", "dev2")
        self.cli("dev1", "proxima")
        self.doubt("dev1", self.cards[0], "--segue")
        self.cli("coord", "soltar", self.n(self.cards[0]))
        self.cli("dev2", "proxima")
        self.assertIn("$3 vai ser acordado", self.cli("coord", "responder", self.n(self.cards[0]), "--texto", "Use A"))
        self.assertEqual([[line.partition(" ")[0] for line in self.orders(chat)] for chat in ("dev1", "dev2")], [["Sua"], ["Resposta"]])

    def test_released_card_does_not_go_back_alone_to_who_lost_it(self):
        self.turn_on(); self.cli("dev1", "proxima")
        self.assertIn("não volta sozinho para $2", self.cli("coord", "soltar", self.n(self.cards[0])))
        self.rotina("coord")
        self.assertEqual((self.owner(self.cards[0]), self.owner(self.cards[1])), (None, self.devs["dev1"]))

    def test_released_or_off_in_the_middle_of_the_cleaning_keeps_the_link(self):
        for number, stop in enumerate((("soltar", self.n(self.cards[1])), ("desligar",))):
            with self.subTest(stop[0]):
                chat = "dev%d" % (number + 1)
                self.turn_on("coord", chat)
                if number:
                    self.cli(chat, "proxima"); self.cli(chat, "entregar", self.n(self.cards[1]), "--texto", "ok")
                else:
                    self.first()
                done = troca.proximo(self.facts(conversa=chat))
                self.assertEqual(troca.liberar(dict(self.facts(conversa=chat), id=done["id"]))["acao"], "limpar")
                self.cli("coord", *stop)
                self.assertEqual(troca.retomar(dict(self.facts(conversa=chat + "-b"), id=done["id"])), dict(acao="nada"))
                self.assertEqual((troca._estado(chat)["conversa"], troca.chat_de(chat + "-b"), troca.pedidos(chat)), (chat + "-b", chat, []))

    def test_released_during_the_check_stops_before_cleaning(self):
        self.turn_on(); self.first()
        done = troca.proximo(self.facts(conversa="dev1"))
        self.cli("coord", "soltar", self.n(self.cards[1]))
        said = troca.liberar(dict(self.facts(conversa="dev1"), id=done["id"]))
        self.assertEqual((said["acao"], said["motivo"], troca.pedidos("dev1")), ("avisar", "o card foi solto", []))


class NinguemEsperaEmSilencioTest(FilaBase):
    def setUp(self):
        super().setUp()
        self.image = Path(self.tmp.name, "tela.png")
        self.image.write_bytes(b"png")

    def test_card_freed_later_reaches_the_idle_developer_and_the_summary_tells_the_truth(self):
        self.turn_on()
        for card in self.cards[1:]:
            self.tasks.edit(card, dict(dependencias=[self.cards[0]]))
        self.first()
        text = self.notes("resumo")[0]["texto"]
        self.assertNotIn("vazia", text); self.assertIn("Esperando: ", text)
        self.tasks.merge_confirmed = True
        self.tasks.edit(self.cards[0], dict(coluna="concluido"))
        self.rotina("coord")
        self.assertEqual(self.owner(self.cards[1]), self.devs["dev1"])
        self.assertIn(self.n(self.cards[1]) + " Dois", self.mod("dev1", "dev1-b")[1])

    def test_merged_and_answered_give_the_card_at_once(self):
        self.turn_on("coord", "dev1", "dev2")
        for card in self.cards[1:]:
            self.tasks.edit(card, dict(dependencias=[self.cards[0]]))
        self.first()
        self.git("branch", "dev")
        self.event("coord", "juntado", self.cards[0], "--commit", "HEAD", "--base", "dev")
        self.assertEqual(self.owner(self.cards[1]), self.devs["dev1"])

    def test_silent_chat_is_not_given_a_card(self):
        self.turn_on()
        self.rotina("dev1")
        path = fila.pasta() / "vistos" / (troca._nome("dev1") + ".json")
        troca._gravar(path, dict(troca._ler(path), ts=time.time() - fila.SUMIU - 60))
        self.rotina("coord")
        self.assertIsNone(self.owner(self.cards[0]))
        self.assertIn("não dá sinal", self.cli("coord", "distribuir"))

    def test_off_works_without_the_board_and_without_the_front(self):
        for name, broken in dict(quadro=patch.object(troca, "_tasks", return_value=(None, {})),
                                 frente=patch.object(fronts, "find", side_effect=KeyError("Frente não encontrada: vendas")),
                                 aviso=patch.object(fila, "_desligar_avisos", side_effect=ValueError("arquivo ruim")),
                                 trava=patch.object(fila, "_trava", side_effect=BlockingIOError("ocupada"))).items():
            for args in ((), ("+Vendas",)):
                with self.subTest(name, args=args):
                    self.turn_on(); self.cli("dev1", "proxima") if not self.owner(self.cards[0]) else None
                    with broken:
                        self.cli("coord", "desligar", *args)
                    self.assertEqual((fila.ligadas(), troca._marca_geral().exists()), ({}, False))
                    self.assertFalse(troca.situacao(dict(conversa="dev1"))["ligado"])

    def test_off_after_the_front_was_deleted(self):
        self.turn_on(); self.first()
        fronts.delete(self.store, "+Vendas")
        self.cli("coord", "desligar")
        self.assertEqual((fila.ligadas(), troca._marca_geral().exists(), troca.pedidos("dev1")), ({}, False, []))

    def test_off_and_on_again_does_not_lose_the_question(self):
        self.turn_on(); self.cli("dev1", "proxima"); self.doubt("dev1", self.cards[0])
        self.cli("coord", "desligar"); self.turn_on()
        self.rotina("coord")
        self.assertIn("Falta a regra", self.mod("coord")[1])

    def test_answer_by_card_with_two_open_questions_is_refused_with_both(self):
        self.turn_on(); self.cli("dev1", "proxima")
        self.event("dev1", "conflito", self.cards[0], "--travou", "Apago a tabela antiga?", "--opcao", "Apagar", "--opcao", "Guardar", "--recomendada", "2")
        self.event("dev1", "tela", self.cards[0], "--imagem", str(self.image), "--pergunta", "Ficou bom?")
        said = self.cli("coord", "responder", self.n(self.cards[0]), "--texto", "Sim, pode", code=2)
        for item in self.notes()[-2:]:
            self.assertIn(item["id"], said)
        self.assertIn("Apago a tabela antiga?", said); self.assertIn("Ficou bom?", said)
        self.assertFalse(any(item.get("respondida") for item in self.notes()))

    def test_same_failure_after_another_delivery_is_told_again(self):
        self.turn_on(); self.cli("dev1", "proxima")
        fail = lambda: self.event("coord", "teste_falhou", self.cards[0], "--texto", "test_login falhou")
        self.cli("dev1", "entregar", self.n(self.cards[0]), "--texto", "v1")
        fail(); self.assertIn("há pouco", fail())
        self.mod("dev1", "dev1-b"); self.mod("dev1-b")
        with patch("tasks_runtime.store.now", return_value=stamp(5)):  # outra entrega, outro segundo
            self.cli("dev1-b", "entregar", self.n(self.cards[0]), "--texto", "v2")
            self.assertIn("vai ser acordado", fail())
        self.assertEqual(self.data(self.cards[0])["fila"]["estado"], "reservado")

    def test_fall_in_the_middle_of_a_question_leaves_only_one(self):
        self.turn_on(); self.cli("dev1", "proxima")
        with patch.object(fila.Fila, "gravar", side_effect=OSError("caiu")):
            self.doubt("dev1", self.cards[0], code=2)
        self.doubt("dev1", self.cards[0])
        self.cli("coord", "responder", self.n(self.cards[0]), "--texto", "Use A")
        self.assertIsNone(fila.Fila("+Vendas").leitura().reason(self.data(self.cards[0])))

    def test_reopened_chat_is_unlocked_by_the_short_turn(self):
        self.turn_on(); self.first()
        self.assertEqual(self.mod("dev1", rodando=None)[0], "avisar")
        self.rotina("dev1", cortado=True)  # é o que o mod manda do chat reaberto: `troca_mod.mjs`
        self.assertIn("responda só ok", self.mod("dev1", rodando=None)[1])
        self.assertEqual(self.mod("dev1", "dev1-b")[0], "enviar")

    def test_failed_assumption_says_so_and_the_state_command_finishes_it(self):
        self.turn_on()
        with patch.object(fila, "_trava", side_effect=BlockingIOError("ocupada")):
            said = self.submit("yabook assume coordenador do +Vendas", "novo")
        self.assertIn("assumiu o cargo de coordenador", said); self.assertIn("estado`", said); self.assertIn("ocupada", said)
        self.assertTrue((fila.pasta() / "vendas.assumindo").exists())
        self.assertIn("## Bilhete do coordenador anterior", self.cli("novo", "estado"))
        self.assertFalse((fila.pasta() / "vendas.assumindo").exists())
        self.assertFalse(troca.situacao(dict(conversa="coord"))["ligado"])

    def test_failed_assumption_is_finished_by_the_routine(self):
        self.turn_on(); self.cli("dev1", "proxima"); self.doubt("dev1", self.cards[0])
        with patch.object(fila, "_trava", side_effect=BlockingIOError("ocupada")):
            self.submit("yabook assume coordenador do +Vendas", "novo")
        self.assertTrue(troca.situacao(dict(conversa="novo"))["ligado"])
        self.rotina("novo")
        self.assertEqual((troca.pedidos("coord"), len(troca.pedidos("novo"))), ([], 1))

    def test_screen_adjustment_stays_with_who_made_the_screen(self):
        self.turn_on("coord", "dev1", "dev2")
        self.cli("dev1", "proxima")
        self.event("dev1", "tela", self.cards[0], "--imagem", str(self.image), "--pergunta", "Bom?")
        self.mod("coord")
        said = self.cli("coord", "responder", self.n(self.cards[0]), "--texto", "Aumente o botão")
        self.assertIn("no começo da fila de $2", said)
        self.rotina("coord"); self.rotina("dev1")
        new = fronts.find(self.store, "+Vendas")["cards"][0]["tarefa"]
        self.assertEqual((self.owner(new), troca.pedidos("dev1")), (self.devs["dev1"], []))  # chega depois da entrega em andamento
        self.assertNotIn(self.n(new) + " ", self.cli("dev2", "proxima"))
        self.assertIn("A próxima é " + self.n(new), self.cli("dev1", "entregar", self.n(self.cards[0]), "--texto", "Pronto."))

    def test_screen_adjustment_does_not_take_the_place_of_the_task_on_its_way(self):
        self.turn_on(); self.cli("dev1", "proxima")
        self.event("dev1", "tela", self.cards[0], "--imagem", str(self.image), "--pergunta", "Bom?")
        self.mod("coord")
        self.cli("dev1", "entregar", self.n(self.cards[0]), "--texto", "Pronto.")
        self.cli("coord", "responder", self.n(self.cards[0]), "--texto", "Aumente o botão")
        new = fronts.find(self.store, "+Vendas")["cards"][0]["tarefa"]
        self.assertEqual(self.owner(new), self.devs["dev1"])
        self.assertIn(self.n(self.cards[1]) + " Dois", self.mod("dev1", "dev1-b")[1])
        self.doubt("dev1-b", self.cards[1])  # parado numa dúvida, o card de agora continua sendo este
        for _ in range(3):
            self.rotina("dev1-b"); self.rotina("coord"); self.later(400)
        self.assertEqual(troca.pedidos("dev1"), [])
        self.cli("coord", "responder", self.n(self.cards[1]), "--texto", "Use A"); self.mod("dev1-b")
        self.assertIn("A próxima é " + self.n(new), self.cli("dev1-b", "entregar", self.n(self.cards[1]), "--texto", "Pronto."))
        self.assertEqual(len(troca.pedidos("dev1")), 1)

    def test_delivery_lists_what_git_does_not_have(self):
        self.turn_on(); self.cli("dev1", "proxima")
        (self.repo / "novo.py").write_text("x")
        self.assertIn("sem Git: novo.py", self.cli("dev1", "entregar", self.n(self.cards[0]), "--texto", "ok"))

    def test_permission_prompt_in_the_developer_chat_reaches_the_coordinator_once(self):
        self.turn_on(); self.cli("dev1", "proxima")
        since = (time.time() - 300) * 1000
        for _ in range(2):
            self.rotina("dev1", esperando=since); self.rotina("coord")
        self.assertEqual(len(self.notes("espera_pessoa")), 1)
        self.assertIn("Só a pessoa pode responder", self.mod("coord")[1])

    def test_answer_that_does_not_arrive_is_told(self):
        self.turn_on(); self.cli("dev1", "proxima"); self.doubt("dev1", self.cards[0])
        self.cli("coord", "responder", self.n(self.cards[0]), "--texto", "Use A")
        self.later(fila.PRAZO + 1); self.rotina("coord")
        self.assertIn("a resposta sobre", self.notes("nao_trocou")[0]["texto"])


class PerguntaNoChatTest(FilaBase):
    ASK = [dict(question='Pego a @3? O card diz "branch atual"', options=[dict(label="Criar branch nova"), dict(label="Branch atual (Recomendado)")])]

    def ask(self, chat="dev1"):
        output, _ = hook.respond(dict(hook_event_name="PreToolUse", tool_name="AskUserQuestion", tool_input=dict(questions=self.ASK), session_id=chat,
                                      transcript_path=str(self.transcript), cwd=str(self.repo)), None)
        return output.get("hookSpecificOutput") or {}

    def stop(self, text, chat="dev1"):
        _, after = hook.respond(dict(hook_event_name="Stop", last_assistant_message=text, session_id=chat, transcript_path=str(self.transcript),
                                     cwd=str(self.repo)), None)
        for action in after:
            action()

    def start(self):
        self.turn_on(); self.cli("dev1", "proxima")
        self.write([self.person("yabook assume desenvolvedor"), self.answer("ok"), self.automatic()])

    def test_question_tool_is_refused_with_the_command_ready(self):
        self.start()
        found = self.ask()
        self.assertEqual(found["permissionDecision"], "deny")
        said = found["permissionDecisionReason"]
        self.assertIn('evento duvida --card %s --travou "Pego a @3? O card diz branch atual" --opcao "Criar branch nova" --opcao "Branch atual" --recomendada 2`'
                      % self.n(self.cards[0]), said)
        self.cli("dev1", "entregar", self.n(self.cards[0]), "--texto", "ok")
        self.write([self.automatic()])
        self.assertIn("encerre a resposta", self.ask()["permissionDecisionReason"])

    def test_question_tool_opens_for_the_person_and_for_everyone_else(self):
        self.assertEqual(self.ask(), {})  # desligada
        self.turn_on()
        self.write([self.automatic()])
        self.assertEqual(self.ask(), {})  # sem card
        self.start()
        self.assertEqual(self.ask("coord"), {})
        self.write([self.automatic(), self.person("Estou aqui, pode perguntar")])
        self.assertEqual(self.ask(), {})

    def test_written_question_goes_to_the_coordinator_at_once_and_once(self):
        self.start()
        text = "Não comecei.\n\n**Você decide:** em qual branch faço o commit?"
        self.stop(text); self.stop(text)
        self.assertEqual(len(self.notes("duvida")), 1)
        said = self.mod("coord")[1]
        self.assertIn("Texto do desenvolvedor, como ele escreveu: Em qual branch faço o commit?", said)
        self.assertIn("não vale como ok", said)
        self.assertIn("falta a resposta", fila.Fila("+Vendas").leitura().reason(self.data(self.cards[0])))
        self.cli("coord", "responder", self.n(self.cards[0]), "--texto", "Na atual")
        self.assertIn("Na atual", self.mod("dev1")[1])

    def test_written_question_is_left_alone_when_it_has_an_owner(self):
        self.start()
        asked = "Qual cor?"
        self.stop("Entregue.\n\n**Você decide:** nada pendente.")
        self.write([self.automatic(), self.person("Oi, como vai o card?")])
        self.stop(asked)  # a pessoa está no chat
        self.write([self.automatic()])
        self.stop(asked, chat="coord")
        self.assertEqual(self.notes("duvida"), [])
        self.doubt("dev1", self.cards[0])
        self.stop(asked)
        self.assertEqual(len(self.notes("duvida")), 1)
        self.cli("coord", "responder", self.n(self.cards[0]), "--texto", "A")
        self.cli("dev1", "entregar", self.n(self.cards[0]), "--texto", "ok")
        self.stop(asked)
        self.assertEqual(len(self.notes("duvida")), 1)

    def test_the_order_says_it_can_start_and_the_branch_rule_is_one(self):
        self.turn_on()
        said = self.cli("dev1", "proxima")
        self.assertIn("Comece agora, sem pedir confirmação", said)
        self.assertIn("Branch: a que o card disser; se ele não disser nenhuma, crie uma", said)


class TravaGeralTest(FilaBase):
    def wake(self, chat, times, **change):
        found = []
        for number in range(times):
            troca.pedir(chat, "aviso %d" % number, tipo="acordar")
            found.append(self.mod(chat, **change)[0])
        return found

    def test_automatic_turns_stop_at_the_limit_until_the_person_speaks(self):
        self.turn_on()
        self.assertEqual(self.wake("coord", troca.TURNOS + 2), ["enviar"] * troca.TURNOS + ["avisar"] * 2)
        did, why = self.mod("coord")
        self.assertIn("turnos automáticos", why)
        self.rotina("coord")
        self.assertEqual(self.notes("limite"), [])  # o do próprio coordenador aparece no chat dele
        self.write([self.person("oi", timestamp=stamp(1))])
        self.assertEqual(self.mod("coord")[0], "enviar")

    def test_limit_of_the_developer_is_told_once_and_a_new_task_passes(self):
        self.turn_on()
        self.wake("dev1", troca.TURNOS + 1)
        self.rotina("dev1"); self.rotina("dev1")
        self.assertEqual(len(self.notes("limite")), 1)
        self.assertIn("parou de acordá-lo", self.mod("coord")[1])
        self.first()
        self.assertIn(self.n(self.cards[1]) + " Dois", self.mod("dev1", "dev1-b")[1])
        self.assertEqual(self.mod("dev1-b")[0], "enviar")  # a conta recomeçou, e o aviso que esperava sai

    def test_the_hour_passes(self):
        self.turn_on()
        self.wake("coord", troca.TURNOS + 1)
        clock = time.time()
        with patch.object(troca.time, "time", return_value=clock + troca.HORA + 1):
            self.assertEqual(self.mod("coord")[0], "enviar")


del TrocaBase
if __name__ == "__main__":
    unittest.main()
