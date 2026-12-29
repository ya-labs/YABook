"""O botão que oculta todos os painéis e traz os mesmos de volta (#1235), no navegador de verdade, com dados inventados.

    python -m unittest discover -s skills/yabook/tests/telas -p test_ocultar_paineis.py
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from exemplo import Exemplo
from navegador import Navegador, encontrar
from test_painel_decisoes import DECISOES
from test_paineis import AGENTES

CAIXAS = "Object.fromEntries([...document.querySelectorAll('.pn:not([hidden])')].map((no) => { const r = no.getBoundingClientRect(); return [no.id, [...[r.left, r.top, r.width, r.height].map(Math.round), no.dataset.onde, no.dataset.lado, no.style.zIndex]]; }))"
AREA = "(() => { const r = document.querySelector('.area-trabalho').getBoundingClientRect(); return [r.left, r.right].map(Math.round); })()"
OLHO = "(() => { const no = document.querySelector('.pn-olho'); return no.hidden ? null : [no.getAttribute('aria-label'), no.title, no.innerText.trim(), no.classList.contains('marcado')]; })()"
OCULTAR = ["Ocultar painéis", "Ocultar painéis (\\)", "", False]


def mostrar(total):
    return ["Mostrar painéis: %d oculto%s" % (total, "s" * (total > 1)), "Mostrar painéis (\\)", str(total), True]


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class OcultarPaineisTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = Navegador()
        cls.addClassCleanup(cls.web.fechar)

    def setUp(self):
        base = Exemplo()
        self.base = base.__enter__()
        self.addCleanup(base.__exit__, None, None, None)
        self.addCleanup(self.web.abrir, "about:blank")
        self.web.erros.clear()
        self.web.tamanho(1920)
        self.web.abrir(self.base.url)
        self.web.js("['mesa', 'agentes.ordem'].forEach((nome) => localStorage.removeItem('yabook.' + nome))")
        self.recarregar()

    def tearDown(self):
        if not self._outcome.success:
            destino = Path(os.environ.get("YABOOK_TELAS_IMAGENS") or tempfile.mkdtemp(prefix="yabook-telas-falha-")) / (self._testMethodName + ".png")
            self.web.imagem(destino)
            print("\nImagem da falha: %s" % destino)
        else:
            self.assertEqual(self.web.erros, [], "o navegador registrou erros")

    def recarregar(self):
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.web.esperar("app.decisoes && !app.decisoesCarregando", "a primeira leitura")
        self.web.js(DECISOES)
        self.web.js(AGENTES)

    def abrir(self, **modos):
        for painel, modo in modos.items():
            self.web.js("Paineis.mesa.abrir('%s', { modo: '%s' })" % (painel, modo))
        self.web.js("new Promise((fim) => setTimeout(fim, 400))")

    def olho(self):
        return self.web.js(OLHO)

    def ida_e_volta(self):
        """Oculta, passa pela Equipe, recarrega e mostra: tudo no mesmo lugar."""
        livre, caixas = self.area_livre, self.web.js(CAIXAS)
        self.web.clicar(".pn-olho")
        self.assertEqual((self.web.js(CAIXAS), self.web.js(AREA), self.olho()), ({}, livre, mostrar(len(caixas))))
        self.assertTrue(self.web.js("document.activeElement.matches('.pn-olho')"))
        self.web.js("location.hash = 'equipe'")
        self.web.esperar("currentView() === 'equipe'", "a tela Equipe")
        self.assertEqual((self.web.js(CAIXAS), self.web.js(AREA), self.olho()), ({}, livre, mostrar(len(caixas))))
        self.web.js("location.hash = 'quadro'")
        self.recarregar()
        self.assertEqual((self.web.js(CAIXAS), self.web.js(AREA), self.olho()), ({}, livre, mostrar(len(caixas))))
        self.web.clicar(".pn-olho")
        self.assertEqual((self.web.js(CAIXAS), self.olho()), (caixas, OCULTAR))

    def test_ida_e_volta_com_um_e_dois_paineis_soltos_e_encaixados(self):
        for largura in (1366, 1920):
            for modos in (dict(agentes="livre"), dict(decisoes="dir"), dict(agentes="esq", decisoes="dir"), dict(decisoes="dir", agentes="livre")):
                with self.subTest(largura=largura, modos=modos):
                    self.web.tamanho(largura)
                    self.web.js("Paineis.mesa.padrao()")
                    self.assertIsNone(self.olho())  # nenhum aberto nem oculto: o botão não aparece
                    self.area_livre = self.web.js(AREA)
                    self.abrir(**modos)
                    self.assertEqual(len(self.web.js(CAIXAS)), len(modos))
                    self.ida_e_volta()

    def test_o_botao_nao_empurra_agentes_nem_decisoes(self):
        lugares = "[...document.querySelectorAll('.pn-atalho')].map((no) => { const r = no.getBoundingClientRect(); return [r.left, r.top]; })"
        antes = self.web.js(lugares)
        self.abrir(decisoes="livre")
        self.assertEqual(self.web.js(lugares), antes)
        self.web.clicar(".pn-olho")
        self.assertEqual(self.web.js(lugares), antes)

    def test_volta_com_texto_rolagem_decisao_aberta_e_outros_chats(self):
        self.web.tamanho(1366, 700)
        self.web.js("window.reler([...window.lidas, ...[1, 2, 3, 4, 5, 6, 7, 8].map((n) => ({ ...window.lidas[0], chave: 'avulsa' + n, equipe: false, frente: null, nome: 'Avulso ' + n, resumo: 'Pergunta ' + n + '?', texto: 'Pergunta ' + n + '?', campos: { pergunta: 'Pergunta ' + n + '?' } }))])")
        self.abrir(agentes="esq", decisoes="livre")
        self.web.clicar("[aria-label='Buscar em agentes']")
        self.web.chamar("Input.insertText", text="pint")
        self.web.clicar("#pn-decisoes .dc-outros")
        self.web.js("document.querySelector('.dc-lista').scrollTop = 200")
        estado = "[document.querySelector('.ap-busca input').value, document.querySelectorAll('.dc-item').length, document.querySelector('.dc-lista').scrollTop, document.querySelector('.dc-uma').hidden]"
        antes = self.web.js(estado)
        self.assertEqual((antes[0], antes[3]), ("pint", True))
        self.assertGreater(antes[2], 50)
        self.web.clicar(".pn-olho")
        self.web.clicar(".pn-olho")
        self.assertEqual(self.web.js(estado), antes)
        self.web.js("Paineis.mesa.abrir('decisoes')")
        self.web.clicar(".dc-item .dc-alvo")
        self.web.esperar("!document.querySelector('.dc-uma').hidden", "a decisão abrir")
        texto = "document.querySelector('.dc-q, .dc-uma').innerText"
        aberta = self.web.js(texto)
        self.web.clicar(".pn-olho")
        self.web.clicar(".pn-olho")
        self.assertEqual((self.web.js(texto), self.web.js("document.querySelector('.dc-uma').hidden")), (aberta, False))

    def test_agentes_ou_decisoes_traz_todos_com_o_pedido_em_foco(self):
        self.abrir(agentes="livre", decisoes="livre")
        self.web.clicar(".pn-olho")
        self.web.clicar(".pn-atalho", "Agentes")
        self.assertEqual(sorted(self.web.js(CAIXAS)), ["pn-agentes", "pn-decisoes"])
        self.assertTrue(self.web.js("document.getElementById('pn-agentes').contains(document.activeElement)"))
        z = "['agentes', 'decisoes'].map((id) => Number(document.getElementById('pn-' + id).style.zIndex))"
        self.assertGreater(*self.web.js(z))
        self.web.clicar("#pn-agentes [data-fechar]")
        self.web.clicar(".pn-olho")
        self.assertEqual(self.olho(), mostrar(1))
        self.web.clicar(".pn-atalho", "Agentes")  # não estava entre os ocultos: abre junto
        self.assertEqual(sorted(self.web.js(CAIXAS)), ["pn-agentes", "pn-decisoes"])
        self.assertEqual(self.olho(), OCULTAR)

    def test_oculto_nao_le_e_ao_mostrar_vem_o_que_ja_estava_lido(self):
        self.abrir(agentes="livre", decisoes="livre")
        self.web.ver("Obra", "#pn-agentes")
        self.web.js("window.leituras = 0; window.loadTeam = () => { window.leituras++; return app.equipe; }; window.loadDecisions = async () => { window.leituras++; }; window.loadDecisionAlert = async () => { window.leituras++; }")
        self.web.clicar(".pn-olho")
        self.web.js("document.dispatchEvent(new Event('visibilitychange'))")
        self.assertEqual(self.web.js("new Promise((fim) => setTimeout(() => fim(window.leituras), 2500))"), 0)
        visto = self.web.js("(document.querySelector('.pn-olho').click(), [document.querySelector('#pn-agentes').innerText.includes('Obra'), document.querySelectorAll('.dc-item').length > 0])")
        self.assertEqual(visto, [True, True])
        self.web.esperar("window.leituras > 0", "a leitura nova")

    def test_tecla_oculta_e_mostra_menos_ao_digitar(self):
        self.abrir(agentes="livre")
        self.web.clicar("[aria-label='Buscar em agentes']")
        self.web.tecla("\\")
        self.assertEqual(self.olho(), OCULTAR)
        self.web.js("document.activeElement.blur()")
        self.web.tecla("\\")
        self.assertEqual(self.olho(), mostrar(1))
        self.assertTrue(self.web.js("document.activeElement.matches('.pn-olho')"))
        self.web.tecla("\\")
        self.assertEqual(self.olho(), OCULTAR)

    def test_card_aberto_no_quadro_continua_aberto(self):
        self.abrir(agentes="livre")
        self.web.js("openTask(%s)" % json.dumps(self.base.id["vitrine"]))
        self.web.esperar("!document.getElementById('painel').hidden", "o card abrir")
        self.web.js("document.querySelector('.pn-olho').click()")
        self.assertEqual((self.web.js(CAIXAS), self.web.js("document.getElementById('painel').hidden")), ({}, False))


if __name__ == "__main__":
    unittest.main()
