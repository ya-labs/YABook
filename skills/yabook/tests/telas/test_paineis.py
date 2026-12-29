"""Painéis do Tasks no navegador de verdade: a moldura e a lista do painel Agentes, com agentes inventados.

    python -m unittest discover -s skills/yabook/tests/telas -p test_paineis.py
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from exemplo import Exemplo
from navegador import Navegador, encontrar

# A leitura da tela Agentes, já pronta, no lugar da que o servidor daria: `loadTeam` devolve sempre a que está em `app.equipe`.
AGENTES = """(() => {
  const atras = (minutos) => new Date(Date.now() - minutos * 60000).toISOString();
  const card = (n, titulo, etapa) => ({ id: "c" + n, numero: n, titulo, etapa, fazendo: etapa === "Fazendo" });
  const pessoa = (numero, turno, minutos, mais = {}) => ({ numero, referencia: "$" + numero + "@casa", turno, proprio: turno, desde: turno ? atras(minutos) : null, ultimo: atras(minutos),
    abertos: [], ajudantes: [], card: null, area: "", titulo: "", link: "claude://exemplo/" + numero, fila: [], campos: [], mensagem: { texto: "Feito.", em: atras(minutos) }, ...mais });
  const frente = (numero, nome, cor, agente, desenvolvedores = [], fila = [], filas_livres = []) => ({ numero, frente: nome, cor, agente, desenvolvedores, fila, filas_livres });
  const dividido = card(12, "Trocar o piso", "Fazendo");
  window.loadTeam = () => app.equipe;
  app.equipe = { em: Date.now(), primeira: Promise.resolve(), tudo: Promise.resolve(), andando: false, falhas: {}, lidos: { dados: atras(0) },
    uso: { conectada: "a", contas: [
      { conta: "b", nome: "Claude da empresa", curta: null, usado: 86, renova: atras(-6000), estado: "real", leitura: { lido: atras(1) } },
      { conta: "a", nome: "Claude pessoal", curta: { usado: 97, renova: atras(-60), lido: atras(1) }, usado: 44, renova: atras(-3000), estado: "real", leitura: { lido: atras(1) } }] },
    conversas: [1, 2, 3, 4, 5].map((n) => ({ chave: "k" + n, em: atras(n * 9), assunto: "Assunto " + n, ultimo: "",
      entre: [{ nome: "+Obra", cor: "azul", numero: 58, papel: "coordenador" }, { nome: "+Pintura", cor: "laranja", numero: 98, papel: "coordenador" }] })),
    esperas: [{ chave: "q1", frente: "+Jardim", agente: "$56@casa", texto: "Há duas mudas.\\n\\n- Rosa\\n- Lírio\\n\\nPosso plantar a rosa?", pergunta: "Posso plantar a rosa?", em: atras(25), mais: 0, link: "claude://exemplo/56" },
      { chave: "q2", frente: "+Telhado", agente: "$59@casa", texto: "Parou", pergunta: "", parou: true, em: atras(12) }],
    dados: { aqui: "casa", outros: [pessoa(70, true, 3, { titulo: "$70 · Conferir links" })],
      orquestradores: [{ ...pessoa(6, true, 2), nome: "Orquestrador da casa" }, { ...pessoa(6, false, 7200), nome: "$90 · Orquestrador do trabalho", fora: true }],
      coordenadores: [
        frente(58, "+Obra", "azul", pessoa(58, true, 4), [pessoa(8, true, 3, { area: "telas", fila: [dividido, card(13, "Lixar a porta", "Pronto para dev")] }), pessoa(9, false, 4320, { fila: [card(14, "Medir a sala", "Backlog")] })],
          [], [{ titulo: "Depois", fila: [card(15, "Comprar tinta", "Backlog")] }, { titulo: "Ideias", fila: [dividido, ...Array.from({ length: 12 }, (_, n) => card(20 + n, "Ideia " + n, "Backlog"))] }]),
        frente(98, "+Pintura", "laranja", pessoa(98, true, 1), [pessoa(11, true, 7, { area: "desenhista" })]),
        frente(56, "+Jardim", "verde", pessoa(56, false, 25)), frente(59, "+Telhado", "roxo", pessoa(59, false, 12)), frente(60, "+Garagem", "cinza", pessoa(60, false, 4320))] } };
})()"""
# O trilho de colunas do Quadro, embaixo, com 34 px de altura. Como o de verdade, volta a cada desenho do Quadro.
TRILHO = """(() => { const no = document.createElement('nav'), casa = document.querySelector('.conteudo'); no.className = 'borda-aviso';
  no.style.cssText = 'position: fixed; left: 248px; right: 0; bottom: 8px; height: 34px';
  const por = () => { if (!no.isConnected) casa.append(no); }; new MutationObserver(por).observe(casa, { childList: true }); por(); })()"""
CAIXA = "(() => { const r = document.getElementById('pn-%s').getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(Math.round); })()"


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class PaineisTest(unittest.TestCase):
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
        self.web.tamanho(1440)
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        if self._testMethodName not in ("test_desligado_a_pagina_fica_como_era", "test_aparece_por_padrao_com_o_painel_fechado"):
            self.recarregar()
            self.web.clicar(".pn-atalho")
            self.web.ver("Obra", "#pn-agentes")

    def tearDown(self):
        if not self._outcome.success:
            destino = Path(os.environ.get("YABOOK_TELAS_IMAGENS") or tempfile.mkdtemp(prefix="yabook-telas-falha-")) / (self._testMethodName + ".png")
            self.web.imagem(destino)
            print("\nImagem da falha: %s" % destino)
        else:
            self.assertEqual(self.web.erros, [], "o navegador registrou erros")

    def recarregar(self, agentes=True):
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        if not agentes:
            return
        self.web.js(AGENTES)
        self.web.js("Paineis.mesa.lista().forEach(({ id, visivel }) => { if (visivel) { Paineis.mesa.fechar(id); Paineis.mesa.abrir(id); } })")

    def caixa(self, painel="agentes"):
        return self.web.js(CAIXA % painel)

    def guardado(self, painel="agentes"):
        return self.web.js("JSON.parse(localStorage['yabook.mesa']).p['%s']" % painel)

    def puxar(self, de, para, soltar=True):
        self.web._mouse("mouseMoved", *de)
        self.web._mouse("mousePressed", *de, button="left", clickCount=1)
        for passo in range(1, 7):
            self.web._mouse("mouseMoved", *(a + (b - a) * passo / 6 for a, b in zip(de, para)), button="left", buttons=1)
        if soltar:
            self.web._mouse("mouseReleased", *para, button="left", clickCount=1)

    def cabecalho(self):
        x, y, *_ = self.caixa()
        return x + 120, y + 20

    def segundo(self):
        """Um painel a mais, só do teste: a moldura é a mesma para todos."""
        self.web.js("""Paineis.mesa.painel({ id: "outro", nome: "Outro", montar(no) { no.append(no.ownerDocument.createElement("textarea")); } })""")

    # Moldura
    def test_aparece_por_padrao_com_o_painel_fechado(self):
        self.assertEqual(self.web.js("[localStorage['yabook.paineis'] ?? null, document.querySelectorAll('.pn-atalho').length, Paineis.mesa.lista().filter((item) => item.visivel).length]"), [None, 2, 0])
        self.assertEqual(self.web.js("performance.getEntriesByType('resource').filter((item) => item.name.includes('tela-agentes')).length"), 0)
        self.web.clicar(".pn-atalho")
        self.assertEqual(self.web.js("document.getElementById('pn-agentes').dataset.onde"), "livre")

    def test_desligado_a_pagina_fica_como_era(self):
        self.web.js("setPref('paineis', 'nao')")
        self.recarregar(agentes=False)
        self.assertEqual(self.web.js("[document.querySelectorAll('[class^=\"pn\"], [class*=\" pn-\"]').length, localStorage['yabook.mesa'] ?? null, document.documentElement.style.length]"), [0, None, 0])
        self.web.tecla("\\")
        self.assertEqual(self.web.js("performance.getEntriesByType('resource').filter((item) => item.name.includes('tela-agentes')).length"), 0)

    def test_o_endereco_liga_e_desliga_neste_navegador(self):
        for escolha, botoes in (("nao", 0), ("sim", 2)):
            self.web.chamar("Page.navigate", url=self.base.url + "?paineis=" + escolha + "#quadro")
            self.web.esperar("document.readyState === 'complete' && !location.search && window.Paineis && document.querySelector('.card') && document.querySelectorAll('.pn-atalho').length === %d" % botoes, "os painéis em " + escolha)

    def test_nasce_livre_sem_cobrir_botao_nenhum_das_barras(self):
        for largura, altura in ((1920, 1080), (1366, 630)):
            with self.subTest(largura=largura):
                self.web.tamanho(largura, altura)
                self.web.js("localStorage.removeItem('yabook.mesa')")
                self.recarregar()
                self.web.js("document.getElementById('limpar-filtros').hidden = false")
                self.web.clicar(".pn-atalho")
                x, y, l, a = self.caixa()
                self.assertEqual((self.guardado()["modo"], l), ("livre", 400))
                self.assertLessEqual(y + a, altura)
                cobertos = self.web.js("""[...document.querySelectorAll('.projeto button, .barra-filtro :is(button, input, select)')].filter((no) => { const r = no.getBoundingClientRect(); return r.width && r.bottom > %d && r.right > %d; }).map((no) => no.id || no.innerText)""" % (y, x))
                self.assertEqual(cobertos, [])
                self.assertTrue(self.web.js("document.getElementById('edicao').getBoundingClientRect().width > 0"))

    def test_lugar_e_altura_iniciais_param_acima_do_trilho_de_colunas(self):
        fundo = "document.getElementById('pn-agentes').getBoundingClientRect().bottom"
        trilho = "document.querySelectorAll('.borda-aviso').forEach((n) => { n.hidden = %s; n.style.display = %s; })"
        self.web.tamanho(1366, 630)
        self.web.js("localStorage.removeItem('yabook.mesa')")
        self.recarregar()
        self.web.clicar(".pn-atalho")
        self.web.esperar("Math.abs(%s - 580) <= 1" % fundo, "a altura acima do trilho do Quadro")
        self.web.js(trilho % ("true", "'none'"))
        self.web.esperar("Math.abs(%s - 622) <= 1" % fundo, "a altura sem o trilho")
        self.web.js(trilho % ("false", "''"))
        self.web.esperar("Math.abs(%s - 580) <= 1" % fundo, "a altura com o trilho de volta")

    def test_em_janela_baixa_o_painel_cobre_o_trilho_e_nao_os_filtros(self):
        self.web.tamanho(911, 420)
        for com in (False, True):
            with self.subTest(trilho=com):
                self.web.js("localStorage.removeItem('yabook.mesa')")
                self.recarregar()
                if not com:  # por folha de estilo: o Quadro recoloca o trilho a cada desenho
                    self.web.js("document.head.insertAdjacentHTML('beforeend', '<style>.borda-aviso { display: none !important }</style>')")
                self.assertEqual(self.web.js("[...document.querySelectorAll('.borda-aviso')].some((n) => n.offsetHeight > 0)"), com)
                self.web.clicar(".pn-atalho")
                filtros = "document.querySelector('.barra-filtro').getBoundingClientRect().bottom"
                _, y, _, a = self.caixa()
                self.assertGreaterEqual(y, self.web.js(filtros))
                self.assertLessEqual(y + a, 420)
                self.assertGreater(a, 160)
                sem = a if not com else sem
                self.assertEqual(a, sem)  # espremido acima do trilho, ele perderia altura

    def test_dois_livres_nao_nascem_no_mesmo_lugar(self):
        self.web.tamanho(1366, 630)
        self.web.js("localStorage.removeItem('yabook.mesa')")
        self.recarregar()
        self.web.clicar(".pn-atalho", "Agentes")
        agentes = self.caixa()
        self.web.clicar("#pn-agentes [data-fechar]")
        self.web.clicar(".pn-atalho", "Decisões")
        self.assertNotEqual(self.caixa("decisoes")[:2], agentes[:2])
        self.web.clicar(".pn-atalho", "Agentes")
        x, y, l, a = self.caixa()
        outro = self.caixa("decisoes")
        self.assertTrue(outro[0] + outro[2] <= x or x + l <= outro[0], "um cobre o outro")

    def test_sem_trilho_em_tela_larga_a_altura_do_painel_nao_muda(self):
        fundo = "document.getElementById('pn-agentes').getBoundingClientRect().bottom"
        self.web.tamanho(1920, 1080)
        self.web.js("localStorage.removeItem('yabook.mesa')")
        self.recarregar()
        self.web.clicar(".pn-atalho")
        antes = self.web.js(fundo)
        self.web.js("document.querySelectorAll('.borda-aviso').forEach((n) => n.remove())")
        time.sleep(0.5)
        self.assertAlmostEqual(self.web.js(fundo), antes, delta=1)

    def test_painel_levado_para_cima_do_trilho_fica_onde_a_pessoa_deixou(self):
        self.web.tamanho(1366, 630)
        self.web.js("localStorage.removeItem('yabook.mesa')")
        self.recarregar()
        self.web.js(TRILHO)
        self.web.clicar(".pn-atalho")
        self.web.esperar("Math.abs(document.getElementById('pn-agentes').getBoundingClientRect().bottom - 580) <= 1", "acima do trilho")
        x, y, l, a = self.caixa()
        self.puxar((x + 160, y + 20), (x + 160, y + 60))
        depois = self.caixa()
        self.assertGreater(depois[1] + depois[3], 588)
        self.web.js("Paineis.mesa.aplicar(false)")
        self.assertEqual(self.caixa(), depois)

    def test_abrir_com_o_mouse_poe_o_foco_no_painel_e_esc_fecha(self):
        self.web.clicar("#pn-agentes [data-fechar]")
        self.web.clicar(".pn-atalho")
        self.assertTrue(self.web.js("document.getElementById('pn-agentes').contains(document.activeElement)"))
        x, y, *_ = self.caixa()
        self.web.clicar_em(x + 60, y + 20)  # o clique no que não é botão também deixa o foco no painel
        self.assertTrue(self.web.js("document.getElementById('pn-agentes').contains(document.activeElement)"))
        self.web.tecla("Escape")
        self.assertEqual(self.web.js("[document.getElementById('pn-agentes').hidden, document.activeElement.classList.contains('pn-atalho')]"), [True, True])

    def test_atalhos_mostram_as_teclas_dos_paineis(self):
        self.web.js("showShortcuts()")
        self.web.ver("Fechar os painéis abertos ou trazê-los de volta", "#painel .atalhos")
        self.web.ver("F6", "#painel .atalhos")

    def test_barra_invertida_nao_age_com_algo_aberto_por_cima(self):
        visivel = "!document.getElementById('pn-agentes').hidden"
        self.web.js("showShortcuts()")
        self.web.tecla("\\")
        self.assertTrue(self.web.js(visivel))
        self.web.js("closePanel()")
        self.web.esperar("document.getElementById('painel').hidden", "o painel lateral sair")
        self.web.js("document.body.append(Object.assign(document.createElement('dialog'), { id: 'teste-dialogo' })); document.getElementById('teste-dialogo').showModal()")
        self.web.tecla("\\")
        self.assertTrue(self.web.js(visivel))
        self.web.js("document.getElementById('teste-dialogo').remove()")
        self.web.tecla("\\")
        self.assertFalse(self.web.js(visivel))

    def test_menus_e_avisos_do_quadro_ficam_acima_do_painel(self):
        self.web.tamanho(1366, 630)
        self.web.js("(() => { const mesa = JSON.parse(localStorage['yabook.mesa']); Object.assign(mesa.p.agentes, { x: 250, y: 130, l: 1100, a: 490 }); localStorage['yabook.mesa'] = JSON.stringify(mesa); })()")
        self.recarregar()
        # De cada controle à vista em `sel`, quem está de fato por cima no meio dele: o painel não pode ser.
        tapados = """((sel) => { const nos = [...document.querySelectorAll(sel + ' :is(button, select, input, summary)')].filter((no) => no.checkVisibility() && no.getBoundingClientRect().width);
          const meio = (no) => { const r = no.getBoundingClientRect(); return document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); };
          return [nos.length > 0, nos.filter((no) => meio(no)?.closest('.pn')).length]; })('%s')"""
        self.web.clicar("#alternar-filtros")
        self.assertEqual(self.web.js(tapados % "#opcoes"), [True, 0])
        self.web.js("document.querySelector('.quadro-ocultas').open = true")
        self.assertEqual(self.web.js(tapados % ".quadro-ocultas-opcoes"), [True, 0])
        self.web.js("document.querySelector('.quadro-ocultas').open = false")
        self.web.tecla("Escape")
        # Sobre as colunas quem manda é o painel, inclusive sobre os atalhos de coluna.
        self.assertTrue(self.web.js("Boolean(document.elementFromPoint(400, 400).closest('#pn-agentes'))"))
        camada = "Number(getComputedStyle(document.querySelector('%s')).zIndex)"
        self.assertTrue(self.web.js("(() => { const r = document.querySelector('.borda-aviso').getBoundingClientRect();"
                                    " return Boolean(document.elementFromPoint(400, r.top + 4).closest('#pn-agentes')); })()"), "o painel cobre o trilho")
        self.assertTrue(self.web.js("%s > %s" % (camada % "#painel", camada % ".pn-andar")))

    def test_f6_nao_age_ao_digitar_nem_com_algo_por_cima(self):
        foco = "document.activeElement.id"
        self.web.js("document.getElementById('filtro').focus()")
        self.web.tecla("F6")
        self.assertEqual(self.web.js(foco), "filtro")
        self.web.js("showShortcuts()")
        self.web.esperar("document.getElementById('painel').contains(document.activeElement)", "o foco no painel lateral")
        self.web.tecla("F6")
        self.assertTrue(self.web.js("document.getElementById('painel').contains(document.activeElement)"))
        self.web.js("closePanel()")
        self.web.esperar("document.getElementById('painel').hidden", "o painel lateral sair")
        self.web.js("document.activeElement.blur()")
        self.web.tecla("F6")
        self.assertTrue(self.web.js("document.getElementById('pn-agentes').contains(document.activeElement)"))

    def test_menu_do_card_aberto_segura_a_barra_invertida(self):
        self.web.tamanho(1366, 630)
        self.recarregar()
        visivel = "!document.getElementById('pn-agentes').hidden"
        # O código fica no canto do card: o painel sai de cima dele antes do clique.
        self.web.js("(() => { const mesa = JSON.parse(localStorage['yabook.mesa']); Object.assign(mesa.p.agentes, { x: 260, y: 130, l: 400, a: 400 });"
                    " localStorage['yabook.mesa'] = JSON.stringify(mesa); })()")
        self.recarregar()
        self.web.clicar(".card button.card-codigo", botao="right")
        self.web.esperar("document.querySelector('#menu-codigo-tarefa:popover-open')", "o menu do card")
        self.web.tecla("\\")
        self.assertTrue(self.web.js(visivel))
        self.web.tecla("Escape")
        self.web.esperar("!document.querySelector(':popover-open')", "o menu fechar")
        self.assertTrue(self.web.js(visivel))
        self.web.js("document.activeElement.blur()")
        self.web.tecla("\\")
        self.assertFalse(self.web.js(visivel))

    def test_reabrir_depois_de_falhas_recomeca_a_espera(self):
        self.web.js("""(() => {
          window.pedidos = 0;
          retries["/api/tela-agentes"] = { wait: 1000 };
          window.screenRead = async () => { window.pedidos++; };  // continua faltando: a espera dobra a cada volta
          document.dispatchEvent(new Event("visibilitychange"));
        })()""")
        self.web.esperar("window.pedidos === 2", "a segunda volta, com a próxima em 8 s", 9)
        self.web.clicar("#pn-agentes [data-fechar]")
        self.web.clicar(".pn-atalho")
        self.web.esperar("window.pedidos === 3", "o pedido 2 s depois de reabrir", 4)

    def test_em_tela_estreita_o_botao_vira_icone_e_nao_empurra_o_sino(self):
        self.web.tamanho(375, 700)
        self.web.js("document.getElementById('sino').hidden = false")
        alto = "document.getElementById('sino').getBoundingClientRect().top"
        com = self.web.js(alto)
        botao, nome = self.web.js("['.pn-atalho', '.pn-atalho > span'].map((sel) => document.querySelector(sel).getBoundingClientRect().width)")
        self.assertLessEqual(botao, 40)
        self.assertLessEqual(nome, 1)  # some da vista, não do leitor de tela
        arvore = self.web.chamar("Accessibility.getFullAXTree")["nodes"]
        self.assertIn(("button", "Agentes"), [(no.get("role", {}).get("value"), no.get("name", {}).get("value")) for no in arvore])
        self.web.js("document.querySelector('.pn-atalho').style.display = 'none'")
        self.assertEqual(self.web.js(alto), com)
        self.web.js("document.querySelector('.pn-atalho').style.display = ''")
        self.web.tamanho(1366, 630)
        self.assertGreater(self.web.js("document.querySelector('.pn-atalho').getBoundingClientRect().width"), 80)

    def test_puxar_a_borda_alem_do_maximo_nao_empurra_o_painel(self):
        self.web.tamanho(1920)
        self.web.js("(() => { const mesa = JSON.parse(localStorage['yabook.mesa']); Object.assign(mesa.p.agentes, { l: 1100, x: 700, y: 80 }); localStorage['yabook.mesa'] = JSON.stringify(mesa); })()")
        self.recarregar()
        self.puxar((700, 400), (400, 400))
        x, _, l, _ = self.caixa()
        self.assertEqual((x, l), (600, 1200))
        self.web.js("(() => { const mesa = JSON.parse(localStorage['yabook.mesa']); Object.assign(mesa.p.agentes, { l: 1100, x: 300 }); localStorage['yabook.mesa'] = JSON.stringify(mesa); })()")
        self.recarregar()
        self.puxar((1400, 400), (1700, 400))
        self.assertEqual((self.caixa()[0], self.guardado()["l"]), (300, 1200))

    def test_abre_livre_e_fixo_o_quadro_cede_o_lugar(self):
        self.assertEqual(self.caixa()[2:], [400, 640])
        self.assertEqual(self.caixa()[0], 1440 - 400 - 8)
        area = "(() => { const r = document.querySelector('.area-trabalho').getBoundingClientRect(); return [r.left, r.right].map(Math.round); })()"
        esquerda, direita = self.web.js(area)
        self.web.clicar("[data-modo=dir]")
        self.assertEqual((self.caixa(), self.web.js(area)), ([1040, 0, 400, 900], [esquerda, direita - 400]))
        self.web.clicar("[data-modo=esq]")
        self.assertEqual((self.caixa(), self.web.js(area)), ([esquerda, 0, 400, 900], [esquerda + 400, direita]))
        self.web.clicar("#pn-agentes [data-fechar]")
        self.assertEqual(self.web.js(area), [esquerda, direita])

    def test_lembra_modo_lugar_e_tamanho_ao_fechar_e_recarregar(self):
        self.puxar(self.cabecalho(), (700, 300))
        x, y, l, a = self.caixa()
        self.puxar((x + l, y + a - 40), (x + l + 90, y + a - 40))
        esperado = [x, y, l + 90, a]
        self.assertEqual(self.caixa(), esperado)
        self.web.tecla("Escape") if self.web.js("document.getElementById('pn-agentes').contains(document.activeElement)") else self.web.clicar("[data-fechar]")
        self.web.clicar(".pn-atalho")
        self.assertEqual(self.caixa(), esperado)
        self.recarregar()
        self.assertEqual(self.caixa(), esperado)

    def test_janela_menor_muda_so_o_que_se_ve(self):
        self.puxar(self.cabecalho(), (900, 200))
        livre, caixa = self.guardado(), self.caixa()
        self.web.tamanho(700, 500)
        self.web.esperar("document.getElementById('pn-agentes').getBoundingClientRect().right <= 700", "o painel caber")
        self.assertEqual(self.guardado(), livre)
        self.web.tamanho(1440)
        self.web.esperar("document.getElementById('pn-agentes').getBoundingClientRect().left === %d" % caixa[0], "o painel voltar")
        self.web.clicar("[data-modo=dir]")
        fixo = self.guardado()
        self.web.tamanho(900)  # sem largura para fixar: por cima, no mesmo lado, e continua guardado como fixo
        self.web.esperar("document.getElementById('pn-agentes').dataset.onde === 'cima'", "o painel passar por cima")
        self.assertEqual((self.caixa(), self.guardado()), ([500, 0, 400, 900], fixo))
        self.assertTrue(self.web.js("document.querySelector('[data-modo=esq]').disabled"))
        self.puxar((500, 450), (460, 450))
        self.assertEqual((self.caixa()[2], self.guardado()["modo"], self.guardado()["lf"]), (440, "dir", 440))

    def test_janela_estreita_mostra_um_por_vez(self):
        self.segundo()
        self.web.js("Paineis.mesa.abrir('outro')")
        visiveis = "Paineis.mesa.lista().filter((item) => item.visivel).map((item) => item.id)"
        self.assertEqual(self.web.js(visiveis), ["agentes", "outro"])
        self.web.tamanho(800)
        self.web.esperar("%s.join() === 'outro'" % visiveis, "sobrar um")
        self.web.clicar(".pn-atalho")
        self.assertEqual(self.web.js(visiveis), ["agentes"])
        self.web.tamanho(1440)
        self.web.esperar("%s.length === 2" % visiveis, "os dois voltarem")

    def test_dois_fixos_dividem_ou_empilham_sem_apertar_o_quadro(self):
        self.segundo()
        self.web.js("Paineis.mesa.abrir('outro', { modo: 'dir' }); Paineis.mesa.definirModo('agentes', 'dir')")
        self.assertEqual([self.caixa("outro"), self.caixa()], [[1040, 0, 400, 450], [1040, 450, 400, 450]])
        self.web.tamanho(1920)
        self.web.esperar("document.getElementById('pn-outro').getBoundingClientRect().height === 900", "duas colunas")
        self.assertEqual([self.caixa("outro")[0], self.caixa()[0]], [1520, 1120])

    def test_arrastar_ate_a_faixa_fixa_e_esc_desiste(self):
        antes = self.caixa()
        self.puxar(self.cabecalho(), (1430, 400), soltar=False)
        self.assertFalse(self.web.js("document.querySelector('.pn-previa').hidden"))
        self.web.tecla("Escape")
        self.web._mouse("mouseReleased", 1430, 400, button="left", clickCount=1)
        self.assertEqual((self.caixa(), self.guardado()["modo"]), (antes, "livre"))
        self.puxar(self.cabecalho(), (1430, 400))
        self.assertEqual(self.guardado()["modo"], "dir")

    def test_teclado_move_redimensiona_e_fecha_uma_coisa_por_vez(self):
        x, y, l, a = self.caixa()
        self.web.js("document.querySelector('.pn-alca').focus()")
        self.web.tecla("ArrowLeft")
        self.assertEqual(self.caixa(), [x - 16, y, l, a])
        self.web.js("document.querySelector('#pn-agentes [data-b=o]').focus()")
        self.web.tecla("ArrowLeft")
        self.assertEqual(self.caixa(), [x - 32, y, l + 16, a])
        self.web.js("document.querySelector('.pn-alca').focus()")
        self.web.tecla("Enter")
        self.assertFalse(self.web.js("document.querySelector('.pn-menu').hidden"))
        self.web.tecla("Escape")
        self.assertEqual(self.web.js("[document.querySelector('.pn-menu').hidden, document.getElementById('pn-agentes').hidden]"), [True, False])
        self.web.tecla("Escape")
        self.assertTrue(self.web.js("document.getElementById('pn-agentes').hidden && document.activeElement.classList.contains('pn-atalho')"))
        self.web.tecla("\\")
        self.assertTrue(self.web.js("document.getElementById('pn-agentes').hidden"))  # fechado um a um: não há conjunto a trazer
        self.web.js("Paineis.mesa.abrir('agentes')")
        self.web.tecla("\\")
        self.assertTrue(self.web.js("document.getElementById('pn-agentes').hidden"))
        self.web.tecla("\\")
        self.assertFalse(self.web.js("document.getElementById('pn-agentes').hidden"))

    def test_voltar_ao_padrao(self):
        self.puxar(self.cabecalho(), (600, 300))
        self.web.js("ui = null; setPref('agentes.ordem', 'orq,con,par,pre,trab')")
        self.web.clicar("[data-mais]")
        self.web.clicar(".pn-menu button", "Voltar tudo ao padrão")
        self.assertTrue(self.web.js("document.getElementById('pn-agentes').hidden"))
        self.web.clicar(".pn-atalho")
        self.assertEqual(self.caixa()[:1] + self.caixa()[2:], [1032, 400, 640])
        self.assertEqual(self.web.js("localStorage['yabook.agentes.ordem']"), "pre,trab,outros,con,orq")

    def test_preferencia_estragada_abre_no_padrao(self):
        for valor in ("não é json", "[]", "null", '{"p":{"agentes":{"aberto":true,"modo":"fora","x":"a","l":null}},"ordem":[3],"divisao":7}'):
            self.web.js("localStorage['yabook.mesa'] = %s" % json.dumps(valor))
            self.recarregar()
            self.web.js("Paineis.mesa.abrir('agentes')")
            self.assertEqual(self.caixa()[2:], [400, 640], valor)

    # Conteúdo
    def test_nada_do_que_ficou_de_fora_aparece_e_todo_botao_tem_nome(self):
        nomes = self.web.js("[...document.querySelectorAll('#pn-agentes .pn-cab button')].map((botao) => botao.getAttribute('aria-label'))")
        self.assertEqual(nomes, ["Mover Agentes: setas movem, Enter abre as opções", "Buscar em agentes", "Fixar à esquerda", "Livre: fica onde você soltar", "Fixar à direita", "Opções de Agentes", "Fechar Agentes"])
        self.assertEqual(self.web.js("[...document.querySelectorAll('#pn-agentes .ap button')].filter((botao) => !botao.dataset.a && !botao.dataset.puxa).length"), 0)

    def test_secoes_com_o_orquestrador_na_linha_dele(self):
        secao = lambda nome: self.web.texto("#pn-agentes .ap-bloco[data-sec=%s]" % nome)
        self.assertRegex(secao("trab"), r"Trabalhando 3 Orquestrador da casa .*Obra.*Pintura")
        self.assertIn("Jardim 25 min Posso plantar a rosa?", self.web.js("document.querySelector('.ap-pre-corpo').innerText.replace(/\\s+/g, ' ')"))
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-rola [data-sec]')].map((item) => item.dataset.sec)"), ["pre", "trab", "outros", "con", "orq"])
        self.assertRegex(self.web.texto(".ap-linha-parados h3"), r"Parados\s*2")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-parado')].map((item) => item.getAttribute('aria-label'))"), ["Telhado, chat interrompido", "Garagem, parado"])
        self.assertEqual(self.web.js("document.querySelectorAll('.ap-orq, .ap-outro').length"), 0)  # recolhidos
        self.web.clicar("[data-a=orqs]")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-orq')].map((item) => item.innerText.trim())"), ["Trabalho"])

    def test_cada_tarefa_conta_uma_vez_e_toda_fila_sem_dono_aparece(self):
        self.web.ver("1 fazendo 1 pronta para dev 14 backlog", ".ap-etapas")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-membro')].filter((item) => item.innerText.includes('Fila sem dono')).map((item) => item.innerText.split('\\n')[0].trim())"), ["Depois", "Ideias"])

    def test_atualizar_e_fechar_nao_perdem_texto_equipe_nem_rolagem(self):
        self.web.clicar(".ap-membro button", "Ideias")
        self.web.js("document.querySelector('.ap-rola').scrollTop = 260")
        rolagem = self.web.js("document.querySelector('.ap-rola').scrollTop")
        self.assertGreater(rolagem, 100)
        self.web.js("app.equipe.dados.coordenadores[1].agente.turno = false; app.equipe.dados.coordenadores.reverse(); document.dispatchEvent(new Event('visibilitychange'))")
        self.web.js(AGENTES)  # a leitura nova chega com outros objetos
        self.web.js("document.dispatchEvent(new Event('visibilitychange'))")
        self.web.clicar("[data-fechar]")
        self.web.clicar(".pn-atalho")
        self.assertEqual(self.web.js("[document.querySelector('.ap-rola').scrollTop, document.querySelectorAll('.ap-membro.aberto').length]"), [rolagem, 1])
        self.web.clicar("[aria-label='Buscar em agentes']")
        self.web.chamar("Input.insertText", text="pint")
        self.web.esperar("document.querySelectorAll('.ap-co').length === 1", "a busca filtrar")
        self.assertEqual(self.web.js("app.busca || ''"), "")
        self.web.tecla("Escape")  # com texto, Esc fecha o painel e guarda o que foi digitado
        self.assertTrue(self.web.js("document.getElementById('pn-agentes').hidden"))
        self.web.clicar(".pn-atalho")
        self.assertEqual(self.web.js("[document.querySelector('.ap-busca input').value, document.querySelector('.ap-busca').hidden, document.querySelectorAll('.ap-co').length]"), ["pint", False, 1])

    def test_fila_sem_dono_aberta_continua_a_mesma_quando_a_ordem_muda(self):
        self.web.clicar(".ap-membro button", "Ideias")
        self.web.js("app.equipe.dados.coordenadores[0].filas_livres.reverse(); document.dispatchEvent(new Event('visibilitychange'))")
        self.web.esperar("[...document.querySelectorAll('.ap-membro')].filter((item) => /Ideias|Depois/.test(item.innerText))[0].innerText.includes('Ideias')", "a ordem mudar")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-membro.aberto')].map((item) => item.innerText.split('\\n')[0].trim())"), ["Ideias"])

    def test_leitura_velha_e_refeita_em_dois_segundos(self):
        """O servidor manda o guardado com `atualizando`: só o que falta é pedido de novo, sem esperar os 45 segundos."""
        self.web.js("""(() => {
          const nova = [{ chave: "q9", frente: "+Garagem", agente: "$60@casa", texto: "Posso fechar?", pergunta: "Posso fechar?", em: new Date().toISOString(), mais: 0 }];
          window.pedidos = [];
          window.chatRequest = async (caminho) => { window.pedidos.push(caminho); return window.pedidos.length === 1 ? { esperas: [], atualizando: true } : { esperas: nova }; };
          const nunca = new Promise(() => {});  // as conversas demoram: não podem segurar o resto
          window.loadTeam = () => Object.assign(app.equipe, { primeira: screenRead("/api/tela-agentes/esperas", (lido) => { app.equipe.esperas = lido.esperas; }), tudo: nunca });
          document.dispatchEvent(new Event("visibilitychange"));
        })()""")
        self.web.esperar("document.querySelector('#pn-agentes').innerText.includes('Posso fechar?')", "a pergunta nova", 4)
        self.assertEqual(self.web.js("window.pedidos"), ["/api/tela-agentes/esperas"] * 2)

    def test_fechado_nao_pede_nada(self):
        """Fechar com a leitura no meio, ou com a próxima já marcada, para os pedidos; voltar para a aba também não pede."""
        self.web.js("""(() => {
          window.leituras = 0;
          retries["/api/tela-agentes"] = { wait: 1000 };
          window.screenRead = async () => { window.leituras++; };
          window.loadTeam = () => { window.leituras++; return Object.assign(app.equipe, { primeira: new Promise((fim) => { window.chegou = fim; }) }); };
          document.dispatchEvent(new Event("visibilitychange"));
        })()""")
        self.web.clicar("#pn-agentes [data-fechar]")
        self.web.js("window.chegou(); document.dispatchEvent(new Event('visibilitychange'))")
        parado = "new Promise((fim) => setTimeout(() => fim(window.leituras), 2600))"
        self.assertEqual(self.web.js(parado), 1)
        self.web.clicar(".pn-atalho")
        self.web.js("window.chegou()")
        self.web.clicar("#pn-agentes [data-fechar]")  # a próxima estava marcada para daqui a 2 s
        self.assertEqual(self.web.js(parado), 2)

    def test_o_foco_fica_onde_estava_quando_os_dados_mudam(self):
        self.web.js("document.querySelector('[data-foco=af98]').focus(); app.equipe.dados.coordenadores[1].agente.turno = null; app.equipe.dados.coordenadores[1].desenvolvedores = []; document.dispatchEvent(new Event('visibilitychange'))")
        self.web.esperar("document.querySelector('.ap-parado[aria-label^=Pintura]')", "Pintura ir para Parados")
        self.assertEqual(self.web.js("document.activeElement.dataset.foco"), "af98")

    def test_pergunta_que_nao_esta_em_decisoes_abre_o_chat(self):
        linha = "document.querySelector('#pn-agentes .ap-espera > *')"
        self.assertEqual(self.web.js("[%s.tagName, %s.getAttribute('href')]" % (linha, linha)), ["A", "claude://exemplo/56"])
        self.assertEqual(self.web.js("document.querySelectorAll('.ap-resposta').length"), 0)
        self.web.js("app.equipe.esperas[0].link = ''; document.dispatchEvent(new Event('visibilitychange'))")
        self.assertEqual(self.web.js("[%s.tagName, %s.dataset.a]" % (linha, linha)), ["BUTTON", "detalhe"])

    def largura(self, largura, tela=(1440, 900), modo="livre"):
        self.web.tamanho(*tela)
        self.web.js("(() => { const mesa = JSON.parse(localStorage['yabook.mesa']); Object.assign(mesa.p.agentes, { l: %d, lf: %d, x: 260, y: 40, a: %d, modo: '%s' }); localStorage['yabook.mesa'] = JSON.stringify(mesa); })()" % (largura, largura, tela[1] - 80, modo))
        self.recarregar()

    LUGARES = """Object.fromEntries([...document.querySelectorAll('.ap-rola :is([data-frente], .ap-co)')].map((no) => {
      const chave = no.dataset.frente || no.querySelector('[data-k]').dataset.k, r = no.getBoundingClientRect();
      return [chave, [no.classList.contains('ap-co'), Math.round(r.left), Math.round(r.width)]];
    }))"""

    def test_a_seta_so_recolhe_ou_abre_e_o_vizinho_fica_onde_esta(self):
        for largura in (400, 700, 1100):
            self.largura(largura)
            self.web.clicar(".ap-co button", "Pintura")
            antes = self.web.js(self.LUGARES)
            abertos = [chave for chave, lugar in antes.items() if not lugar[0]]
            self.assertEqual(len(abertos), 2, largura)  # quantos a pessoa quiser, um embaixo do outro
            self.assertEqual(len({tuple(lugar[1:]) for lugar in antes.values()}), 1)  # todos na largura toda
            for chave in abertos:
                self.web.js("document.querySelector('.ap-recolher[data-k=%s]').click()" % chave)
                agora = self.web.js(self.LUGARES)
                self.assertEqual(agora[chave], [True] + antes[chave][1:], largura)
                self.assertEqual({k: v for k, v in agora.items() if k != chave}, {k: v for k, v in antes.items() if k != chave})
                self.web.js("document.querySelector('.ap-co button[data-k=%s]').click()" % chave)
                self.assertEqual(self.web.js(self.LUGARES), antes)

    def test_sem_escolha_abre_so_o_primeiro_que_trabalha(self):
        abertos = "[...document.querySelectorAll('.ap-aberto .ap-titulo .ap-nome')].map((no) => no.textContent)"
        self.assertEqual(self.web.js(abertos), ["Obra"])

    def test_precisam_de_voce_vira_linha_presa_ao_sair_da_vista(self):
        self.largura(700, (1366, 630))
        linha = "getComputedStyle(document.querySelector('.ap-presa button')).display"
        self.assertEqual(self.web.js(linha), "none")
        self.web.js("document.querySelector('.ap-rola').scrollTop = 4000")
        self.web.esperar("%s === 'flex'" % linha, "a linha presa")
        self.assertIn("Jardim", self.web.texto(".ap-presa"))
        self.web.clicar(".ap-presa button")
        self.web.esperar("%s === 'none'" % linha, "voltar ao alto")
        self.web.js("app.equipe.esperas = []; document.dispatchEvent(new Event('visibilitychange'))")
        self.assertEqual(self.web.js("document.querySelectorAll('.ap-presa, [data-sec=pre]').length"), 0)

    def test_parados_ficam_embaixo_com_o_excedente_em_mais(self):
        self.web.js("""(() => { const c = app.equipe.dados.coordenadores, um = c.at(-1);
          for (let n = 0; n < 30; n++) c.push({ ...um, numero: 200 + n, frente: '+Parada' + n, agente: { ...um.agente, numero: 200 + n, referencia: '$' + (200 + n) + '@casa' } });
          document.dispatchEvent(new Event('visibilitychange')); })()""")
        linha = "(() => { const no = document.querySelector('.ap-linha-parados'), r = no.getBoundingClientRect(), p = document.querySelector('.ap').getBoundingClientRect(); return [no.querySelectorAll('.ap-parado:not([hidden])').length, no.querySelector('.ap-mais').textContent, Math.round(r.height), r.right <= p.right && no.scrollWidth <= no.clientWidth]; })()"
        vistos, mais, altura, cabe = self.web.js(linha)
        self.assertEqual((vistos + int(mais[1:]), altura < 60, cabe), (32, True, True))
        self.web.js("document.querySelector('.ap-parado').focus()")
        self.web.tecla("Tab")
        self.assertTrue(self.web.js("!document.querySelector('.ap-dica').hidden"))
        self.web.clicar(".ap-mais")
        self.assertEqual(self.web.js(linha)[:2], [32, "menos"])

    def test_preferencia_do_arranjo_antigo_nao_esconde_ninguem(self):
        for guardada, esperada in (("trab,pre,par,con,orq", ["pre", "trab", "outros", "con", "orq"]), ("orq,con,par,pre,trab", ["orq", "con", "pre", "trab", "outros"])):
            self.web.js("localStorage['yabook.agentes.ordem'] = '%s'" % guardada)
            self.recarregar()
            self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-rola [data-sec]')].map((item) => item.dataset.sec)"), esperada)
            self.assertEqual(self.web.js("document.querySelectorAll('.ap-parado:not([hidden])').length"), 2)

    def so_a_obra(self):
        """Só a Obra trabalhando: é o único aberto, na linha inteira."""
        self.web.js("app.equipe.dados.coordenadores.forEach((item) => { if (item.frente !== '+Obra') [item.agente, ...item.desenvolvedores].forEach((pessoa) => { pessoa.turno = false; }); }); document.dispatchEvent(new Event('visibilitychange'))")

    COLUNAS = """(() => [...document.querySelectorAll('.ap-membro.aberto')].map((no) => {
      const r = no.getBoundingClientRect(), rolo = no.querySelector('.ap-rolo'), chat = no.querySelector('.ap-dentro > .botao')?.getBoundingClientRect();
      return { altura: Math.round(r.height), rola: rolo.scrollHeight > rolo.clientHeight + 1, por: getComputedStyle(rolo).overflowY, chat: !chat || chat.bottom <= r.bottom && chat.top > r.top };
    }))()"""

    def filas(self, *tamanhos):
        obra = "app.equipe.dados.coordenadores.find((item) => item.frente === '+Obra')"
        for i, tamanho in enumerate(tamanhos):
            self.web.js("%s.desenvolvedores[%d] = { ...%s.desenvolvedores[0], numero: %d, referencia: '$%d@casa', turno: false, fila: Array.from({ length: %d }, (_, n) => ({ id: 'x%d-' + n, numero: 100 + n, titulo: 'Passo ' + n, etapa: 'Backlog' })) }; 0"
                        % (obra, i, obra, 30 + i, 30 + i, tamanho, i))
        self.web.js("document.dispatchEvent(new Event('visibilitychange'))")
        for i in range(len(tamanhos)):
            self.web.js("""document.querySelector(".ap-membro button[data-k$='p$%d@casa']")?.click()""" % (30 + i))  # lado a lado a fila já vem

    def test_colunas_da_equipe_tem_a_mesma_altura_e_cada_uma_rola(self):
        for largura, tela, modo, tema, tamanhos in ((700, (1366, 630), "livre", "dark", (1, 30)), (1100, (1920, 1080), "livre", "light", (1, 5, 30)), (700, (1920, 1080), "dir", "dark", (5, 30))):
            with self.subTest(largura=largura, tela=tela, modo=modo):
                self.web.js("localStorage.removeItem('yabook.agentes.ordem')")
                self.largura(largura, tela, modo)
                self.web.js("app.equipe.esperas = []")
                self.web.js("document.documentElement.style.colorScheme = '%s'" % tema)
                self.so_a_obra()
                chave = self.web.js("[...document.querySelectorAll('.ap-aberto')].find((no) => no.innerText.includes('Obra')).dataset.frente")
                self.filas(*tamanhos)
                colunas = self.web.js(self.COLUNAS)
                espaco = self.web.js("(() => { const no = document.querySelector('[data-frente=%s]'), rola = document.querySelector('.ap-rola'), base = rola.querySelector('.ap-aberto, .ap-co').getBoundingClientRect().top - rola.getBoundingClientRect().top + rola.scrollTop; return Math.floor(rola.clientHeight - base - (no.querySelector('.ap-equipe').getBoundingClientRect().top - no.getBoundingClientRect().top) - 10); })()" % chave)
                self.assertEqual({c["altura"] for c in colunas}, {max(320, espaco)})
                self.assertEqual({c["por"] for c in colunas}, {"auto"})
                self.assertEqual([c["rola"] for c in colunas[:len(tamanhos)] if c["rola"]], [True] * sum(n == 30 for n in tamanhos))
                self.assertTrue(all(c["chat"] for c in colunas))
                if espaco >= 320:  # com o coordenador no alto, a coluna inteira e o botão dela estão à vista
                    self.assertTrue(self.web.js("(() => { const rola = document.querySelector('.ap-rola'), no = document.querySelector('[data-frente=%s]'); rola.scrollTop += no.getBoundingClientRect().top - rola.getBoundingClientRect().top; return [...no.querySelectorAll('.ap-membro.aberto')].slice(0, 2).every((m) => m.getBoundingClientRect().bottom <= rola.getBoundingClientRect().bottom); })()" % chave))
                ultima = "document.querySelectorAll('.ap-membro.aberto .ap-rolo')[%d]" % tamanhos.index(30)
                self.web.js(ultima + ".scrollTop = 200")
                self.web.js("app.equipe.dados.coordenadores.find((item) => item.frente === '+Obra').desenvolvedores[0].fila[0].titulo = 'Outro nome'; document.dispatchEvent(new Event('visibilitychange'))")
                self.assertEqual(self.web.js(ultima + ".scrollTop"), 200)
                self.web.js("[...%s.querySelectorAll('.ap-tarefa')].at(-1).focus()" % ultima)
                self.assertTrue(self.web.js("(() => { const r = document.activeElement.getBoundingClientRect(), c = document.activeElement.closest('.ap-rolo').getBoundingClientRect(); return r.top >= c.top - 1 && r.bottom <= c.bottom + 1; })()"))

    def test_em_uma_coluna_quem_rola_e_o_painel(self):
        self.largura(400)
        self.filas(30, 5)
        self.assertEqual([(c["rola"], c["por"]) for c in self.web.js(self.COLUNAS)], [(False, "visible")] * 2)

    def test_ver_todas_as_conversas(self):
        self.web.clicar("[data-a=conversas]")
        self.assertEqual(self.web.js("document.querySelectorAll('.ap-conversa').length"), 3)
        self.web.clicar("[data-a=todas]", "Ver todas (5)")
        self.assertEqual(self.web.js("[document.querySelectorAll('.ap-conversa').length, app.equipeConversas ?? null]"), [5, None])

    def test_uso_avisa_perto_do_limite_e_some_sem_conta(self):
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-dono b')].map((nome) => nome.innerText)"), ["Pessoal", "Empresa"])
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-janela')].map((item) => item.className.trim())"), ["ap-janela critico", "ap-janela", "ap-janela", "ap-janela alerta"])
        self.web.ver("sem leitura", ".ap-uso")
        self.web.js("app.equipe.uso = { contas: [] }; document.dispatchEvent(new Event('visibilitychange'))")
        self.web.esperar("getComputedStyle(document.querySelector('.ap-uso')).display === 'none'", "o rodapé sumir")

    def test_rodape_fechado_cabe_em_uma_linha_por_conta(self):
        alturas = "[...document.querySelectorAll('.ap-dono')].map((item) => item.getClientRects().length && item.offsetHeight)"
        self.web.js("app.equipe.uso.contas[0].leitura = null; app.equipe.uso.contas[0].curta = { usado: 10, renova: new Date(Date.now() + 3600000).toISOString(), lido: new Date().toISOString() }; document.dispatchEvent(new Event('visibilitychange'))")
        self.web.esperar("[...document.querySelectorAll('.ap-janela')].some((item) => item.dataset.dica.includes('sem leitura nova'))", "a dica da leitura velha")
        self.assertNotIn("sem leitura nova", self.web.texto(".ap-uso"))
        self.assertLess(max(self.web.js(alturas)), 20)
        self.web.clicar(".ap-contas")
        self.web.ver("sem leitura nova", ".ap-uso")

    def test_a_contagem_fica_na_linha_do_titulo(self):
        self.assertEqual(self.web.js("""[...document.querySelectorAll('#pn-agentes .ap-sec small')].map((item) => {
          const base = (no) => { const faixa = document.createRange(); faixa.selectNodeContents(no); return faixa.getBoundingClientRect().bottom; };
          return Math.abs(base(item) - base(item.previousSibling)) < 0.3;
        })"""), [True] * 6)

    def test_trocar_com_mouse_e_teclado(self):
        x, y = self.web._ponto(".ap-trocar", None)
        self.web._mouse("mouseMoved", x, y)
        self.web.esperar("!document.querySelector('.pn-troca').hidden", "a grade abrir com o mouse")
        nomes = self.web.js("[...document.querySelectorAll('.pn-troca button')].map((item) => item.innerText.split('\\n')[0].trim())")
        self.assertEqual(nomes[0], "Jardim")
        self.assertEqual(self.web.js("document.querySelectorAll('.pn-troca .ap-pausa').length"), 1)
        self.web._mouse("mouseMoved", x, 20)
        self.web.esperar("document.querySelector('.pn-troca').hidden", "a grade fechar sozinha")
        self.web.js("document.querySelector('.ap-trocar').focus()")
        self.web.tecla("Enter")
        self.web.tecla("Escape")
        self.assertEqual(self.web.js("[document.querySelector('.pn-troca').hidden, document.activeElement.className]"), [True, "ap-trocar"])
        self.web.tecla("Enter")
        self.web.tecla("Home")
        self.web.tecla("Enter")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-aberto')].map((item) => item.dataset.frente)"), ["f56"])

    def test_secao_arrastada_pelo_titulo(self):
        ordem = "[...new Set([...document.querySelectorAll('.ap-rola [data-cab]')].map((item) => item.dataset.cab))].join()"
        ponto = lambda nome: self.web._ponto("[data-cab=%s] .ap-sec" % nome, None)
        self.assertEqual(self.web.js(ordem), "pre,trab,outros,con,orq")
        (x, y), (_, topo) = ponto("con"), ponto("pre")
        self.puxar((x, y), (x, topo - 6), soltar=False)
        self.web.tecla("Escape")
        self.web._mouse("mouseReleased", x, topo, button="left", clickCount=1)
        self.assertEqual(self.web.js(ordem), "pre,trab,outros,con,orq")
        self.puxar(ponto("con"), (x, topo - 6))
        self.assertEqual(self.web.js(ordem), "con,pre,trab,outros,orq")
        self.assertEqual(self.web.js("[localStorage['yabook.agentes.ordem'], document.querySelectorAll('.ap-ficha, .caindo').length]"), ["con,pre,trab,outros,orq", 0])
        self.web.js("document.querySelector('[data-puxa=con]').focus()")
        self.web.tecla("ArrowDown")
        self.assertEqual(self.web.js("[%s, document.activeElement.dataset.puxa]" % ordem), ["pre,con,trab,outros,orq", "con"])

    def test_colunas_seguem_a_largura_do_painel(self):
        for largura, colunas in ((400, 1), (590, 1), (640, 2), (880, 2), (930, 3), (1100, 3)):
            self.largura(largura, (1440, 900))
            self.assertEqual(self.web.js("getComputedStyle(document.querySelector('.ap-equipe')).gridTemplateColumns.split(' ').length"), colunas, largura)
            self.assertEqual(self.web.js("(() => { const lista = document.querySelector('.ap-rola'); return lista.scrollWidth - lista.clientWidth; })()"), 0)
            self.assertEqual(self.web.js("document.querySelectorAll('.ap-membro > button').length > 0"), colunas == 1, largura)

    def test_pesos_de_letra_valem_sobre_a_regra_geral(self):
        pesos = {".pn-nome": "600", ".ap-nome": "600", ".ap-dono b": "600", ".ap-sec > button": "500", ".ap-nome small, .ap-sec small": "400", ".ap-janela b": "400"}
        self.assertEqual(self.web.js("Object.fromEntries(%s.map((alvo) => [alvo, getComputedStyle(document.querySelector('#pn-agentes ' + alvo.replace(', ', ', #pn-agentes '))).fontWeight]))" % json.dumps(list(pesos))), pesos)

    def test_projetos_tem_o_desenho_dele(self):
        self.web.js("app.equipe.dados.coordenadores.at(-1).frente = '+Projetos'; document.dispatchEvent(new Event('visibilitychange'))")
        self.web.esperar("document.querySelector('.ap-parado[aria-label^=Projetos]')", "o ícone em Parados")
        self.assertTrue(self.web.js("document.querySelector('.ap-parado[aria-label^=Projetos] path').getAttribute('d').startsWith('M7 7l-4 5')"))

    def test_card_e_detalhe_abrem_por_cima_e_esc_fecha_primeiro_o_detalhe(self):
        self.web.clicar(".ap-titulo")
        self.web.ver("Fazendo agora", "#painel")
        self.web.tecla("Escape")
        self.web.esperar("document.getElementById('painel').hidden", "o detalhe fechar")
        self.assertFalse(self.web.js("document.getElementById('pn-agentes').hidden"))

    def test_o_conteudo_desenha_no_documento_do_no_recebido(self):
        self.web.js("""(() => {
          const quadro = document.body.appendChild(document.createElement("iframe")), fora = quadro.contentDocument;
          const no = fora.body.appendChild(fora.createElement("section")).appendChild(fora.createElement("div"));
          window.fora = Paineis.painelAgentes(no, { dizer() {} });
          window.foraNo = no;
          fora.aoMostrar?.(true);
          window.fora.aoMostrar(true);
        })()""")
        self.assertEqual(self.web.js("""(() => {
          const no = window.foraNo, botao = [...no.querySelectorAll(".ap-co button")].find((item) => item.textContent.includes("Pintura"));
          botao.click();
          return [botao.ownerDocument === no.ownerDocument, no.querySelectorAll(".ap-aberto").length, document.querySelectorAll("#pn-agentes .ap-aberto").length];
        })()"""), [True, 2, 1])
        self.web.js("document.querySelector('iframe').remove()")


if __name__ == "__main__":
    unittest.main()
