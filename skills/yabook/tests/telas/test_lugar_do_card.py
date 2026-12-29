"""O card aberto ao lado dos painéis (@1189): o lado, a largura e o que não se perde quando um painel muda, com dados inventados.

    python -m unittest discover -s skills/yabook/tests/telas -p test_lugar_do_card.py
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from exemplo import Exemplo
from navegador import Navegador, encontrar
from test_paineis import AGENTES

# Os cards da lista de Agentes abrem um card que existe no quadro de exemplo.
LISTA = AGENTES.replace('id: "c" + n', "id: n < 20 ? app.estado.tarefas.find((item) => item.titulo === 'Trocar a vitrine').id : 'c' + n")
MEDIDA = """(() => {
  const caixa = (no) => { const r = no.getBoundingClientRect(); return [r.left, r.right].map(Math.round); };
  const card = document.getElementById('painel'), corpo = [...card.querySelectorAll('*')].filter((no) => no.checkVisibility() && no.clientWidth && !no.closest('svg'));
  return { card: caixa(card), nav: caixa(document.querySelector('.navegacao'))[1], paineis: [...document.querySelectorAll('.pn:not([hidden])')].map(caixa), colunas: getComputedStyle(card.querySelector('.painel-colunas')).gridTemplateColumns.split(' ').length,
    vazou: corpo.filter((no) => no.scrollWidth > no.clientWidth + 1 && getComputedStyle(no).overflowX === 'visible' && getComputedStyle(no).display !== 'inline').map((no) => no.className + ':' + no.textContent.slice(0, 40)),
    cortado: corpo.filter((no) => no.getBoundingClientRect().right > card.getBoundingClientRect().right + 1).length, lateral: card.scrollWidth - card.clientWidth,
    fechar: (() => { const r = card.querySelector('[aria-label="Fechar painel"]').getBoundingClientRect(); return card.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)); })() };
})()"""
PARADO = "document.getElementById('painel').getAnimations().length === 0 && document.querySelector('#painel.aberto .painel-colunas')"


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class LugarDoCardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = Navegador()
        cls.addClassCleanup(cls.web.fechar)
        cls.fotos = os.environ.get("YABOOK_TELAS_IMAGENS")

    def setUp(self):
        base = Exemplo()
        self.base = base.__enter__()
        self.addCleanup(base.__exit__, None, None, None)
        self.addCleanup(self.web.abrir, "about:blank")
        self.web.erros.clear()

    def tearDown(self):
        if not self._outcome.success:
            destino = Path(self.fotos or tempfile.mkdtemp(prefix="yabook-telas-falha-")) / ("falha-%s.png" % self._testMethodName)
            self.web.imagem(destino)
            print("\nImagem da falha: %s" % destino)
        else:
            self.assertEqual(self.web.erros, [], "o navegador registrou erros")

    def carregar(self, tamanho=(1920, 1080), tema="dark", agentes="dir", mais="", largura=None):
        """`agentes` e `mais` ("esq", "dir" ou "") põem o painel Agentes e um segundo painel fixos num lado."""
        self.web.tamanho(*tamanho)
        self.web.abrir(self.base.url)
        self.web.js("localStorage.clear(); localStorage['yabook.tema'] = %s" % json.dumps(tema))
        if largura:
            self.web.js("localStorage['yabook.card.largura'] = '%d'" % largura)
        self.recarregar()
        for painel, lado in (("agentes", agentes), ("outro", mais)):
            if lado:
                self.web.js("Paineis.mesa.abrir('%s', { modo: '%s' })" % (painel, lado))

    def recarregar(self):
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.web.js(LISTA)
        self.web.js("""Paineis.mesa.painel({ id: "outro", nome: "Outro", montar(no) { const botao = document.createElement("button"); botao.id = "do-outro"; botao.textContent = "Card";
            botao.onclick = () => openTask(app.estado.tarefas.find((item) => item.titulo === "Trocar a vitrine").id); no.append(botao); } })""")
        self.web.js("Paineis.mesa.lista().forEach(({ id, visivel }) => { if (visivel) { Paineis.mesa.fechar(id); Paineis.mesa.abrir(id); } })")

    def do_quadro(self):
        self.web.js("openTask(app.estado.tarefas.find((item) => item.titulo === 'Trocar a vitrine').id)")
        return self.medir()

    def expandir(self, nome):
        if not self.web.js("[...document.querySelectorAll('#pn-agentes .ap-titulo')].some((no) => no.textContent.includes(%s))" % json.dumps(nome)):
            self.web.clicar("#pn-agentes .ap-co button[data-a=abrir]", nome)

    def da_lista(self):
        """Pela lista de Agentes, como a pessoa: a frente, quem trabalha nela e um card da fila."""
        self.expandir("Obra")
        if not self.web.js("Boolean(document.querySelector('#pn-agentes .ap-tarefa'))"):
            self.web.clicar("#pn-agentes .ap-mcab")
        self.web.clicar("#pn-agentes .ap-tarefa")
        return self.medir()

    def medir(self):
        self.web.esperar(PARADO, "o card parar")
        return self.web.js(MEDIDA)

    def largura(self):
        return self.web.js("document.getElementById('painel').offsetWidth")

    def guardada(self, tipo="card"):
        return self.web.js("localStorage['yabook.%s.largura'] || null" % tipo)

    def puxar(self, distancia):
        x = self.web.js("document.getElementById('painel-borda').getBoundingClientRect().left + 4")
        self.web._mouse("mouseMoved", x, 300)
        self.web._mouse("mousePressed", x, 300, button="left", clickCount=1)
        for passo in range(1, 6):
            self.web._mouse("mouseMoved", x + distancia * passo / 5, 300, button="left", buttons=1)
        self.web._mouse("mouseReleased", x + distancia, 300, button="left", clickCount=1)

    def inteiro(self, medida, onde):
        self.assertEqual((medida["vazou"], medida["cortado"], medida["lateral"], medida["fechar"]), ([], 0, 0, True), onde)

    # Lado
    def test_abre_do_lado_oposto_sem_cobrir_agentes(self):
        for tamanho in ((1920, 1080), (1366, 630)):
            for tema in ("dark", "light"):
                for lado in ("dir", "esq"):
                    onde = "%d %s agentes %s" % (tamanho[0], tema, lado)
                    with self.subTest(onde):
                        self.carregar(tamanho, tema, lado)
                        medida = self.da_lista()
                        [painel] = medida["paineis"]
                        self.inteiro(medida, onde)
                        if lado == "dir":
                            self.assertEqual(medida["card"][0], medida["nav"])
                            self.assertLessEqual(medida["card"][1], painel[0])
                        else:
                            self.assertEqual(medida["card"][1], tamanho[0])
                            self.assertGreaterEqual(medida["card"][0], painel[1])
                        if self.fotos:
                            self.web.imagem(Path(self.fotos) / ("card-%d-%s-agentes-%s.png" % (tamanho[0], "escuro" if tema == "dark" else "claro", lado)))

    def test_sem_painel_ou_com_eles_desligados_abre_como_antes(self):
        self.carregar(agentes="")
        self.assertEqual(self.do_quadro()["card"], [980, 1920])
        self.web.js("setPref('paineis', 'nao')")
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.assertEqual(self.do_quadro()["card"], [980, 1920])
        self.puxar(-100)
        self.assertEqual((self.largura(), self.guardada()), (1040, "1040"))

    def test_com_paineis_nos_dois_lados_vale_de_onde_veio_o_clique(self):
        self.carregar(agentes="dir", mais="esq")
        self.web.clicar("#do-outro")
        medida = self.medir()
        self.assertEqual(self.web.js("document.getElementById('painel').dataset.lado"), "dir")
        self.assertGreaterEqual(medida["card"][0], min(fim for _, fim in medida["paineis"]))
        self.assertEqual(medida["card"][1], 1920)  # por cima do painel que já estava daquele lado
        self.web.clicar("#painel [aria-label='Fechar painel']")
        self.web.esperar("document.getElementById('painel').hidden", "o card fechar")
        self.web.clicar(".card", "Trocar a vitrine")
        self.medir()
        self.assertEqual(self.web.js("document.getElementById('painel').dataset.lado"), "esq")  # do Quadro, o oposto ao de Agentes

    def test_fica_por_cima_do_painel_do_proprio_lado_e_nunca_o_do_clique(self):
        self.carregar((1366, 630))
        self.web.js("(() => { const mesa = JSON.parse(localStorage['yabook.mesa']); mesa.p.outro = { aberto: true, modo: 'livre', x: 260, y: 130, l: 440, a: 400 }; mesa.ordem.unshift('outro');"
                    " localStorage['yabook.mesa'] = JSON.stringify(mesa); })()")
        self.recarregar()
        medida = self.da_lista()
        esquerdo, direito = sorted(medida["paineis"])
        self.inteiro(medida, "por cima de outro")
        self.assertEqual(medida["card"][0], medida["nav"])  # passa por cima do painel da esquerda
        self.assertLess(medida["card"][0], esquerdo[1])
        self.assertLessEqual(medida["card"][1], direito[0])

    def test_painel_solto_conta_pelo_lado_em_que_esta(self):
        for x, lado in ((700, "dir"), (1300, "esq")):
            with self.subTest(x=x):
                self.carregar(agentes="livre")
                self.web.js("(() => { const mesa = JSON.parse(localStorage['yabook.mesa']); Object.assign(mesa.p.agentes, { x: %d, y: 130, l: 400, a: 500 }); localStorage['yabook.mesa'] = JSON.stringify(mesa); })()" % x)
                self.web.abrir("about:blank")
                self.web.abrir(self.base.url)
                self.web.ver("Trocar a vitrine")
                medida = self.do_quadro()
                self.assertEqual(self.web.js("document.getElementById('painel').dataset.lado"), lado)
                [painel] = medida["paineis"]
                self.assertTrue(medida["card"][0] >= painel[1] or medida["card"][1] <= painel[0], medida)

    # Largura
    def test_mudar_a_largura_com_o_mouse_as_setas_e_voltar_ao_padrao(self):
        self.carregar()
        self.da_lista()
        self.assertEqual((self.largura(), self.guardada()), (940, None))
        self.puxar(-240)
        self.assertEqual((self.largura(), self.guardada()), (700, "700"))
        self.web.js("document.getElementById('painel-borda').focus()")
        self.web.tecla("ArrowRight")
        self.web.tecla("ArrowLeft", shift=True)
        self.assertEqual((self.largura(), self.guardada()), (636, "636"))
        self.puxar(-900)
        self.inteiro(self.medir(), "a menor largura")
        if self.fotos:
            self.web.imagem(Path(self.fotos) / "card-1920-escuro-menor-largura.png")
        self.assertEqual((self.largura(), self.guardada()), (380, "380"))
        x = self.web.js("document.getElementById('painel-borda').getBoundingClientRect().left + 4")
        for vez in (1, 2):
            self.web._mouse("mousePressed", x, 300, button="left", clickCount=vez)
            self.web._mouse("mouseReleased", x, 300, button="left", clickCount=vez)
        self.assertEqual((self.largura(), self.guardada()), (940, None))
        # Agentes na esquerda: a borda solta é a da esquerda, e puxar para lá alarga.
        self.web.js("Paineis.mesa.definirModo('agentes', 'esq')")
        self.puxar(-60)
        self.assertEqual((self.largura(), self.guardada()), (1000, "1000"))

    def test_a_falta_de_espaco_nao_muda_o_que_a_pessoa_escolheu(self):
        self.carregar((1366, 630), largura=900)
        self.da_lista()
        cortada = self.largura()
        self.assertLess(cortada, 900)
        self.web.js("document.getElementById('painel-borda').focus()")
        self.web.tecla("ArrowRight")  # já está no limite
        self.assertEqual((self.largura(), self.guardada()), (cortada, "900"))
        self.web.tamanho(1920, 1080)
        self.web.esperar("document.getElementById('painel').offsetWidth === 900", "a largura escolhida voltar")

    def test_sem_espaco_cobre_a_borda_do_painel_e_nao_o_empurra(self):
        self.carregar((900, 700), agentes="dir")
        antes = self.web.js("document.getElementById('pn-agentes').getBoundingClientRect().left")
        medida = self.da_lista()
        self.inteiro(medida, "janela pequena")
        self.assertGreaterEqual(medida["card"][1] - medida["card"][0], 380)
        self.assertEqual(self.web.js("document.getElementById('pn-agentes').getBoundingClientRect().left"), antes)

    # Detalhes do coordenador, uso e recados: a mesma folha
    def titulo(self):
        self.web.esperar("document.getElementById('painel').getAnimations().length === 0 && document.querySelector('#painel.aberto #painel-titulo')", "a folha parar")
        return self.web.texto("#painel-titulo")

    def fechada(self, motivo):
        self.web.esperar("document.getElementById('painel').hidden", motivo)

    def detalhes(self, nome="Obra"):
        self.expandir(nome)
        self.web.clicar("#pn-agentes .ap-titulo", nome)
        return self.titulo()

    def test_detalhes_abrem_do_lado_oposto_e_o_fundo_continua_clicavel(self):
        for tamanho, tema, lado in (((1920, 1080), "dark", "dir"), ((1920, 1080), "light", "esq"), ((1366, 630), "light", "dir"), ((1366, 630), "dark", "esq")):
            with self.subTest(tamanho=tamanho, lado=lado):
                self.carregar(tamanho, tema, lado)
                self.assertIn("Obra", self.detalhes())
                folha, painel, sombra, vazou = self.web.js("""(() => { const caixa = (id) => { const r = document.getElementById(id).getBoundingClientRect(); return [r.left, r.right]; }, no = document.getElementById('painel');
                  return [caixa('painel'), caixa('pn-agentes'), getComputedStyle(no).boxShadow, no.scrollWidth - no.clientWidth]; })()""")
                self.assertTrue(folha[1] <= painel[0] if lado == "dir" else folha[0] >= painel[1], (folha, painel))
                self.assertEqual((folha[1] - folha[0], vazou), (500, 0))
                self.assertNotIn("9999", sombra)
                if self.fotos:
                    self.web.imagem(Path(self.fotos) / ("detalhes-%d-%s-agentes-%s.png" % (tamanho[0], "escuro" if tema == "dark" else "claro", lado)))
                self.assertEqual(self.web.js("(() => { const r = document.getElementById('painel').getBoundingClientRect(), x = %s; return Boolean(document.elementFromPoint(x, innerHeight / 2).closest('.conteudo')); })()"
                                             % ("r.right + 60" if lado == "dir" else "r.left - 60")), True)
                if tamanho[0] == 1920:
                    self.web.clicar(".card", "Trocar a vitrine")  # um clique só, sem fechar antes
                    self.medir()

    def test_o_mesmo_nome_fecha_outro_troca_e_esc_devolve_o_foco(self):
        self.carregar()
        self.detalhes()
        self.web.clicar("#pn-agentes .ap-titulo .agt-icone", None)  # o ícone faz o mesmo que o nome
        self.fechada("o mesmo nome fechar")
        self.detalhes()
        self.assertIn("Pintura", self.detalhes("Pintura"))
        self.assertEqual(self.web.js("document.querySelectorAll('.painel:not([hidden])').length"), 1)
        self.web.tecla("Escape")
        self.fechada("Esc fechar")
        self.assertIn("Pintura", self.web.js("document.activeElement.closest('.ap-titulo')?.textContent || ''"))

    def test_card_aberto_dos_detalhes_tem_voltar(self):
        self.carregar((1366, 630))
        self.web.js("app.equipe.dados.coordenadores[0].desenvolvedores[0].card = null; app.equipe.dados.coordenadores[0].fila = app.equipe.dados.coordenadores[0].filas_livres[1].fila; Paineis.mesa.fechar('agentes'); Paineis.mesa.abrir('agentes')")
        self.detalhes()
        self.web.clicar("#painel button", "Ver todas")
        self.web.js("document.querySelectorAll('#painel details').forEach((no) => { no.open = true; }); document.getElementById('painel').scrollTop = 120")
        self.web.clicar("#painel .agt-tarefa button", "Trocar o piso")
        self.inteiro(self.medir(), "card com Voltar")
        self.web.clicar("#painel button", "Reforma da loja")  # outro card, ainda dentro da mesma volta
        self.web.ver("Histórias (2)", "#painel")
        self.web.clicar("#painel .painel-voltar button")
        self.assertIn("Obra", self.titulo())
        self.assertEqual(self.web.js("[document.getElementById('painel').scrollTop > 0, [...document.querySelectorAll('#painel details')].every((no) => no.open), document.querySelectorAll('#painel .agt-tarefa').length > 5, document.activeElement.textContent, app.voltar]"),
                         [True, True, True, "Trocar o piso", None])
        self.web.tecla("Escape")
        self.fechada("Esc fechar")
        self.da_lista()
        self.assertFalse(self.web.js("Boolean(document.querySelector('.painel-voltar'))"))  # aberto da lista: não há para onde voltar

    def test_leitura_nova_nao_mexe_na_folha_aberta(self):
        self.carregar((1366, 630))
        self.detalhes()
        self.web.js("document.querySelectorAll('#painel details').forEach((no) => { no.open = true; }); window.titulo = document.getElementById('painel-titulo'); document.getElementById('painel').scrollTop = 40;"
                    " window.rolagem = document.getElementById('painel').scrollTop; app.equipe = { ...app.equipe, em: Date.now() }; Paineis.mesa.fechar('agentes'); Paineis.mesa.abrir('agentes'); render()")
        self.assertEqual(self.web.js("[titulo.isConnected, document.getElementById('painel').scrollTop === rolagem, [...document.querySelectorAll('#painel details')].every((no) => no.open)]"), [True, True, True])

    def test_o_card_e_os_detalhes_guardam_cada_um_a_sua_largura(self):
        self.carregar()
        self.detalhes()
        self.puxar(120)
        self.assertEqual((self.largura(), self.guardada("folha"), self.guardada()), (620, "620", None))
        self.da_lista()
        self.assertEqual(self.largura(), 940)
        self.puxar(-140)
        self.assertEqual((self.largura(), self.guardada("folha"), self.guardada()), (800, "620", "800"))
        self.detalhes()
        self.assertEqual(self.largura(), 620)

    def arrastar(self, x, y, dx, dy):
        self.web._mouse("mouseMoved", x, y)
        self.web._mouse("mousePressed", x, y, button="left", clickCount=1)
        for passo in range(1, 6):
            self.web._mouse("mouseMoved", x + dx * passo / 5, y + dy * passo / 5, button="left", buttons=1)
        self.web._mouse("mouseReleased", x + dx, y + dy, button="left", clickCount=1)

    def test_a_borda_de_puxar_e_a_barra_de_rolagem_nao_se_misturam(self):
        """Nos dois lados, com a folha encostada no painel: cada pixel da barra rola e cada pixel da borda puxa."""
        ALVO = "document.elementFromPoint(%s, 300).id"
        for lado in ("dir", "esq"):
            with self.subTest(agentes=lado):
                self.carregar((1366, 630), agentes=lado)
                esquerda, direita = self.da_lista()["card"]
                borda = self.web.js("(() => { const r = document.getElementById('painel-borda').getBoundingClientRect(); return [r.left, r.right, getComputedStyle(document.getElementById('painel-borda')).cursor]; })()")
                solta = direita if lado == "dir" else esquerda
                self.assertEqual(borda, [solta, solta + 8, "ew-resize"])
                for ponto in range(8):
                    self.assertEqual(self.web.js(ALVO % (solta + ponto + .5)), "painel-borda")
                    self.assertEqual(self.web.js(ALVO % (direita - (2 if lado == "dir" else 1) - ponto)), "painel", "a barra do card")  # à esquerda, a linha de 1 px fica entre as duas
                antes = self.largura()
                self.arrastar(direita - 5, 60, 0, 150)
                self.assertGreater(self.web.js("document.getElementById('painel').scrollTop"), 50)
                self.assertEqual(self.largura(), antes)
                rolagem = self.web.js("document.getElementById('painel').scrollTop")
                self.arrastar(solta + 4, 300, -100 if lado == "dir" else 100, 0)
                self.assertEqual(self.largura(), antes - 100)
                self.assertGreater(rolagem, 0)

    def test_o_traco_aparece_ao_apontar_e_no_foco(self):
        self.carregar()
        self.da_lista()
        traco = "getComputedStyle(document.getElementById('painel-borda'), '::after').opacity === '%d'"
        self.web._mouse("mouseMoved", 700, 500)
        self.web.esperar(traco % 0, "o traço sumir")
        self.web._mouse("mouseMoved", self.web.js("document.getElementById('painel').getBoundingClientRect().right + 4"), 500)
        self.web.esperar(traco % 1, "o traço aparecer com o mouse")
        self.web._mouse("mouseMoved", 700, 500)
        self.web.esperar(traco % 0, "o traço sumir de novo")
        self.web.tecla("Tab")
        self.web.js("document.getElementById('painel-borda').focus()")
        self.web.esperar(traco % 1, "o traço aparecer no foco")

    def test_a_lista_marca_o_que_esta_aberto_na_folha(self):
        marcados = "[...document.querySelectorAll('#pn-agentes [aria-current]')].map((no) => no.dataset.a + ':' + no.textContent.replace(/\\d+ min/, '').trim())"
        self.carregar()
        self.assertEqual(self.web.js(marcados), [])
        self.detalhes()
        self.assertEqual(self.web.js(marcados), ["detalhe:Obra"])
        self.web.js("Paineis.mesa.fechar('agentes'); Paineis.mesa.abrir('agentes')")
        self.web.esperar(marcados + ".join() === 'detalhe:Obra'", "a marca voltar com a lista refeita")
        self.da_lista()
        self.web.esperar("document.querySelector('#pn-agentes .ap-tarefa[aria-current]') && !document.querySelector('#pn-agentes .ap-titulo[aria-current]')", "a marca passar para o card")
        self.web.tecla("Escape")
        self.web.esperar(marcados + ".length === 0", "a marca sair")

    def test_trocar_a_folha_nao_perde_o_que_foi_escrito(self):
        self.carregar()
        self.da_lista()
        self.web.clicar("#painel button", "Editar")
        self.web.ver("Editar tarefa", "#painel")
        self.web.escrever("#painel textarea[name=proximo_passo]", "Texto pela metade")
        self.detalhes()
        self.web.clicar("#pn-agentes .ap-tarefa")
        self.medir()
        self.assertEqual(self.web.js("document.querySelector('#painel textarea[name=proximo_passo]').value"), "Texto pela metade")
        # Anotação ainda não aplicada: pergunta antes e, com "não", tudo fica como estava.
        self.web.js("window.perguntas = 0; window.confirm = () => { perguntas += 1; return perguntas > 1; }; const no = document.createElement('form'); no.className = 'material-form'; no.id = 'nova-anotacao'; no.innerHTML = '<textarea></textarea>';"
                    " document.querySelector('#painel .painel-lateral').append(no); no.firstChild.value = 'a'; no.firstChild.dispatchEvent(new Event('input', { bubbles: true }))")
        self.web.clicar("#pn-agentes .ap-titulo", "Obra")
        self.assertEqual(self.web.js("[perguntas, document.querySelector('#nova-anotacao textarea').value, document.getElementById('painel').classList.contains('aberto')]"), [1, "a", True])
        self.web.clicar("#pn-agentes .ap-titulo", "Obra")
        self.assertIn("Obra", self.titulo())

    # Texto ainda não aplicado: pergunta antes de sair do card, e só quando há o que perder
    ABERTA = "(() => { const no = document.getElementById('painel'); return !no.hidden && !no.classList.contains('fechando'); })()"

    def editar(self, tamanho=(1920, 1080)):
        """O card aberto pela lista, em edição, com "Nova anotação" aberta e as respostas da pergunta sob controle."""
        self.carregar(tamanho)
        self.da_lista()
        self.web.clicar("#painel button", "Editar")
        self.web.ver("Editar tarefa", "#painel")
        self.web.js("window.perguntas = 0; window.resposta = false; window.confirm = () => { perguntas += 1; return resposta; }; "
                    "[...document.querySelectorAll('#painel .material-form')].find((no) => no.textContent.includes('Aplicar anotação')).id = 'nota'; document.querySelector('#nota').closest('details').open = true")

    # O Quadro muda o card que está aberto em edição
    def valor(self, nome):
        return self.web.js("document.querySelector('#painel [name=%s]').value" % nome)

    def rascunho(self):
        return self.web.js("app.rascunho.tarefas[%s]?.campos || null" % json.dumps(self.card()))

    def card(self):
        return self.web.js("app.folha.slice(5)")

    def no_quadro(self, nome, valor):
        self.web.js("(() => { const campo = document.querySelector('.card[data-id=\"' + app.folha.slice(5) + '\"] .card-prioridade-editar'); campo.value = '%s';"
                    " campo.dispatchEvent(new Event('change', { bubbles: true })); })()" % valor if nome == "prioridade" else "moveCard(app.folha.slice(5), '%s')" % valor)

    def test_mudanca_no_quadro_aparece_no_formulario_e_digitar_nao_a_desfaz(self):
        self.editar()
        coluna = "backlog" if self.valor("coluna") != "backlog" else "pronto"
        self.no_quadro("prioridade", 4)
        self.no_quadro("coluna", coluna)
        self.assertEqual([self.valor("prioridade"), self.valor("coluna")], ["4", coluna])
        self.web.escrever("#painel [name=proximo_passo]", "Medir a parede ")
        self.assertEqual(self.valor("proximo_passo"), "Medir a parede ", "o espaço do fim fica enquanto a pessoa digita")
        self.assertEqual(self.rascunho(), {"prioridade": 4, "coluna": coluna, "proximo_passo": "Medir a parede"})
        self.no_quadro("prioridade", 2)
        self.web.escolher("#painel [name=size]", "3")
        self.assertEqual(self.rascunho(), {"prioridade": 2, "coluna": coluna, "proximo_passo": "Medir a parede", "size": 3})
        self.web.escolher("#painel [name=prioridade]", "P5 · menos urgente")
        self.assertEqual(self.web.js("document.querySelector('#painel [name=proximo_passo]').value + app.rascunho.tarefas[app.folha.slice(5)].campos.prioridade"), "Medir a parede 5")

    def test_aplicar_sem_tocar_em_nada_nao_mexe_no_rascunho(self):
        self.editar()
        self.no_quadro("prioridade", 4)
        self.web.clicar("#painel button[type=submit]", "Aplicar ao rascunho")
        self.assertEqual(self.web.js("Object.values(app.rascunho.tarefas).map((item) => item.campos)"), [{"prioridade": 4}])

    def test_valor_gravado_por_outra_ponta_aparece_so_no_campo_nao_tocado(self):
        self.editar()
        id = self.card()
        self.web.escrever("#painel [name=proximo_passo]", "Texto da pessoa")
        self.base.tarefas().edit(id, dict(titulo="Título de outra ponta", proximo_passo="Texto de outra ponta", prioridade=5))
        self.web.esperar("document.querySelector('#painel [name=titulo]').value === 'Título de outra ponta'", "o título novo")
        self.assertEqual([self.valor("prioridade"), self.valor("proximo_passo")], ["5", "Texto da pessoa"])
        self.assertEqual(self.rascunho(), {"proximo_passo": "Texto da pessoa"})

    def test_sem_rascunho_o_que_chegou_de_outra_ponta_e_a_base_do_que_se_digita(self):
        self.editar()
        id = self.card()
        self.base.tarefas().edit(id, dict(prioridade=5))
        self.web.esperar("document.querySelector('#painel [name=prioridade]').value === '5'", "a prioridade nova")
        self.web.escrever("#painel [name=proximo_passo]", "Medir a parede")
        self.web.js("document.querySelector('#salvar').click()")
        self.web.ver("Salvo", "#painel-titulo")
        gravado = self.base.tarefas().store.get(id)["data"]
        self.assertEqual((gravado["prioridade"], gravado["proximo_passo"]), (5, "Medir a parede"))

    def outra_ponta(self, id, mudar):
        """Outra ponta grava enquanto o card está aberto; volta quando a tela já releu o card."""
        self.web.js("window.releu = 0; if (!window.lerAntes) { lerAntes = app.formulario.reread; } app.formulario.reread = function (novo) { lerAntes.call(this, novo); releu += 1; }; 0")
        mudar()
        self.web.esperar("releu", "a tela reler o card", 20)

    def conflito(self):
        self.web.js("document.querySelector('#salvar').click()")
        self.web.ver("alterada", "#painel-titulo")
        self.assertTrue(all("409" in erro for erro in self.web.erros), self.web.erros)
        self.web.erros.clear()

    def test_anotacao_mudada_por_outra_ponta_nao_e_apagada(self):
        for operacao in ("editar", "excluir"):
            with self.subTest(operacao):
                base = self.base.tarefas()
                id = next(tarefa["data"]["id"] for tarefa in base.store.view() if tarefa["data"]["titulo"] == "Trocar a vitrine")
                base.edit(id, dict(anotacoes=[dict(numero=1, titulo="Medida", texto="Texto antigo")], anotacoes_seq=1))
                self.carregar()
                self.da_lista()
                self.web.clicar("#painel button", "Editar")
                self.web.ver("Editar tarefa", "#painel")
                self.outra_ponta(id, lambda: base.edit(id, dict(anotacoes=[dict(numero=1, titulo="Medida", texto="Texto de outra ponta")])))
                self.web.js("draftTask('%s', {}, { anotacoes: [%s] }, app.formulario.detail.base); renderToolbar()" % (id, json.dumps(
                    dict(acao="editar", numero=1, titulo="Medida", texto="Texto da pessoa") if operacao == "editar" else dict(acao="excluir", numero=1))))
                self.conflito()
                self.assertEqual([nota["texto"] for nota in base.store.get(id)["data"]["anotacoes"]], ["Texto de outra ponta"])

    def test_qualquer_outro_dado_do_card_que_muda_segura_a_base(self):
        self.editar()
        base = self.web.js("app.formulario.detail.base")
        for mudanca in ("data.campo_que_ainda_nao_existe = 1", "data.anotacoes_seq = 9", "data.documentos_gerais = [1]", "data.links = ['https://exemplo.com']", "body = 'Outro histórico'"):
            self.web.js("(() => { const novo = structuredClone(app.formulario.detail); novo.revision = 'nova'; novo.%s; app.formulario.reread(novo); })()" % mudanca)
            self.assertEqual(self.web.js("app.formulario.detail.base"), base, mudanca)
        self.web.js("(() => { const novo = structuredClone(app.formulario.detail); novo.revision = 'nova'; novo.data.atualizada = 'depois'; novo.data.titulo = 'Outro'; app.formulario.reread(novo); })()")
        self.assertEqual(self.web.js("app.formulario.detail.base"), "nova")

    def test_campo_com_o_cursor_so_muda_quando_a_pessoa_sai_dele(self):
        self.editar()
        id = self.card()
        antes, base = self.valor("proximo_passo"), self.web.js("app.formulario.detail.base")
        self.web.js("document.querySelector('#painel [name=proximo_passo]').focus()")
        self.outra_ponta(id, lambda: self.base.tarefas().edit(id, dict(proximo_passo="Texto de outra ponta", ficha="Ficha nova")))
        self.assertEqual([self.valor("proximo_passo"), self.valor("ficha"), self.web.js("app.formulario.detail.base")], [antes, "Ficha nova", base])
        self.web.js("document.querySelector('#painel [name=titulo]').focus()")
        self.assertEqual(self.valor("proximo_passo"), "Texto de outra ponta")
        self.assertEqual(self.web.js("app.formulario.detail.base"), self.base.tarefas().store.get(id)["revision"])

    def test_escrever_sobre_um_valor_que_nao_apareceu_acusa_conflito(self):
        self.editar()
        id = self.card()
        self.web.js("document.querySelector('#painel [name=proximo_passo]').focus()")
        self.outra_ponta(id, lambda: self.base.tarefas().edit(id, dict(proximo_passo="Texto de outra ponta")))
        self.web.js("draftPriority('%s', 4)" % id)  # o rascunho do Quadro já nasce com a revisão nova
        self.web.chamar("Input.insertText", text="Da pessoa")
        self.conflito()
        self.assertEqual(self.base.tarefas().store.get(id)["data"]["proximo_passo"], "Texto de outra ponta")

    def test_link_de_outra_ponta_nao_e_apagado_por_um_card_ja_aberto(self):
        self.editar()
        self.web.js("app.formulario.detail.base = 'antiga'; draftTask(app.folha.slice(5), { prioridade: 4 }); draftTask(app.folha.slice(5), { links: [] }, {}, 'antiga')")
        self.assertEqual(self.web.js("app.rascunho.tarefas[app.folha.slice(5)].revision"), "antiga", "salvar tem de acusar o conflito")

    # Salvar
    def segurar_gravacao(self, resposta):
        """A gravação só termina quando o teste chama `responder()`."""
        self.web.js("sendWrite = () => new Promise((certo, errado) => { window.responder = () => { %s; }; })" % resposta)
        self.web.escrever("#painel [name=proximo_passo]", "Medir a parede")
        self.web.js("document.querySelector('#salvar').click()")
        self.web.esperar("window.responder", "a gravação começar")

    def test_campos_ficam_bloqueados_enquanto_salva_e_voltam_com_o_texto_se_falhar(self):
        falhas = [("errado(new Error('sem rede'))", "Servidor indisponível"),
                  ("certo({ ok: false, status: 500, json: async () => ({ error: 'Disco cheio' }) })", "Disco cheio"),
                  ("certo({ ok: false, status: 422, json: async () => ({ error: 'Termo', termos: [] }) })", "Termo confidencial")]
        for resposta, aviso in falhas:
            with self.subTest(aviso):
                self.editar()
                self.segurar_gravacao(resposta)
                self.web.js("document.querySelector('#painel [name=titulo]').focus()")
                self.assertEqual(self.web.js("[document.querySelector('#salvar').textContent.trim(), document.querySelector('#salvar').disabled, document.activeElement.name || '']"), ["Salvando…", True, ""])
                self.web.chamar("Input.insertText", text="perdido")
                self.web.js("responder(); delete window.responder")
                self.web.ver(aviso, "#painel .card-falha")
                self.assertEqual([self.valor("proximo_passo"), self.valor("titulo")], ["Medir a parede", "Trocar a vitrine"])
                self.web.escrever("#painel [name=proximo_passo]", "Medir de novo")
                self.assertEqual(self.rascunho(), {"proximo_passo": "Medir de novo"})

    def test_mover_para_o_complemento_pergunta_antes_de_perder_a_anotacao(self):
        self.editar()
        id = self.card()
        self.web.escrever("#painel [name=proximo_passo]", "Medir a parede")
        self.anotar()
        mover = "moveToComplement({ id: '%s', campo: 'proximo_passo', texto: 'Medir a parede' })" % id
        self.web.js(mover)
        self.ficou(1, "o complemento")
        self.assertEqual(self.web.js("[app.rascunho.complementos.length, app.rascunho.tarefas['%s'].campos.proximo_passo]" % id), [0, "Medir a parede"])
        self.web.js("resposta = true; " + mover)
        self.fechada("fechar depois do sim")
        self.assertEqual(self.web.js("app.rascunho.complementos.length"), 1)

    def test_card_aberto_durante_a_gravacao_tambem_fica_bloqueado(self):
        self.editar()
        self.segurar_gravacao("errado(new Error('sem rede'))")
        self.web.js("reloadCard()")
        self.web.esperar("document.querySelector('#painel .painel-colunas')?.inert", "o card bloqueado")
        self.web.js("responder()")
        self.web.ver("Servidor indisponível", "#painel .card-falha")
        self.assertFalse(self.web.js("document.querySelector('#painel .painel-colunas').inert"))

    # O que fecha a folha
    def test_nome_do_filtro_ativo_nao_fecha_a_folha(self):
        self.carregar()
        self.web.js("searchBoard('vitrine')")
        self.da_lista()
        self.web.js("document.querySelector('.filtro-ativo-rotulo').click()")
        self.assertEqual(self.web.js("[app.busca || '', %s]" % self.ABERTA), ["", True])

    def test_clique_duplo_no_que_ja_esta_aberto_so_fecha(self):
        self.carregar()
        for seletor, abrir in ((".ap-tarefa", self.da_lista), (".ap-titulo", self.detalhes)):
            with self.subTest(seletor):
                abrir()
                x, y = self.web.js("(() => { const r = document.querySelector('#pn-agentes %s').getBoundingClientRect(); return [r.left + 20, r.top + r.height / 2]; })()" % seletor)
                for vez in (1, 2):
                    for tipo in ("mousePressed", "mouseReleased"):
                        self.web.chamar("Input.dispatchMouseEvent", type=tipo, x=x, y=y, button="left", clickCount=vez)
                self.fechada("o clique duplo")
                self.assertFalse(self.web.js(self.ABERTA))

    def test_barra_so_fecha_a_folha_que_cobre_a_busca(self):
        self.carregar()
        foco = "document.activeElement.id"
        cobre = "sheetCovers(document.getElementById('filtro'))"
        self.da_lista()
        self.web.js("window.sheetCoversReal = sheetCovers; sheetCovers = () => false")
        self.web.tecla("/")
        self.assertEqual(self.web.js("[%s, %s]" % (foco, self.ABERTA)), ["filtro", True])
        self.editar((900, 800))
        self.assertTrue(self.web.js(cobre))
        self.anotar()
        self.web.js("document.activeElement.blur()")
        self.web.tecla("/")
        self.ficou(1, "a pergunta de antes")
        self.web.js("resposta = true")
        self.web.tecla("/")
        self.fechada("fechar para mostrar a busca")
        self.assertEqual(self.web.js(foco), "filtro")

    def anotar(self, texto="Texto pela metade"):
        self.web.escrever("#nota textarea", texto)

    def ficou(self, perguntas, motivo):
        self.assertEqual(self.web.js("[perguntas, %s, document.querySelector('#nota textarea')?.value]" % self.ABERTA), [perguntas, True, "Texto pela metade"], motivo)

    def test_anotacao_nao_aplicada_pergunta_em_todo_jeito_de_sair(self):
        self.editar()
        self.anotar()
        saidas = [("o mesmo card", lambda: self.web.clicar("#pn-agentes .ap-tarefa")), ("clique em área vazia", lambda: self.web.clicar_em(1300, 1000)),
                  ("Esc", lambda: self.web.tecla("Escape")), ("X", lambda: self.web.clicar("#painel [aria-label='Fechar painel']")),
                  ("outro nome", lambda: self.web.clicar("#pn-agentes .ap-titulo", "Obra")), ("Lembretes", lambda: self.web.js("openReminders(true)")),
                  ("Atalhos", lambda: self.web.js("showShortcuts()")), ("Planos", lambda: self.web.js("openPlans()")), ("Salvar", lambda: self.web.js("draftCount = () => 1; saveDraft()"))]
        for vez, (nome, sair) in enumerate(saidas, 1):
            sair()
            self.ficou(vez, nome)
        self.web.js("resposta = true")
        self.web.clicar("#pn-agentes .ap-tarefa")
        self.fechada("o mesmo card fechar depois do sim")
        self.assertEqual(self.web.js("perguntas"), len(saidas) + 1)

    def test_mudar_de_tela_tambem_pergunta(self):
        self.editar()
        self.anotar()
        self.web.js("location.hash = 'semana'")
        self.web.esperar("perguntas === 1", "a pergunta")
        self.ficou(1, "outra tela")

    def test_campo_vazio_desfeito_ou_aplicado_nao_pergunta(self):
        self.editar()
        self.anotar()
        self.anotar("")
        self.web.clicar("#pn-agentes .ap-tarefa")
        self.fechada("fechar com o campo vazio")
        self.assertEqual(self.web.js("perguntas"), 0)
        self.editar()
        self.anotar()
        self.web.escrever("#nota input", "Título")
        self.web.clicar("#nota button")
        self.web.ver("· Título", "#painel")
        self.web.tecla("Escape")
        self.fechada("fechar com a anotação aplicada")
        self.assertEqual(self.web.js("perguntas"), 0)

    def test_motivo_de_arquivar_nao_aplicado_pergunta(self):
        self.editar()
        self.web.js("document.querySelector('#painel .material-editar').open = true")
        self.web.escrever("#painel textarea[name=motivo]", "Já foi feito")
        self.web.tecla("Escape")
        self.assertEqual(self.web.js("[perguntas, %s, document.querySelector('#painel textarea[name=motivo]').value]" % self.ABERTA), [1, True, "Já foi feito"])
        self.web.clicar("#painel button", "Arquivar no rascunho")  # aplicado: fecha sem perguntar
        self.fechada("fechar depois de arquivar no rascunho")
        self.assertEqual(self.web.js("perguntas"), 1)

    def test_descartar_pergunta_uma_vez_e_rele_o_card(self):
        self.editar()
        self.anotar()
        self.web.js("resposta = true")
        self.web.js("document.getElementById('descartar').click()")  # a folha cobre a barra do Quadro
        self.web.esperar("document.querySelector('#painel .painel-topo-acoes')?.textContent.includes('Editar') && !document.querySelector('#nota')", "o card voltar da edição")
        self.assertEqual(self.web.js("[perguntas, %s, document.getElementById('painel').dataset.lado]" % self.ABERTA), [1, True, "esq"])
        self.web.js("document.querySelector('#edicao button').click()")  # pela barra do Quadro: o card aberto entra na edição
        self.web.ver("Editar tarefa", "#painel")

    # O fundo continua clicável
    def test_controle_faz_o_que_faz_e_so_area_vazia_do_quadro_fecha(self):
        self.carregar()
        self.detalhes()
        for seletor in ("#pn-agentes .ap-aberto .ap-recolher", "#pn-agentes .ap-co button[data-a=abrir]", "#pn-agentes [data-mais]", "#edicao button"):
            self.web.clicar(seletor)
            self.assertTrue(self.web.js(self.ABERTA), seletor)
        self.web.js("window.vazio = (() => { const r = document.querySelector('#pn-agentes .ap-cab').getBoundingClientRect(); return [r.left + r.width * .7, r.top + r.height / 2]; })()")
        self.web.clicar_em(*self.web.js("vazio"))
        self.assertTrue(self.web.js(self.ABERTA), "área vazia do painel")
        self.web.js("setFiltersOpen(true)")
        self.web.clicar("#opcoes button, #opcoes select, #opcoes summary")
        self.assertTrue(self.web.js(self.ABERTA), "filtro")
        self.web.js("setFiltersOpen(false)")
        self.web.clicar_em(1300, 1000)
        self.fechada("a área vazia do Quadro fechar")

    def test_o_mesmo_card_fecha(self):
        self.carregar()
        self.da_lista()
        self.web.clicar("#pn-agentes .ap-tarefa")
        self.fechada("o mesmo card fechar")
        self.web.clicar(".card", "Revisar o cadastro")
        self.medir()
        self.web.js("app.gestoVezes = 2; openTask(app.folha.slice(5))")  # o segundo clique de um clique duplo
        self.assertTrue(self.web.js(self.ABERTA))

    # Esc, uma coisa por vez
    def test_esc_no_meio_do_arraste_volta_a_largura_de_antes(self):
        self.carregar(largura=700)
        self.da_lista()
        x = self.web.js("document.getElementById('painel-borda').getBoundingClientRect().left + 4")
        self.web._mouse("mouseMoved", x, 300)
        self.web._mouse("mousePressed", x, 300, button="left", clickCount=1)
        self.web._mouse("mouseMoved", x + 200, 300, button="left", buttons=1)
        self.assertEqual(self.largura(), 900)
        self.web.tecla("Escape")
        self.assertEqual((self.largura(), self.guardada(), self.web.js(self.ABERTA)), (700, "700", True))
        self.web._mouse("mouseMoved", x + 250, 300, button="left", buttons=1)
        self.web._mouse("mouseReleased", x + 250, 300, button="left", clickCount=1)
        self.assertEqual((self.largura(), self.guardada(), self.web.js(self.ABERTA)), (700, "700", True))
        self.web.tecla("Escape")
        self.fechada("o Esc seguinte fechar")

    def test_esc_com_o_menu_do_painel_aberto_fecha_so_o_menu(self):
        self.carregar()
        self.detalhes()
        for botao, menu in (("[data-mais]", ".pn-menu"), (".ap-trocar", ".pn-troca")):
            with self.subTest(menu):
                self.web.clicar("#pn-agentes " + botao)
                self.web.esperar("document.querySelector('#pn-agentes %s:not([hidden])')" % menu, "o menu abrir")
                self.web.tecla("Escape")
                self.assertEqual(self.web.js("[Boolean(document.querySelector('#pn-agentes %s:not([hidden])')), %s, document.activeElement.matches('%s')]" % (menu, self.ABERTA, botao)), [False, True, True])
        self.web.tecla("Escape")
        self.fechada("o Esc seguinte fechar a folha")

    def test_voltar_continua_quando_o_card_nao_abre(self):
        self.carregar()
        self.detalhes()
        self.web.js("window.pedir = api; api = (rota) => (rota.includes('/api/tarefa/') ? Promise.reject(new Error('fora do ar')) : pedir(rota));"
                    " const no = document.createElement('button'); no.id = 'abre-card'; no.textContent = 'Card'; no.onclick = () => openTask(app.estado.tarefas[0].id); document.querySelector('#painel .agt-corpo').prepend(no)")
        self.web.clicar("#abre-card")
        self.web.ver("Não foi possível abrir a tarefa", "#painel")
        self.web.clicar("#painel button", "Tentar novamente")
        self.web.ver("Não foi possível abrir a tarefa", "#painel")
        self.web.clicar("#painel .painel-voltar button")
        self.assertIn("Obra", self.titulo())

    def test_na_tela_agentes_sem_painel(self):
        self.carregar(agentes="")
        self.web.js("location.hash = 'agentes'")
        self.web.esperar("document.querySelector('[data-agt=uso]')", "a tela Agentes")
        self.web.clicar("[data-agt=uso]")
        self.assertEqual(self.titulo(), "Uso")
        self.assertEqual(self.web.js("[document.getElementById('painel').dataset.lado, document.getElementById('painel').offsetWidth, Boolean(document.getElementById('painel-borda'))]"), ["dir", 500, True])
        self.web.clicar("[data-agt=conversa]")
        self.web.ver("Recados das últimas 24 horas", "#painel")

    # Painel que muda com o card aberto
    def test_o_painel_muda_e_nada_do_card_se_perde(self):
        self.carregar((1366, 630))
        self.da_lista()
        self.web.clicar("#painel button", "Editar")
        self.web.ver("Editar tarefa", "#painel")
        self.web.escrever("#painel textarea[name=proximo_passo]", "Texto pela metade")
        self.web.js("window.campo = document.querySelector('#painel textarea[name=proximo_passo]'); campo.focus(); campo.setSelectionRange(5, 9); document.querySelector('#painel .detalhes-tecnicos').open = true;"
                    " document.getElementById('painel').scrollTop = 260")
        igual = "[campo.isConnected, document.activeElement === campo, campo.value, campo.selectionStart, document.querySelector('#painel .detalhes-tecnicos').open, document.getElementById('painel').scrollTop > 0]"
        antes = self.web.js(igual)
        self.assertEqual(antes, [True, True, "Texto pela metade", 5, True, True])
        for passo, lado in (("definirModo('agentes', 'esq')", "dir"), ("fechar('agentes')", "dir"), ("abrir('agentes', { modo: 'dir' })", "esq")):
            self.web.js("Paineis.mesa." + passo)
            self.assertEqual(self.web.js("document.getElementById('painel').dataset.lado"), lado, passo)
            self.assertEqual(self.web.js(igual), antes, passo)

    def test_botoes_do_painel_nao_fecham_o_card_e_clicar_fora_fecha(self):
        self.carregar()
        self.da_lista()
        self.web.clicar("#pn-agentes [data-modo=esq]")
        self.assertGreaterEqual(self.medir()["card"][0], 980)
        self.web.clicar("#pn-agentes [data-fechar]")
        self.assertEqual(self.medir()["card"], [980, 1920])
        self.web.clicar_em(700, 20)
        self.web.esperar("document.getElementById('painel').hidden && !document.getElementById('painel-borda')", "o card fechar com o clique fora")

    def test_esc_fecha_e_devolve_o_foco_ao_item_da_lista(self):
        self.carregar()
        self.da_lista()
        self.web.js("document.getElementById('painel-borda').focus()")
        self.web.tecla("Escape")
        self.web.esperar("document.getElementById('painel').hidden", "o card fechar")
        self.assertTrue(self.web.js("document.getElementById('pn-agentes').contains(document.activeElement) && !document.getElementById('pn-agentes').hidden"))

    def test_as_outras_listas_do_mesmo_lugar_nao_ganham_a_borda(self):
        self.carregar()
        self.web.js("showShortcuts()")
        self.web.esperar("document.querySelector('#painel.aberto .atalhos')", "os atalhos")
        self.assertEqual(self.web.js("[document.getElementById('painel').offsetWidth, document.getElementById('painel-borda'), document.getElementById('painel').dataset.lado]"), [460, None, "esq"])

    def test_no_celular_o_card_ocupa_a_tela(self):
        self.carregar((700, 800), agentes="")
        self.assertEqual(self.do_quadro()["card"], [0, 700])
        self.assertIsNone(self.web.js("document.getElementById('painel-borda')"))


if __name__ == "__main__":
    unittest.main()
