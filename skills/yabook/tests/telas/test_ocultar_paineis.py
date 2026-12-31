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
OLHO = "(() => { const nos = [...document.querySelectorAll('.pn-olho')].filter((no) => no.checkVisibility()); return nos.length ? nos.map((no) => [no.className.match(/pn-(ocultar|voltar)/)[1], no.getAttribute('aria-label') || no.innerText.trim(), no.title, no.lastElementChild.innerText.trim()]) : null; })()"
# Tudo o que não pode ficar debaixo do botão à vista: a barra de cima, o trilho do Quadro e os painéis.
COBERTOS = """(() => {
  const botao = [...document.querySelectorAll('.pn-olho')].find((no) => no.checkVisibility()), b = botao.getBoundingClientRect(), bate = (r) => r.width && r.height && r.left < b.right && b.left < r.right && r.top < b.bottom && b.top < r.bottom;
  const nos = document.querySelectorAll('.visao-icone, #visao-titulo, .projeto-acoes > *, .barra-filtro *, .chats-topo > button, .chats-recortes, .chat-aba, .borda-aviso, .pn, .navegacao');
  return [...nos].filter((no) => no.checkVisibility() && bate(no.getBoundingClientRect())).map((no) => no.id || no.className || no.tagName);
})()"""
CENTRO = "(() => { const nav = document.querySelector('.navegacao').offsetWidth, r = [...document.querySelectorAll('.pn-olho')].find((no) => no.checkVisibility()).getBoundingClientRect(); return (r.left + r.right) / 2 - ((nav < innerWidth / 2 ? nav : 0) + innerWidth) / 2; })()"
# Com tudo rolado até o fim, o texto que ainda fica atrás do botão de ocultar: esse ninguém consegue ler.
PRESOS = """(() => {
  const raiz = document.getElementById('conteudo'), b = document.querySelector('.pn-ocultar').getBoundingClientRect(), presos = [];
  for (const no of [...raiz.querySelectorAll('*'), raiz]) if (no.scrollHeight > no.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(no).overflowY)) no.scrollTop = no.scrollHeight;
  const passeio = document.createTreeWalker(raiz, NodeFilter.SHOW_TEXT);
  while (passeio.nextNode()) {
    const texto = passeio.currentNode, dono = texto.parentElement;
    if (!texto.data.trim() || !dono.checkVisibility({ visibilityProperty: true, opacityProperty: true })) continue;
    const faixa = document.createRange();
    faixa.selectNodeContents(texto);
    for (const r of faixa.getClientRects()) {
      if (r.width < 2 || r.left >= b.right || b.left >= r.right || r.top >= b.bottom || b.top >= r.bottom) continue;
      let corte = dono, visto = true;  // o que a própria caixa já corta não está atrás do botão
      for (; corte && corte !== raiz.parentElement; corte = corte.parentElement) if (getComputedStyle(corte).overflowY !== 'visible' && r.top >= corte.getBoundingClientRect().bottom - 2) visto = false;
      if (visto) presos.push(texto.data.trim().slice(0, 40));
    }
  }
  return presos;
})()"""
# Um temporizador dispara sem o arquivo na pilha: guarda a pilha de quem o ligou, para saber de quem é a leitura.
QUEM_LE = """(() => {
  window.leituras = 0; window.doApp = 0; window.ligou = '';
  for (const nome of ['setTimeout', 'setInterval']) {
    const real = window[nome];
    window[nome] = (acao, ...resto) => {
      const pilha = new Error().stack;
      return real(typeof acao !== 'function' ? acao : (...valores) => { window.ligou = pilha; try { return acao(...valores); } finally { window.ligou = ''; } }, ...resto);
    };
  }
  window.loadTeam = () => { window.leituras++; return app.equipe; };
  window.loadDecisions = async () => { if (/painel-decisoes\\.js|paineis\\.js/.test(new Error().stack + window.ligou)) window.leituras++; else window.doApp++; };
  window.loadDecisionAlert = async () => { window.leituras++; };
})()"""
# O que está de fato atrás do botão à vista, entre os controles e textos dos painéis e do card.
ATRAS = """(() => {
  const b = [...document.querySelectorAll('.pn-olho')].find((no) => no.checkVisibility()).getBoundingClientRect();
  return [...document.querySelectorAll('.pn:not([hidden]) .pn-corpo :is(button, a, input, p, small)')].filter((no) => no.checkVisibility({ visibilityProperty: true })).filter((no) => {
    const r = no.getBoundingClientRect(), x = Math.max(r.left, b.left), y = Math.max(r.top, b.top), fx = Math.min(r.right, b.right), fy = Math.min(r.bottom, b.bottom);
    if (fx - x < 1 || fy - y < 1) return false;
    for (let corte = no.parentElement; corte && !corte.matches('.pn'); corte = corte.parentElement) if (getComputedStyle(corte).overflowY !== 'visible' && y >= corte.getBoundingClientRect().bottom - 1) return false;
    return true;
  }).map((no) => (no.className || no.tagName) + ': ' + no.innerText.slice(0, 40));
})()"""
LUGAR = "(() => { const r = [...document.querySelectorAll('.pn-olho')].find((no) => no.checkVisibility()).getBoundingClientRect(); return [(r.left + r.right) / 2, r.top].map(Math.round); })()"
NO_TOPO = "Boolean(document.querySelector('.pn-voltar').closest('.projeto'))"
OCULTAR = [["ocultar", "Ocultar painéis", "Ocultar painéis (\\)", "Ocultar painéis"]]


