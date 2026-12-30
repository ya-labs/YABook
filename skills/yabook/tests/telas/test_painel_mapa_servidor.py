"""Painel Mapa com o servidor de verdade (#1157): endereço assinado, política de segurança dele e marcas gravadas.

Usa entregas inventadas, gravadas ao lado de um config temporário."""
import datetime
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[2] / "scripts")]
from exemplo import Exemplo
from mostras import TELA, esquema
from navegador import Navegador
from tasks_runtime import shown, shown_screen
from test_painel_mapa import Pagina


class Servidor6(ThreadingHTTPServer):
    address_family = socket.AF_INET6


class PainelMapaServidorTest(unittest.TestCase):
    def setUp(self):
        base = Exemplo()
        self.base = base.__enter__()
        self.addCleanup(base.__exit__, None, None, None)
        pasta = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name).resolve()
        ambiente = patch.dict(os.environ, YABOOK_CONFIG=str(self.pasta / "mapa/config.json"))
        ambiente.start()
        self.addCleanup(ambiente.stop)
        self.web = Navegador()
        self.addCleanup(self.web.fechar)
        self.web.tamanho(1920, 1080)

    def gravar(self, n, tipo, fonte, titulo, minutos, agente=None, **mais):
        hora = (datetime.datetime.now().astimezone() - datetime.timedelta(minutes=minutos)).isoformat(timespec="milliseconds")
        with shown.lock() as alvo:
            shown.append(alvo, [dict(id="%032x" % n, alvo=mais.pop("alvo", "arquivo|%s|" % fonte), tipo=tipo, fonte=str(fonte), titulo=titulo, versao="1", hora=hora,
                                     agente=agente, chat="Conversa %d" % n, conversa="conversa-%d" % n, pasta="C:/exemplo/yabook", **mais)])

    def arquivo(self, nome, texto):
        caminho = self.pasta / nome
        caminho.write_text(texto, encoding="utf-8")
        return caminho

    def abrir(self):
        self.web.abrir(self.base.url)
        self.web.js("localStorage['yabook.mapa'] = 'sim'; localStorage['yabook.mesa'] = %s" % json.dumps(json.dumps(
            dict(p=dict(mapa=dict(aberto=True, modo="livre", x=1480, y=120, l=400, a=760)), ordem=["mapa"]))))
        self.web.abrir("about:blank")
        self.web.erros.clear()
        self.web.abrir(self.base.url)
        self.web.esperar("document.querySelector('.mp-quem h3')?.textContent", "o destaque aparecer")

    def carregada(self):
        self.web.esperar("document.querySelector('.mp-foco .mp-espera')?.hidden", "a obra carregar")

    def escolher(self, n):
        self.web.clicar(".mp-linha[data-k='%032x']" % n)
        self.web.esperar("!document.querySelector(\".mp-linha[data-k='%032x']\")" % n, "a escolhida sair da lista")

    def test_desenho_tela_pagina_e_marcas(self):
        previa = ThreadingHTTPServer(("127.0.0.1", 0), Pagina)
        threading.Thread(target=previa.serve_forever, daemon=True).start()
        self.addCleanup(previa.server_close)
        self.addCleanup(previa.shutdown)
        porta = previa.server_address[1]
        self.gravar(1, "desenho", self.arquivo("fluxo.svg", esquema(840, 680, 18)), "Um fluxo", 1, dict(nome="+Memória", cor="verde", papel="coordenador"))
        self.gravar(2, "tela", self.arquivo("card.html", TELA), "Uma tela", 2)
        self.gravar(3, "tela", "http://127.0.0.1:%d/previa" % porta, "Uma prévia", 3, alvo="pagina|%d" % porta, porta=porta)
        self.gravar(4, "desenho", self.pasta / "apagado.svg", "Um que sumiu", 4)
        previa6 = Servidor6(("::1", 0), Pagina)  # a política da página não deixa embutir este endereço
        threading.Thread(target=previa6.serve_forever, daemon=True).start()
        self.addCleanup(previa6.server_close)
        self.addCleanup(previa6.shutdown)
        porta6 = previa6.server_address[1]
        self.gravar(5, "tela", "http://[::1]:%d/previa" % porta6, "Uma prévia em IPv6", 5, alvo="pagina|%d" % porta6, porta=porta6)
        self.abrir()
        self.carregada()
        self.assertEqual(self.web.js("[document.querySelector('.mp-quem h3').textContent, document.querySelector('.mp-quem [data-cor]').dataset.cor, document.querySelector('.mp-foco .mp-obra img').naturalWidth]"), ["Um fluxo", "verde", 840])
        self.escolher(2)
        self.carregada()
        self.assertEqual(self.web.js("document.querySelector('.mp-foco iframe').getAttribute('sandbox')"), "allow-scripts")
        self.assertIn("Conversa 2 mostrou", self.web.texto(".mp-quando"))
        self.assertNotEqual(self.web.js("document.title"), "INVADIDA")
        self.escolher(3)
        self.carregada()
        self.assertEqual(self.web.js("document.querySelector('.mp-foco iframe').src"), "http://127.0.0.1:%d/previa" % porta)
        self.escolher(5)
        self.assertEqual(self.web.js("[document.querySelectorAll('.mp-foco iframe').length, document.querySelector('.mp-ligacao a').href]"), [0, "http://[::1]:%d/previa" % porta6])
        self.web.ver("Abrir a prévia", ".mp-ligacao")
        self.escolher(4)
        self.web.ver("O arquivo não está mais aqui", ".mp-figura")
        self.web.clicar(".mp-falha button", "Tirar do Mapa")
        self.web.esperar("document.querySelector('.mp-quem h3').textContent !== 'Um que sumiu'", "sair do Mapa")
        itens = {item["titulo"]: (bool(item.get("visto")), bool(item.get("tirado"))) for item in shown.load().values()}
        self.assertEqual(itens, {"Um fluxo": (True, False), "Uma tela": (True, False), "Uma prévia": (True, False), "Uma prévia em IPv6": (True, False), "Um que sumiu": (True, True)})
        self.assertEqual(self.web.erros, [])

    def test_texto_e_imagem_escrita_da_resposta_ao_painel(self):
        obra = self.pasta / "yabook obra"
        obra.mkdir()
        (obra / "plano novo.md").write_bytes("# Plano\r\n\r\nAção de amanhã.\r\n\r\n![x](https://exemplo.com/x.png)<img src=x onerror='window.invadiu=1'>".encode("cp1252"))
        (obra / "tela um.svg").write_text(esquema(840, 680, 18), encoding="utf-8")
        conversa = self.pasta / "conversa.jsonl"
        conversa.write_text(json.dumps(dict(type="user", origin=dict(kind="human"), message=dict(content="oi")), separators=(",", ":")) + "\n", encoding="utf-8")
        resposta = "Escrevi o [plano](<plano novo.md>). A foto está em `%s`." % (obra / "tela um.svg")
        self.assertEqual(shown.record(self.base.base, dict(machine="trabalho"), "s", "claude", "c", conversa, resposta, str(obra), "Conversa"), 2)
        self.abrir()
        for titulo in ("plano", "Desenho sem título"):
            if self.web.js("document.querySelector('.mp-quem h3').textContent") != titulo:
                self.web.clicar(".mp-linha", titulo)
                self.web.ver(titulo, ".mp-quem")
            self.carregada()
            if titulo == "plano":
                self.assertEqual(self.web.js("[document.querySelector('.mp-pagina h3').textContent, document.querySelectorAll('.mp-pagina img').length, Boolean(window.invadiu)]"), ["Plano", 0, False])
                self.assertIn("Ação de amanhã.", self.web.texto(".mp-pagina"))
        self.assertEqual(self.web.erros, [])

    def test_endereco_vencido_se_renova(self):
        for n, (tipo, nome, texto) in enumerate((("desenho", "a.svg", esquema(840, 680, 18)), ("tela", "a.html", TELA)), 1):
            with self.subTest(tipo):
                self.gravar(n, tipo, self.arquivo(nome, texto), "Entrega %d" % n, 5 - n)
                verdadeiro, vezes = shown_screen.address, []

                def endereco(chave, ident, now=None):  # o primeiro endereço de cada um já sai vencido
                    vezes.append(ident)
                    return verdadeiro(chave, ident, time.time() - 9000 if vezes.count(ident) == 1 else now)
                with patch.object(shown_screen, "address", endereco):
                    self.abrir()
                    self.web.ver("Entrega %d" % n, ".mp-quem")
                    self.carregada()


if __name__ == "__main__":
    unittest.main()
