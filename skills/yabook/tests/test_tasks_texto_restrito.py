"""Verificação de texto restrito no Tasks: o que grava, o que a tela mostra e a conferência dos dados. Termo inventado."""
import contextlib
import hashlib
import io
import json
import os
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent / "telas"))
from exemplo import Exemplo
import yabook_tasks as cli
from tasks_runtime import accounts, decision_alert, lote, reminders, server
from tasks_runtime.store import TaskStore

TERMO = "zebrolina"


class TextoRestrito(unittest.TestCase):
    def setUp(self):
        self.b = Exemplo()
        self.b.__enter__()
        self.addCleanup(self.b.__exit__, None, None, None)
        self.dados = self.b.casa / "dados"
        self.lista = self.b.casa / "termos.txt"
        self.lista.write_text("outro\n%s\n" % TERMO, encoding="utf-8")
        self.b.cfg["terms"] = str(self.lista)
        self.board = self.b.servidor.RequestHandlerClass.board
        self.board.fresh_terms()
        self.b.config.write_text(json.dumps(dict(tasks=dict(self.b.cfg, root=str(self.dados)))), encoding="utf-8")

    def retrato(self):
        return {str(path.relative_to(self.b.casa)): (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
                for path in sorted(self.b.casa.rglob("*")) if path.is_file()}

    def gravou(self):
        return any(TERMO in path.read_text(encoding="utf-8", errors="replace").lower() for path in self.dados.rglob("*") if path.is_file())

    def comando(self, *args):
        saida, erro = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(erro), patch("tasks_runtime.sync_worker.schedule"):
            codigo = cli.main(["--config", str(self.b.config), *args])
        return codigo, saida.getvalue() + erro.getvalue()

    def rota(self, caminho):
        pedido = urllib.request.Request(self.b.url + caminho.lstrip("/"), headers={"X-YABook-Token": self.b.servidor.RequestHandlerClass.token})
        try:
            with urllib.request.urlopen(pedido, timeout=20) as resposta:
                return resposta.status, json.loads(resposta.read())
        except urllib.error.HTTPError as erro:
            return erro.code, json.loads(erro.read())

    # Gravação
    def test_lembrete_e_conta_recusam_antes_de_gravar(self):
        for args in (("lembrete", "add", "--texto", "Ver Zebrolina hoje", "--destino", "maquina:casa"),
                     ("lembrete", "add", "--texto", "Ver isto", "--destino", "conversa:claude:" + TERMO),
                     ("uso", "conta", "--conta", "Conta " + TERMO, "--id", "abc"),
                     ("uso", "conta", "--conta", "Conta nova", "--id", TERMO)):
            with self.subTest(args[0] + args[1]):
                codigo, saida = self.comando(*args)
                self.assertEqual((codigo, self.gravou()), (1, False))
                self.assertIn("termo confidencial", saida)
                self.assertNotIn(TERMO, saida.lower())

    def test_lote_recusa_o_lembrete(self):
        lista = self.b.casa / "lote.json"
        lista.write_text(json.dumps([dict(acao="lembrete", texto="Ver " + TERMO, destino="maquina:casa")]), encoding="utf-8")
        codigo, saida = self.comando("lote", "--input", str(lista))
        self.assertEqual((codigo, self.gravou(), reminders.state(self.dados)), (1, False, {}))
        self.assertIn("termo confidencial", saida)
        self.assertNotIn(TERMO, saida.lower())

    def test_texto_comum_continua_valendo(self):
        reminders.create(self.dados, "casa", "Ver o frete", "maquina:casa", store=self.b.base)
        accounts.name_account(self.b.base, "casa", "Conta nova", identity="abc")
        self.assertEqual(len(reminders.state(self.dados)), 1)

    # Lista de termos
    def protege(self):
        return self.rota("/api/estado")[0] == 200 and TERMO in self.b.base.terms

    def test_lista_ruim_mantem_os_termos_e_o_quadro_de_pe(self):
        bom = self.lista.read_bytes()
        for nome, dado in (("vazia", b""), ("cortada", b"outro\nzeb"), ("utf-16", bom.decode().encode("utf-16")),
                           ("utf-16 sem marca", bom.decode().encode("utf-16-le")), ("ansi", "ação\n".encode("cp1252"))):
            with self.subTest(nome):
                self.lista.write_bytes(bom)
                self.board.fresh_terms()
                self.lista.write_bytes(dado)
                self.assertTrue(self.protege())
                self.assertTrue(self.protege())
        self.lista.write_bytes(bom)
        with patch("tasks_runtime.precommit_hook.open", side_effect=PermissionError("preso"), create=True):
            self.assertTrue(self.protege())
        self.lista.unlink()
        self.assertTrue(self.protege())

    def test_termo_novo_vale_no_pedido_seguinte_e_o_retirado_sai_com_a_leitura_repetida(self):
        self.lista.write_text("novo\n", encoding="utf-8")
        self.rota("/api/estado")
        self.assertEqual(set(self.b.base.terms), {"outro", TERMO, "novo"})
        agora = time.monotonic()
        with patch.object(server.time, "monotonic", return_value=agora + 60):
            self.board.fresh_terms()
        self.assertEqual(self.b.base.terms, ["novo"])

    def test_lista_vazia_nunca_libera(self):
        agora = time.monotonic()
        for nome, dado in (("vazia", b""), ("só comentário", b"# nada\n")):
            with self.subTest(nome):
                self.lista.write_bytes(dado)
                for passou in (0, 60, 3600):
                    with patch.object(server.time, "monotonic", return_value=agora + passou):
                        self.board.fresh_terms()
                    self.assertEqual(self.b.base.terms, ["outro", TERMO])
                board = server.Board(TaskStore(self.dados, str(self.lista)), dict(self.b.cfg))
                for passou in (0, 60, 3600):  # ligado já com ela assim, não há termo anterior: a recusa diz o motivo
                    with patch.object(server.time, "monotonic", return_value=agora + passou):
                        board.fresh_terms()
                    with self.assertRaisesRegex(ValueError, "não pôde ser lida"):
                        board.tasks.add("tarefa", "Ver o frete", coluna="backlog")

    def test_quadro_que_liga_com_lista_ruim_esconde(self):
        from tasks_runtime.company import Company
        antigo = time.time() - 3600
        for nome, dado in (("vazia", b""), ("utf-16", "zebrolina\n".encode("utf-16")), ("ansi", "ação\n".encode("cp1252")), ("ausente", None)):
            with self.subTest(nome):
                self.lista.unlink(missing_ok=True)
                if dado is not None:
                    self.lista.write_bytes(dado)
                    os.utime(self.lista, (antigo, antigo))
                store = TaskStore(self.dados, str(self.lista))
                board = server.Board(store, dict(self.b.cfg))
                self.assertTrue(Company({}, store.terms, "casa").text("qualquer texto"))
                self.lista.write_text(TERMO + "\n", encoding="utf-8")
                board.fresh_terms()
                self.assertEqual(store.terms, [TERMO])
                self.assertFalse(Company({}, store.terms, "casa").text("qualquer texto"))

    def grava(self, caminho, corpo):
        pedido = urllib.request.Request(self.b.url + caminho.lstrip("/"), data=json.dumps(corpo).encode(), headers={
            "X-YABook-Token": self.b.servidor.RequestHandlerClass.token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(pedido, timeout=20) as resposta:
                return resposta.status, resposta.read().decode()
        except urllib.error.HTTPError as erro:
            return erro.code, erro.read().decode()

    def salvar(self, texto):
        card = self.b.base.get(self.b.id["espera"])
        return self.grava("/api/salvar", dict(tarefas=[dict(id=self.b.id["espera"], revision=card["revision"], campos=dict(proximo_passo=texto))]))

    def test_gravacao_como_primeiro_pedido_ja_usa_a_lista_nova(self):
        self.lista.write_text("outro\n%s\nnovatermo\n" % TERMO, encoding="utf-8")
        codigo, saida = self.grava("/api/plano/contas", dict(acao="adicionar", conta="Conta novatermo"))
        self.assertEqual(codigo, 400, saida)
        self.lista.write_text("outro\n%s\nnovatermo\nmaisum\n" % TERMO, encoding="utf-8")
        codigo, saida = self.salvar("Ver maisum")
        self.assertEqual(codigo, 422, saida)
        self.assertFalse([path for path in self.dados.rglob("*") if path.is_file() and b"maisum" in path.read_bytes()])

    def test_gravacao_libera_o_termo_retirado_depois_da_espera(self):
        with patch("tasks_runtime.terms_reading.STABLE", 0.5):
            self.lista.write_text("outro\n", encoding="utf-8")
            self.assertEqual(self.salvar("Ver " + TERMO)[0], 422)  # a recusa já começa a contar
            time.sleep(0.6)
            codigo, saida = self.salvar("Ver " + TERMO)
        self.assertEqual(codigo, 200, saida)

    def test_lista_ruim_diz_o_motivo_ao_gravar_e_ao_mostrar(self):
        motivo = "não pôde ser lida"
        self.b.base.terms = None
        self.lista.write_bytes("ação\n".encode("cp1252"))
        for codigo, saida in (self.salvar("Texto comum"), self.grava("/api/plano/contas", dict(acao="adicionar", conta="Conta comum"))):
            self.assertEqual(codigo, 400)
            self.assertIn(motivo, saida)
            self.assertNotIn("termo confidencial", saida.lower())
        for caminho in ("/api/tela-agentes", "/api/tela-agentes/esperas", "/api/equipe", "/api/mostras"):
            codigo, saida = self.rota(caminho)
            self.assertEqual((codigo, motivo in json.dumps(saida, ensure_ascii=False)), (400, True), (caminho, saida))
        self.assertEqual(self.rota("/api/estado")[0], 200)
        for args in (("lembrete", "add", "--texto", "Ver o frete", "--destino", "maquina:casa"), ("uso", "conta", "--conta", "Conta comum", "--id", "abc"),
                     ("edit", self.b.id["espera"], "--proximo-passo", "Ligar")):
            codigo, saida = self.comando(*args)
            self.assertEqual(codigo, 1)
            self.assertIn(motivo, saida)
            self.assertNotIn("termo confidencial", saida.lower())

    def test_comando_recusa_texto_com_a_lista_ausente_ou_vazia(self):
        espera, antigo = self.b.id["espera"], time.time() - 3600
        for nome in ("ausente", "vazia"):
            with self.subTest(nome):
                self.lista.unlink(missing_ok=True)
                if nome == "vazia":
                    self.lista.write_bytes(b"")
                    os.utime(self.lista, (antigo, antigo))
                antes = {path: path.read_bytes() for path in (self.dados / "tarefas").iterdir()}
                for args in (("lembrete", "add", "--texto", "Ver o frete", "--destino", "maquina:casa"), ("uso", "conta", "--conta", "Conta comum", "--id", "abc"),
                             ("edit", espera, "--proximo-passo", "Ligar"), ("edit", espera, "--append", "Liguei"), ("log", espera, "1", "Liguei")):
                    codigo, saida = self.comando(*args)
                    self.assertEqual(codigo, 1, args)
                    self.assertIn("não pôde ser lida", saida)
                self.assertEqual((reminders.state(self.dados), {path: path.read_bytes() for path in (self.dados / "tarefas").iterdir()}), ({}, antes))

    def test_comando_sem_texto_novo_funciona_com_a_lista_ruim(self):
        espera = self.b.id["espera"]
        lembrete = reminders.create(self.dados, "casa", "Ver o frete", "maquina:casa", store=self.b.base)["id"]
        self.lista.unlink()
        for args in (("show", espera), ("lembrete", "list"), ("lembrete", "concluir", lembrete), ("start", self.b.id["caixa"]),
                     ("edit", espera, "--coluna", "pronto"), ("edit", espera, "--prazo", "2030-01-02"), ("edit", espera, "--unset", "aguardando"),
                     ("log", espera, "1"), ("plano",), ("validate",)):
            codigo, saida = self.comando(*args)
            self.assertEqual(codigo, 0, (args, saida))
        self.assertEqual((self.b.card("espera")["coluna"], self.b.card("espera")["prazo"]), ("pronto", "2030-01-02"))

    def test_configuracao_vazia_e_sem_lista(self):
        store = TaskStore(self.dados, "")
        server.Board(store, dict(machine="casa", terms=""))
        self.assertIsNone(store.terms)

    # Decisões
    def test_decisao_de_card_bloqueado_nao_sai_pela_rota(self):
        espera, vitrine = self.b.id["espera"], self.b.id["vitrine"]
        self.b.tarefas().edit(espera, {"aguardando": "Você decidir a transportadora"})
        vigia = decision_alert.Watch(self.b.base, self.b.cfg, self.b.url)
        vigia.tick()
        antes = self.rota("/api/decisoes")[1]
        limpa = lambda dados: {item["chave"] for item in dados["decisoes"]}
        sobre = {item["tarefa"] for item in antes["decisoes"]}
        self.assertIn(espera, sobre)
        alvos = {item["chave"] for item in antes["decisoes"] if item["tarefa"] in (espera, vitrine)
                 or self.b.base.get(item["tarefa"] or espera)["data"].get("sobre") == vitrine}
        textos = [item["texto"] for item in antes["decisoes"] if item["chave"] in alvos]
        for card in (espera, vitrine):
            self.b.tarefas().edit(card, {"refs": ["confidencial:demanda/900101"]})
        depois = self.rota("/api/decisoes")[1]  # a primeira resposta pode vir da leitura guardada
        corpo = json.dumps(depois, ensure_ascii=False)
        self.assertEqual(limpa(depois), limpa(antes) - alvos)
        for texto in (*textos, "Contratar o transporte", "Trocar a vitrine"):
            self.assertNotIn(texto, corpo)
        for chave in alvos:
            self.assertEqual(self.rota("/api/decisoes/" + chave)[0], 404)
        vigia.tick()
        self.assertFalse([chave for chave in alvos if chave in vigia.mark])
        esperas = self.rota("/api/tela-agentes/esperas")[1]
        self.assertFalse([item for item in esperas["esperas"] if item["chave"] in alvos])

    def test_bloqueio_pela_falta_do_complemento_vale_sem_reler(self):
        base = self.b.casa / "complemento"
        (base / "demanda").mkdir(parents=True)
        (base / "demanda" / "900101.md").write_text("x", encoding="utf-8")
        self.b.cfg["confidential"] = self.board.cfg["confidential"] = str(base)
        espera = self.b.id["espera"]
        self.b.tarefas().edit(espera, {"aguardando": "Você decidir a transportadora", "refs": ["confidencial:demanda/900101"]})
        tem = lambda: espera in {item["tarefa"] for item in self.rota("/api/decisoes")[1]["decisoes"]}
        self.assertTrue(tem())
        (base / "demanda" / "900101.md").unlink()
        self.assertFalse(tem())

    # Conferência dos dados gravados
    def test_conferir_conta_sem_mostrar_nem_gravar(self):
        card = self.dados / "tarefas" / (self.b.id["espera"] + ".md")
        numero = self.b.card("espera")["numero"]
        card.write_text(card.read_text(encoding="utf-8") + "\nFalar com a Zebrolina.\n", encoding="utf-8")
        for pasta, linha in (("lembretes", dict(texto="Ver " + TERMO)), ("plano", dict(nome="Conta " + TERMO)),
                             ("eventos", dict(tarefa=self.b.id["espera"], obs="x\n" + TERMO))):
            (self.dados / pasta).mkdir(exist_ok=True)
            with (self.dados / pasta / "outra.jsonl").open("a", encoding="utf-8") as saida:
                saida.write(json.dumps(linha) + "\n")
        (self.dados / "anotacoes").mkdir(exist_ok=True)
        (self.dados / "anotacoes" / (TERMO + ".bin")).write_bytes(b"\xff\x00\xfe")
        antes = self.retrato()
        codigo, saida = self.comando("termos", "conferir")
        self.assertEqual((codigo, self.retrato()), (0, antes))
        self.assertNotIn(TERMO, saida.lower())
        self.assertNotIn("transporte", saida.lower())
        dados = json.loads(saida)
        self.assertEqual(dados["conferido"], "parcial")
        self.assertIn(dict(tipo="anotação", quantidade=1), dados["nao_conferidos"])
        for item in (dict(tipo="card", card=numero, quantidade=1), dict(tipo="evento", card=numero, quantidade=1), dict(tipo="lembrete", quantidade=1),
                     dict(tipo="conta", quantidade=1), dict(tipo="anotação (nome do arquivo)", quantidade=1)):
            self.assertIn(item, dados["achados"])

    def test_conferir_sem_lista_boa_diz_que_nao_conferiu(self):
        for nome, dado in (("vazia", b""), ("só comentário", b"# nada\n"), ("ansi", (TERMO + "ção\n").encode("cp1252")), ("ausente", None)):
            with self.subTest(nome):
                self.lista.unlink(missing_ok=True)
                if dado is not None:
                    self.lista.write_bytes(dado)
                codigo, saida = self.comando("termos", "conferir")
                self.assertEqual(codigo, 1)
                self.assertIn("Não conferido", saida)
                self.assertNotIn("achados", saida)
                self.assertNotIn(TERMO, saida.lower())

    def test_conferir_com_arquivo_preso_conta_e_nao_cita_o_nome(self):
        preso, leitura = self.dados / "anotacoes" / (TERMO + ".md"), Path.read_bytes
        preso.parent.mkdir(exist_ok=True)
        preso.write_text("x", encoding="utf-8")

        def ler(path):
            if path.name == preso.name:
                raise PermissionError(13, "preso", str(path))
            return leitura(path)
        with patch.object(Path, "read_bytes", ler):
            codigo, saida = self.comando("termos", "conferir")
        self.assertEqual((codigo, json.loads(saida)["conferido"]), (0, "parcial"))
        self.assertNotIn(TERMO, saida.lower())


if __name__ == "__main__":
    unittest.main()