NA_CABECA = "Boolean(document.querySelector('.pn-ocultar').dataset.cabeca)"
# Título e botões do cabeçalho dos painéis que o botão cobre.
SOBRE_A_CABECA = """(() => {
  const b = document.querySelector('.pn-ocultar').getBoundingClientRect();
  return [...document.querySelectorAll('.pn:not([hidden]) .pn-cab > *')].filter((no) => no.offsetWidth).filter((no) => {
    const texto = document.createRange();
    texto.selectNodeContents(no);
    const r = no.matches('.pn-nome') ? texto.getBoundingClientRect() : no.getBoundingClientRect();
    return r.left < b.right && b.left < r.right && r.top < b.bottom && b.top < r.bottom;
  }).map((no) => no.className);
})()"""


def mostrar(total):
    return [["voltar", "Mostrar painéis: %d oculto%s" % (total, "s" * (total > 1)), "Mostrar painéis (\\)", str(total)]]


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
        self.assertTrue(self.web.js("document.activeElement.matches('.pn-voltar')"))
        self.web.js("location.hash = 'equipe'")
        self.web.esperar("currentView() === 'equipe'", "a tela Equipe")
        self.assertEqual((self.web.js(CAIXAS), self.web.js(AREA), self.olho()), ({}, livre, mostrar(len(caixas))))
        self.web.js("location.hash = 'quadro'")
        self.recarregar()
        self.assertEqual((self.web.js(CAIXAS), self.web.js(AREA), self.olho()), ({}, livre, mostrar(len(caixas))))
        self.web.clicar(".pn-olho")
        self.assertEqual((self.web.js(CAIXAS), self.olho()), (caixas, OCULTAR))
        self.assertTrue(self.web.js("document.activeElement.matches('.pn-ocultar')"))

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

    def test_leitura_ligada_a_temporizador_conta_para_quem_o_ligou(self):
        self.web.js(QUEM_LE)
        for arquivo, conta in (("painel-decisoes.js", "leituras"), ("app.js", "doApp")):
            with self.subTest(arquivo=arquivo):
                self.web.js("window.leituras = 0; window.doApp = 0; window.relogio = 0")
                self.web.js("(0, eval)(%s)" % json.dumps("window.relogio = setInterval(loadDecisions, 20)\n//# sourceURL=%s%s" % (self.base.url, arquivo)))
                self.web.esperar("window.%s > 1" % conta, "a leitura do temporizador")
                self.web.js("clearInterval(window.relogio)")

    def test_oculto_nao_le_e_ao_mostrar_vem_o_que_ja_estava_lido(self):
        self.web.js(QUEM_LE)  # antes de abrir: pega também o temporizador que o painel liga ao aparecer
        self.abrir(agentes="livre", decisoes="livre")
        self.web.ver("Obra", "#pn-agentes")
        # As decisões também são lidas pelo app.js, para o número do menu, com ou sem painel: aqui contam só as leituras do painel.
        self.web.js("window.leituras = 0; window.doApp = 0")
        self.web.clicar(".pn-olho")
        self.web.js("document.dispatchEvent(new Event('visibilitychange'))")
        self.web.js("loadDecisions()")  # a releitura do app.js, que antes caía aqui por acaso
        self.assertEqual(self.web.js("new Promise((fim) => setTimeout(() => fim(window.leituras), 2500))"), 0)
        self.assertGreaterEqual(self.web.js("window.doApp"), 1)
        visto = self.web.js("([...document.querySelectorAll('.pn-olho')].find((no) => no.checkVisibility()).click(), [document.querySelector('#pn-agentes').innerText.includes('Obra'), document.querySelectorAll('.dc-item').length > 0])")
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
        self.assertTrue(self.web.js("document.activeElement.matches('.pn-voltar')"))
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

    def nas_telas(self, largura, modos):
        """Em cada tela do menu: os dois botões no lugar, clicáveis, sem cobrir nada, e a última linha à vista."""
        self.web.tamanho(largura)
        self.do_servidor()
        self.web.js("setPref('conversas.recorte', 'tudo')")
        for modo in modos:
            self.web.js("Paineis.mesa.padrao()")
            self.abrir(**modo)
            for tela in self.web.js("menuOrder()"):
                with self.subTest(largura=largura, modo=modo, tela=tela):
                    self.ir(tela)
                    caixas = self.web.js(CAIXAS)
                    self.assertEqual(self.olho(), OCULTAR)
                    self.assertEqual(self.web.js(COBERTOS), [])
                    self.assertEqual(self.web.js(PRESOS), [])
                    if largura > 800 and modo != dict(agentes="dir", decisoes="livre"):
                        self.assertLessEqual(abs(self.web.js(CENTRO)), 1)
                    self.web.clicar(".pn-olho")
                    self.assertEqual((self.web.js(CAIXAS), self.olho()), ({}, mostrar(len(caixas))))
                    self.assertEqual(self.web.js(COBERTOS), [])
                    self.assertLessEqual(abs(self.web.js(CENTRO)), 1)
                    self.web.clicar(".pn-olho")
                    self.assertEqual((self.web.js(CAIXAS), self.olho()), (caixas, OCULTAR))

    def test_telas_800(self):
        self.nas_telas(800, [dict(agentes="livre"), dict(decisoes="dir")])

    def test_telas_800_na_esquerda(self):
        self.nas_telas(800, [dict(decisoes="esq")])

    def test_telas_1366(self):
        self.nas_telas(1366, [dict(agentes="livre"), dict(decisoes="dir")])

    def test_telas_1366_na_esquerda(self):
        self.nas_telas(1366, [dict(decisoes="esq")])

    def test_telas_1920(self):
        self.nas_telas(1920, [dict(agentes="livre"), dict(decisoes="dir")])

    def test_telas_1920_na_esquerda_e_dos_dois_lados(self):
        self.nas_telas(1920, [dict(decisoes="esq"), dict(agentes="esq", decisoes="dir")])

    def test_em_janela_baixa_a_ultima_linha_de_cada_tela_rola_ate_aparecer(self):
        self.web.tamanho(1366, 520)
        self.do_servidor()
        self.web.js("setPref('conversas.recorte', 'tudo')")
        self.abrir(decisoes="dir")
        sem_folga = []
        for tela in self.web.js("menuOrder()"):
            with self.subTest(tela=tela):
                self.ir(tela)
                self.assertEqual(self.web.js(PRESOS), [])
                # Sem a folga no fim, a mesma conferência acha texto preso: ela não passa por acaso.
                self.web.js("(() => { const no = document.createElement('style'); no.id = 'semfolga'; no.textContent = '#conteudo, #conteudo :is(.itens, .chat-mensagens, .chats-lista) { padding-bottom: 0 !important; }'; document.head.append(no); })()")
                sem_folga += self.web.js(PRESOS)
                self.web.js("document.getElementById('semfolga').remove()")
        self.assertTrue(sem_folga)

    def test_fundo_solido_no_claro_e_no_escuro(self):
        self.abrir(agentes="livre")
        for tema in ("light", "dark"):
            self.web.chamar("Emulation.setEmulatedMedia", features=[dict(name="prefers-color-scheme", value=tema)])
            for _ in range(2):
                with self.subTest(tema=tema, botao=self.olho()[0][0]):
                    cores = self.web.js("(() => { const estilo = getComputedStyle([...document.querySelectorAll('.pn-olho')].find((no) => no.checkVisibility())), tela = Object.assign(document.createElement('canvas'), { width: 1, height: 1 }).getContext('2d', { willReadFrequently: true }); return [estilo.backgroundColor, estilo.color].map((cor) => { tela.clearRect(0, 0, 1, 1); tela.fillStyle = cor; tela.fillRect(0, 0, 1, 1); return [...tela.getImageData(0, 0, 1, 1).data]; }); })()")
                    self.assertEqual([cor[3] for cor in cores], [255, 255])
                    luz = [sum(peso * (v / 3294.6 if v <= 10 else ((v / 255 + .055) / 1.055) ** 2.4) for peso, v in zip((.2126, .7152, .0722), cor)) for cor in cores]
                    self.assertGreater((max(luz) + .05) / (min(luz) + .05), 4.5)
                self.web.clicar(".pn-olho")
        self.web.chamar("Emulation.setEmulatedMedia", features=[])

    def test_painel_no_caminho_desloca_o_botao_o_minimo(self):
        self.web.tamanho(1366)
        self.abrir(agentes="livre")
        casa = "(() => { const r = document.querySelector('.pn-ocultar').getBoundingClientRect(); return [r.left, r.top].map(Math.round); })()"
        antes = self.web.js(casa)
        self.web.js("(() => { const mesa = JSON.parse(localStorage['yabook.mesa']); Object.assign(mesa.p.agentes, { x: 600, y: 300, a: 600, l: 400 }); localStorage['yabook.mesa'] = JSON.stringify(mesa); })()")
        self.recarregar()
        self.web.js("new Promise((fim) => setTimeout(fim, 500))")
        depois = self.web.js(casa)
        self.assertEqual(self.web.js(COBERTOS), [])
        self.assertEqual(depois[1], antes[1])
        self.assertNotEqual(depois[0], antes[0])
        self.assertLessEqual(abs(depois[0] - antes[0]), 300)

    def test_botao_acima_do_card_e_do_painel_e_abaixo_do_dialogo(self):
        self.abrir(agentes="livre")
        self.web.js("openTask(%s)" % json.dumps(self.base.id["vitrine"]))
        self.web.esperar("document.getElementById('painel').classList.contains('aberto')", "o card abrir")
        self.web.js("new Promise((fim) => setTimeout(fim, 500))")
        self.web._ponto(".pn-ocultar", None)  # falha se o card o cobre
        fim = self.web.js("(() => { const no = document.getElementById('painel'); no.scrollTop = no.scrollHeight; const b = document.querySelector('.pn-ocultar').getBoundingClientRect(); return [...no.querySelectorAll('button, a, input, textarea, select, p')].filter((um) => um.checkVisibility()).filter((um) => { const r = um.getBoundingClientRect(); return r.width && r.left < b.right && b.left < r.right && r.top < b.bottom && b.top < r.bottom; }).map((um) => um.outerHTML.slice(0, 80)); })()")
        self.assertEqual(fim, [])
        self.web.js("(() => { const no = document.createElement('dialog'); no.className = 'visualizador'; document.body.append(no); no.showModal(); })()")
        self.assertFalse(self.web.js("(() => { const r = document.querySelector('.pn-ocultar').getBoundingClientRect(); return document.querySelector('.pn-ocultar').contains(document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2)); })()"))

    def test_avisos_de_baixo_nao_ficam_um_sobre_o_outro(self):
        self.web.tamanho(1366)
        self.abrir(agentes="livre")
        self.web.js("Paineis.mesa.dizer('Um aviso dos painéis', true); announce('Uma mensagem do rodapé'); new Promise((fim) => setTimeout(fim, 100))")
        caixas = self.web.js("['.pn-recado', '#feedback', '.pn-ocultar'].map((nome) => { const r = document.querySelector(nome).getBoundingClientRect(); return [r.top, r.bottom, r.height]; })")
        self.assertTrue(all(caixa[2] for caixa in caixas))
        self.assertLessEqual(caixas[0][1], caixas[1][0])
        self.assertLessEqual(caixas[1][1], caixas[2][0])

    def test_na_tela_agentes_a_busca_nao_cobre_os_botoes(self):
        self.ir("agentes")
        for largura in (800, 1101, 1110, 1250, 1366, 1920):
            for modos in (dict(decisoes="livre"), dict(decisoes="dir"), dict(agentes="esq", mapa="dir")):
                with self.subTest(largura=largura, modos=modos):
                    self.web.tamanho(largura)
                    self.web.js("Paineis.mesa.padrao()")
                    self.abrir(**modos)
                    juntos = self.web.js("(() => { const busca = document.querySelector('.barra-filtro .filtro').getBoundingClientRect(); return [...document.querySelectorAll('.projeto h1, .projeto-acoes > :not([hidden])')].filter((no) => { const r = no.getBoundingClientRect(); return r.left < busca.right && busca.left < r.right && r.top < busca.bottom && busca.top < r.bottom; }).map((no) => no.className || no.id || no.tagName); })()")
                    self.assertEqual(juntos, [])

    def test_topo_com_os_tres_botoes_nada_se_cobre_em_nenhuma_tela(self):
        # O título conta pelo texto; o painel que passa por cima, sem largura para fixar, não conta.
        juntos = """(() => { const nos = [...document.querySelectorAll('.projeto h1, .projeto-acoes > *, .barra-filtro .filtro, .barra-filtro > button, .chats-topo > :not(.pn-faixa)')].filter((no) => no.checkVisibility() && no.getBoundingClientRect().width > 1);
          const caixas = nos.map((no) => { const r = no.getBoundingClientRect(); if (no.tagName !== "H1") return r; const faixa = document.createRange(); faixa.selectNodeContents(no); return faixa.getBoundingClientRect(); });
          const nome = (no) => no.id || no.className || no.tagName, ruins = [];
          nos.forEach((no, i) => { const a = caixas[i]; if (a.left < -1 || a.right > innerWidth + 1) ruins.push(nome(no) + " fora da tela");
            nos.slice(i + 1).forEach((outro, n) => { const b = caixas[i + 1 + n]; if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) ruins.push(nome(no) + " x " + nome(outro)); }); });
          return ruins; })()"""
        self.do_servidor()
        self.web.js("document.getElementById('sino').hidden = false")
        telas = self.web.js("menuOrder()")
        for largura, modos in ((800, {}), (800, dict(agentes="esq", mapa="dir")), (1101, {}), (1101, dict(agentes="esq", mapa="dir")), (1250, dict(mapa="livre")), (1366, dict(agentes="esq", mapa="dir")),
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
                    if modos:  # e com o Mostrar no centro da barra
                        self.web.js("Paineis.mesa.tudo(); new Promise((fim) => setTimeout(fim, 80))")
                        self.assertEqual((self.web.js(juntos), self.web.js(COBERTOS)), ([], []))
                        self.web.js("Paineis.mesa.tudo()")

    def test_em_conversas_o_mostrar_ganha_linha_se_as_abas_passam_do_centro(self):
        self.do_servidor()
        self.web.js("setPref('conversas.recorte', 'tudo')")
        self.abrir(agentes="livre")
        self.web.clicar(".pn-olho")
        self.ir("conversas")
        self.web.ver("Medidas da vitrine", ".chats-barra")
        for largura, modo in ((1920, "inteiro"), (1366, "linha"), (480, "linha")):
            with self.subTest(largura=largura):
                self.web.tamanho(largura)
                self.web.js("new Promise((fim) => setTimeout(fim, 300))")
                self.assertEqual(self.web.js("document.querySelector('.pn-faixa').dataset.modo"), modo)
                self.assertEqual(self.web.js(COBERTOS), [])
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
        for alvo in ("#pn-agentes [data-fechar]", "#pn-agentes .ap-recolher", ".dc-item .dc-alvo"):
            with self.subTest(alvo=alvo):
                self.web.js("window.alvo = document.querySelector(%s); window.alvo.focus()" % json.dumps(alvo))
                self.assertTrue(self.web.js("document.activeElement === window.alvo"))
                self.web.tecla("\\")
                self.assertTrue(self.web.js("document.activeElement.matches('.pn-voltar')"))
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
        self.assertTrue(self.web.js("document.activeElement.matches('.pn-ocultar')"))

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
        for trazer in ("[...document.querySelectorAll('.pn-olho')].find((no) => no.checkVisibility()).click()", "Paineis.mesa.abrir('agentes')"):
            with self.subTest(trazer=trazer):
                self.web.js("[...document.querySelectorAll('.pn-olho')].find((no) => no.checkVisibility()).click()")
                self.assertIn("Painéis ocultos", self.web.js(aviso))
                self.web.js(trazer)
                self.assertFalse(self.web.js(aviso))

    def abrir_card(self):
        self.web.js("openTask(%s)" % json.dumps(self.base.id["vitrine"]))
        self.web.esperar("document.querySelector('#painel.aberto .painel-principal')", "o card abrir")
        self.web.js("new Promise((fim) => setTimeout(fim, 400))")

    def fechar_card(self):
        self.web.js("closePanel()")
        self.web.esperar("document.getElementById('painel').hidden", "o card fechar")

    def test_card_aberto_no_quadro_continua_aberto(self):
        for largura in (400, 800, 1366, 1920):
            with self.subTest(largura=largura):
                self.web.tamanho(largura)
                self.web.js("Paineis.mesa.padrao()")
                self.abrir(agentes="livre")
                caixas = self.web.js(CAIXAS)
                self.abrir_card()
                self.web.clicar(".pn-ocultar")  # clicar confere, com elementFromPoint, que nada cobre o meio do botão
                self.assertEqual((self.web.js(CAIXAS), self.web.js("document.getElementById('painel').hidden")), ({}, False))
                self.assertEqual(self.olho(), mostrar(1))
                self.assertFalse(self.web.js(NO_TOPO))
                self.assertGreater(self.web.js(LUGAR)[1], 700)
                self.assertTrue(self.web.js("document.activeElement.matches('.pn-voltar')"))
                self.web._ponto(".pn-voltar", None)
                self.web.clicar(".pn-voltar")
                self.assertEqual((self.web.js(CAIXAS), self.olho()), (caixas, OCULTAR))
                self.assertTrue(self.web.js("document.activeElement.matches('.pn-ocultar')"))
                self.web.clicar(".pn-ocultar")
                self.fechar_card()
                self.assertTrue(self.web.js(NO_TOPO))
                self.web._ponto(".pn-voltar", None)
                self.assertEqual(self.web.js("document.documentElement.dataset.olho || ''"), "")

    def test_card_que_nao_cobre_o_mostrar_o_deixa_na_barra(self):
        self.web.tamanho(1920)
        self.abrir(agentes="livre")
        self.web.clicar(".pn-ocultar")
        self.web.js("setPref('card.largura', '400')")
        self.abrir_card()
        self.assertTrue(self.web.js(NO_TOPO))
        self.web._ponto(".pn-voltar", None)
        self.web.js("app.cardLargura = 1100; placePanel()")  # alargado até cobrir o botão: ele desce
        self.web.esperar("!(%s)" % NO_TOPO, "o botão descer")
        self.web._ponto(".pn-voltar", None)

    def test_tecla_com_card_aberto(self):
        for largura in (400, 1366):
            with self.subTest(largura=largura):
                self.web.tamanho(largura)
                self.web.js("Paineis.mesa.padrao()")
                self.abrir(agentes="livre")
                caixas = self.web.js(CAIXAS)
                self.abrir_card()
                self.web.js("document.activeElement.blur()")
                self.web.tecla("\\")
                self.assertEqual((self.web.js(CAIXAS), self.olho()), ({}, mostrar(1)))
                self.web._ponto(".pn-voltar", None)
                self.assertTrue(self.web.js("document.activeElement.matches('.pn-voltar')"))
                self.web.tecla("\\")
                self.assertEqual((self.web.js(CAIXAS), self.olho()), (caixas, OCULTAR))
                self.assertFalse(self.web.js("document.getElementById('painel').hidden"))
                self.fechar_card()

    def test_o_foco_nao_volta_para_um_painel_que_o_card_cobriu(self):
        self.web.tamanho(400)
        self.abrir(agentes="livre")
        self.web.js("document.querySelector('#pn-agentes [data-fechar]').focus()")
        self.web.tecla("\\")
        self.web.js("openTask(%s)" % json.dumps(self.base.id["vitrine"]))
        self.web.esperar("document.querySelector('#painel.aberto .painel-principal')", "o card abrir")
        self.web.js("document.querySelector('.pn-voltar').focus()")
        self.web.tecla("\\")
        self.assertTrue(self.web.js("document.activeElement.matches('.pn-ocultar')"))

    def test_quem_digita_no_card_nao_perde_o_campo_nem_o_rascunho(self):
        for largura in (400, 1366):
            with self.subTest(largura=largura):
                self.web.tamanho(largura)
                self.web.js("Paineis.mesa.padrao()")
                self.abrir(agentes="livre")
                self.abrir_card()
                if largura == 400:  # na segunda volta o rascunho já reabre em edição
                    self.web.clicar("#painel button", "Editar")
                self.web.ver("Editar tarefa", "#painel")
                self.web.escrever("#painel [name=proximo_passo]", "")
                self.web.js("window.campo = document.activeElement; 0")
                self.web.chamar("Input.insertText", text="meio do texto")
                estado = "[document.activeElement === window.campo, window.campo.value, window.campo.selectionStart, window.campo.isConnected]"
                antes = self.web.js(estado)
                self.assertTrue(antes[0])
                self.assertIn("meio do texto", antes[1])
                for botao in (".pn-ocultar", ".pn-voltar"):
                    self.web.clicar(botao)
                    self.assertEqual(self.web.js(estado), antes)
                self.web.tecla("\\")  # digitando, a tecla é texto
                self.assertEqual(self.olho(), OCULTAR)
                self.recarregar()

    def test_campo_do_painel_recebe_o_foco_de_volta(self):
        self.abrir(agentes="livre")
        self.web.clicar("[aria-label='Buscar em agentes']")
        self.web.chamar("Input.insertText", text="pint")
        self.web.clicar(".pn-ocultar")
        self.assertTrue(self.web.js("document.activeElement.matches('.pn-voltar')"))
        self.web.clicar(".pn-voltar")
        self.assertEqual(self.web.js("[document.activeElement.closest('.ap-busca') !== null, document.activeElement.value]"), [True, "pint"])

    def test_painel_que_toma_a_tela_guarda_a_faixa_do_botao(self):
        for altura in (900, 600):
            self.web.tamanho(400, altura)
            for painel in ("agentes", "decisoes"):
                for modo in ("livre", "dir"):
                    with self.subTest(altura=altura, painel=painel, modo=modo):
                        self.web.js("Paineis.mesa.padrao()")
                        self.abrir(**{painel: modo})
                        if painel == "decisoes":
                            self.web.clicar(".dc-item[data-chave=piso] .dc-alvo")
                            self.web.ver("Deixar para depois", ".dc-uma")
                            self.web.js("window.chega.piso?.('Uma linha longa da resposta.\\n\\n'.repeat(40))")  # o conteúdo cresce com o painel já aberto
                        lugar = self.web.js(LUGAR)
                        for fracao in (0, .3, .6, 1):
                            self.web.js("(() => { for (const no of document.querySelectorAll('.pn:not([hidden]) *')) if (no.scrollHeight > no.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(no).overflowY)) no.scrollTop = (no.scrollHeight - no.clientHeight) * %s; return new Promise((fim) => setTimeout(fim, 60)); })()" % fracao)
                            self.assertEqual((self.web.js(ATRAS), self.web.js(LUGAR)), ([], lugar))  # nada atrás, e o botão parado
                        self.web._ponto(".pn-ocultar", None)

    def test_paineis_na_largura_toda_usam_a_altura_e_o_botao_vai_para_a_barra(self):
        no_topo = "Boolean(document.querySelector('.pn-ocultar').closest('.projeto'))"
        faixas = "[...document.querySelectorAll('.pn:not([hidden])')].map((no) => parseFloat(getComputedStyle(no).paddingBottom))"
        self.web.tamanho(1317, 800)
        self.abrir(agentes="livre", mapa="livre", decisoes="livre")
        self.web.js("""(() => { const mesa = JSON.parse(localStorage['yabook.mesa']), x = document.querySelector('.navegacao').offsetWidth, l = Math.floor((innerWidth - x) / 3);
          ['decisoes', 'mapa', 'agentes'].forEach((id, n) => Object.assign(mesa.p[id], { x: x + n * l, y: 100, l, a: 700 })); localStorage['yabook.mesa'] = JSON.stringify(mesa); })()""")
        self.recarregar()
        self.web.esperar(no_topo, "o botão ir para a barra")
        self.assertEqual((self.web.js(faixas), self.web.js(COBERTOS), self.web.js("document.documentElement.dataset.olho || ''")), ([0, 0, 0], [], ""))
        self.web.clicar(".pn-ocultar")
        self.assertEqual((self.web.js(CAIXAS), self.olho()), ({}, mostrar(3)))
        self.web.clicar(".pn-voltar")
        self.assertTrue(self.web.js(no_topo))
        self.web.clicar("#pn-mapa [data-fechar]")  # abriu lugar no fim da tela: ele desce
        self.web.esperar("!(%s)" % no_topo, "o botão descer")
        self.assertEqual(self.web.js(COBERTOS), [])

    def cobrir_tudo(self, largura, menu="compacta", decisoes=None):
        """Decisões e Agentes fixos nos lados e o Mapa solto entre eles, do topo ao fim da tela."""
        self.web.tamanho(largura, 698)
        self.web.js("Paineis.mesa.padrao()")
        self.web.js("if (document.documentElement.dataset.nav !== '%s') document.getElementById('compactar').click()" % menu)
        self.abrir(decisoes="esq", agentes="dir", mapa="livre")
        self.web.js("""(() => { const mesa = JSON.parse(localStorage['yabook.mesa']), lado = (id) => document.getElementById('pn-' + id).getBoundingClientRect();
          const x = lado('decisoes').right + 4; Object.assign(mesa.p.mapa, { x, y: 0, l: lado('agentes').left - x - 4, a: innerHeight });
          localStorage['yabook.mesa'] = JSON.stringify(mesa); })()""")
        self.recarregar()
        self.web.esperar(NA_CABECA, "o botão ir para o cabeçalho de um painel")

    def test_paineis_por_cima_da_barra_deixam_o_botao_no_cabecalho_perto_do_meio(self):
        for menu, largura in (("compacta", 1317), ("compacta", 1373), ("expandida", 1600), ("compacta", 1920)):
            with self.subTest(menu=menu, largura=largura):
                self.cobrir_tudo(largura, menu)
                self.assertEqual(self.web.js("[...document.querySelectorAll('.pn:not([hidden])')].map((no) => [parseFloat(getComputedStyle(no).paddingBottom), Math.round(no.getBoundingClientRect().bottom) >= innerHeight - 10])"), [[0, True]] * 3)
                self.assertEqual((self.web.js(SOBRE_A_CABECA), self.web.js("document.documentElement.dataset.olho || ''")), ([], ""))
                self.assertLessEqual(abs(self.web.js(CENTRO)), 260)
                antes = self.web.js(LUGAR)
                self.web.js("dispatchEvent(new Event('resize')); new Promise((fim) => setTimeout(fim, 300))")
                self.assertEqual(self.web.js(LUGAR), antes)  # a mesma conta dá a mesma resposta
                self.web.clicar(".pn-ocultar")
                self.assertEqual((self.web.js(CAIXAS), self.olho(), self.web.js(COBERTOS)), ({}, mostrar(3), []))
                self.assertLessEqual(abs(self.web.js(LUGAR)[0] - antes[0]), 1)  # o mostrar fica debaixo do mouse
                self.assertTrue(self.web.js("Boolean(document.elementFromPoint(%d, %d).closest('.pn-voltar'))" % (antes[0], antes[1] + 15)))
                self.web.clicar(".pn-voltar")
                self.assertEqual((self.web.js(LUGAR), self.web.js(NA_CABECA)), (antes, True))

    def test_no_cabecalho_o_botao_desvia_do_titulo_que_cresce_e_volta_ao_centro_ao_recarregar(self):
        self.cobrir_tudo(1373)
        self.web.js("(() => { const cab = document.elementsFromPoint(...(() => { const r = document.querySelector('.pn-ocultar').getBoundingClientRect(); return [r.left + 5, r.top + 5]; })()).map((no) => no.closest('.pn')).find(Boolean); cab.querySelector('.pn-conta').textContent = ' 12345678901234567890'; })()")
        self.web.js("new Promise((fim) => setTimeout(fim, 300))")
        self.assertEqual((self.web.js(SOBRE_A_CABECA), self.web.js(NA_CABECA)), ([], True))
        self.web.clicar(".pn-ocultar")
        self.recarregar()
        self.assertEqual((self.olho(), self.web.js(COBERTOS)), (mostrar(3), []))
        self.assertLessEqual(abs(self.web.js(CENTRO)), 1)

    def test_painel_escondido_atras_do_card_nao_desvia_o_botao(self):
        self.web.tamanho(400)
        self.abrir(agentes="livre")
        self.web.js("(() => { const mesa = JSON.parse(localStorage['yabook.mesa']); Object.assign(mesa.p.agentes, { x: 20, y: 560, a: 340, l: 360 }); localStorage['yabook.mesa'] = JSON.stringify(mesa); })()")
        self.recarregar()
        desviado = self.web.js(LUGAR)
        self.abrir_card()
        com_painel = self.web.js(LUGAR)
        self.assertGreater(com_painel[1], desviado[1])
        self.web.clicar(".pn-ocultar")
        self.assertEqual(abs(self.web.js(LUGAR)[1] - com_painel[1]) <= 1, True)
        self.assertLessEqual(abs(com_painel[0] - 200), 1)


if __name__ == "__main__":
    unittest.main()
