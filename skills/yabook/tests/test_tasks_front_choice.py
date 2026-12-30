"""Escolha do plano de cada card (#1252): na criação, depois dela, no aviso e no painel Agentes."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

import test_tasks_frente_dona as base
from tasks_runtime import agents_screen, front_choice, fronts, issue_new

DESCRICAO = "## Resumo rápido\n\n- **Tarefa** — a\n- **Entrega esperada** — b\n- **Limite** — c"


class FrontChoiceTest(unittest.TestCase):
    setUp_base = base.FrenteDonaTest.setUp
    chat, criar = base.FrenteDonaTest.chat, base.FrenteDonaTest.criar

    def setUp(self):
        self.setUp_base()
        fronts.include(self.store, "+Vendas", self.criar("Card do plano", "c-dono"))
        fronts.create_plan(self.store, "+Vendas", "$2: telas")

    def cli(self, *args, conversa="c-dono"):
        out = io.StringIO()
        with self.chat(conversa), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), patch("sys.argv", ["tasks"]):
            code = base.cli.main(["--config", str(self.home / "config.json"), *args])
        return code, out.getvalue()

    def add(self, titulo, *args, **opcoes):
        with patch("tasks_runtime.commands.validate_task_details"), patch.object(base.cli, "validate_task_details", create=True):
            return self.cli("add", "--tipo", "tarefa", "--titulo", titulo, "--descricao", DESCRICAO, "--size", "2", *args, **opcoes)

    def achado(self, titulo):
        return next((task["data"] for task in self.store.view() if task["data"]["titulo"] == titulo), None)

    def faltam(self, **opcoes):
        return {front: [data["titulo"] for data in cards] for front, cards in front_choice.undecided(self.store, **opcoes).items()}

    def test_so_conta_card_aberto_sem_plano_nem_marca_de_frente_que_usa_plano(self):
        self.criar("Pronto e solto", "c-dono", coluna="pronto")
        self.criar("Só no Backlog", "c-dono")
        self.criar("Feito", "c-dono", coluna="concluido")
        self.criar("Para depois", "c-dono", coluna="pronto", fora_do_plano="1.1")
        self.criar("Sem frente", coluna="pronto")
        self.criar("De quem não usa plano", coluna="pronto", frente_dona="estoque")
        self.assertEqual(self.faltam(), {"vendas": ["Pronto e solto"]})
        self.assertEqual(self.faltam(entry=True), {"vendas": ["Pronto e solto", "Só no Backlog"]})

    def test_criar_sem_escolha_avisa_e_com_escolha_ja_resolve(self):
        code, saida = self.add("Sem escolha")
        self.assertEqual(code, 0, saida)
        self.assertIn("fora dos planos da +Vendas", saida)
        self.assertIn("task frente depois +Vendas @", saida)
        code, saida = self.add("No plano 2", "--plano", "2")
        self.assertEqual((code, "fora dos planos" in saida), (0, False), saida)
        self.assertEqual(fronts._holder(self.store, fronts.listing(self.store), self.achado("No plano 2")["id"])[1], 2)
        code, saida = self.add("Na próxima", "--plano", "depois:1.1")
        self.assertEqual((code, "fora dos planos" in saida, self.achado("Na próxima")["fora_do_plano"]), (0, False, "1.1"), saida)

    def test_escolha_errada_nao_cria_o_card(self):
        for valor in ("9", "0", "amanhã", "depoisdela"):
            code, saida = self.add("Não nasce", "--plano", valor)
            self.assertNotEqual(code, 0, saida)
        code, saida = self.add("Não nasce", "--plano", "1", conversa="c-solto")
        self.assertIn("não tem frente", saida)
        self.assertIsNone(self.achado("Não nasce"))

    def test_deixar_para_depois_tira_do_plano_e_voltar_apaga_a_marca(self):
        card = self.criar("Vai e volta", "c-dono", coluna="pronto")
        numero = "@%d" % self.store.get(card)["data"]["numero"]
        fronts.link(self.store, "+Vendas", 2, card)
        code, saida = self.cli("frente", "depois", "+Vendas", numero, "--texto", "1.1")
        self.assertEqual(code, 0, saida)
        dados = self.store.get(card)["data"]
        self.assertEqual((dados["fora_do_plano"], dados["coluna"], card in fronts._planned(self.store), self.faltam()), ("1.1", "pronto", False, {}))
        self.assertEqual(self.cli("frente", "incluir", "+Vendas", numero, "--numero", "2")[0], 0)
        self.assertNotIn("fora_do_plano", self.store.get(card)["data"])
        fronts.unlink(self.store, "+Vendas", 2, card)
        self.assertEqual(self.faltam(), {"vendas": ["Vai e volta"]})
        self.assertIn("Vai e volta", self.cli("frente", "decidir", "+Vendas")[1])

    def test_card_no_plano_de_outra_frente_nao_e_adiado(self):
        card = self.criar("Do estoque", "c-dono")
        fronts.include(self.store, "+Estoque", card)
        with self.assertRaisesRegex(ValueError, "Estoque"):
            front_choice.postpone(self.tasks, "+Vendas", card)
        self.assertIn(card, fronts._planned(self.store))

    def test_painel_recebe_os_cards_do_coordenador(self):
        self.criar("Pronto e solto", "c-dono", coluna="pronto")
        found = {front["frente"]: front for front in agents_screen.cards(self.store, self.cfg)["coordenadores"]}
        self.assertEqual([(card["titulo"], card["etapa"]) for card in found["+Vendas"]["decidir"]], [("Pronto e solto", "Pronto para dev")])


if __name__ == "__main__":
    unittest.main()
