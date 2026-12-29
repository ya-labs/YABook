"""Frente dona de cada card (#1129): na criação, no plano, no estado do quadro e nos cards antigos."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks as cli
from tasks_runtime import agents, front_owner, fronts, issueflow, sync_data, team
from tasks_runtime.batch import Capture
from tasks_runtime.commands import Tasks
from tasks_runtime.server import Board
from tasks_runtime.store import TaskStore, scaffold


class FrenteDonaTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"))
        env.start(); self.addCleanup(env.stop)
        for name in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID"):
            os.environ.pop(name, None)
        self.root = self.home / "dados"
        scaffold(self.root)
        self.cfg = dict(root=str(self.root), machine="casa")
        (self.home / "config.json").write_text(json.dumps(dict(tasks=self.cfg)), encoding="utf-8")
        self.store = TaskStore(self.root, terms=["Segredo"])
        self.tasks = Tasks(self.store, self.cfg)
        self.dono, self.segundo, self.solto = (agents.create(self.store, "claude", "casa", chat, None)
                                               for chat in ("c-dono", "c-segundo", "c-solto"))
        fronts.define(self.store, "+Vendas", agent="$1", developer="$2")
        fronts.define(self.store, "+Estoque")

    @contextlib.contextmanager
    def chat(self, conversa):
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID=conversa):
            yield

    def criar(self, titulo, conversa=None, **campos):
        with self.chat(conversa) if conversa else contextlib.nullcontext():
            return self.tasks.add("tarefa", titulo, **campos)["id"]

    def gravada(self, card):
        return self.store.get(card)["data"].get("frente_dona")

    def estado(self, maquina="trabalho"):
        return Board(self.store, dict(self.cfg, machine=maquina)).state()

    def dono_na_tela(self, card, **opcoes):
        return next(item for item in self.estado(**opcoes)["tarefas"] if item["id"] == card).get("dono")

    def antigo(self, titulo, conversa=None, **campos):
        """Card de antes do campo, com o evento de criação que a conversa deixou."""
        with patch.object(Tasks, "front_owner", return_value={}):
            return self.criar(titulo, conversa, **campos)

    # Criação ------------------------------------------------------------------
    def test_dono_e_segundo_papel_criam_card_da_frente(self):
        self.assertEqual(self.gravada(self.criar("Card do dono", "c-dono")), "vendas")
        self.assertEqual(self.gravada(self.criar("Card do segundo", "c-segundo")), "vendas")

    def test_frente_da_equipe_vale_para_quem_nao_e_dono(self):
        team.give(self.store, agents.get(self.store, 3), "desenvolvedor", "assumiu", title="", front_name="+Estoque")
        self.assertEqual(self.gravada(self.criar("Card da equipe", "c-solto")), "estoque")

    def test_sem_frente_ou_sem_conversa_nasce_sem_dona(self):
        self.assertIsNone(self.gravada(self.criar("Card solto", "c-solto")))
        self.assertIsNone(self.gravada(self.criar("Card sem conversa")))

    def test_frente_do_card_em_que_o_chat_trabalha_nao_carimba_outro(self):
        card = self.antigo("Card do plano")
        fronts.include(self.store, "+Vendas", card)
        agents.update(self.store, 3, front=card)
        self.assertEqual(fronts.of_chat(self.store, agents.get(self.store, 3))["id"], "vendas")
        self.assertIsNone(self.gravada(self.criar("Outro card", "c-solto")))

    def test_ajudante_conta_como_o_chat_que_o_abriu(self):
        agents.mark_call(self.store, "s", "claude", "c-dono", 1, subagent=True)
        with self.chat("c-dono"):
            self.assertTrue(agents.caller(self.store)["sub"])
        self.assertEqual(self.gravada(self.criar("Card do ajudante", "c-dono")), "vendas")

    def test_numero_repetido_em_dois_pcs_vale_o_da_conversa(self):
        gemeo = dict(agents.get(self.store, 1), maquina="trabalho", _arquivo="trabalho-1.json",
                     chats=[dict(provedor="claude", conversa="c-gemeo")])
        agents.save(self.store, gemeo)
        fronts.define(self.store, "+Estoque", agent="$1@trabalho")
        self.assertEqual(self.gravada(self.criar("Card do outro PC", "c-gemeo")), "estoque")

    def test_pessoa_no_quadro_nao_herda_o_chat_da_janela(self):
        agents.mark_call(self.store, "s", "claude", "c-dono", 1)
        self.assertEqual(self.gravada(self.criar("Card do agente")), "vendas")  # o hook marcou a conversa
        card = Tasks(self.store, self.cfg, origem="quadro").add("tarefa", "Card da pessoa")["id"]
        self.assertIsNone(self.gravada(card))

    def test_captura_carimba_card_e_pergunta(self):
        lote = dict(itens=[dict(chave="a", tipo="tarefa", titulo="Card capturado", size=1,
                                descricao="## Resumo rápido\n\n- **Tarefa** — a\n- **Entrega esperada** — b\n- **Limite** — c")],
                    perguntas=[dict(texto="Qual a cor?", sobre="a")])
        with self.chat("c-dono"), patch("tasks_runtime.batch.validate_task_details"):
            feito = Capture(self.store, self.cfg).apply(lote)
        self.assertEqual([self.gravada(card) for card in feito["criadas"] + feito["perguntas"]], ["vendas", "vendas"])

    def test_issue_achada_pela_conciliacao_nao_e_de_quem_a_rodou(self):
        info = dict(title="Issue de exemplo", body="", number=7, url="https://github.com/ana/app/issues/7", labels=[])
        with self.chat("c-dono"), patch.object(issueflow, "_issue_info", return_value=info), \
                patch.object(issueflow, "issue_parent", return_value=None), patch.object(issueflow, "missing_cards", return_value=["ana/app#7"]):
            minha = issueflow.create_from_issue(self.store, self.cfg, "ana/app#7")
            self.assertEqual(self.gravada(minha), "vendas")
            self.store.path(minha).unlink()
            [achada] = issueflow.create_missing_cards(self.store, self.cfg)
        self.assertIsNone(self.gravada(achada))

    def test_cadastro_ilegivel_nao_impede_criar(self):
        with patch.object(front_owner, "of_origin", side_effect=KeyError("x")):
            self.assertIsNone(self.gravada(self.criar("Card mesmo assim", "c-dono")))

    def test_frente_com_termo_restrito_nao_recusa_o_card(self):
        self.store.terms = ["vendas"]  # o termo entrou na lista depois da frente
        self.assertIsNone(self.gravada(self.criar("Card de exemplo", "c-dono")))

    def test_criar_le_a_conversa_uma_vez_so(self):
        with self.chat("c-dono"), patch.object(agents, "caller", wraps=agents.caller) as caller:
            self.tasks.add("tarefa", "Card contado")
        self.assertEqual(caller.call_count, 1)

    # Quem é a dona -------------------------------------------------------------
    def test_plano_vale_mais_que_quem_criou(self):
        card = self.criar("Card de Vendas", "c-dono")
        self.assertEqual(self.dono_na_tela(card), "vendas")
        fronts.include(self.store, "+Estoque", card)
        self.assertEqual(self.dono_na_tela(card), "estoque")
        self.assertEqual(self.gravada(card), "vendas")  # fora do plano, volta a ser de quem criou

    def test_em_dois_planos_vale_o_principal_e_depois_a_ordem_das_frentes(self):
        card, outro = self.antigo("Card nos dois"), self.antigo("Card nos dois principais")
        numero = fronts.create_plan(self.store, "+Estoque", "Segundo plano")["numero"]
        fronts.link(self.store, "+Estoque", numero, card)
        self.assertEqual(self.dono_na_tela(card), "estoque")
        for nome, cards in (("vendas", [card, outro]), ("estoque", [outro])):  # como dois PCs deixariam
            path = self.root / "frentes" / (nome + ".json")
            path.write_text(json.dumps(dict(json.loads(path.read_text(encoding="utf-8")),
                                            cards=[dict(tarefa=item) for item in cards])), encoding="utf-8")
        self.assertEqual(self.dono_na_tela(card), "vendas")
        self.assertEqual(self.dono_na_tela(outro), "estoque")

    def test_plano_descartado_nao_conta(self):
        card = self.antigo("Card solto")
        numero = fronts.create_plan(self.store, "+Estoque", "Segundo plano")["numero"]
        fronts.link(self.store, "+Estoque", numero, card)
        fronts.discard_plan(self.store, "+Estoque", numero)
        self.assertIsNone(self.dono_na_tela(card))

    def test_trocar_o_coordenador_nao_muda_o_card(self):
        card = self.criar("Card de Vendas", "c-dono")
        fronts.define(self.store, "+Vendas", agent="$3")
        self.assertEqual(self.dono_na_tela(card), "vendas")

    def test_frente_renomeada_apagada_e_unida(self):
        card = self.criar("Card de Vendas", "c-dono")
        fronts.rename(self.store, "+Vendas", "+Comercial")
        self.assertEqual(self.dono_na_tela(card), "vendas")
        fronts.delete(self.store, "+Comercial")
        self.assertIsNone(self.dono_na_tela(card))
        self.tasks.edit(card, dict(prioridade=2))  # o card continua editável
        fronts.rename(self.store, "+Estoque", "+Vendas")  # a que ficou assume o nome da apagada
        self.assertEqual(self.dono_na_tela(card), "estoque")

    def test_frente_renomeada_apagada_e_recriada_com_o_nome_atual(self):
        card = self.criar("Card de Vendas", "c-dono")
        fronts.rename(self.store, "+Vendas", "+Comercial")
        fronts.delete(self.store, "+Comercial")
        fronts.define(self.store, "+Comercial")
        self.assertEqual(self.dono_na_tela(card), "comercial")

    def test_nome_atual_vale_antes_do_antigo_de_outra(self):
        """O renomear recusa esse par; ele chega pela sincronização, com um nome dado em cada PC."""
        antiga = dict(id="balcao", nome="+Balcão", nomes_antigos=["+Caixa"], cards=[])
        atual = dict(id="loja", nome="+Caixa", nomes_antigos=[], cards=[])
        for items in ([antiga, atual], [atual, antiga]):
            self.assertEqual(front_owner._names(self.store, items)["caixa"], "loja")

    def test_copia_de_frente_apagada_com_formato_estranho_e_ignorada(self):
        card = self.criar("Card de Vendas", "c-dono")
        folder = self.root / fronts.DIRECTORY / fronts.DELETED / "antiga"
        folder.mkdir(parents=True)
        for number, front in enumerate((["x"], "x", 7, dict(nome=["x"]), dict(nome="+X", nomes_antigos=7))):
            with self.subTest(frente=front):
                (folder / ("%d.json" % number)).write_text(json.dumps(dict(frente=front)), encoding="utf-8")
                self.assertEqual(self.dono_na_tela(card), "vendas")

    # Estado do quadro -----------------------------------------------------------
    def test_estado_traz_todas_as_frentes(self):
        card = self.antigo("Card do plano")
        fronts.include(self.store, "+Vendas", card)
        frentes = {frente["id"]: frente for frente in self.estado()["frentes"]}
        self.assertEqual(set(frentes), {"vendas", "estoque"})
        self.assertEqual(frentes["estoque"]["cards"], [])
        self.assertFalse({"rotulo", "titulo"} & set(frentes["estoque"]))  # com um deles, a tela mostraria um plano vazio

    def test_card_oculto_so_mostra_a_dona_que_o_plano_ja_mostra(self):
        card = self.criar("Card da empresa", "c-dono", demanda="ABC1234")
        self.assertEqual(self.dono_na_tela(card), "vendas")
        self.assertIsNone(self.dono_na_tela(card, maquina="casa"))
        fronts.include(self.store, "+Vendas", card)
        self.assertEqual(self.dono_na_tela(card, maquina="casa"), "vendas")

    def test_card_oculto_que_o_plano_nao_mostra_fica_sem_dona(self):
        numero = fronts.create_plan(self.store, "+Vendas", "Segundo plano")["numero"]
        for campos in (dict(demanda="ABC1234"), dict(refs=["confidencial:nota"])):
            for plano in (1, numero):
                with self.subTest(campos=campos, plano=plano):
                    card = self.criar("Card %s no plano %d" % (next(iter(campos)), plano), "c-dono", **campos)
                    fronts.include(self.store, "+Vendas", card) if plano == 1 else fronts.link(self.store, "+Vendas", plano, card)
                    self.assertEqual(self.dono_na_tela(card, maquina="casa"), "vendas")
                    self.tasks.forget(card)
                    self.assertIsNone(self.dono_na_tela(card, maquina="casa"))

    def test_card_com_confidencial_bloqueado_nao_diz_a_dona(self):
        card = self.criar("Card com referência", "c-dono", refs=["confidencial:nota"])
        self.assertIsNone(self.dono_na_tela(card))

    def test_card_aberto_nao_traz_o_campo_cru(self):
        card = self.criar("Card de Vendas", "c-dono")
        self.assertNotIn("frente_dona", Board(self.store, self.cfg).task(card)["data"])

    def test_busca_pelo_nome_da_frente_nao_traz_os_cards_dela(self):
        self.criar("Card qualquer", "c-dono")
        citado = self.criar("Revisar vendas de abril", "c-solto")
        self.assertEqual([item["id"] for item in self.tasks.search("vendas")["tarefas"]], [citado])

    # Dados ------------------------------------------------------------------------
    def test_campo_invalido_e_recusado(self):
        with self.assertRaisesRegex(ValueError, "frente_dona"):
            self.antigo("Card ruim", frente_dona="+Vendas")

    def test_donas_diferentes_nos_dois_pcs_nao_param_a_sincronizacao(self):
        card = self.antigo("Card antigo")
        task = self.store.get(card)
        lado = lambda **campos: self.store.render(dict(task["data"], **campos), task["body"])
        junto = sync_data._merge_card(self.store, lado(), lado(frente_dona="vendas", atualizada="2026-12-28T10:00:00-03:00"),
                                      lado(frente_dona="estoque", atualizada="2026-12-28T11:00:00-03:00"))
        self.assertIn("frente_dona: estoque\n", junto)

    # Cards antigos ------------------------------------------------------------------
    def rodar(self, *args):
        saida = io.StringIO()
        with patch("tasks_runtime.sync_worker.schedule") as agendou, contextlib.redirect_stdout(saida):
            codigo = cli.main(["--config", str(self.home / "config.json"), "frente", "donas", *args])
        self.assertEqual(codigo, 0)
        return json.loads(saida.getvalue()), agendou.called

    def test_previa_conta_por_regra_e_so_apply_grava(self):
        plano, conversa = self.antigo("Card do plano", "c-dono"), self.antigo("Card do chat", "c-dono")
        nada, achado = self.antigo("Card de ninguém", "c-solto"), self.antigo("Card achado", "c-dono")
        self.tasks.edit(achado, {}, append=front_owner.RECONCILED + ": a issue estava no Project sem tarefa.")
        fronts.include(self.store, "+Estoque", plano)
        ja = self.criar("Card novo", "c-dono")
        antes = {path: path.read_bytes() for path in (self.root / "tarefas").glob("*.md")}
        previa, agendou = self.rodar()
        self.assertEqual(previa["por_regra"], dict(plano=1, conversa=1, nada=2))
        self.assertEqual((previa["cards"], previa["ja_tinham"], previa["sem_dona"]), (5, 1, 2))
        self.assertEqual(previa["por_frente"], {"+Estoque": dict(plano=1, total=1), "+Vendas": dict(conversa=1, total=1)})
        self.assertFalse(agendou)
        self.assertEqual(antes, {path: path.read_bytes() for path in antes})
        feito, agendou = self.rodar("--apply")
        self.assertEqual((feito["gravados"], feito["recusados"], agendou), (2, [], True))
        self.assertEqual([self.gravada(card) for card in (plano, conversa, nada, achado, ja)],
                         ["estoque", "vendas", None, None, "vendas"])
        self.assertEqual(self.rodar("--apply")[0]["gravados"], 0)

    def test_apply_recusa_e_lista_o_card_com_termo_restrito(self):
        bom, citado = self.antigo("Card do chat", "c-dono"), self.antigo("Card do Projeto Lua", "c-dono")
        antes = self.store.path(citado).read_bytes()
        feito = front_owner.fill(TaskStore(self.root, terms=["Lua"]), apply=True)
        self.assertEqual((feito["gravados"], feito["recusados"]), (1, [citado]))
        self.assertEqual((self.gravada(bom), self.store.path(citado).read_bytes()), ("vendas", antes))

    def test_gravar_a_dona_nao_mexe_na_data_do_card(self):
        card = self.antigo("Card do chat", "c-dono")
        path = self.store.path(card)
        path.write_text(path.read_text(encoding="utf-8").replace("atualizada: ", "atualizada: 2026-12-01T10:00:00-03:00 #", 1)
                        .split(" #")[0] + "\n---\n", encoding="utf-8")
        self.rodar("--apply")
        self.assertEqual(self.store.get(card)["data"]["atualizada"], "2026-12-01T10:00:00-03:00")
        self.assertEqual(self.gravada(card), "vendas")

    def test_gravar_a_dona_nao_recalcula_nada(self):
        card = self.antigo("Card do chat", "c-dono")
        task = self.store.get(card)
        velho = dict(task["data"], size=3, aguardando="Você", fatores_estimativa=["qa"], tipo_trabalho="feature")
        self.store.path(card).write_text(self.store.render(velho, task["body"]), encoding="utf-8")  # sem estimativa nem data de espera
        self.rodar("--apply")
        self.assertEqual(self.store.get(card)["data"], dict(velho, frente_dona="vendas"))

    def test_card_antigo_fica_com_a_frente_que_o_chat_tinha(self):
        card = self.antigo("Card do chat", "c-solto")
        data = agents.get(self.store, 3)
        data["equipe"] = dict(frente="estoque", cargo="desenvolvedor")
        data["historico_equipe"] = [dict(frente="vendas", cargo="desenvolvedor", de="2020-01-01T00:00:00-03:00", ate="2099-01-01T00:00:00-03:00"),
                                    dict(frente="estoque", cargo="desenvolvedor", de="2099-01-01T00:00:00-03:00", ate=None)]
        agents.save(self.store, data)
        self.rodar("--apply")
        self.assertEqual(self.gravada(card), "vendas")

    def test_apply_so_vale_em_donas(self):
        with contextlib.redirect_stdout(io.StringIO()) as saida, contextlib.redirect_stderr(io.StringIO()) as erro:
            codigo = cli.main(["--config", str(self.home / "config.json"), "frente", "list", "--apply"])
        self.assertNotEqual(codigo, 0)
        self.assertIn("frente donas", saida.getvalue() + erro.getvalue())


if __name__ == "__main__":
    unittest.main()
