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
  const frente = (numero, nome, cor, agente, desenvolvedores = [], fila = [], filas_livres = []) => ({ numero, frente: nome, referencia: agente.referencia, cor, agente, desenvolvedores, fila, filas_livres });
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
        frente(56, "+Jardim", "verde", pessoa(56, false, 25)), frente(59, "+Telhado", "roxo", pessoa(59, false, 12, { interrompido: { em: atras(12), motivo: "pessoa" } })), frente(60, "+Garagem", "cinza", pessoa(60, false, 4320))] } };
})()"""
ABRIR_OBRA = "[...document.querySelectorAll('.ap-co')].find((no) => no.textContent.includes('Obra'))?.querySelector('[data-a=abrir]').click()"
# O trilho de colunas do Quadro, embaixo, com 34 px de altura. Como o de verdade, volta a cada desenho do Quadro.
TRILHO = """(() => { const no = document.createElement('nav'), casa = document.querySelector('.conteudo'); no.className = 'borda-aviso';
  no.style.cssText = 'position: fixed; left: 248px; right: 0; bottom: 8px; height: 34px';
  const por = () => { if (!no.isConnected) casa.append(no); }; new MutationObserver(por).observe(casa, { childList: true }); por(); })()"""
# A janela própria é outra página do navegador (Document Picture-in-Picture): `Navegador.janela` a dirige.
MESA = "JSON.parse(localStorage['yabook.mesa']).p"
ABRIU = "documentPictureInPicture.window"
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
            if "sem_escolha" not in self._testMethodName and "abre_sozinho" not in self._testMethodName:
                self.web.js(ABRIR_OBRA)  # com mais de um trabalhando, nenhum abre sozinho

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
        self.assertEqual(self.web.js("[localStorage['yabook.paineis'] ?? null, document.querySelectorAll('.pn-atalho').length, Paineis.mesa.lista().filter((item) => item.visivel).length]"), [None, 3, 0])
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
        for escolha, botoes in (("nao", 0), ("sim", 3)):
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
        self.web.ver("Ocultar os painéis abertos ou mostrá-los de novo", "#painel .atalhos")
        self.web.ver("F6", "#painel .atalhos")

    def test_barra_invertida_age_com_a_folha_aberta_e_nao_com_dialogo(self):
        visivel = "!document.getElementById('pn-agentes').hidden"
        self.web.js("showShortcuts()")  # a folha do lado, a mesma do card: o botão fica por cima dela, e a tecla faz o que ele faz
        self.web.tecla("\\")
        self.assertFalse(self.web.js(visivel))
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
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-parado')].map((item) => item.getAttribute('aria-label'))"), ["Telhado, interrompido há 12 min · você parou", "Garagem, parado"])
        self.assertEqual(self.web.js("document.querySelectorAll('.ap-orq, .ap-outro').length"), 0)  # recolhidos
        self.web.clicar("[data-a=orqs]")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-orq')].map((item) => item.innerText.trim())"), ["Trabalho"])

    def test_cada_tarefa_conta_uma_vez_e_toda_fila_sem_dono_aparece(self):
        self.largura(1100)
        self.web.esperar("!!document.querySelector('.ap-faixa')", "a equipe")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-faixa > h4')].map((item) => item.innerText.replace(/\\s+/g, ' ').trim())"), ["Fazendo 1", "Pronto para dev 1", "Backlog 1"])
        self.assertRegex(self.web.texto(".ap-semdono"), r"Sem dono\s*14")  # o card dividido entre duas filas conta uma vez
        self.web.clicar(".ap-semdono")
        cards = "[...document.querySelectorAll('.ap-soltos section')].map((item) => item.querySelectorAll('.ap-tarefa').length)"
        self.assertEqual(self.web.js(cards), [1, 6])
        self.web.clicar(".ap-soltos .ap-alem", "Mais 7")
        self.assertEqual(self.web.js(cards), [1, 13])
        self.web.clicar(".ap-soltos .ap-menos")
        self.assertEqual(self.web.js(cards), [1, 6])
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-soltos h4')].map((item) => item.firstChild.textContent)"), ["Depois", "Ideias"])
        self.assertIn("Backlog", self.web.texto(".ap-soltos .ref"))

    def test_atualizar_e_fechar_nao_perdem_texto_equipe_nem_rolagem(self):
        self.web.clicar(".ap-semdono")
        self.web.js("document.querySelector('.ap-rola').scrollTop = 260")
        rolagem = self.web.js("document.querySelector('.ap-rola').scrollTop")
        self.assertGreater(rolagem, 100)
        self.web.js("app.equipe.dados.coordenadores[1].agente.turno = false; app.equipe.dados.coordenadores.reverse(); document.dispatchEvent(new Event('visibilitychange'))")
        self.web.js(AGENTES)  # a leitura nova chega com outros objetos
        self.web.js("document.dispatchEvent(new Event('visibilitychange'))")
        self.web.clicar("[data-fechar]")
        self.web.clicar(".pn-atalho")
        self.assertEqual(self.web.js("[document.querySelector('.ap-rola').scrollTop, document.querySelectorAll('.ap-soltos').length]"), [rolagem, 1])
        self.web.clicar("[aria-label='Buscar em agentes']")
        self.web.chamar("Input.insertText", text="pint")
        self.web.esperar("document.querySelectorAll('.ap-co').length === 1", "a busca filtrar")
        self.assertEqual(self.web.js("app.busca || ''"), "")
        self.web.tecla("Escape")  # com texto, Esc fecha o painel e guarda o que foi digitado
        self.assertTrue(self.web.js("document.getElementById('pn-agentes').hidden"))
        self.web.clicar(".pn-atalho")
        self.assertEqual(self.web.js("[document.querySelector('.ap-busca input').value, document.querySelector('.ap-busca').hidden, document.querySelectorAll('.ap-co').length]"), ["pint", False, 1])

    def test_fila_sem_dono_aberta_continua_a_mesma_quando_a_ordem_muda(self):
        self.web.clicar(".ap-semdono")
        self.web.js("app.equipe.dados.coordenadores[0].filas_livres.reverse(); document.dispatchEvent(new Event('visibilitychange'))")
        self.web.esperar("document.querySelector('.ap-soltos h4').firstChild.textContent === 'Ideias'", "a ordem mudar")
        self.assertEqual(self.web.js("document.querySelector('.ap-semdono').getAttribute('aria-expanded')"), "true")

    def test_leitura_velha_e_refeita_em_dois_segundos(self):
        """O servidor manda o guardado com `atualizando`: só o que falta é pedido de novo, sem esperar os 45 segundos."""
        self.web.js("""(() => {
          const nova = [{ chave: "q9", frente: "+Garagem", agente: "$60@casa", texto: "Posso fechar?", pergunta: "Posso fechar?", em: new Date().toISOString(), mais: 0 }];
          window.pedidos = [];
          window.chatRequest = async (caminho) => { if (!caminho.startsWith('/api/tela-agentes')) return {}; window.pedidos.push(caminho); return window.pedidos.length === 1 ? { esperas: [], atualizando: true } : { esperas: nova }; };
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

    SEGUIDO = "document.addEventListener('click', (e) => { const a = e.target.closest?.('a[href^=\"claude:\"]'); if (a) { e.preventDefault(); window.seguido = a.getAttribute('href'); } }, true)"

    def test_pergunta_que_nao_esta_em_decisoes_abre_o_chat(self):
        self.web.js(self.SEGUIDO)
        self.web.clicar(".ap-espera button")
        self.web.esperar("window.seguido === 'claude://exemplo/56'", "o chat")
        self.web.js("app.equipe.esperas[0].link = ''; document.dispatchEvent(new Event('visibilitychange'))")
        self.web.clicar(".ap-espera button")
        self.web.esperar("!document.getElementById('painel').hidden", "os detalhes")

    def test_pergunta_antes_de_a_lista_chegar_abre_o_chat(self):
        self.web.js(self.SEGUIDO)
        self.web.js("app.decisoes = null; window.loadDecisions = async () => { app.decisoes = { itens: [] }; }; document.dispatchEvent(new Event('visibilitychange'))")
        self.web.esperar("document.querySelector('.ap-espera button')?.dataset.a === 'espera'", "a linha sem a lista")
        self.web.clicar(".ap-espera button")
        self.web.esperar("window.seguido === 'claude://exemplo/56'", "o chat")

    def test_pergunta_mais_nova_que_a_lista_vai_para_decisoes(self):
        self.web.js(self.SEGUIDO)
        self.web.js("""app.decisoes = { itens: [] }; app.equipe.esperas[0].chave = 'nova';
          window.loadDecisions = async () => { app.decisoes = { itens: [{ chave: 'nova', origem: 'chat', tarefa: null }] }; };
          window.addEventListener('mesa:abrir', (e) => { window.aberto = e.detail.foco; }); document.dispatchEvent(new Event('visibilitychange'))""")
        self.web.clicar(".ap-espera button")
        self.web.esperar("window.aberto === 'nova'", "a pergunta em Decisões")
        self.assertIsNone(self.web.js("window.seguido || null"))

    def test_pergunta_nao_abre_atras_da_folha_de_detalhes(self):
        self.largura(400, (1920, 1080))
        self.web.js("""app.decisoes = { itens: [{ chave: 'nova', origem: 'chat', tarefa: null }] }; app.equipe.esperas[0].chave = 'nova';
          window.loadDecisions = async () => {}; window.addEventListener('mesa:abrir', (e) => { window.aberto = [e.detail.foco, document.getElementById('painel').classList.contains('aberto')]; }); document.dispatchEvent(new Event('visibilitychange'))""")
        self.web.clicar(".ap-aberto .ap-titulo")
        self.web.esperar("document.getElementById('painel').classList.contains('aberto')", "a folha")
        self.web.js("app.decisoes = { itens: [{ chave: 'nova', origem: 'chat', tarefa: null }] }; document.querySelector('.ap-espera button').click()")
        self.web.esperar("!!window.aberto", "a pergunta")
        self.assertEqual(self.web.js("window.aberto"), ["nova", False])

    def test_recolhido_o_nome_abre_os_detalhes_e_a_seta_abre(self):
        antes = self.web.js("document.querySelectorAll('.ap-aberto').length")
        self.web.clicar(".ap-co button[data-a=detalhe]", "Pintura")
        self.web.ver("Pintura", "#painel")
        self.assertEqual(self.web.js("document.querySelectorAll('.ap-aberto').length"), antes)
        self.web.tecla("Escape")
        self.web.clicar(".ap-co button[data-a=abrir]", "Pintura")
        self.assertEqual(self.web.js("document.querySelectorAll('.ap-aberto').length"), antes + 1)

    def test_quem_so_espera_resposta_abre_e_recolhe_a_fila_em_precisam_de_voce(self):
        linha = "[...document.querySelectorAll('[data-sec=pre] .ap-espera')].find((no) => no.textContent.includes('%s'))"
        self.assertEqual(self.web.js("document.querySelectorAll('[data-sec=pre] [data-a=abrir]').length"), 0)  # sem equipe nem tarefa, nada a abrir
        for largura in (400, 700, 1100):
            with self.subTest(largura=largura):
                self.largura(largura)
                self.web.js("""(() => { const jardim = app.equipe.dados.coordenadores.find((um) => um.frente === '+Jardim'), obra = app.equipe.dados.coordenadores.find((um) => um.frente === '+Obra');
                  jardim.desenvolvedores = [{ ...obra.desenvolvedores[1], turno: false, numero: 77, referencia: '$77@casa', fila: [{ id: 'c90', numero: 90, titulo: 'Podar a cerca', etapa: 'Backlog', fazendo: false }] }];
                  app.equipe.esperas.push({ ...app.equipe.esperas[0], chave: 'q3', frente: '+Obra', agente: '$58@casa' }); document.dispatchEvent(new Event('visibilitychange')); })()""")
                self.web.esperar("%s?.querySelector('[data-a=abrir]')" % (linha % "Jardim"), "a seta do Jardim")
                self.assertFalse(self.web.js("Boolean(%s.querySelector('[data-a=abrir]'))" % (linha % "Obra")))  # trabalhando, a seta dela é a de lá
                self.assertTrue(self.web.js("(() => { const no = %s, r = no.getBoundingClientRect(), s = no.querySelector('[data-a=abrir]').getBoundingClientRect(), p = no.querySelector('button').getBoundingClientRect(); return p.right <= s.left && s.right <= r.right + 1 && s.width >= 34 && s.width <= 44; })()" % (linha % "Jardim")))
                self.web.clicar("[data-sec=pre] [data-a=abrir]")
                aberto = "[data-sec=pre] .ap-aberto"
                self.web.ver("Podar a cerca", aberto)
                self.web.ver("Posso plantar a rosa?", aberto)
                self.assertTrue(self.web.js("document.activeElement.matches('%s .ap-recolher')" % aberto))
                self.web.clicar(aberto + " .ap-recolher")
                self.assertEqual(self.web.js("[document.querySelectorAll('%s').length, document.activeElement.matches('[data-sec=pre] .ap-espera [data-a=abrir]')]" % aberto), [0, True])

    def test_parado_aberto_e_recolhido_volta_para_parados(self):
        self.largura(700)
        self.web.js("window.dispatchEvent(new CustomEvent('mesa:abrir', { detail: { id: 'agentes', foco: [...document.querySelectorAll('.ap-parado')].find((no) => no.getAttribute('aria-label').startsWith('Telhado')).dataset.k } }))")
        telhado = ".ap-aberto[data-frente='%s']" % self.web.js("[...document.querySelectorAll('.ap-aberto')].find((no) => no.querySelector('.ap-nome').textContent === 'Telhado').dataset.frente")
        self.assertIn("interrompido", self.web.texto(telhado + " header"))
        self.web.clicar(telhado + " .ap-recolher")
        self.assertEqual(self.web.js("[[...document.querySelectorAll('.ap-co')].filter((no) => no.textContent.includes('Telhado')).length, !!document.querySelector('.ap-parado[aria-label^=Telhado]')]"), [0, True])

    def test_o_total_de_tarefas_fica_ao_lado_do_nome_do_coordenador(self):
        somas = "[...document.querySelectorAll('.ap-soma')].map((no) => no.parentElement.textContent)"
        self.assertEqual(self.web.js(somas), ["Obra16 tarefas"])  # recolhido; quem não tem tarefa fica sem a conta
        self.web.js(ABRIR_OBRA)
        self.assertEqual(self.web.js(somas), ["Obra16 tarefas"])  # o card que está em duas filas conta uma vez
        self.web.js("app.equipe.dados.coordenadores.find((item) => item.frente === '+Jardim').agente.fila = []; app.equipe.dados.coordenadores.find((item) => item.frente === '+Jardim').desenvolvedores = [{ ...app.equipe.dados.coordenadores[0].desenvolvedores[1] }]; document.dispatchEvent(new Event('visibilitychange'))")
        self.web.esperar("document.querySelectorAll('.ap-soma').length === 2", "o total de quem pergunta")
        self.assertRegex(self.web.js(somas)[0], r"^Jardim1 tarefa25 min")

    def test_o_codigo_vem_antes_do_nome_e_com_mais_destaque(self):
        self.web.js(ABRIR_OBRA)
        for largura, onde in ((1100, ".ap-pessoa"), (356, ".ap-membro")):
            with self.subTest(largura=largura):
                self.largura(largura, (1366, 768))
                lido = self.web.js("[...document.querySelectorAll('%s .ap-quem')].map((no) => [no.textContent.slice(0, 16), +getComputedStyle(no.firstElementChild).fontWeight > +getComputedStyle(no).fontWeight])" % onde)
                self.assertEqual(lido[:2], [["$8 Desenvolvedor", True], ["$9 Desenvolvedor", True]])

    def test_a_altura_do_bloco_acompanha_o_cabecalho(self):
        self.largura(1100, (1920, 1080))
        self.equipe((2, 2), (1, 1))
        alto = "parseInt(document.querySelector('.ap-aberto').style.getPropertyValue('--alto'), 10)"
        antes = self.web.js(alto)
        time.sleep(1)  # o desenho que segue a troca da equipe
        self.web.esperar("(document.querySelector('.ap-aberto > header').style.minHeight = '140px', %s < %d)" % (alto, antes), "a altura diminuir")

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
            self.web.js("[...document.querySelectorAll('.ap-co')].find((no) => no.textContent.includes('Pintura'))?.querySelector('[data-a=abrir]').click()")  # na largura seguinte já está aberta
            antes = self.web.js(self.LUGARES)
            abertos = [chave for chave, lugar in antes.items() if not lugar[0]]
            self.assertEqual(len(abertos), 2, largura)  # quantos a pessoa quiser, um embaixo do outro
            self.assertEqual(len({tuple(lugar[1:]) for lugar in antes.values()}), 1)  # todos na largura toda
            for chave in abertos:
                self.web.js("document.querySelector('.ap-recolher[data-k=%s]').click()" % chave)
                agora = self.web.js(self.LUGARES)
                self.assertEqual(agora[chave], [True] + antes[chave][1:], largura)
                self.assertEqual({k: v for k, v in agora.items() if k != chave}, {k: v for k, v in antes.items() if k != chave})
                self.web.js("document.querySelector('.ap-co [data-a=abrir][data-k=%s]').click()" % chave)
                self.assertEqual(self.web.js(self.LUGARES), antes)

    ABERTOS = "[...document.querySelectorAll('.ap-aberto .ap-nome')].map((no) => no.firstChild.textContent)"

    def test_sem_escolha_com_dois_trabalhando_nenhum_abre(self):
        self.assertEqual(self.web.js(self.ABERTOS), [])
        self.web.js(ABRIR_OBRA)
        self.assertEqual(self.web.js(self.ABERTOS), ["Obra"])
        self.recarregar()
        self.web.ver("Obra", "#pn-agentes")
        self.assertEqual(self.web.js(self.ABERTOS), ["Obra"])  # o que a pessoa abriu é lembrado
        self.web.clicar(".ap-aberto .ap-recolher")
        self.recarregar()
        self.web.ver("Obra", "#pn-agentes")
        self.assertEqual(self.web.js(self.ABERTOS), [])

    def test_um_so_trabalhando_abre_sozinho(self):
        self.web.js("app.equipe.dados.coordenadores.find((item) => item.frente === '+Pintura').agente.turno = false; app.equipe.dados.coordenadores.find((item) => item.frente === '+Pintura').desenvolvedores = []; document.dispatchEvent(new Event('visibilitychange'))")
        self.web.esperar("document.querySelectorAll('.ap-aberto').length === 1", "o único abrir")
        self.assertEqual(self.web.js(self.ABERTOS), ["Obra"])

    SECOES = """(() => {
      const faixas = [...document.querySelectorAll('.ap .ap-cab, .ap .ap-paradas .ap-sec')].map((no) => no.getBoundingClientRect());
      const blocos = [...document.querySelectorAll('.ap-rola > .ap-bloco')].map((no) => no.getBoundingClientRect());
      return [new Set(faixas.map((r) => Math.round(r.left) + ':' + Math.round(r.right))).size, blocos.every((r, i) => !i || r.top >= blocos[i - 1].bottom + 20), faixas.length >= 4];
    })()"""

    def test_secoes_empilhadas_com_as_mesmas_bordas_em_toda_largura(self):
        self.web.js(ABRIR_OBRA)
        for largura in (354, 740, 1000, 1044, 1100):
            with self.subTest(largura=largura):
                self.largura(largura, (1366, 768))
                self.assertEqual(self.web.js(self.SECOES), [1, True, True])
                self.assertEqual(self.web.js("document.querySelector('.ap-trocar')"), None)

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

    def test_parados_rolam_com_a_lista_e_o_uso_fica_em_uma_linha(self):
        self.assertEqual(self.web.js("[document.querySelector('.ap-rola').lastElementChild.matches('.ap-paradas'), [...document.querySelector('.ap').children].map((no) => no.className)]"),
                         [True, ["ap-busca", "ap-rola", "ap-uso", "ap-dica"]])
        for largura in (356, 430, 1100):
            with self.subTest(largura=largura):
                self.largura(largura)
                uso = "(() => { const topos = [...document.querySelectorAll('.ap-conta')].map((no) => Math.round(no.getBoundingClientRect().top)); return [topos.length > 1, new Set(topos).size, document.querySelectorAll('.ap-uso .agt-barra, .ap-renova').length > 0]; })()"
                self.assertEqual(self.web.js(uso), [True, 1, False])
                self.web.clicar("[data-a=uso]")
                contas, linhas, barras = self.web.js(uso)
                self.assertEqual((contas, linhas > 1, barras), (True, True, True))
                self.web.clicar("[data-a=uso]")

    def test_parados_mostram_o_nome_de_todos_em_quantas_linhas_precisar(self):
        mais = """(() => { const c = app.equipe.dados.coordenadores, um = c.at(-1);
          for (const [n, nome] of ['Reforma do Telhado e da Varanda Azul', 'Impermeabilizaçãodavarandaedoterraço', 'Horta', 'Piscina', 'Muro', 'Portas'].entries())
            c.push({ ...um, numero: 200 + n, frente: '+' + nome, agente: { ...um.agente, numero: 200 + n, referencia: '$' + (200 + n) + '@casa' } });
          document.dispatchEvent(new Event('visibilitychange')); })()"""
        lido = """(() => { const p = document.querySelector('.ap-rola').getBoundingClientRect(), nomes = [...document.querySelectorAll('.ap-parado .ap-nome')], caixa = (no) => no.getBoundingClientRect();
          return [nomes.map((no) => no.textContent), new Set(nomes.map((no) => Math.round(caixa(no.closest('.ap-um')).top))).size > 1,
            nomes.every((no) => caixa(no).width > 20 && caixa(no).left >= p.left && caixa(no).right <= p.right && no.scrollWidth <= no.clientWidth && getComputedStyle(no).textOverflow !== 'ellipsis'), !!document.querySelector('.ap-mais')]; })()"""
        for largura, tela in ((356, (1366, 630)), (430, (1920, 1080))):
            with self.subTest(largura=largura):
                self.largura(largura, tela)
                self.web.js(mais)
                self.assertEqual(self.web.js(lido), [["Telhado", "Garagem", "Reforma do Telhado e da Varanda Azul", "Impermeabilizaçãodavarandaedoterraço", "Horta", "Piscina", "Muro", "Portas"], True, True, False])

    def test_quem_ficou_de_fora_aparece_no_fim_do_painel_e_da_pagina(self):
        def avisos(seletor, puladas, escondidas):
            self.web.js("Object.assign(app.equipe.dados, { puladas: %s, escondidas: %d }); document.dispatchEvent(new Event('visibilitychange')); if (location.hash === '#agentes') render()" % (json.dumps(puladas), escondidas))
            return self.web.js("[...document.querySelectorAll('%s p')].map((no) => no.textContent)" % seletor)
        sem, arquivo = (lambda nome: dict(nome=nome, motivo="sem_coordenador")), (lambda nome: dict(nome=nome, motivo="arquivo"))
        for seletor in (".ap-fora", ".agt-fora"):
            with self.subTest(seletor=seletor):
                if seletor == ".agt-fora":
                    self.web.js("location.hash = 'agentes'")
                    self.web.esperar("document.querySelector('.agt-tela')", "a tela Agentes")
                    self.web.js(AGENTES)
                self.assertEqual(avisos(seletor, [], 0), [])
                self.assertFalse(self.web.js("!!document.querySelector('%s')" % seletor))
                self.assertEqual(avisos(seletor, [sem("+Horta"), sem("+Muro"), arquivo("jardim"), arquivo(None)], 1),
                                 ["Fora da lista, sem coordenador: Horta, Muro", "Fora da lista, arquivo não pôde ser lido: jardim e mais 1", "1 coordenador não aparece neste PC"])
                self.assertEqual(avisos(seletor, [arquivo(None)], 2), ["Fora da lista, arquivo não pôde ser lido: 1 frente", "2 coordenadores não aparecem neste PC"])
        self.assertTrue(self.web.js("document.querySelector('.agt-parados').nextElementSibling.matches('.agt-fora')"))
        self.assertTrue(self.web.js("document.querySelector('.ap-rola').lastElementChild.matches('.ap-fora')"))

    def test_preferencia_do_arranjo_antigo_nao_esconde_ninguem(self):
        for guardada, esperada in (("trab,pre,par,con,orq", ["pre", "trab", "outros", "con", "orq"]), ("orq,con,par,pre,trab", ["orq", "con", "pre", "trab", "outros"])):
            self.web.js("localStorage['yabook.agentes.ordem'] = '%s'" % guardada)
            self.recarregar()
            self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-rola [data-sec]')].map((item) => item.dataset.sec)"), esperada)
            self.assertEqual(self.web.js("document.querySelectorAll('.ap-parado').length"), 2)

    FAIXAS = """(() => { const q = document.querySelector('.ap-quadro'), r = (no) => no.getBoundingClientRect(), dif = (lista) => (lista.length ? Math.max(...lista) - Math.min(...lista) : 0);
      return { colunas: q.querySelectorAll('.ap-pessoa').length, cabecalhos: Math.round(dif([...q.querySelectorAll('.ap-pessoa')].map((no) => r(no).height))),
        faixas: [...q.querySelectorAll('.ap-faixa')].map((faixa) => { const titulo = faixa.querySelector('h4'), celulas = [...faixa.querySelectorAll('.ap-cel')];
          return { nome: titulo.childNodes[1].textContent, altura: Math.round(dif(celulas.map((no) => r(no).top))), abaixo: celulas.every((no) => r(no).top >= r(titulo).bottom - 1 || r(titulo).top > r(faixa).top + 1),
            cards: celulas.map((no) => no.querySelectorAll('.ap-tarefa').length), mais: celulas.map((no) => no.querySelector('.ap-alem')?.textContent || '') }; }),
        lado: q.scrollWidth - q.clientWidth + document.querySelector('.ap-rola').scrollWidth - document.querySelector('.ap-rola').clientWidth }; })()"""

    def interromper(self, quem, motivo="erro", minutos=8, mais=""):
        """`quem` é a frente (o coordenador) ou "frente/n" (a pessoa n da equipe)."""
        self.web.js("""((quem, motivo, minutos, volta) => { const [frente, n] = quem.split('/'), item = app.equipe.dados.coordenadores.find((i) => i.frente === frente);
          const p = n === undefined ? item.agente : item.desenvolvedores[+n]; p.turno = false;
          p.interrompido = { em: new Date(Date.now() - minutos * 60000).toISOString(), motivo, volta: volta === null ? undefined : new Date(Date.now() + volta * 60000).toISOString() };
          document.dispatchEvent(new Event('visibilitychange')); })(%s, %s, %d, %s)""" % (json.dumps(quem), json.dumps(motivo), minutos, mais or "null"))

    def test_interrompido_na_equipe_leva_selo_motivo_e_chat(self):
        self.largura(1100, (1366, 768))
        for motivo, volta, texto in (("pessoa", "", "você parou"), ("erro", "", "deu erro"), ("fechou", "", "o programa fechou"), ("limite", "90", "limite de uso, volta "), ("limite", "-5", "limite de uso")):
            with self.subTest(motivo=motivo, volta=volta):
                self.interromper("+Obra/0", motivo, 8, volta)
                lido = self.web.js("(() => { const p = document.querySelector('.ap-pessoa'); return [p.querySelector('.ap-parada').textContent, !!p.querySelector('.ap-selo'), !!p.querySelector('.ap-chat.forte')]; })()")
                self.assertTrue(lido[0].startswith("interrompido há 8 min · " + texto), lido)
                self.assertEqual((", volta " in lido[0], lido[1:]), (volta == "90", [True, True]))

    def test_interrompido_ha_mais_de_um_dia_fica_so_o_texto_e_fora_da_conta(self):
        self.interromper("+Telhado", "erro", 3000)
        self.assertEqual(self.web.js("[!!document.querySelector('.ap-parado[aria-label^=Telhado] .ap-selo'), !!document.querySelector('.ap-quantos'), document.querySelector('.ap-parado[aria-label^=Telhado]').getAttribute('aria-label').includes('interrompido')]"), [False, False, True])

    def test_parados_contam_os_interrompidos_primeiro_e_abrem_em_lista(self):
        self.interromper("+Garagem", "fechou", 40)
        self.interromper("+Telhado", "erro", 3000)
        self.assertEqual(self.web.js("[document.querySelector('.ap-quantos').textContent, document.querySelector('.ap-parado').getAttribute('aria-label').split(',')[0]]"), ["· 1 interrompido", "Garagem"])
        self.web.clicar(".ap-linha-parados h3 button")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-linha-parados .ap-um')].map((no) => [no.querySelector('.ap-nome').textContent, !!no.querySelector('.ap-chat')])"), [["Garagem", True], ["Telhado", True]])

    def test_coordenador_interrompido_fica_trabalhando_so_com_a_equipe(self):
        self.largura(700)
        self.interromper("+Obra", "limite", 18)
        self.assertIsNone(self.web.js("document.querySelector('.ap-aberto .ap-faz')"))  # sem card dele, não vale o da equipe
        self.web.js("app.equipe.dados.coordenadores.find((item) => item.frente === '+Obra').agente.card = { id: 'k9', numero: 9, titulo: 'Pintar o muro' }; document.dispatchEvent(new Event('visibilitychange'))")
        self.web.esperar("document.querySelector('.ap-aberto .ap-faz')?.textContent === 'Estava em: Pintar o muro'", "o que ele fazia")
        self.assertEqual(self.web.js("[!!document.querySelector('.ap-aberto header .ap-selo'), !!document.querySelector('.ap-aberto header .botao.primario'), !!document.querySelector('.ap-parado[aria-label^=Obra]')]"), [True, True, False])
        self.web.clicar(".ap-aberto .ap-recolher")
        self.assertEqual(self.web.js("(() => { const no = [...document.querySelectorAll('.ap-co')].find((i) => i.textContent.includes('Obra')); return [no.querySelector('.ap-parada').textContent.includes('limite de uso'), !!no.querySelector('.ap-chat.forte')]; })()"), [True, True])

    def test_volta_em_outro_dia_leva_a_data(self):
        self.interromper("+Obra/0", "limite", 8, "4320")
        self.assertRegex(self.web.js("document.querySelector('.ap-aberto .ap-parada').textContent"), r"volta \d\d/\d\d às \d\d:\d\d$")

    def test_o_botao_do_chat_cabe_na_linha_sem_cobrir_o_nome(self):
        medir = """(() => { const rola = document.querySelector('.ap-rola'), no = [...document.querySelectorAll('.ap-co, .ap-espera')].find((item) => item.textContent.includes('Obra') && item.querySelector('.ap-chat')), r = (item) => item.getBoundingClientRect();
          const filhos = [...no.children].map(r).filter((caixa) => caixa.width);
          return [rola.scrollWidth <= rola.clientWidth, filhos.every((caixa, i) => !i || caixa.left >= filhos[i - 1].right - 1), filhos.at(-1).right <= r(no).right + 1, r(no.querySelector('button')).width > r(no.querySelector('.ap-chat')).width]; })()"""
        self.web.clicar(".ap-aberto .ap-recolher")
        for largura in (400, 700, 1100):
            self.largura(largura, (1366, 768))
            self.interromper("+Obra", "limite", 18)
            with self.subTest(caso="trabalhando", largura=largura):
                self.assertEqual(self.web.js(medir), [True] * 4)
            self.web.js("""(() => { app.equipe.esperas = [{ chave: 'xo', frente: '+Obra', texto: 'Posso pintar?', em: new Date().toISOString(), mais: 0 }]; document.dispatchEvent(new Event('visibilitychange')); })()""")
            self.web.esperar("[...document.querySelectorAll('.ap-espera')].some((no) => no.textContent.includes('Obra'))", "a Obra pedir")
            with self.subTest(caso="precisa de você", largura=largura):
                self.assertEqual(self.web.js(medir), [True] * 4)

    def test_conversas_que_falham_nao_param_a_leitura_dos_agentes(self):
        self.web.js("""(() => { window.leituras = 0; const antes = window.setTimeout, agora = Date.now.bind(Date), zero = agora();
          Date.now = () => zero + (agora() - zero) * 60;  // um segundo vale um minuto
          window.setTimeout = (funcao, ms, ...mais) => antes(funcao, ms / 60, ...mais);
          window.chatRequest = async (caminho) => { if (caminho.endsWith('/conversas')) throw new Error('fora'); return {}; };
          const pronto = Promise.resolve();
          window.loadTeam = () => { window.leituras += 1; return Object.assign(app.equipe, { primeira: screenRead('/api/tela-agentes/conversas', () => {}).catch(() => {}), tudo: pronto }); };
          document.dispatchEvent(new Event('visibilitychange')); })()""")
        self.web.esperar("window.leituras >= 4", "os agentes serem relidos", 12)

    def test_conversas_que_falham_sao_relidas_logo(self):
        self.web.js("""(() => { window.pedidos = [];
          window.chatRequest = async (caminho) => { if (!caminho.startsWith('/api/tela-agentes')) return {}; window.pedidos.push(caminho); if (window.pedidos.length === 1) throw new Error('fora'); return { conversas: [] }; };
          const nunca = new Promise(() => {});
          window.loadTeam = () => Object.assign(app.equipe, { primeira: screenRead('/api/tela-agentes/conversas', () => {}).catch(() => {}), tudo: nunca });
          document.dispatchEvent(new Event('visibilitychange')); })()""")
        self.web.esperar("window.pedidos.length > 1", "a releitura das conversas", 6)
        self.assertEqual(self.web.js("window.pedidos.slice(0, 2)"), ["/api/tela-agentes/conversas"] * 2)

    def equipe(self, *filas):
        """A equipe da Obra com uma pessoa por par (fazendo, prontos); a última tem o nome que ocupa duas linhas."""
        self.web.js("""((filas) => { app.equipe.esperas = []; const obra = app.equipe.dados.coordenadores.find((item) => item.frente === '+Obra'), base = obra.desenvolvedores[0]; let n = 100;
          obra.filas_livres = [];
          obra.desenvolvedores = filas.map(([fazendo, prontos], i) => ({ ...base, numero: 21 + i, referencia: '$' + (21 + i) + '@casa', cargo: '', turno: false, ajudantes: [], link: 'claude://exemplo/' + i,
            area: i === filas.length - 1 ? 'central de atendimento e acompanhamento das entregas do dia' : 'telas',
            fila: Array.from({ length: fazendo + prontos }, (_, k) => ({ id: 'e' + ++n, numero: n, titulo: 'Passo ' + n + ' com um título que ocupa mais de uma linha na coluna', etapa: k < fazendo ? 'Fazendo' : 'Pronto para dev', fazendo: k < fazendo })) }));
          document.dispatchEvent(new Event('visibilitychange')); })(%s)""" % json.dumps(filas))

    def parar(self, *frentes):
        self.web.js("""((frentes) => { for (const item of app.equipe.dados.coordenadores) if (frentes.includes(item.frente)) { item.agente.turno = false; item.agente.ajudantes = []; item.desenvolvedores.forEach((dev) => { dev.turno = false; dev.ajudantes = []; }); }
          document.dispatchEvent(new Event('visibilitychange')); })(%s)""" % json.dumps(list(frentes)))

    CONTAS = """(() => { const texto = (no) => no ? no.querySelector('.ap-sec small')?.textContent ?? null : null;
      return { abertos: [...document.querySelectorAll('.ap-aberto .ap-nome')].map((no) => no.firstChild.textContent),
        trab: texto(document.querySelector('.ap-bloco[data-sec=trab]')), par: texto(document.querySelector('.ap-bloco[data-sec=par]')),
        pe: document.querySelector('.ap-linha-parados h3 small')?.textContent ?? null, icones: document.querySelectorAll('.ap-parado').length,
        emTrab: document.querySelectorAll('.ap-bloco[data-sec=trab] :is(.ap-aberto, .ap-co)').length }; })()"""

    def conferir_contas(self, abertos):
        self.web.esperar("document.querySelector('.ap-bloco[data-sec=par]')", "o aberto ir para Parados")
        v = self.web.js(self.CONTAS)
        self.assertEqual((v["abertos"], int(v["par"]), int(v["trab"] or 0)), (abertos, len(abertos), v["emTrab"]))
        self.assertEqual(int(v["pe"] or 0), v["icones"])
        return v

    def test_o_aberto_que_para_vai_para_parados_uma_vez_so(self):
        self.assertEqual(self.web.js(self.ABERTOS), ["Obra"])
        self.web.js("document.querySelector('.ap-aberto .ap-recolher').click()")
        self.web.js("[...document.querySelectorAll('.ap-co')].find((no) => no.textContent.includes('Pintura')).querySelector('[data-a=abrir]').click()")
        self.parar("+Pintura")
        v = self.conferir_contas(["Pintura"])
        self.assertEqual(self.web.js("document.querySelectorAll('.ap-parado[aria-label^=Pintura]').length"), 0)

    def test_parando_todos_o_aberto_continua_uma_vez_so(self):
        self.parar("+Obra", "+Pintura")
        self.conferir_contas(["Obra"])

    # A Obra (coordenador) e o primeiro orquestrador passam juntos por todos os estados, abertos e recolhidos.
    ESTADO = """((estado) => { const d = app.equipe.dados, obra = d.coordenadores.find((item) => item.frente === '+Obra'), chefe = d.orquestradores[0], trabalha = estado === 'trabalhando';
      obra.agente.turno = chefe.turno = trabalha; chefe.fora = false; obra.agente.ajudantes = []; obra.desenvolvedores.forEach((dev) => { dev.turno = false; dev.ajudantes = []; });
      const em = new Date(Date.now() - 60000).toISOString();
      app.equipe.esperas = estado === 'pergunta' || estado === 'interrompido' ? ['+Obra', 'Orquestrador'].map((frente) => ({ chave: 'x' + frente, frente, em, mais: 0,
        texto: estado === 'pergunta' ? 'Posso pintar?' : '', parou: estado === 'interrompido' })) : [];
      document.dispatchEvent(new Event('visibilitychange')); return ['f' + obra.numero, 'orq' + (chefe.referencia || 0)]; })(%s)"""
    ONDE = """(() => { const todos = [...document.querySelectorAll('.ap-aberto, .ap-co, .ap-espera, .ap-parado, .ap-orq')].filter((no) => !(no.matches('.ap-espera') && no.closest('.ap-aberto')));
      return { onde: todos.map((no) => [(no.dataset.frente || no.dataset.chave || no.parentElement.dataset.chave).replace(/^[lw](?=f|orq)/, ''), no.closest('[data-sec]')?.dataset.sec || 'pe', no.matches('.ap-aberto')]),
        contas: [...document.querySelectorAll('.ap-rola > .ap-bloco')].filter((no) => ['pre', 'trab', 'par', 'orq'].includes(no.dataset.sec))
          .map((no) => [no.dataset.sec, Number(no.querySelector('.ap-sec small')?.textContent || 0), no.querySelectorAll('.ap-aberto, .ap-co, .ap-espera:not(.ap-aberto .ap-espera), .ap-orq').length]),
        pe: [Number(document.querySelector('.ap-linha-parados h3 small')?.textContent || 0), document.querySelectorAll('.ap-parado').length] }; })()"""

    def test_cada_um_uma_vez_so_em_todas_as_transicoes(self):
        self.web.js("document.querySelector('[data-foco=sorq]').click()")  # orquestradores à vista, para contar
        lugar = {"trabalhando": "trab", "parado": "parado", "pergunta": "pre", "interrompido": "parado"}
        for aberto in (True, False):
            for estado in ("trabalhando", "parado", "trabalhando", "pergunta", "trabalhando", "interrompido", "pergunta", "parado", "trabalhando"):
                chaves = self.web.js(self.ESTADO % json.dumps(estado))
                self.web.js("new Promise((fim) => setTimeout(fim, 250))")
                if estado == "trabalhando":
                    for chave in chaves:  # quem deve estar aberto está, e o contrário
                        self.web.js("""((k, abrir) => { const no = document.querySelector(`.ap-recolher[data-k="${k}"]`); if (no && (no.getAttribute('aria-expanded') === 'true') !== abrir) no.click(); })(%s, %s)""" % (json.dumps(chave), json.dumps(aberto)))
                v = self.web.js(self.ONDE)
                with self.subTest(aberto=aberto, estado=estado):
                    for i, chave in enumerate(chaves):
                        vistos = [(sec, abre) for k, sec, abre in v["onde"] if k == chave]
                        esperado = lugar[estado]
                        if esperado == "parado":
                            esperado = "orq" if i else "par" if aberto else "pe"
                        self.assertEqual(vistos, [(esperado, aberto)], chave)
                    for sec, conta, linhas in v["contas"]:
                        self.assertEqual(conta, linhas, sec)
                    self.assertEqual(v["pe"][0], v["pe"][1])

    def test_o_bloco_lido_nao_pula_quando_o_de_cima_para(self):
        self.largura(1100)
        self.web.esperar("document.querySelector('.ap-recolher[aria-expanded]')", "os coordenadores")
        self.web.js("[...document.querySelectorAll('.ap-co')].find((no) => no.textContent.includes('Pintura')).querySelector('.ap-recolher').click()")
        self.web.esperar("document.querySelectorAll('.ap-aberto').length === 2", "os dois abertos")
        self.equipe((1, 8), (1, 8))
        topo = "document.querySelectorAll('.ap-aberto')[%d].getBoundingClientRect().top - document.querySelector('.ap-rola').getBoundingClientRect().top"
        self.web.esperar("document.querySelectorAll('.ap-aberto').length === 2", "os dois abertos")
        self.web.js("""(() => { const c = app.equipe.dados.coordenadores, de = (f) => c.find((item) => item.frente === f);
          de('+Pintura').desenvolvedores = de('+Obra').desenvolvedores.map((dev, i) => ({ ...dev, numero: 41 + i, referencia: '$' + (41 + i) + '@casa', turno: true, fila: dev.fila.map((card) => ({ ...card, id: 'p' + card.id })) }));
          document.dispatchEvent(new Event('visibilitychange')); })()""")
        self.web.esperar("document.querySelectorAll('.ap-aberto')[1].querySelectorAll('.ap-tarefa').length >= 6", "a equipe da Pintura")
        # A Obra logo acima da vista, a Pintura no alto dela.
        self.web.js("document.querySelector('.ap-rola').scrollTop += %s" % (topo % 1))
        antes = self.web.js(topo % 1)
        self.assertLess(self.web.js("document.querySelectorAll('.ap-aberto')[0].getBoundingClientRect().bottom - document.querySelector('.ap-rola').getBoundingClientRect().top"), 60)
        self.parar("+Obra")
        self.web.esperar("document.querySelector('.ap-bloco[data-sec=par]')", "a Obra ir para Parados")
        pintura = "[...document.querySelectorAll('.ap-aberto')].find((no) => no.textContent.includes('Pintura')).getBoundingClientRect().top - document.querySelector('.ap-rola').getBoundingClientRect().top"
        self.assertAlmostEqual(self.web.js(pintura), antes, delta=2)

    def duas_equipes(self, largura):
        """Obra e Pintura abertas, duas pessoas com 9 cards em cada; na Obra também há fila sem dono."""
        self.largura(largura)
        self.web.esperar("document.querySelector('.ap-recolher[aria-expanded]')", "os coordenadores")
        self.web.js("[...document.querySelectorAll('.ap-co')].find((no) => no.textContent.includes('Pintura')).querySelector('.ap-recolher').click()")
        self.equipe((1, 8), (1, 8))
        self.web.js("""(() => { const c = app.equipe.dados.coordenadores, de = (f) => c.find((item) => item.frente === f), obra = de('+Obra');
          const copia = (card, p) => ({ ...card, id: p + card.id });
          de('+Pintura').desenvolvedores = obra.desenvolvedores.map((dev, i) => ({ ...dev, numero: 41 + i, referencia: '$' + (41 + i) + '@casa', turno: true, fila: dev.fila.map((card) => copia(card, 'p')) }));
          obra.filas_livres = [{ titulo: 'Fila', fila: obra.desenvolvedores[0].fila.map((card) => copia(card, 's')) }];
          document.dispatchEvent(new Event('visibilitychange')); })()""")
        self.web.esperar("document.querySelectorAll('.ap-aberto').length === 2 && document.querySelector('.ap-semdono')", "as duas equipes")

    def fica_no_lugar(self, seletor, acao):
        topo = "document.querySelector(%s).getBoundingClientRect().top" % json.dumps(seletor)
        antes = self.web.js(topo)
        acao(seletor)
        self.web.js("new Promise((fim) => setTimeout(fim, 250))")
        self.assertAlmostEqual(self.web.js(topo), antes, delta=2, msg=seletor)

    def pessoa(self, frente, qual):
        chave = self.web.js("'f' + app.equipe.dados.coordenadores.find((item) => item.frente === %s).numero" % json.dumps(frente))
        return ".ap-aberto[data-frente=%s] .ap-linhas > :nth-child(%d) .ap-mcab" % (chave, qual)

    def test_o_clicado_fica_no_lugar(self):
        self.duas_equipes(354)
        for qual in (1, 2):
            self.web.clicar(self.pessoa("+Pintura", qual))
        self.web.js("document.querySelector('.ap-rola').scrollTop = 0")
        self.fica_no_lugar(self.pessoa("+Obra", 2), self.web.clicar)

        def teclado(seletor):
            self.web.js("document.querySelector(%s).focus({ preventScroll: true })" % json.dumps(seletor))
            self.web.tecla("Enter")
        self.fica_no_lugar(self.pessoa("+Obra", 2), teclado)

    def test_sem_dono_fica_no_lugar(self):
        self.duas_equipes(1044)
        # Obra curta em cima: a Pintura é a que mais aparece, e o "Sem dono" clicado é o da Obra.
        self.web.js("""(() => { app.equipe.dados.coordenadores.find((item) => item.frente === '+Obra').desenvolvedores.forEach((dev) => { dev.fila = dev.fila.slice(0, 1); });
          document.dispatchEvent(new Event('visibilitychange')); })()""")
        self.web.esperar("document.querySelector('.ap-aberto').querySelectorAll('.ap-tarefa').length === 2", "a Obra curta")
        self.web.js("document.querySelector('.ap-rola').scrollTop = 0")
        self.fica_no_lugar(".ap-semdono", self.web.clicar)

    def test_conversas_acima_de_trabalhando_ficam_no_lugar(self):
        self.web.js("localStorage.setItem('yabook.agentes.ordem', 'pre,con,trab,outros,orq')")
        self.duas_equipes(1044)
        self.web.js("document.querySelector('.ap-rola').scrollTop = 0")
        self.fica_no_lugar("[data-foco=scon]", self.web.clicar)

    def test_o_aberto_continua_aberto_depois_de_recarregar(self):
        self.recarregar()
        self.web.esperar("document.querySelector('.ap-aberto')", "a Obra aberta")
        self.parar("+Obra")
        self.web.esperar("document.querySelector('.ap-bloco[data-sec=par] .ap-aberto')", "a Obra continuar aberta, em Parados")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-bloco[data-sec=par] .ap-nome')].map((no) => no.firstChild.textContent)"), ["Obra"])

    def test_o_foco_acompanha_quem_muda_de_secao(self):
        self.web.js("[...document.querySelectorAll('.ap-co')].find((no) => no.textContent.includes('Pintura')).querySelector('.ap-recolher').focus()")
        self.parar("+Pintura")
        self.web.esperar("document.activeElement.matches('.ap-parado') && document.activeElement.getAttribute('aria-label').startsWith('Pintura')", "o foco ir com a Pintura")

    def test_sem_escolha_o_que_abriu_sozinho_continua_aberto_ao_parar(self):
        self.web.js("""(() => { const de = (f) => app.equipe.dados.coordenadores.find((item) => item.frente === f);
          de('+Pintura').agente.turno = false; de('+Pintura').desenvolvedores = []; document.dispatchEvent(new Event('visibilitychange')); })()""")
        self.web.esperar("document.querySelectorAll('.ap-aberto').length === 1", "o único abrir")
        self.parar("+Obra")
        self.web.esperar("document.querySelector('.ap-bloco[data-sec=par] .ap-aberto')", "continuar aberto, em Parados")
        self.web.js("document.querySelector('.ap-bloco[data-sec=par] .ap-recolher').click()")
        self.web.esperar("!document.querySelector('.ap-aberto')", "fechar quando a pessoa fecha")

    def test_recado_sem_pergunta_nao_marca_a_pessoa(self):
        self.equipe((1, 0), (1, 0))
        self.web.js("""(() => { const d = app.equipe.dados.coordenadores.find((item) => item.frente === '+Obra').desenvolvedores;
          app.equipe.esperas = d.map((pessoa, i) => ({ chave: 'e' + i, frente: '+Obra', agente: pessoa.referencia, texto: ['Terminei a parede.', 'Posso pintar?'][i], em: new Date().toISOString(), mais: 0 }));
          document.dispatchEvent(new Event('visibilitychange')); })()""")
        self.web.esperar("document.querySelector('.ap-aberto .ap-equipe .ap-pausa')", "a marca de quem pergunta")
        self.assertEqual(self.web.js("document.querySelectorAll('.ap-aberto .ap-equipe .ap-pausa').length"), 1)

    def test_a_marca_do_aberto_ao_lado_fica_so_no_nome(self):
        self.web.js("document.querySelector('.ap-aberto .ap-recolher').click()")
        self.web.js("[...document.querySelectorAll('.ap-co')].find((no) => no.textContent.includes('Obra')).querySelector('[data-a=detalhe]').click()")
        self.web.esperar("document.querySelector('#pn-agentes [aria-current]')", "a marca")
        self.assertEqual(self.web.js("[...document.querySelectorAll('#pn-agentes [aria-current]')].map((no) => no.dataset.a)"), ["detalhe"])

    def test_toda_etapa_de_alguem_tem_a_sua_faixa(self):
        self.largura(1100)
        self.equipe((0, 1))
        self.web.js("""(() => { const obra = app.equipe.dados.coordenadores.find((item) => item.frente === '+Obra'), card = obra.desenvolvedores[0].fila[0];
          card.etapa = 'Backlog'; obra.filas_livres = []; obra.fila = [{ ...card, etapa: 'Fazendo', fazendo: true }];
          document.dispatchEvent(new Event('visibilitychange')); })()""")
        self.web.esperar("[...document.querySelectorAll('.ap-faixa')].some((no) => no.dataset.chave === 'fBacklog')", "a faixa Backlog")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ap-faixa')].map((no) => [no.dataset.chave, no.querySelector('h4 small').textContent, no.querySelectorAll('.ap-tarefa').length])"),
                         [["fFazendo", "1", 1], ["fBacklog", "1", 1]])  # o mesmo card nas duas filas

    def test_um_titulo_por_etapa_na_mesma_linha_para_todos(self):
        for largura, tela, tema in ((740, (1366, 630), "light"), (1100, (1920, 1080), "dark")):
            with self.subTest(largura=largura):
                self.largura(largura, tela)
                self.web.js("document.documentElement.dataset.theme = '%s'" % tema)
                self.equipe((6, 3), (4, 3), (1, 5))
                antes = self.web.js(self.FAIXAS)
                self.assertEqual((antes["colunas"], antes["cabecalhos"], antes["lado"]), (3, 0, 0))
                self.assertEqual([(f["nome"], f["altura"], f["abaixo"]) for f in antes["faixas"]], [("Fazendo", 0, True), ("Pronto para dev", 0, True)])
                self.assertEqual([f["cards"] for f in antes["faixas"]], [[3, 3, 1], [3, 3, 3]])
                self.assertEqual(antes["faixas"][0]["mais"], ["Mais 3", "Mais 1", ""])
                topo = "Math.round(document.querySelector('.ap-faixa h4').getBoundingClientRect().top)"
                inicio = self.web.js(topo)
                self.web.js("document.querySelector('.ap-alem').click()")
                aberta = self.web.js(self.FAIXAS)
                self.assertEqual((aberta["faixas"][0]["cards"], self.web.js(topo)), ([6, 4, 1], inicio))
                self.assertEqual(self.web.js("document.activeElement.textContent"), "Mostrar menos")
                self.web.js("document.querySelector('.ap-quadro').scrollTop = 200")
                presos = self.web.js("(() => { const q = document.querySelector('.ap-quadro').getBoundingClientRect(), c = document.querySelector('.ap-cabs').getBoundingClientRect(), t = document.querySelector('.ap-faixa h4').getBoundingClientRect(); return [Math.round(c.top - q.top), Math.round(t.top - c.bottom)]; })()")
                self.assertEqual(presos, [1, 0])
                self.assertEqual([f["altura"] for f in self.web.js(self.FAIXAS)["faixas"]], [0, 0])

    def test_uma_pessoa_so_usa_a_largura_toda_e_o_card_diz_de_quem_e(self):
        for largura in (400, 560, 740, 1100):
            with self.subTest(largura=largura):
                self.largura(largura, (1440, 900))
                self.equipe((5, 3))
                medida = self.web.js(self.FAIXAS)
                self.assertEqual((medida["colunas"], medida["lado"], [f["cards"] for f in medida["faixas"]]), (1, 0, [[5], [3]]))
                self.assertTrue(self.web.js("[...document.querySelectorAll('.ap-faixa')].every((faixa) => [...faixa.querySelectorAll('.ap-tarefa')].every((card) => card.getBoundingClientRect().top >= faixa.querySelector('h4').getBoundingClientRect().bottom - 1))"))
                self.assertTrue(self.web.js("document.querySelector('.ap-tarefa').textContent.includes(', de Desenvolvedor $21')"))

    def test_quem_nao_tem_fila_fica_na_linha_do_alto(self):
        self.largura(740, (1440, 900))
        self.equipe((1, 1), (0, 0))
        self.web.js("app.equipe.dados.coordenadores.find((item) => item.frente === '+Obra').desenvolvedores[1].turno = true; app.equipe.esperas = [{ chave: 'z', frente: '+Obra', agente: '$22@casa', texto: 'Posso?', pergunta: 'Posso?', em: new Date().toISOString(), mais: 0 }]; document.dispatchEvent(new Event('visibilitychange'))")
        self.assertRegex(self.web.texto(".ap-topo"), r"\$22 Desenvolvedor.*precisa de você")
        self.assertEqual(self.web.js("[document.querySelectorAll('.ap-pessoa').length, document.querySelector('.ap-sf .ap-chat').getAttribute('href')]"), [1, "claude://exemplo/1"])

    def test_a_roda_no_fim_do_bloco_continua_no_painel(self):
        self.largura(1100, (1920, 1080))
        self.equipe((20, 3), (1, 1))
        self.web.js("document.querySelector('.ap-alem').click(); document.querySelector('.ap-quadro').scrollTop = 1e6")
        x, y = self.web.js("(() => { const r = document.querySelector('.ap-quadro').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
        antes = self.web.js("document.querySelector('.ap-rola').scrollTop")
        for _ in range(3):
            self.web._mouse("mouseWheel", x, y, deltaX=0, deltaY=400)
        self.web.esperar("document.querySelector('.ap-rola').scrollTop > %d" % antes, "o painel rolar")

    AJUDANTES = """(() => { const obra = app.equipe.dados.coordenadores.find((item) => item.frente === '+Obra');
      const card = (n, titulo, etapa, mais) => ({ id: 'j' + n, numero: n, titulo, etapa, fazendo: etapa === 'Em andamento', ...mais });
      const um = card(71, 'Pintar o corredor', 'Em andamento'), dois = card(72, 'Trocar a fechadura', 'Em andamento'), tres = card(73, 'Conferir a pintura da sala', 'Testes');
      obra.desenvolvedores = []; obra.filas_livres = [];
      obra.fila = [um, card(74, 'Encerar o piso', 'Em andamento', { interrompido: true }), card(75, 'Comprar tinta', 'Backlog')];
      obra.agente.ajudantes = [{ tipo: '', cargo: 'Desenvolvedor', descricao: 'Pintura do corredor e fechadura', cards: [um, dois], sem_card: false, falha: false },
        { tipo: 'yabook:revisor-as-cegas', cargo: 'Revisor', descricao: 'Revisar a sala', cards: [tres], sem_card: false, falha: false },
        { tipo: '', cargo: '', descricao: 'Montar a estante', cards: [], sem_card: true, falha: false }, { tipo: 'Explore', cargo: 'Pesquisador', descricao: 'Achar o manual', cards: [], sem_card: false, falha: false }];
      document.dispatchEvent(new Event('visibilitychange')); })()"""

    def test_o_ajudante_aparece_com_o_card_e_so_quem_nao_tem_fica_sem_fila(self):
        for largura in (480, 1100):
            with self.subTest(largura=largura):
                self.largura(largura, (1920, 1080))
                self.web.js(self.AJUDANTES)
                self.web.ver("Pintar o corredor", ".ap-equipe") if largura > 480 else self.web.esperar("document.querySelectorAll('.ap-membro').length === 3", "uma linha por pessoa com card")
                alto = self.web.js("document.querySelector('.ap-aberto .ap-topo').innerText")
                self.assertEqual((alto.count("Sem fila"), alto.count("Sem card"), alto.count("Subagente"), alto.count("Pesquisador · subagente"), "Revisor" in alto), (1, 1, 1, 1, False))
                nomes = self.web.js("[...document.querySelectorAll('.ap-equipe :is(.ap-pessoa, .ap-membro) .ap-quem')].map((no) => no.firstChild.textContent)")
                self.assertEqual(nomes[:2], ["Desenvolvedor · subagente", "Revisor · subagente"])
                self.assertNotIn("Ajudante", self.web.texto("#pn-agentes"))
                self.assertIn("5 tarefas", self.web.js("document.querySelector('.ap-aberto .ap-soma').textContent"))  # o card do ajudante conta uma vez
                self.assertLessEqual(self.web.js("(() => { const no = document.querySelector('.ap-rola'); return no.scrollWidth - no.clientWidth; })()"), 0)
        cards = self.web.js("[...document.querySelectorAll('.ap-quadro .ap-tarefa')].map((no) => no.dataset.k)")
        self.assertEqual(sorted(cards), ["j71", "j72", "j73", "j74", "j75"])  # o que está com o ajudante sai da fila do coordenador
        self.assertEqual(self.web.js("""[...document.querySelectorAll('.ap-quadro .ap-faixa')].map((no) => [no.querySelector('h4').firstChild.nextSibling.textContent, [...no.querySelectorAll('.ap-tarefa')].map((card) => card.dataset.k)])"""),
                         [["Fazendo", ["j71", "j72"]], ["Interrompido", ["j74"]], ["Testes", ["j73"]], ["Backlog", ["j75"]]])
        self.assertEqual(self.web.erros, [])

    def test_o_subagente_retomado_sem_card_diz_isso(self):
        self.web.js(self.AJUDANTES.replace("sem_card: true", "sem_card: true, retomado: true").replace("'Montar a estante'", "''"))
        self.web.ver("Retomado sem dizer o card", ".ap-aberto .ap-topo")
        self.assertIn("Sem descrição do trabalho", self.web.js("[...document.querySelectorAll('.ap-topo [data-dica]')].map((no) => no.dataset.dica)"))

    # Concluídas: `chatRequest` conta os pedidos e responde o que o teste guardou em `window.feitas`.
    CONCLUIDAS = """(() => { const de = window.chatRequest; window.pedidos = [];
      window.chatRequest = (caminho, corpo) => { if (!caminho.includes('/concluidas/')) return de(caminho, corpo); pedidos.push(caminho); return window.feitas(); };
      const card = (n, horas) => ({ id: 'f' + n, numero: 100 + n, titulo: 'Tarefa feita ' + n, em: horas === null ? null : new Date(Date.now() - horas * 3600000).toISOString() });
      const muitas = Array.from({ length: 30 }, (_, n) => card(n, n / 4));
      window.resposta = { total: 32, grupos: [{ tipo: 'coordenador', numero: 58, referencia: '$58@casa', cards: [card(1, .25)] }, { tipo: 'desenvolvedor', numero: 8, referencia: '$8@casa', cargo: null, area: 'telas', cards: muitas },
        { tipo: 'subagente', cargo: 'Revisor', cards: [card(1, .25), card(2, .5)] }, { tipo: 'subagente', cargo: '', cards: [card(40, 50)] }, { tipo: 'sem', cargo: '', cards: [card(41, null)] }] };
      window.feitas = () => Promise.resolve(resposta); })()"""
    FEITAS = "[...document.querySelectorAll('.ap-feitas > section')].map((no) => [no.querySelector('h4 > span:not(.ap-cargo)').textContent, no.querySelector('h4 small').textContent, no.querySelectorAll('.ap-tarefa').length])"

    def test_concluidas_por_pessoa_so_leem_ao_abrir_e_nao_a_cada_atualizacao(self):
        self.web.js(self.CONCLUIDAS)
        chave = ".ap-aberto [data-a=feitas]"
        self.assertEqual(self.web.js("(() => { const no = document.querySelector('%s'); return [no.textContent, no.getAttribute('aria-expanded'), pedidos.length]; })()" % chave), ["Concluídas", "false", 0])
        self.web.js("document.querySelector('%s').focus()" % chave)
        self.web.tecla("Enter")
        self.web.ver("Sem registro", ".ap-feitas")
        self.assertEqual(self.web.js("(() => { const no = document.querySelector('%s'); return [no.textContent, no.getAttribute('aria-expanded'), document.activeElement === no, pedidos]; })()" % chave),
                         ["Concluídas32", "true", True, ["/api/tela-agentes/concluidas/%2458%40casa"]])
        self.assertEqual(self.web.js(self.FEITAS), [["%58 Coordenador", "1", 1], ["$8 Desenvolvedor · telas", "30", 5], ["Revisor · subagente", "2", 2], ["Subagente", "1", 1], ["Sem registro", "1", 1]])
        self.assertRegex(self.web.texto(".ap-feitas .ap-tarefa"), "@101 · há 15 min Tarefa feita 1")
        self.assertIn("sem data", self.web.texto(".ap-feitas > section:last-of-type"))
        for _ in range(3):
            self.web.js("document.dispatchEvent(new Event('visibilitychange'))")
        self.web.clicar(chave)
        self.assertEqual(self.web.js("[document.querySelector('.ap-feitas'), document.querySelector('%s').textContent]" % chave), [None, "Concluídas32"])
        self.web.clicar(chave)
        self.web.esperar("document.querySelectorAll('.ap-feitas > section').length === 5", "as concluídas voltarem")
        self.assertEqual(self.web.js("pedidos.length"), 1)

    def test_concluidas_mostram_mais_sem_pular_e_o_clique_abre_o_card(self):
        self.web.js(self.CONCLUIDAS)
        self.web.clicar(".ap-aberto [data-a=feitas]")
        self.web.ver("Sem registro", ".ap-feitas")
        self.web.js("document.querySelector('.ap-feitas .ap-alem').scrollIntoView({ block: 'center' })")
        quinta = "document.querySelectorAll('.ap-feitas > section:nth-of-type(2) .ap-tarefa')[4].getBoundingClientRect().top"
        antes = self.web.js(quinta)
        self.web.clicar(".ap-feitas .ap-alem")
        self.assertEqual(self.web.js("[document.querySelectorAll('.ap-feitas > section:nth-of-type(2) .ap-tarefa').length, document.activeElement.textContent]"), [25, "Mostrar mais"])
        self.assertAlmostEqual(self.web.js(quinta), antes, delta=2)
        self.web.clicar(".ap-feitas .ap-alem")
        self.assertEqual(self.web.js("[document.querySelectorAll('.ap-feitas > section:nth-of-type(2) .ap-tarefa').length, document.activeElement.textContent]"), [30, "Mostrar menos"])
        self.web.js("document.activeElement.click()")
        self.assertEqual(self.web.js(self.FEITAS)[1][2], 5)
        self.web.js("window.openTask = (id) => { window.aberto = id; }")
        self.web.js("document.querySelector('.ap-feitas .ap-tarefa').scrollIntoView({ block: 'center' })")
        self.web.clicar(".ap-feitas .ap-tarefa")
        self.assertEqual(self.web.js("window.aberto"), "f1")

    def test_concluidas_carregando_vazias_e_com_falha(self):
        self.web.js(self.CONCLUIDAS)
        self.web.js("window.feitas = () => new Promise((_, recusar) => { window.recusar = recusar; })")
        self.web.clicar(".ap-aberto [data-a=feitas]")
        self.web.ver("Lendo as concluídas", ".ap-feitas [aria-busy=true]")
        self.web.js("recusar(new Error('x'))")
        self.web.ver("Não foi possível ler as concluídas", ".ap-feitas [role=alert]")
        self.web.js("window.feitas = () => Promise.resolve({ total: 0, grupos: [] })")
        self.web.clicar(".ap-feitas button", "Tente de novo")
        self.web.ver("Nenhuma tarefa concluída por esta equipe ainda.", ".ap-feitas")
        self.assertEqual(self.web.js("[document.querySelector('.ap-feitas [role=alert]'), document.activeElement.dataset.a, pedidos.length]"), [None, "feitas", 2])

    def test_concluidas_sem_grupos_mostram_o_aviso_de_vazio(self):
        self.web.js(self.CONCLUIDAS)
        self.web.js("window.feitas = () => Promise.resolve({ total: 1, grupos: [] })")
        self.web.clicar(".ap-aberto [data-a=feitas]")
        self.web.ver("Nenhuma tarefa concluída por esta equipe ainda.", ".ap-feitas")

    def test_o_subagente_sem_cargo_tem_desenho_neutro(self):
        desenhos = self.web.js("""(() => { const de = (nome) => Paineis.cargo(nome, 'azul').innerHTML;
          return ['Desenvolvedor', 'Desenvolvedor · subagente', 'Subagente', 'Mestre de obras · subagente', 'Revisor · subagente', 'Revisor'].map(de); })()""")
        self.assertEqual((desenhos[0] == desenhos[1], desenhos[2] == desenhos[3], desenhos[2] != desenhos[0], desenhos[4] == desenhos[5]), (True, True, True, True))
        self.web.js(self.AJUDANTES)
        self.web.ver("Subagente", ".ap-aberto .ap-topo")
        neutro = "[...document.querySelectorAll('.ap-aberto .ap-sf')].find((no) => no.textContent.includes('Subagente')).querySelector('.ap-cargo').innerHTML"
        self.assertEqual(self.web.js(neutro), desenhos[2])

    def test_concluidas_cabem_em_toda_largura_e_o_texto_tem_contraste(self):
        contraste = """(() => { const no = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
          const luz = (cor, fundo) => { no.fillStyle = fundo || '#000'; no.fillRect(0, 0, 1, 1); no.fillStyle = cor; no.fillRect(0, 0, 1, 1); const [r, g, b] = [...no.getImageData(0, 0, 1, 1).data].map((v) => { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
          const fundo = (item) => { while (item && /, 0\\)$|transparent/.test(getComputedStyle(item).backgroundColor)) item = item.parentElement; return getComputedStyle(item).backgroundColor; };
          return Math.min(...[...document.querySelectorAll('.ap-feitas :is(h4 > span:not(.ap-cargo), small, .ref, .ap-tarefa > span, .ap-alem), [data-a=feitas]')].map((item) => { const a = luz(getComputedStyle(item).color), b = luz(fundo(item)); return (Math.max(a, b) + .05) / (Math.min(a, b) + .05); })); })()"""
        self.web.js(self.CONCLUIDAS)
        self.web.clicar(".ap-aberto [data-a=feitas]")
        self.web.ver("Sem registro", ".ap-feitas")
        for largura, tela in ((1100, (1920, 1080)), (480, (1920, 1080)), (700, (1366, 630)), (400, (1366, 630))):
            for tema in ("dark", "light"):
                with self.subTest(largura=largura, tela=tela, tema=tema):
                    self.web.js("document.documentElement.dataset.theme = '%s'" % tema)
                    self.largura(largura, tela)
                    self.assertLessEqual(self.web.js("(() => { const no = document.querySelector('.ap-rola'); return no.scrollWidth - no.clientWidth; })()"), 0)
                    self.assertGreaterEqual(self.web.js(contraste), 4.5)

    def test_detalhes_da_pessoa_com_o_teclado(self):
        self.largura(1100, (1920, 1080))
        self.equipe((1, 1), (1, 1))
        self.web.js("app.equipe.dados.coordenadores.find((item) => item.frente === '+Obra').desenvolvedores[0].ajudantes = [{ tipo: '', descricao: 'Conferir as medidas' }]; document.dispatchEvent(new Event('visibilitychange'))")
        self.assertIn("Conferir as medidas", self.web.js("document.querySelector('button.ap-eu').dataset.dica"))
        self.web.js("document.querySelector('button.ap-eu').focus()")
        self.web.tecla("Enter")
        self.web.ver("Conferir as medidas", "#painel")

    def test_o_quadro_ocupa_o_painel_abaixo_do_primeiro_coordenador(self):
        for largura, tela, modo in ((700, (1366, 630), "livre"), (1100, (1920, 1080), "livre"), (700, (1920, 1080), "dir")):
            with self.subTest(largura=largura, tela=tela, modo=modo):
                self.largura(largura, tela, modo)
                self.equipe((20, 3), (1, 1))
                espaco, altura, por = self.web.js("(() => { const q = document.querySelector('.ap-quadro'), no = q.closest('.ap-aberto'), rola = document.querySelector('.ap-rola'); q.querySelector('.ap-alem').click(); const base = rola.querySelector('.ap-aberto, .ap-co').getBoundingClientRect().top - rola.getBoundingClientRect().top + rola.scrollTop; return [Math.floor(rola.clientHeight - base - (q.getBoundingClientRect().top - no.getBoundingClientRect().top) - 26), q.offsetHeight, getComputedStyle(q).overflowY]; })()")
                baixo = self.web.js("document.querySelector('.ap-rola').clientHeight < 480")
                if baixo:  # painel baixo: o bloco cresce e quem rola é o painel
                    self.assertEqual((por, self.web.js("document.querySelector('.ap-quadro').classList.contains('baixo')")), ("visible", True))
                else:
                    self.assertEqual((altura, por), (max(320, espaco), "auto"))

    def test_falta_decidir_abre_a_lista_dos_cards_sem_plano(self):
        self.assertNotIn("Falta decidir", self.web.js("document.querySelector('.ap-topo').textContent"))
        self.web.js("app.equipe.dados.coordenadores[0].decidir = Array.from({ length: 8 }, (_, n) => ({ id: 'd' + n, numero: 300 + n, titulo: 'Card novo ' + n, etapa: 'Pronto para dev', fazendo: false })); document.dispatchEvent(new Event('visibilitychange'))")
        self.web.clicar("[data-chave=decidir]", "Falta decidir")
        lista = "[...document.querySelectorAll('.ap-soltos section')].map((no) => [no.querySelector('h4').textContent, no.querySelectorAll('.ap-tarefa').length])"
        self.assertEqual(self.web.js(lista), [["Pôr em um plano ou deixar para depois8", 6]])  # só ela: "Sem dono" continua fechado
        self.web.clicar(".ap-soltos .ap-alem")
        self.assertEqual(self.web.js(lista)[0][1], 8)
        self.web.clicar("[data-chave=semdono]")
        self.assertEqual(len(self.web.js(lista)), 3)
        self.web.clicar("[data-chave=decidir]")
        self.assertEqual(len(self.web.js(lista)), 2)

    def test_a_borda_de_baixo_aumenta_o_quadro_da_equipe(self):
        self.largura(740, (1366, 800))
        self.equipe((14, 9), (4, 3), (1, 5))
        quadro = "document.querySelector('.ap-quadro')"
        alto, meio = quadro + ".offsetHeight", "(() => { const no = document.querySelector('.ap-estica'); no.scrollIntoView({ block: 'center' }); const r = no.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()"
        antes = self.web.js(alto)
        self.web.js("document.querySelector('.ap-alem').click()")
        x, y = self.web.js(meio)
        self.web._mouse("mousePressed", x, y, button="left", clickCount=1)
        for passo in (20, 60, 100):
            self.web._mouse("mouseMoved", x, y - passo, button="left", buttons=1)
        self.web._mouse("mouseReleased", x, y - 100, button="left", clickCount=1)
        self.web.esperar("%s === %d" % (alto, antes - 100), "a altura seguir o mouse")
        self.assertEqual(self.web.js("document.querySelector('.ap-estica').getAttribute('aria-expanded')"), "false")  # puxar não é clicar
        self.web.js("document.dispatchEvent(new Event('visibilitychange')); document.querySelector('.ap-estica').focus()")
        self.web.tecla("ArrowDown")
        self.assertEqual(self.web.js(alto), antes - 52)
        self.web.clicar(".ap-estica")
        self.assertEqual(self.web.js("[%s.scrollHeight - %s.clientHeight, document.querySelectorAll('.ap-quadro .ap-tarefa').length, document.querySelectorAll('.ap-quadro .ap-alem').length]" % (quadro, quadro)), [0, 36, 0])
        self.assertEqual(json.loads(self.web.js("Object.values(localStorage).find((valor) => valor.includes('\"tudo\"'))")), {self.web.js("document.querySelector('.ap-estica').dataset.k"): dict(alto=antes - 52, tudo=True)})
        self.web.clicar(".ap-estica")
        self.assertTrue(self.web.js("(() => { const r = document.querySelector('.ap-aberto').getBoundingClientRect(), p = document.querySelector('.ap-rola').getBoundingClientRect(); return r.top >= p.top - 1 && r.top < p.bottom - 80; })()"))
        self.assertEqual(self.web.js(alto), antes - 52)  # volta à altura puxada
        self.recarregar()
        self.equipe((14, 9), (4, 3), (1, 5))
        self.assertEqual(self.web.js(alto), antes - 52)

    def test_sem_largura_cada_pessoa_e_uma_linha_e_quem_rola_e_o_painel(self):
        self.largura(400)
        self.equipe((6, 3), (4, 3), (1, 5))
        self.assertEqual(self.web.js("[document.querySelectorAll('.ap-quadro').length, document.querySelectorAll('.ap-membro').length, document.querySelectorAll('.ap-mlinha .ap-chat').length]"), [0, 3, 3])
        self.web.clicar(".ap-mcab", "$21")
        self.assertEqual(self.web.js("[document.querySelectorAll('.ap-membro.aberto .ap-tarefa').length, getComputedStyle(document.querySelector('.ap-membro.aberto .ap-fila')).overflowY]"), [9, "visible"])

    def test_colunas_seguem_a_largura_do_painel(self):
        for largura, colunas in ((400, 0), (640, 0), (740, 3), (1100, 3)):
            with self.subTest(largura=largura):
                self.largura(largura, (1440, 900))
                self.equipe((1, 1), (1, 1), (1, 1))
                self.assertEqual(self.web.js("[document.querySelectorAll('.ap-pessoa').length, document.querySelectorAll('.ap-membro').length]"), [colunas, 0 if colunas else 3])
                self.assertEqual(self.web.js("(() => { const lista = document.querySelector('.ap-rola'); return lista.scrollWidth - lista.clientWidth; })()"), 0)

    def test_pesos_de_letra_valem_sobre_a_regra_geral(self):
        pesos = {".pn-nome": "600", ".ap-nome": "600", ".ap-dono b": "600", ".ap-sec > button": "500", ".ap-nome small:not(.ap-soma), .ap-sec small": "400", ".ap-janela b": "400"}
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
          const no = window.foraNo, botao = [...no.querySelectorAll(".ap-co [data-a=abrir]")].find((item) => item.textContent.includes("Pintura"));
          botao.click();
          return [botao.ownerDocument === no.ownerDocument, no.querySelectorAll(".ap-aberto").length, document.querySelectorAll("#pn-agentes .ap-aberto").length];
        })()"""), [True, 2, 1])
        self.web.js("document.querySelector('iframe').remove()")

    def test_em_painel_baixo_saem_as_contas_e_cabe_um_agente_inteiro(self):
        cabem = """(() => { const r = document.querySelector('#pn-agentes .ap-rola').getBoundingClientRect();
          return [...document.querySelectorAll('#pn-agentes :is(.ap-co, .ap-espera)')].filter((item) => { const c = item.getBoundingClientRect(); return c.height && c.top >= r.top && c.bottom <= r.bottom; }).length; })()"""
        contas = "getComputedStyle(document.querySelector('#pn-agentes .ap-uso')).display"
        self.assertNotEqual(self.web.js(contas), "none")
        for altura, esperado in ((300, "none"), (640, "block")):
            self.web.js("(() => { document.getElementById('pn-agentes').style.height = '%dpx'; })()" % altura)
            self.web.esperar("%s === '%s'" % (contas, esperado), "as contas em %d px" % altura)
        for altura in (300, 223):
            self.web.js("(() => { document.getElementById('pn-agentes').style.height = '%dpx'; })()" % altura)
            self.web.esperar("%s === 'none'" % contas, "as contas saírem")
            self.assertGreaterEqual(self.web.js(cabem), 1, altura)

    # A janela própria
    def soltar(self, painel="agentes"):
        self.addCleanup(self.web.js, "documentPictureInPicture?.window?.close()")
        self.web.clicar("#pn-%s [data-mais]" % painel)
        self.web.clicar("#pn-%s .pn-menu button" % painel, "Abrir em janela própria")
        self.web.esperar("%s?.document.getElementById('pn-%s')" % (ABRIU, painel), "o painel ir para a janela")

    def janela(self):
        janela = self.web.janela()
        self.addCleanup(janela.fechar)
        return janela

    def test_o_painel_vai_para_a_janela_e_volta_ao_fechar_ela(self):
        self.web.clicar("#pn-agentes [data-modo=dir]")
        self.soltar()
        janela = self.janela()
        janela.ver("Fazendo", "#pn-agentes .ap-aberto")  # o que estava aberto continua aberto
        self.assertEqual(self.web.js("[document.getElementById('pn-agentes'), document.querySelector('.area-trabalho').style.marginRight]"), [None, ""])
        self.assertEqual(self.web.js("[%s.agentes.modo, %s.agentes.antes, document.querySelector('.pn-atalho').getAttribute('aria-pressed')]" % (MESA, MESA)), ["fora", "dir", "true"])
        self.assertEqual(janela.js("(() => { const r = document.getElementById('pn-agentes').getBoundingClientRect(); return [r.left, r.top, r.width === innerWidth, r.height === innerHeight]; })()"), [0, 0, True, True])
        self.assertEqual(janela.js("['.pn-alca', '.pn-onde', '.pn-borda'].map((item) => getComputedStyle(document.querySelector(item)).display)"), ["none"] * 3)
        # O tema é o da aba, na abertura e na troca.
        fundo = "getComputedStyle(document.querySelector('.pn')).backgroundColor"
        for tema in ("dark", "light"):
            self.web.js("Object.assign(document.documentElement.dataset, { theme: '%s', palette: 'verde' })" % tema)
            janela.esperar("document.documentElement.dataset.theme === '%s'" % tema, "o tema chegar")
            self.web.esperar("%s === %s.getComputedStyle(%s.document.querySelector('.pn')).backgroundColor" % ("'%s'" % janela.js(fundo), ABRIU, ABRIU), "a mesma cor")
            self.assertEqual(janela.js("document.documentElement.dataset.palette"), "verde")
        self.web.js("%s.close()" % ABRIU)
        self.web.esperar("document.getElementById('pn-agentes')?.dataset.onde === 'fixo'", "o painel voltar ao lado direito")
        self.assertEqual(self.web.js("[%s.agentes.modo, %s.agentes.aberto, document.querySelector('.area-trabalho').style.marginRight, document.querySelectorAll('#pn-agentes .ap-aberto').length]" % (MESA, MESA)),
                         ["dir", True, "400px", 1])

    def test_dentro_da_janela_menu_dica_foco_busca_e_esc(self):
        self.soltar()
        janela = self.janela()
        janela.clicar("#pn-agentes [data-mais]")
        self.assertEqual(janela.js("[...document.querySelectorAll('.pn-menu button')].map((item) => item.textContent)"), ["Voltar para o Tasks", "Voltar tudo ao padrão"])
        self.assertEqual(janela.js("document.activeElement.textContent"), "Voltar para o Tasks")
        janela.clicar(".ap-cab h3", "Trabalhando")  # clique fora fecha o menu
        janela.esperar("document.querySelector('.pn-menu').hidden", "o menu fechar")
        janela.js("document.querySelector('.ap-co button').focus({ focusVisible: true })")
        janela.esperar("!document.querySelector('.ap-dica').hidden", "a dica aparecer")
        janela.tecla("/")
        janela.esperar("document.activeElement.type === 'search'", "a busca abrir")
        janela.tecla("Escape")
        janela.esperar("document.querySelector('.ap-busca').hidden", "a busca fechar antes do painel")
        janela.js("document.getElementById('pn-agentes').focus()")
        janela.js("setTimeout(() => document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })))")
        self.web.esperar("document.getElementById('pn-agentes')?.hidden && !%s" % ABRIU, "o painel fechar e a janela com ele")
        self.assertEqual(self.web.js("[%s.agentes.modo, %s.agentes.aberto]" % (MESA, MESA)), ["livre", False])

    def test_o_segundo_painel_entra_na_mesma_janela_e_o_tamanho_so_vale_com_um(self):
        self.soltar()
        janela = self.janela()
        janela.chamar("Emulation.setDeviceMetricsOverride", width=520, height=700, deviceScaleFactor=1, mobile=False)
        self.web.esperar("%s.agentes.jl === 520 && %s.agentes.ja === 700" % (MESA, MESA), "guardar o tamanho da janela")
        self.web.clicar(".pn-atalho", "Decisões")
        self.soltar("decisoes")
        caixas = "[...document.querySelectorAll('.pn')].map((item) => { const r = item.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(Math.round); })"
        (em_cima, embaixo) = janela.js(caixas)  # um embaixo do outro, meio a meio
        self.assertEqual([em_cima[0], embaixo[0], em_cima[2], embaixo[2], em_cima[1], embaixo[1]], [0, 0, 520, 520, 0, em_cima[3]])
        self.assertAlmostEqual(em_cima[3], embaixo[3], delta=1)
        janela.chamar("Emulation.setDeviceMetricsOverride", width=800, height=600, deviceScaleFactor=1, mobile=False)
        janela.esperar("innerWidth === 800", "a largura nova")
        esquerda, direita = janela.js(caixas)  # lado a lado, meio a meio
        self.assertEqual([esquerda[0], esquerda[1], direita[1], direita[0], esquerda[3], direita[3]], [0, 0, 0, esquerda[2], 600, 600])
        self.assertAlmostEqual(esquerda[2], direita[2], delta=1)
        self.assertEqual(self.web.js("[%s.agentes.jl, %s.decisoes.jl ?? null]" % (MESA, MESA)), [520, None])
        # "\" na aba não mexe no que está na janela; o menu traz um de volta e o outro fica.
        self.web.tecla("\\")
        self.assertEqual(janela.js("document.querySelectorAll('.pn:not([hidden])').length"), 2)
        janela.clicar("#pn-decisoes [data-mais]")
        janela.clicar("#pn-decisoes .pn-menu button", "Voltar para o Tasks")
        self.web.esperar("document.getElementById('pn-decisoes')?.dataset.onde === 'livre'", "as Decisões voltarem")
        self.assertEqual(self.web.js("[...%s.document.querySelectorAll('.pn')].map((item) => item.id)" % ABRIU), ["pn-agentes"])
        janela.clicar("#pn-agentes [data-fechar]")
        self.web.esperar("!%s" % ABRIU, "a janela fechar com o último painel")

    def test_o_que_volta_da_janela_aparece_e_os_ocultos_continuam_ocultos(self):
        self.web.clicar(".pn-atalho", "Decisões")
        self.soltar("decisoes")
        janela = self.janela()
        self.web.tecla("\\")  # oculta o que está na aba: os Agentes
        self.web.esperar("document.getElementById('pn-agentes').hidden", "os Agentes ocultos")
        janela.clicar("#pn-decisoes [data-mais]")
        janela.clicar("#pn-decisoes .pn-menu button", "Voltar para o Tasks")
        self.web.esperar("document.getElementById('pn-decisoes')?.checkVisibility()", "as Decisões voltarem à vista")
        self.assertTrue(self.web.js("document.getElementById('pn-agentes').hidden"))
        self.assertEqual(self.web.js("[...document.querySelectorAll('.pn-olho')].find((no) => no.checkVisibility()).textContent"), "Mostrar painéis1")

    def test_recarregar_devolve_o_painel_ao_modo_de_antes(self):
        self.web.clicar("#pn-agentes [data-modo=esq]")
        self.soltar()
        self.recarregar()
        self.web.esperar("document.getElementById('pn-agentes').dataset.onde === 'fixo'", "o painel voltar")
        self.assertEqual(self.web.js("[document.getElementById('pn-agentes').dataset.lado, Boolean(%s)]" % ABRIU), ["esq", False])

    def test_atualiza_com_a_aba_escondida_e_o_link_sai_pela_aba(self):
        self.soltar()
        janela = self.janela()
        self.web.js("Object.defineProperty(document, 'hidden', { configurable: true, get: () => true })")
        self.addCleanup(self.web.js, "delete document.hidden")
        self.web.js("window.abertos = []; document.addEventListener('click', (e) => { const link = e.target.closest?.('a[href^=\"claude:\"]'); if (link) { e.preventDefault(); window.abertos.push(link.getAttribute('href')); } }, true)")
        janela.clicar(".ap-espera button", "Jardim")
        self.web.esperar("window.abertos.length === 1", "a aba do Tasks seguir o link")
        self.assertEqual(self.web.js("window.abertos"), ["claude://exemplo/56"])
        self.assertTrue(self.web.js("Boolean(%s)" % ABRIU))
        self.web.js("app.equipe.esperas = []; app.equipe.em = 0")
        janela.js("document.dispatchEvent(new Event('visibilitychange'))")
        janela.esperar("!document.querySelector('.ap-espera')", "a leitura nova aparecer")

    def test_chrome_recusou_o_painel_fica_e_avisa(self):
        self.web.js("documentPictureInPicture.requestWindow = () => Promise.reject(new DOMException('negado', 'NotAllowedError'))")
        caixa = self.web.js(CAIXA % "agentes")
        self.web.clicar("#pn-agentes [data-mais]")
        self.web.clicar("#pn-agentes .pn-menu button", "Abrir em janela própria")
        self.web.ver("O Chrome não abriu a janela", ".pn-recado")
        self.assertEqual(self.web.js(CAIXA % "agentes"), caixa)
        self.assertEqual(self.web.js("%s.agentes.modo" % MESA), "livre")

    def test_dentro_de_outra_pagina_a_opcao_nao_aparece(self):
        # Como na aba do VS Code: o navegador tem o recurso, mas só a página de fora pode usar.
        self.web.js("""new Promise((fim) => { const quadro = document.createElement('iframe'); quadro.style.cssText = 'position:fixed;inset:0;width:1400px;height:800px;z-index:9999'; quadro.onload = fim; quadro.src = location.href; document.body.append(quadro); }).then(() => 0)""")
        self.addCleanup(self.web.js, "document.querySelector('body > iframe')?.remove()")
        dentro = "document.querySelector('body > iframe').contentDocument"
        self.web.esperar("%s?.querySelector('#pn-agentes [data-mais]')?.checkVisibility()" % dentro, "o painel dentro da outra página")
        self.web.js("%s.querySelector('#pn-agentes [data-mais]').click()" % dentro)
        menu = self.web.js("%s.querySelector('#pn-agentes .pn-menu').textContent" % dentro)
        self.assertIn("Voltar tudo ao padrão", menu)
        self.assertNotIn("janela própria", menu)

    def test_o_recado_de_cada_lugar_some_sozinho(self):
        # Um relógio só deixava preso o recado do outro lugar.
        self.soltar()
        self.web.js("app.avisoEm = document; dispatchEvent(new CustomEvent('mesa:abrir', { detail: { id: 'decisoes', foco: 'nao-existe' } })); 0")
        self.web.esperar("document.querySelector('.pn-recado.visivel')", "o recado na aba")
        self.web.clicar("#pn-decisoes [data-mais]")
        self.web.clicar("#pn-decisoes .pn-menu button", "Abrir em janela própria")
        self.web.esperar("%s.document.getElementById('pn-decisoes')" % ABRIU, "as Decisões irem para a janela")
        self.web.js("dispatchEvent(new CustomEvent('mesa:abrir', { detail: { id: 'decisoes', foco: 'nao-existe-2' } })); 0")
        self.web.esperar("%s.document.querySelector('.pn-recado.visivel')" % ABRIU, "o recado na janela")
        self.web.esperar("[document, %s.document].every((doc) => !doc.querySelector('.pn-recado.visivel'))" % ABRIU, "os dois sumirem", 9)

    def test_sem_o_recurso_a_opcao_nao_aparece(self):
        self.web.js("Object.defineProperty(window, 'documentPictureInPicture', { configurable: true, value: undefined }); 0")
        self.addCleanup(self.web.js, "delete window.documentPictureInPicture")
        self.web.clicar("#pn-agentes [data-mais]")
        self.assertNotIn("janela própria", self.web.js("document.querySelector('#pn-agentes .pn-menu').textContent"))


if __name__ == "__main__":
    unittest.main()
