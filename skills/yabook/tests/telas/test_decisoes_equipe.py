"""Decisões só da equipe, com "Outros chats" no fim, e "Ver em Decisões" abrindo a decisão no painel ao lado."""
import time
import unittest

from exemplo import Exemplo
from navegador import Navegador, encontrar
from test_painel_decisoes import DECISOES, FIM
from test_paineis import AGENTES

# A pergunta que Agentes mostra em "Precisam de você" (chave q1) está nas decisões: a linha leva a ela.
LIGADA = """(() => { app.equipe.esperas[0].link = null;
  window.pergunta = { ...window.lidas[0], chave: "q1", texto: "Posso plantar a rosa?", campos: null, frente: window.lidas[3].frente, em: new Date().toISOString(), espera_desde: new Date().toISOString(), chat: { agente: "claude", conversa: "c-q1" } };
  window.reler([...window.lidas, window.pergunta]); })()"""
AVULSO = "((chaves) => window.reler(window.lidas.map((item) => chaves.includes(item.chave) ? { ...item, equipe: false, nome: 'Chat ' + item.chave } : item)))(%s)"
ABERTA = "document.querySelector('.dc-uma:not([hidden]) h2')?.textContent || ''"
LUGAR = "['agentes', 'decisoes'].map((id) => { const no = document.getElementById('pn-' + id), r = no.getBoundingClientRect(); return [no.hidden, no.dataset.onde || '', no.dataset.lado || '', Math.round(id === 'agentes' ? r.left : r.right)]; })"


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class DecisoesDaEquipeTest(unittest.TestCase):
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

    def tearDown(self):
        if self._outcome.success:
            self.assertEqual(self.web.erros, [], "o navegador registrou erros")

    def preparar(self, largura=1366, altura=630, paineis="sim"):
        web = self.web
        web.tamanho(largura, altura)
        web.abrir(self.base.url)
        web.js("localStorage.clear(); localStorage['yabook.paineis'] = '%s'; %s0" % (paineis, "localStorage['yabook.navegacao'] = 'compacta'; " if largura < 1600 else ""))
        web.abrir("about:blank")
        web.abrir(self.base.url)
        web.ver("Trocar a vitrine")
        if paineis == "sim":
            web.esperar("!!window.Paineis?.mesa", "os painéis ligarem")
        web.esperar("app.decisoes && !app.decisoesCarregando", "a primeira leitura do servidor")
        web.js(DECISOES + "; 0")
        web.js(AGENTES + "; 0")
        web.js(LIGADA + "; 0")

    def lados(self, *abertos):
        """Agentes fixo à esquerda e Decisões à direita."""
        self.web.js("window.Paineis.mesa.definirModo('agentes', 'esq'); window.Paineis.mesa.definirModo('decisoes', 'dir'); 0")
        for painel in abertos:
            self.web.js("window.Paineis.mesa.abrir('%s'); 0" % painel)

    def pedir(self):
        self.web.esperar("document.querySelector('#pn-agentes .ap-espera button')", "a pergunta em Agentes")
        self.web.clicar(".ap-espera button", "Jardim")

    def conferir_aberta(self, endereco):
        self.web.esperar("(%s) === 'Posso plantar a rosa?'" % ABERTA, "a decisão abrir")
        self.web.esperar("document.activeElement === document.querySelector('.dc-uma h2')", "o foco na decisão")
        self.assertEqual(self.web.js("location.hash"), endereco)
        self.assertFalse(self.web.js("document.getElementById('pn-agentes').hidden"))

    def test_so_a_equipe_na_lista_e_nos_contadores_e_os_outros_recolhidos(self):
        self.preparar(1440, 800)
        self.web.js(AVULSO % "['cor', 'rodape']" + "; 0")
        self.web.js("window.Paineis.mesa.abrir('decisoes'); 0")
        self.web.esperar("document.querySelector('.dc-outros')", "a linha dos outros")
        self.assertEqual(self.web.texto(".dc-outros").split(), ["Outros", "chats", "2"])
        cartoes = "[...document.querySelectorAll('.dc-item')].map((n) => n.dataset.chave)"
        self.assertNotIn("cor", self.web.js(cartoes))
        # 5 perguntas da equipe (piso, muda, luz, prazo, q1): o título e o menu contam o mesmo
        self.assertEqual(self.web.js("decisionsWaiting()"), 5)
        self.assertEqual(self.web.js("Number(document.querySelector('#pn-decisoes .pn-conta').textContent)"), 5)
        self.web.clicar(".dc-outros")
        self.assertEqual(self.web.js(cartoes)[-2:], ["cor", "rodape"])
        self.assertIn("Chat cor", self.web.texto(".dc-item[data-chave=cor]"))
        self.web.js("window.Paineis.mesa.fechar('decisoes'); window.Paineis.mesa.abrir('decisoes'); 0")
        self.assertEqual(self.web.js("document.querySelector('.dc-outros').getAttribute('aria-expanded')"), "false")

    def test_so_outros_chats_esperando(self):
        self.preparar(1440, 800)
        self.web.js(AVULSO % "window.lidas.map((i) => i.chave)" + "; 0")
        self.web.js("window.Paineis.mesa.abrir('decisoes'); 0")
        self.web.ver("Nenhuma decisão esperando você", "#pn-decisoes")
        self.assertEqual(self.web.js("document.querySelectorAll('.dc-item').length"), 0)
        self.assertTrue(self.web.js("!!document.querySelector('.dc-outros')"))
        self.assertEqual(self.web.js("decisionsWaiting()"), 0)

    def test_ver_em_decisoes_abre_no_painel_ao_lado(self):
        for largura, altura in ((1366, 630), (1920, 1080)):
            for abertos in (("agentes",), ("agentes", "decisoes")):
                with self.subTest(largura=largura, abertos=abertos):
                    self.preparar(largura, altura)
                    self.lados(*abertos)
                    self.web.esperar(FIM, "os painéis pararem")
                    antes = self.web.js(LUGAR)
                    endereco = self.web.js("location.hash")
                    self.pedir()
                    self.conferir_aberta(endereco)
                    self.web.esperar(FIM, "o movimento terminar")
                    depois = self.web.js(LUGAR)
                    self.assertEqual(depois[0], antes[0])
                    if "decisoes" in abertos:
                        self.assertEqual(depois[1], antes[1])

    def test_decisao_escondida_ou_com_outra_aberta_ou_em_outros_chats(self):
        casos = {
            "em +N": "window.reler(window.lidas.map((i) => i.chave === 'muda' ? { ...i, em: new Date(Date.now() - 9e8).toISOString() } : i))",
            "outros chats": AVULSO % "['q1']",
        }
        for nome, ajuste in casos.items():
            with self.subTest(nome):
                self.preparar()
                self.web.js(ajuste + "; 0")
                self.lados("agentes")
                self.pedir()
                self.conferir_aberta("")
        with self.subTest("outra aberta"):
            self.preparar()
            self.lados("agentes", "decisoes")
            self.web.clicar(".dc-item[data-chave=piso] .dc-alvo")
            self.web.esperar("(%s).startsWith('Troco o piso')" % ABERTA, "a outra abrir")
            self.pedir()
            self.conferir_aberta("")

    def test_com_a_lista_ainda_carregando(self):
        self.preparar()
        self.web.js("window.itens = app.decisoes; app.decisoes = null; window.loadDecisions = () => new Promise((fim) => { window.leu = () => { app.decisoes = window.itens; fim(); }; }); 0")
        self.lados("agentes")
        self.pedir()
        self.web.esperar("window.leu", "a leitura começar")
        self.assertEqual(self.web.js(ABERTA), "")
        self.web.js("window.leu(); 0")
        self.conferir_aberta("")

    def test_a_que_acabou_de_sair_avisa(self):
        self.preparar()
        self.lados("agentes")
        self.web.esperar("document.querySelector('#pn-agentes .ap-espera button')", "a pergunta em Agentes")
        self.web.js("window.reler(window.lidas.filter((i) => i.chave !== 'q1')); 0")  # sai antes de Agentes redesenhar
        self.pedir()
        self.web.ver("Essa decisão já não espera por você.", ".pn-recado")
        self.assertEqual(self.web.js(ABERTA), "")

    # A primeira leitura depois do clique volta sem a pergunta: guardada (o servidor ainda lê), falha ou já marcada.
    LEITURA = "(() => { window.cheias = window.lidas; const sem = window.lidas.filter((i) => i.chave !== 'q1'); app.decisoes = { itens: sem }; window.loadDecisions = async () => { app.decisoes = %s; }; })(); 0"

    def pedir_com_a_leitura(self, leitura):
        self.preparar()
        self.lados("agentes")
        self.web.esperar("document.querySelector('#pn-agentes .ap-espera button')", "a pergunta em Agentes")
        self.web.js(self.LEITURA % leitura)
        self.pedir()

    def test_leitura_que_demora_mantem_o_pedido(self):
        self.pedir_com_a_leitura("{ itens: sem, atualizando: true }")
        time.sleep(1.5)
        self.assertEqual(self.web.js("[(%s), document.querySelector('.pn-recado')?.textContent || '']" % ABERTA), ["", ""])
        self.web.js("app.decisoes = { itens: window.cheias }; 0")
        self.conferir_aberta("")

    def test_leitura_que_falha_ou_decisao_para_depois_nao_diz_que_saiu(self):
        casos = {"Não consegui ler as decisões": "{ itens: sem, erro: 'sem rede' }",
                 "deixada para depois": "{ itens: window.cheias.map((i) => i.chave === 'q1' ? { ...i, marca: 'depois' } : i) }"}
        for frase, leitura in casos.items():
            with self.subTest(frase):
                self.pedir_com_a_leitura(leitura)
                self.web.ver(frase, ".pn-recado")
                self.assertNotIn("já não espera", self.web.texto(".pn-recado"))

    def test_pelo_detalhe_do_agente_e_sem_paineis(self):
        botao = "openTeamPanel({ nome: '+Jardim', cor: 'verde', numero: 56, papel: 'coordenador' }, null, [app.equipe.esperas[0]]); 0"
        self.preparar()
        self.web.js(botao)
        self.web.clicar(".agt-pe button", "Ver em Decisões")
        self.web.esperar("(%s) === 'Posso plantar a rosa?'" % ABERTA, "a decisão abrir")
        self.assertEqual(self.web.js("location.hash"), "")
        self.preparar(paineis="nao")
        self.web.js(botao)
        self.web.clicar(".agt-pe button", "Ver em Decisões")
        self.web.esperar("location.hash === '#perguntas'", "a tela Decisões")
        self.web.esperar("document.activeElement?.dataset?.focus === 'decisaoq1'", "o foco na decisão pedida")
        self.web.js("location.hash = 'quadro'; app.busca = document.getElementById('filtro').value = 'zzz'; 0")
        self.web.js(botao)
        self.web.clicar(".agt-pe button", "Ver em Decisões")
        self.web.esperar("document.activeElement?.dataset?.focus === 'decisaoq1'", "a busca não esconder a pedida")
        self.assertEqual(self.web.js("app.busca"), "")
        self.web.js("localStorage.clear(); 0")


if __name__ == "__main__":
    unittest.main()
