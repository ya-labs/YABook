"""Descartar e deixar para depois (#1237), na tela Decisões e no painel, com decisões inventadas e o servidor de verdade."""
import json
import os
import unittest
from pathlib import Path

from exemplo import Exemplo
from navegador import Navegador, encontrar
from test_painel_decisoes import FIM
from tasks_runtime import decisions

FOTOS = os.environ.get("YABOOK_TELAS_IMAGENS")
# A lista é inventada; a marca é gravada pelo servidor de verdade e volta em cada leitura.
LISTA = """(() => {
  const atras = (horas) => new Date(Date.now() - horas * 3600000).toISOString();
  const frente = (numero, nome, cor) => ({ numero, nome, cor, papel: "coordenador" });
  const obra = frente(58, "+Obra", "azul"), jardim = frente(56, "+Jardim", "verde");
  const item = (n, origem, face, horas, texto, recomendacao, mais) => ({ chave: String(n).repeat(16), origem, texto, resumo: texto, recomendacao, em: atras(horas), espera_desde: atras(horas), marca: null, prazo: null, frente: face, equipe: true,
    nome: "Conversa " + n, chat: { agente: "claude", conversa: "conversa-" + n }, link: "claude://exemplo/" + n, tarefa: null, tarefa_titulo: null, numero: null, campos: null, ...mais });
  const itens = [item(1, "chat", obra, 200, "Uso o desenho antigo da fachada?", ""), item(2, "chat", obra, 30, "Troco o piso antes da pintura?", "Sim, o piso vem antes."),
    item(3, "chat", jardim, 5, "Planto a rosa na frente?", "Sim, pega sol."), item(4, "card", jardim, 50, "Compro a terra em saco?", "", { tarefa: "c4", tarefa_titulo: "Preparar o canteiro", numero: 4 }),
    item(5, "entrega", null, 90, "Trocar a cor do portão", "", { nome: "Portão", repositorio: "exemplo" }), item(6, "entrega", null, 95, "Refazer a cerca", "", { nome: "Cerca", repositorio: "exemplo" })];
  const verdade = window.chatRequest;
  window.marcas = {};
  window.chatRequest = async (caminho, corpo) => {
    if (caminho === "/api/decisoes" && corpo) { const lido = await verdade(caminho, corpo); Object.assign(window.marcas, lido.marcas); return lido; }
    if (caminho === "/api/decisoes") return { decisoes: itens.map((item) => ({ ...item, marca: window.marcas[item.chave] || null })) };
    if (caminho.startsWith("/api/decisoes/")) return { chave: caminho.split("/").pop(), texto: "O motivo da pergunta, em uma frase de exemplo." };
    return verdade(caminho, corpo);
  };
  return loadDecisions().then(() => render()).then(() => 0);
})()"""
NA_TELA = "document.querySelectorAll('section[aria-label=Decisões] > .decisoes .decisao').length === %d"
CONTADOR = "document.querySelector('[data-view=perguntas] .contador').textContent === '%s'"
ESTREITA = """(() => { const raiz = document.querySelector('.dc'), limite = raiz.getBoundingClientRect(); return [...raiz.querySelectorAll('.dc-uma *')].filter((no) => { const r = no.getBoundingClientRect(); return r.width && !no.closest('svg') && (r.left < limite.left - 1 || r.right > limite.right + 1 || no.matches('.dc-marcas button') && no.scrollWidth > no.clientWidth + 1); }).map((no) => no.className || no.tagName); })()"""


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class DescartarDecisaoTest(unittest.TestCase):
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
        self.web.chamar("Emulation.setEmulatedMedia", features=[])

    def tearDown(self):
        if self._outcome.success:
            self.assertEqual(self.web.erros, [], "o navegador registrou erros")

    def preparar(self, tela="perguntas"):
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url + "#" + tela)
        self.web.esperar("app.estado && app.decisoes && !app.decisoesCarregando", "a primeira leitura do servidor", 20)
        self.web.js(LISTA)

    def foto(self, nome):
        if FOTOS:
            self.web.esperar(FIM, "o movimento terminar")
            for tema in ("claro", "escuro"):
                self.web.chamar("Emulation.setEmulatedMedia", features=[dict(name="prefers-color-scheme", value=dict(claro="light", escuro="dark")[tema])])
                self.web.js("new Promise((fim) => setTimeout(fim, 500))")  # a cor muda com transição
                self.web.imagem(Path(FOTOS) / ("%s-%s.png" % (nome, tema)))

    def descartadas(self):
        return set(decisions.discarded(self.base.base))

    def test_descartar_desfazer_e_trazer_de_volta_na_tela(self):
        self.preparar()
        self.web.esperar(NA_TELA % 4, "as quatro perguntas, sem as entregas")
        self.web.esperar(CONTADOR % 4, "o número sem as entregas")
        self.foto("tela-lista")
        self.web.clicar(".decisao button", "Descartar")
        self.web.esperar(NA_TELA % 3, "a decisão sair")
        self.web.esperar(CONTADOR % 3, "o número baixar")
        self.web.ver("Descartada.", "#feedback")
        self.assertEqual(self.descartadas(), {"1" * 16})
        self.foto("tela-desfazer")
        self.web.clicar("#feedback button", "Desfazer")
        self.web.esperar(NA_TELA % 4, "a decisão voltar")
        self.web.ver("Trazida de volta.", "#feedback")
        self.assertEqual(self.descartadas(), set())
        self.web.clicar(".decisao button", "Descartar")
        self.web.ver("Descartada.", "#feedback")
        self.assertFalse(self.web.js("[...document.querySelectorAll('details.decisoes-fim')].some((no) => no.open)"))
        self.web.clicar("summary", "Descartadas: 1")
        self.web.esperar("document.querySelector('.decisao.marcada')?.checkVisibility()", "a lista abrir")
        self.foto("tela-descartadas")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.decisao.marcada .decisao-acoes .botao')].map((no) => no.textContent)"), ["Abrir o chat", "Trazer de volta"])
        self.web.clicar(".decisao.marcada button", "Trazer de volta")
        self.web.esperar(NA_TELA % 4, "a decisão voltar da lista")

    def test_teclado_descarta_desfaz_e_devolve_o_foco(self):
        self.preparar()
        self.web.esperar(NA_TELA % 4, "as perguntas")
        self.web.js("[...document.querySelectorAll('.decisao button')].find((no) => no.textContent === 'Descartar').focus()")
        self.web.tecla("Enter")
        self.web.esperar("document.activeElement?.textContent === 'Desfazer'", "o foco em Desfazer")
        self.web.tecla("Enter")
        self.web.esperar(NA_TELA % 4, "a decisão voltar")
        self.web.esperar("document.activeElement?.dataset.focus === 'decisao%s'" % ("1" * 16), "o foco na decisão que voltou")

    def test_trazer_de_volta_pelo_teclado_leva_o_foco_ao_proximo_e_depois_ao_titulo(self):
        self.preparar()
        for n in (3, 2, 1):
            self.web.clicar(".decisao button", "Descartar")
            self.web.esperar(NA_TELA % n, "a decisão sair")
        self.web.clicar("summary", "Descartadas: 3")
        self.web.esperar("document.querySelectorAll('.decisao.marcada').length === 3", "a lista abrir")
        voltar = "(() => { const lista = [...document.querySelectorAll('.decisao.marcada')], li = lista.at(%d); window.vizinha = li.nextElementSibling?.querySelector('.decisao-corpo').dataset.focus; [...li.querySelectorAll('button')].find((no) => no.textContent === 'Trazer de volta').focus(); })()"
        gravado = "!app.decisoesMarcando && !app.decisoesCarregando"
        self.web.js(voltar % 0)
        self.web.tecla("Enter")
        self.web.esperar(NA_TELA % 2, "a decisão voltar")
        self.web.esperar("document.activeElement?.dataset.focus === window.vizinha && " + gravado, "o foco na próxima")
        self.web.js(voltar % -1)
        self.web.tecla("Enter")
        self.web.esperar(NA_TELA % 3, "a decisão voltar")
        self.web.esperar("document.activeElement?.dataset.focus === 'fimdescartadas' && " + gravado, "o foco no título")
        self.web.js("render().then(() => 0)")
        self.assertEqual(self.web.js("document.activeElement?.dataset.focus"), "fimdescartadas")

    def test_leitura_pedida_antes_da_marca_nao_faz_a_decisao_piscar(self):
        self.preparar()
        self.web.esperar(NA_TELA % 4, "as perguntas")
        for gravando in (True, False):  # a leitura antiga chega antes e depois de a marca ser gravada
            self.web.js("""(() => {
              window.antes ||= window.chatRequest;
              window.vistos = []; window.leituras = 0;
              let valor = app.decisoes;
              Object.defineProperty(app, "decisoes", { configurable: true, get: () => valor, set: (novo) => { valor = novo; window.vistos.push(openDecisions().length); } });
              const leitura = new Promise((fim) => { window.soltarLeitura = fim; }), gravacao = new Promise((fim) => { window.soltarGravacao = fim; });
              window.chatRequest = async (caminho, corpo) => {
                const lido = await window.antes(caminho, corpo);
                if (caminho === "/api/decisoes") { if (corpo) await gravacao; else if (!window.leituras++) await leitura; }
                return lido;
              };
              loadDecisions();
            })()""")
            self.web.esperar("window.leituras === 1", "a leitura antiga estar no ar")
            self.web.clicar(".decisao button", "Descartar")
            for nome in ("Leitura", "Gravacao") if gravando else ("Gravacao", "Leitura"):
                self.web.js("window.soltar%s(); new Promise((fim) => setTimeout(fim, 150))" % nome)
            self.web.esperar("window.leituras === 2 && !app.decisoesCarregando && !app.decisoesMarcando", "a leitura nova")
            self.assertEqual(set(self.web.js("window.vistos")), {3 if gravando else 2})

    def test_selecionar_varias_e_descartar_de_uma_vez(self):
        self.preparar()
        self.web.clicar("button", "Selecionar várias")
        self.assertTrue(self.web.js("[...document.querySelectorAll('.decisoes-escolha button')].find((no) => no.textContent === 'Descartar').disabled"))
        self.web.clicar(".decisao-escolha input")
        self.web.ver("1 selecionada", ".decisoes-escolha")
        self.web.clicar("summary", "Entregas sem PR: 2")
        self.web.clicar(".decisoes-fim button", "Selecionar todas (2)")
        self.web.ver("3 selecionadas", ".decisoes-escolha")
        self.foto("tela-selecao")
        self.web.clicar(".decisoes-escolha button", "Descartar")
        self.web.ver("3 descartadas.", "#feedback")
        self.web.esperar(NA_TELA % 3, "a pergunta escolhida sair")
        self.assertEqual(self.descartadas(), {n * 16 for n in "156"})
        self.assertNotIn("Entregas sem PR", self.web.texto("#conteudo"))
        self.web.clicar("#feedback button", "Desfazer")
        self.web.ver("Entregas sem PR: 2", "#conteudo")
        self.web.ver("3 trazidas de volta.", "#feedback")
        self.assertEqual(self.descartadas(), set())

    def test_entrega_fica_fora_do_numero_e_so_se_descarta(self):
        self.preparar()
        self.web.clicar("summary", "Entregas sem PR: 2")
        self.web.esperar("document.querySelectorAll('.decisoes-fim .decisao').length === 2", "as entregas")
        self.assertNotIn("Deixar para depois", self.web.texto(".decisoes-fim"))
        self.foto("tela-entregas")
        self.web.clicar(".decisoes-fim .decisao button", "Descartar")
        self.web.ver("Entregas sem PR: 1", "#conteudo")
        self.web.ver("Descartadas: 1", "#conteudo")
        self.web.esperar(CONTADOR % 4, "o número igual")

    def test_falha_ao_gravar_devolve_a_decisao(self):
        self.preparar()
        self.web.js("(() => { const antes = window.chatRequest; window.chatRequest = (caminho, corpo) => corpo ? Promise.reject(new Error('sem disco')) : antes(caminho, corpo); })()")
        self.web.clicar(".decisao button", "Descartar")
        self.web.ver("Não foi possível gravar: sem disco", "#feedback")
        self.web.esperar(NA_TELA % 4, "a decisão continuar")

    def abrir_no_painel(self, largura=None):
        self.preparar("quadro")
        if largura:
            self.web.js("(() => { window.Paineis.mesa.abrir('decisoes'); window.Paineis.mesa.fechar('decisoes'); const mesa = JSON.parse(localStorage['yabook.mesa']); Object.assign(mesa.p.decisoes, { l: %d, a: 640, x: 300, y: 60 }); localStorage['yabook.mesa'] = JSON.stringify(mesa); })()" % largura)
            self.preparar("quadro")
        self.web.js("window.Paineis.mesa.fechar('decisoes'); window.Paineis.mesa.abrir('decisoes'); 0")
        self.web.clicar(".dc-item[data-chave='%s'] .dc-alvo" % ("1" * 16))
        self.web.ver("O motivo da pergunta", ".dc-resposta")
        self.web.esperar(FIM, "o movimento terminar")

    def test_painel_descarta_a_aberta_e_a_outra_do_mesmo_coordenador(self):
        self.abrir_no_painel()
        self.foto("painel-aberta")
        self.web.clicar(".dc-tambem button", "Deixar para depois")
        self.web.ver("Deixada para depois.", "#feedback")
        self.web.esperar("!document.querySelector('.dc-tambem')", "a outra sair")
        self.assertEqual(self.web.js("window.marcas"), {"2" * 16: "depois"})
        self.assertEqual(self.descartadas(), set())
        self.web.clicar("#feedback button", "Desfazer")
        self.web.esperar("document.querySelector('.dc-tambem')", "a outra voltar")
        self.web.clicar(".dc-uma > .dc-rola .dc-resolve ~ .dc-marcas button", "Descartar")
        self.web.ver("Descartada.", ".dc-resolve")
        self.web.ver("Descartada.", "#feedback")
        self.web.esperar("document.querySelector('#pn-decisoes .pn-conta').textContent.trim() === '3'", "o número do painel")
        self.web.esperar(CONTADOR % 3, "o número do menu")
        self.assertEqual(self.descartadas(), {"1" * 16})
        self.foto("painel-descartada")
        self.web.clicar("#feedback button", "Desfazer")
        self.web.esperar("document.querySelector('.dc-resolve .botao.primario')", "a aberta voltar a esperar")
        self.web.ver("Trazida de volta.", "#feedback")  # gravado
        self.assertEqual(self.descartadas(), set())

    def test_painel_pelo_teclado(self):
        self.abrir_no_painel()
        self.web.js("document.querySelector('.dc-uma .dc-marcas [data-marca=descartada]').focus()")
        self.web.tecla("Enter")
        self.web.esperar("document.activeElement?.textContent === 'Desfazer'", "o foco em Desfazer")
        self.web.tecla("Enter")
        self.web.esperar("document.activeElement?.matches('.dc-uma h2')", "o foco na decisão aberta")

    def test_painel_estreito_nao_quebra(self):
        self.abrir_no_painel(340)
        self.assertEqual(self.web.js("Math.round(document.getElementById('pn-decisoes').getBoundingClientRect().width)"), 340)
        self.assertEqual(self.web.js(ESTREITA), [])
        # Um do lado do outro, e discretos: só o principal tem fundo.
        self.assertEqual(self.web.js("[...document.querySelectorAll('.dc-uma .dc-marcas')].map((linha) => new Set([...linha.children].map((no) => no.offsetTop)).size)"), [1, 1])
        self.assertEqual(self.web.js("getComputedStyle(document.querySelector('.dc-marcas .botao')).backgroundColor"), "rgba(0, 0, 0, 0)")
        self.foto("painel-340")


if __name__ == "__main__":
    unittest.main()
