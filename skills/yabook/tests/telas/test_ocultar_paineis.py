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

    def ir(self, tela):
        self.web.js("location.hash = %s" % json.dumps(tela))
        self.web.esperar("app.view === %s && document.getElementById('conteudo').getAttribute('aria-busy') === 'false'" % json.dumps(tela), "a tela " + tela)
        self.web.js("new Promise((fim) => setTimeout(fim, 300))")

    def do_servidor(self):
        """Recarrega sem as respostas inventadas, que seguram a leitura das telas Conversas e Testes."""
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")

    def clique_duplo(self):
        x, y = self.web._ponto(".pn-olho", None)
        self.web._mouse("mouseMoved", x, y)
        for vez in (1, 2):
            for tipo in ("mousePressed", "mouseReleased"):
                self.web._mouse(tipo, x, y, button="left", clickCount=vez)

    def test_em_todas_as_telas_do_menu_o_botao_fica_a_vista_e_clicavel(self):
        self.do_servidor()
        self.abrir(decisoes="dir", agentes="livre")
        telas = self.web.js("menuOrder()")
        self.assertIn("conversas", telas)
        for tela in telas:
            with self.subTest(tela=tela):
                self.web.tamanho(1366)
                self.ir(tela)
                caixas = self.web.js(CAIXAS)
                self.assertEqual(len(caixas), 2)
                self.web.clicar(".pn-olho")  # falha se o botão não aparece ou se algo o cobre
                self.assertEqual((self.web.js(CAIXAS), self.olho()), ({}, mostrar(2)))
                self.web.clicar(".pn-olho")
                self.assertEqual((self.web.js(CAIXAS), self.olho()), (caixas, OCULTAR))

    def test_na_tela_agentes_a_busca_nao_cobre_os_botoes(self):
        self.ir("agentes")
        for largura in (800, 1101, 1110, 1366, 1920):
            for modos in (dict(decisoes="livre"), dict(decisoes="dir"), dict(agentes="esq", mapa="dir")):
                with self.subTest(largura=largura, modos=modos):
                    self.web.tamanho(largura)
                    self.web.js("Paineis.mesa.padrao()")
                    self.abrir(**modos)
                    juntos = self.web.js("(() => { const busca = document.querySelector('.barra-filtro .filtro').getBoundingClientRect(); return [...document.querySelectorAll('.projeto h1, .projeto-acoes > :not([hidden])')].filter((no) => { const r = no.getBoundingClientRect(); return r.left < busca.right && busca.left < r.right && r.top < busca.bottom && busca.top < r.bottom; }).map((no) => no.className || no.id || no.tagName); })()")
                    self.assertEqual(juntos, [])

    def test_topo_com_os_tres_botoes_nada_se_cobre_em_nenhuma_tela(self):
        # O título conta pelo texto; o painel que passa por cima, sem largura para fixar, não conta.
        juntos = """(() => { const nos = [...document.querySelectorAll('.projeto h1, .projeto-acoes > *, .barra-filtro .filtro, .barra-filtro > button, .chats-topo > *')].filter((no) => no.checkVisibility() && no.getBoundingClientRect().width > 1);
          const caixas = nos.map((no) => { const r = no.getBoundingClientRect(); if (no.tagName !== "H1") return r; const faixa = document.createRange(); faixa.selectNodeContents(no); return faixa.getBoundingClientRect(); });
          const nome = (no) => no.id || no.className || no.tagName, ruins = [];
          nos.forEach((no, i) => { const a = caixas[i]; if (a.left < -1 || a.right > innerWidth + 1) ruins.push(nome(no) + " fora da tela");
            nos.slice(i + 1).forEach((outro, n) => { const b = caixas[i + 1 + n]; if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) ruins.push(nome(no) + " x " + nome(outro)); }); });
          return ruins; })()"""
        self.do_servidor()
        self.web.js("document.getElementById('sino').hidden = false")
        telas = self.web.js("menuOrder()")
        for largura, modos in ((800, {}), (800, dict(agentes="esq", mapa="dir")), (1101, {}), (1101, dict(agentes="esq", mapa="dir")), (1366, dict(agentes="esq", mapa="dir")),
                               (1920, dict(agentes="esq", mapa="dir")), (1920, dict(agentes="esq", decisoes="dir", mapa="dir"))):
            self.web.tamanho(largura)
            self.web.js("Paineis.mesa.padrao()")
            for painel, modo in modos.items():
                self.web.js("Paineis.mesa.abrir('%s', { modo: '%s' })" % (painel, modo))
            for tela in telas:
                with self.subTest(largura=largura, modos=modos, tela=tela):
                    self.web.js("location.hash = %s" % json.dumps(tela))
                    self.web.esperar("app.view === %s" % json.dumps(tela), "a tela " + tela)
                    self.web.js("new Promise((fim) => setTimeout(fim, 120))")
                    self.assertEqual(self.web.js(juntos), [])

    def test_em_conversas_fica_no_fim_da_barra_e_nao_muda_o_resto(self):
        self.web.tamanho(1366)
        self.do_servidor()
        medidas = "['.chats-recortes', '.chats-barra', '.chats-area'].map((nome) => { const r = document.querySelector(nome).getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom].map(Math.round); })"
        self.web.js("setPref('conversas.recorte', 'tudo')")
        self.ir("conversas")
        self.web.ver("Medidas da vitrine", ".chats-barra")
        antes = self.web.js(medidas)
        self.assertIsNone(self.olho())
        self.web.js("location.reload()")
        self.web.esperar("window.Paineis?.mesa && document.querySelector('.chats-topo > .pn-olho')", "a tela Conversas recarregar com o botão")
        self.web.ver("Medidas da vitrine", ".chats-barra")
        self.web.js("new Promise((fim) => setTimeout(fim, 600))")  # a entrada da tela desloca tudo por um instante
        self.assertEqual(self.web.js(medidas), antes)  # sem painel aberto, a tela é a mesma de antes
        self.abrir(agentes="livre")
        depois = self.web.js(medidas)
        self.assertEqual((depois[0], depois[2]), (antes[0], antes[2]))
        self.assertEqual(depois[1][:2] + depois[1][3:], antes[1][:2] + antes[1][3:])  # só a faixa das abas cede largura
        olho = self.web.js("(() => { const r = document.querySelector('.pn-olho').getBoundingClientRect(); return [r.left, r.right]; })()")
        self.assertGreaterEqual(olho[0], depois[1][2])
        self.assertLessEqual(abs(olho[1] - antes[1][2]), 1)
        self.web.js("document.querySelector('.pn-olho').focus()")
        self.ir("quadro")
        self.assertTrue(self.web.js("document.querySelector('.pn-olho').matches('.projeto-acoes > :first-child')"))

    def test_em_conversas_estreita_o_botao_traz_de_volta(self):
        self.abrir(agentes="livre")
        self.web.clicar(".pn-olho")
        self.web.tamanho(480, 800)
        self.ir("conversas")
        self.assertEqual(self.olho(), mostrar(1))
        linhas = self.web.js("['.chats-recortes', '.pn-olho', '.chats-barra'].map((nome) => Math.round(document.querySelector(nome).getBoundingClientRect().top))")
        self.assertLess(abs(linhas[0] - linhas[1]), 20)
        self.assertGreater(linhas[2], linhas[1])
        self.web.clicar(".pn-olho")
        self.assertEqual(list(self.web.js(CAIXAS)), ["pn-agentes"])

    def test_clique_duplo_termina_como_comecou(self):
        self.web.tamanho(1366)
        self.abrir(decisoes="dir", agentes="livre")
        caixas = self.web.js(CAIXAS)
        self.web.js("window.vezes = 0; addEventListener('mesa:mudou', () => { window.vezes++; })")
        self.clique_duplo()
        self.assertEqual((self.web.js(CAIXAS), self.olho()), (caixas, OCULTAR))
        self.assertGreaterEqual(self.web.js("window.vezes"), 2)  # ocultou e mostrou; não ignorou os dois
        self.web.js("new Promise((fim) => setTimeout(fim, 700))")
        self.web.clicar(".pn-olho")
        self.web.js("new Promise((fim) => setTimeout(fim, 700))")
        self.clique_duplo()  # ao mostrar, o painel aparece onde estava o mouse: o segundo clique não é dele
        self.assertEqual((self.web.js(CAIXAS), self.olho()), ({}, mostrar(2)))
        self.web.js("new Promise((fim) => setTimeout(fim, 700))")
        self.web.clicar(".pn-olho")
        self.assertEqual(self.web.js(CAIXAS), caixas)

    def test_clique_em_outro_lugar_logo_depois_vale(self):
        self.abrir(decisoes="dir")
        self.web.clicar(".pn-olho")
        self.web.clicar(".pn-atalho", "Agentes")
        self.assertEqual(sorted(self.web.js(CAIXAS)), ["pn-agentes", "pn-decisoes"])

    def test_tecla_devolve_o_foco_a_quem_estava(self):
        self.abrir(agentes="livre", decisoes="dir")
        for alvo in ("#pn-agentes [data-fechar]", "#pn-agentes [data-foco]", ".dc-item .dc-alvo"):
            with self.subTest(alvo=alvo):
                self.web.js("window.alvo = document.querySelector(%s); window.alvo.focus()" % json.dumps(alvo))
                self.assertTrue(self.web.js("document.activeElement === window.alvo"))
                self.web.tecla("\\")
                self.assertTrue(self.web.js("document.activeElement.matches('.pn-olho')"))
                self.web.tecla("\\")
                self.assertTrue(self.web.js("document.activeElement === window.alvo"))
        self.web.js("window.alvo = document.getElementById('abrir-planos'); window.alvo.focus()")  # fora dos painéis, nem sai
        self.web.tecla("\\")
        self.assertTrue(self.web.js("document.activeElement === window.alvo"))
        self.web.tecla("\\")
        self.assertTrue(self.web.js("document.activeElement === window.alvo"))
        self.web.js("window.alvo = document.querySelector('#pn-agentes [data-fechar]'); window.alvo.focus()")
        self.web.tecla("\\")
        self.web.js("window.alvo.remove()")
        self.web.tecla("\\")
        self.assertTrue(self.web.js("document.activeElement.matches('.pn-olho')"))

    def test_decisao_aberta_que_sai_enquanto_oculta_avisa_ao_mostrar(self):
        self.abrir(decisoes="livre")
        self.web.clicar(".dc-item[data-chave=muda] .dc-alvo")
        self.web.ver("Planto a rosa", ".dc-uma")
        self.web.clicar(".pn-olho")
        self.web.js("window.reler(window.lidas.filter((item) => item.chave !== 'muda'))")
        self.web.clicar(".pn-olho")
        self.web.ver("Já não espera por você.", ".dc-resolve")
        self.web.ver("Planto a rosa", ".dc-uma")
        self.web.js("Paineis.mesa.fechar('decisoes'); Paineis.mesa.abrir('decisoes')")  # fechar de verdade continua sem aviso
        self.assertTrue(self.web.js("document.querySelector('.dc-uma').hidden"))

    def test_mostrar_tira_o_aviso_de_ocultos(self):
        self.abrir(agentes="livre")
        aviso = "(() => { const no = document.querySelector('.pn-recado'); return no.classList.contains('visivel') && no.textContent; })()"
        for trazer in ("document.querySelector('.pn-olho').click()", "Paineis.mesa.abrir('agentes')"):
            with self.subTest(trazer=trazer):
                self.web.js("document.querySelector('.pn-olho').click()")
                self.assertIn("Painéis ocultos", self.web.js(aviso))
                self.web.js(trazer)
                self.assertFalse(self.web.js(aviso))

    def test_card_aberto_no_quadro_continua_aberto(self):
        self.abrir(agentes="livre")
        self.web.js("openTask(%s)" % json.dumps(self.base.id["vitrine"]))
        self.web.esperar("!document.getElementById('painel').hidden", "o card abrir")
        self.web.js("document.querySelector('.pn-olho').click()")
        self.assertEqual((self.web.js(CAIXAS), self.web.js("document.getElementById('painel').hidden")), ({}, False))


if __name__ == "__main__":
    unittest.main()
