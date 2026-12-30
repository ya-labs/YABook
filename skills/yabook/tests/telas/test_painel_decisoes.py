"""Painel Decisões no navegador de verdade, com decisões inventadas.

    python -m unittest discover -s skills/yabook/tests/telas -p test_painel_decisoes.py
"""
import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from exemplo import CHATS, Exemplo
from tasks_runtime import agents, fronts
from navegador import Navegador, encontrar
from tasks_runtime.decision_alert import Watch

# As decisões que o servidor daria. A leitura (`loadDecisions`) devolve o que está em `window.lidas`; a resposta inteira só
# chega quando o teste chama `window.chega[chave](texto)` ou `window.falha[chave](erro)`. A cópia fica em `window.copiado`.
DECISOES = """(() => {
  const atras = (horas) => new Date(Date.now() - horas * 3600000).toISOString(), dia = (n) => new Date(Date.parse(app.estado.hoje + "T12:00:00Z") + n * 86400000).toISOString().slice(0, 10);
  const frente = (numero, nome, cor) => ({ numero, nome, cor, papel: "coordenador" });
  const chat = (chave, face, horas, pergunta, recomendacao, mais = {}) => ({ chave, origem: "chat", texto: pergunta, resumo: pergunta, recomendacao, em: atras(horas), espera_desde: atras(horas), marca: null, prazo: null, frente: face,
    nome: "Conversa " + chave, chat: { agente: "claude", conversa: "conversa-" + chave }, link: "claude://exemplo/" + chave, tarefa: null, tarefa_titulo: null, numero: null, campos: { pergunta, recomendacao, ...mais.campos }, ...mais.item });
  const obra = frente(58, "+Tasks", "azul"), jardim = frente(56, "+Docs", "verde"), pintura = frente(98, "+Design", "laranja"), memoria = frente(4, "+IA", "preto");
  window.lidas = [
    chat("cor", pintura, 5, "Pinto a sala de azul?", "Sim, no tom claro."),
    chat("piso", obra, 30, "Troco o piso antes da pintura?", "Sim, o piso vem antes.", { campos: { se_sim: "A pintura começa na quinta.", se_nao: "O rodapé precisa ser refeito depois.", sobre: "O piso novo solta pó. A tinta fresca gruda nele." }, item: { tarefa: "c12", tarefa_titulo: "Trocar o piso", numero: 12 } }),
    chat("rodape", obra, 2, "Uso o rodapé branco?", ""),
    chat("muda", jardim, 80, "Planto a rosa na frente ou nos fundos?", "Na frente, que pega sol."),
    chat("luz", memoria, 1, "Posso ligar a energia?", "", { item: { espera: "permissao", campos: null } }),
    { ...chat("prazo", frente(60, "+Rotinas", "roxo"), 3, "Compro a tinta hoje?", "Sim, 3 latas."), prazo: dia(1) },
    { ...chat("fila", obra, 3, "Item da fila", ""), origem: "fila" }, { ...chat("adiada", obra, 3, "Adiada", ""), marca: "depois" },
  ];
  window.abertos = []; window.pedidos = []; window.copiado = null; window.chega = {}; window.falha = {};
  window.reler = (itens) => { if (itens) window.lidas = itens; app.decisoes = { itens: window.lidas, ...window.queda }; };
  window.loadDecisions = async () => { window.reler(); };
  const deVerdade = window.chatRequest;  // a chave do aviso (#1230) não é pedido de decisão
  window.chatRequest = (caminho, corpo) => caminho.startsWith("/api/avisos/") ? deVerdade(caminho, corpo) : new Promise((sim, nao) => { window.pedidos.push([caminho, corpo ?? null]); const chave = decodeURIComponent(caminho.split("/").pop()); window.chega[chave] = (texto, espera_desde) => sim({ chave, texto, espera_desde }); window.falha[chave] = (erro) => nao(new Error(erro)); });
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async (texto) => { if (window.semCopia) throw new Error("negado"); window.copiado = texto; } } });
  document.addEventListener("click", (e) => { const link = e.target.closest?.("a[href^='claude:']"); if (link) { e.preventDefault(); window.abertos.push(link.getAttribute("href")); } }, true);
  window.reler();
})()"""
NO = "#pn-decisoes "
NOMES = "[...document.querySelectorAll('.dc-item')].map((item) => item.querySelector('.dc-quem').innerText.replace(/\\s+/g, ' ').trim())"
FIM = "document.getAnimations().every((item) => item.playState !== 'running' || item.effect.getTiming().iterations === Infinity)"


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class PainelDecisoesTest(unittest.TestCase):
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
        self.preparar()
        self.abrir_painel()
        self.web.esperar("document.querySelectorAll('.dc-item').length === 5", "a lista aparecer")

    def tearDown(self):
        if not self._outcome.success:
            destino = Path(os.environ.get("YABOOK_TELAS_IMAGENS") or tempfile.mkdtemp(prefix="yabook-telas-falha-")) / (self._testMethodName + ".png")
            self.web.imagem(destino)
            print("\nImagem da falha: %s" % destino)
        else:
            self.assertEqual(self.web.erros, [], "o navegador registrou erros")

    def preparar(self):
        self.web.ver("Trocar a vitrine")
        self.web.esperar("app.decisoes && !app.decisoesCarregando", "a primeira leitura do servidor")  # senão ela chega depois e troca as inventadas
        self.web.js(DECISOES)

    def abrir_painel(self):
        self.web.clicar(".pn-atalho", "Decisões")
        self.web.esperar("!document.getElementById('pn-decisoes').hidden", "o painel abrir")

    def abrir(self, chave):
        self.web.clicar(".dc-item[data-chave=%s] .dc-alvo" % chave)
        self.assentar()

    def sair(self):
        """Tira o mouse e o foco da lista, que para enquanto a pessoa está nela."""
        self.web._mouse("mouseMoved", 300, 500)
        self.web.js("document.activeElement.blur()")

    def copia_lenta(self):
        self.web.js("""Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: (texto) => new Promise((fim) => { window.terminar = () => { window.copiado = texto; fim(); }; }) } })""")

    def assentar(self):
        self.web.esperar(FIM, "o movimento terminar")

    def reler(self, troca=""):
        """A leitura nova chega com outros objetos, como a do servidor."""
        self.web.js("window.reler(JSON.parse(JSON.stringify(window.lidas))%s)" % troca)
        self.web.js("new Promise((fim) => setTimeout(fim, 1200))")  # a conferência é de um em um segundo

    def largura(self, largura, altura=640):
        self.web.js("(() => { const mesa = JSON.parse(localStorage['yabook.mesa']); Object.assign(mesa.p.decisoes, { l: %d, a: %d, x: 300, y: 60 }); localStorage['yabook.mesa'] = JSON.stringify(mesa); })()" % (largura, altura))
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url)
        self.preparar()
        self.web.js("Paineis.mesa.fechar('decisoes'); Paineis.mesa.abrir('decisoes')")
        self.web.esperar("document.querySelectorAll('.dc-item').length === 5", "a lista aparecer")

    def test_a_janela_nao_desliga_os_relogios_da_aba(self):
        # Cada janela numera os relógios a partir do 1: limpar na aba o número que a janela deu derruba um relógio do Tasks.
        self.addCleanup(self.web.js, "documentPictureInPicture?.window?.close()")
        self.web.clicar("#pn-decisoes [data-mais]")
        self.web.clicar("#pn-decisoes .pn-menu button", "Abrir em janela própria")
        self.web.esperar("documentPictureInPicture.window?.document.getElementById('pn-decisoes')", "o painel ir para a janela")
        janela = self.web.janela()
        self.addCleanup(janela.fechar)
        janela.esperar("document.querySelectorAll('.dc-item').length === 5", "a lista chegar")
        self.web.js("""(() => { window.alheios = []; const meus = new Set();
          for (const nome of ["setTimeout", "setInterval"]) { const antes = window[nome]; window[nome] = (...a) => { const id = antes(...a); meus.add(id); return id; }; }
          for (const nome of ["clearTimeout", "clearInterval"]) { const antes = window[nome]; window[nome] = (id) => { if (id && !meus.has(id) && id < 50) window.alheios.push(id); antes(id); }; }
        })()""")
        janela.clicar(".dc-item .dc-alvo")
        janela.esperar("document.querySelector('#pn-decisoes [data-trocar]')", "o botão Trocar da decisão")
        for _ in range(4):
            janela.js("""(() => { const botao = document.querySelector('#pn-decisoes [data-trocar]');
              botao.dispatchEvent(new PointerEvent('pointerover', { bubbles: true })); botao.dispatchEvent(new PointerEvent('pointerout', { bubbles: true })); })()""")
        janela.clicar("#pn-decisoes [data-fechar]")
        self.web.esperar("!documentPictureInPicture.window", "a janela fechar")
        self.assertEqual(self.web.js("window.alheios"), [])

    def test_o_aviso_com_desfazer_sai_na_janela_em_que_a_pessoa_clicou(self):
        self.addCleanup(self.web.js, "documentPictureInPicture?.window?.close()")
        self.web.clicar("#pn-decisoes [data-mais]")
        self.web.clicar("#pn-decisoes .pn-menu button", "Abrir em janela própria")
        self.web.esperar("documentPictureInPicture.window?.document.getElementById('pn-decisoes')", "o painel ir para a janela")
        janela = self.web.janela()
        self.addCleanup(janela.fechar)
        janela.esperar("document.querySelectorAll('.dc-item').length === 5", "a lista chegar")
        janela.clicar(".dc-item .dc-alvo")
        janela.esperar("document.querySelector('[data-marca=depois]')", "a decisão aberta")
        self.web.js("window.chatRequest = async (caminho, corpo) => ({ marcas: Object.fromEntries(corpo.chaves.map((chave) => [chave, corpo.marca])) }); 0")
        antes = self.web.js("app.decisoes.itens.filter((item) => item.marca === 'depois').length")
        janela.clicar("[data-marca=depois]")
        janela.esperar("document.getElementById('feedback').textContent.includes('Desfazer')", "o aviso na janela")
        self.assertEqual(self.web.js("document.getElementById('feedback').textContent"), "")
        janela.clicar("#feedback button", "Desfazer")
        self.web.esperar("app.decisoes.itens.filter((item) => item.marca === 'depois').length === %d" % antes, "a marca sair")
        # A falha e o sino também avisam lá; clicando na aba, o aviso é da aba.
        self.web.js("window.chatRequest = async () => { throw new Error('sem rede'); }; 0")
        janela.clicar(".pn-cab .aviso-decisoes")
        janela.esperar("document.getElementById('feedback').textContent.includes('sem rede')", "a falha do sino na janela")
        self.assertEqual(self.web.js("document.getElementById('feedback').textContent"), "")
        self.web.js("document.body.click(); announce('Da aba')")
        self.assertEqual(self.web.js("document.getElementById('feedback').textContent"), "Da aba")

    def test_na_janela_propria_copia_la_le_a_novidade_e_abre_o_chat_pela_aba(self):
        self.addCleanup(self.web.js, "documentPictureInPicture?.window?.close()")
        self.web.clicar("#pn-decisoes [data-mais]")
        self.web.clicar("#pn-decisoes .pn-menu button", "Abrir em janela própria")
        self.web.esperar("documentPictureInPicture.window?.document.getElementById('pn-decisoes')", "o painel ir para a janela")
        janela = self.web.janela()
        self.addCleanup(janela.fechar)
        janela.esperar("document.querySelectorAll('.dc-item').length === 5", "a lista chegar")
        # Copiar é da janela que está com a pessoa: a da aba, sem foco, o navegador recusa.
        janela.js("""Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async (texto) => { window.copiado = texto; } } })""")
        janela.clicar(".dc-item[data-chave=cor] .dc-bt")
        janela.ver("Copiada", ".dc-item[data-chave=cor]")
        self.assertEqual(janela.js("window.copiado"), "Sim, no tom claro.")
        self.assertIsNone(self.web.js("window.copiado"))
        self.web.esperar("window.abertos.length === 1", "a aba abrir o chat")
        self.assertEqual(self.web.js("window.abertos"), ["claude://exemplo/cor"])
        self.web.js("Object.defineProperty(document, 'hidden', { configurable: true, get: () => true })")
        self.addCleanup(self.web.js, "delete document.hidden")
        janela._mouse("mouseMoved", 5, 5)
        janela.js("document.activeElement.blur()")
        self.web.js("window.reler(window.lidas.filter((item) => item.chave !== 'muda'))")
        janela.esperar("document.querySelectorAll('.dc-item').length === 4", "a leitura nova aparecer")

    # Lista
    def test_ordem_contagem_e_uma_entrada_por_coordenador(self):
        self.assertEqual(self.web.js(NOMES), ["Até amanhã Rotinas", "Docs", "Tasks +1", "Design", "Pede permissão IA"])
        self.assertEqual(self.web.js("[...document.querySelectorAll('.dc-esq small')].map((item) => item.innerText)"), ["3 h", "3 dias", "1 dia", "5 h", "1 h"])
        self.assertEqual(self.web.js("document.querySelector('#pn-decisoes .pn-nome').textContent"), "Decisões 6")
        self.assertNotIn("Sem recomendação", self.web.js("document.getElementById('pn-decisoes').textContent"))
        self.assertEqual(self.web.js("""(() => { const conta = document.querySelector('#pn-decisoes .pn-conta'), faixa = document.createRange(); faixa.selectNode(conta.previousSibling);
            return [Math.round(conta.getBoundingClientRect().left - faixa.getBoundingClientRect().right), getComputedStyle(conta).color === getComputedStyle(document.querySelector('#pn-decisoes .pn-bt')).color, getComputedStyle(conta).color !== getComputedStyle(conta.parentNode).color]; })()"""), [8, True, True])
        self.assertEqual(self.web.js("[...document.querySelectorAll('.dc-item .forte')].map((item) => item.innerText)"), ["3 h"])
        self.assertEqual(self.web.js("[...document.querySelectorAll('.dc-item')].map((item) => Boolean(item.querySelector('.dc-bt')))"), [True, True, True, True, False])
        self.assertEqual(self.web.js("document.querySelectorAll('.dc-item .ap-pausa').length"), 1)
        self.assertEqual(self.web.js("[...document.querySelectorAll('#pn-decisoes .dc button')].filter((botao) => !botao.dataset.a).length"), 0)

    def test_altura_do_cartao_acompanha_o_texto(self):
        """Em uma coluna, cada cartão tem a altura do próprio texto; em duas, só os da mesma fileira se igualam."""
        self.web.js("""window.lidas[3].campos.pergunta = 'Planto a rosa na frente da casa, que pega sol de manhã, ou nos fundos, perto do muro?'; window.reler()""")
        altos = "Object.fromEntries([...document.querySelectorAll('.dc-item')].map((item) => [item.dataset.chave, item.offsetHeight]))"
        self.web.esperar("%s.muda > %s.piso" % (altos, altos), "o de duas linhas mais alto")
        medidas = self.web.js(altos)
        self.assertEqual({medidas[chave] for chave in ("prazo", "piso", "cor")}, {medidas["piso"]})
        self.assertEqual(medidas["muda"] - medidas["piso"], 21)
        self.web.clicar(".dc-item[data-chave=muda] .dc-bt")
        self.web.ver("Copiada", ".dc-item[data-chave=muda]")
        self.assertEqual(self.web.js(altos), medidas)  # copiar não mexe nos de baixo
        self.largura(760)
        self.web.js("window.lidas[3].campos.pergunta = 'Planto a rosa na frente da casa, que pega sol de manhã, ou nos fundos, perto do muro?'; window.reler()")
        fileiras = "Object.values(Object.groupBy([...document.querySelectorAll('.dc-item')].map((item) => item.getBoundingClientRect()), (caixa) => caixa.top)).map((fila) => fila.map((caixa) => Math.round(caixa.height)))"
        self.web.esperar("%s[0]?.[0] > %s[2]?.[0]" % (fileiras, fileiras), "a primeira fileira mais alta")
        self.assertEqual([len(set(fila)) for fila in self.web.js(fileiras)], [1, 1, 1])

    def test_sem_coordenador_o_alto_da_aberta_mostra_so_o_numero(self):
        self.web.js("window.lidas.push({ ...window.lidas[1], chave: 'solta', origem: 'card', frente: null, nome: 'Trocar o rodapé da sala', chat: null, link: null, tarefa: 'c9', tarefa_titulo: 'Trocar o rodapé da sala', numero: 9, campos: { pergunta: 'Troco?', recomendacao: 'Sim.' }, recomendacao: 'Sim.' }); window.reler()")
        self.web.ver("Trocar o rodapé da sala", ".dc-item[data-chave=solta]")
        self.abrir("solta")
        self.assertEqual(self.web.texto(".dc-cab-t b"), "@9")
        self.web.ver("Trocar o rodapé da sala", ".dc-card")
        self.assertEqual(self.web.js("document.querySelectorAll('.dc-pe').length"), 0)  # sem chat, nada reservado

    def test_confidencial_bloqueada_nao_aparece(self):
        self.web.js("app.estado = { ...app.estado, tarefas: [...app.estado.tarefas, { id: 'c12', titulo: 'x', confidencial: 'bloqueado' }] }; window.reler()")
        self.web.esperar("document.querySelectorAll('.dc-item').length === 5 && !document.querySelector('.dc-item[data-chave=piso]')", "a decisão sumir")
        self.assertNotIn("piso", self.web.js("document.getElementById('pn-decisoes').textContent").lower())
        self.assertEqual(self.web.js("document.querySelector('#pn-decisoes .pn-nome').textContent"), "Decisões 5")
        self.web.js("app.estado = { ...app.estado, tarefas: app.estado.tarefas.map((item) => ({ ...item, confidencial: item.id === 'c12' ? 'disponivel' : item.confidencial })) }")
        self.web.esperar("document.querySelector('.dc-item[data-chave=piso]')", "a disponível voltar")
        self.web.js("app.estado = { ...app.estado, mapa_ocultos: ['c12'] }")
        self.web.esperar("!document.querySelector('.dc-item[data-chave=piso]')", "a da empresa sumir")

    def test_apontar_para_responder_mostra_a_resposta(self):
        x, y = self.web._ponto(".dc-item[data-chave=muda] .dc-bt", None)
        self.web._mouse("mouseMoved", x, y)
        opaco = "['.dc-q', '.dc-rec'].map((alvo) => getComputedStyle(document.querySelector('.dc-item[data-chave=muda] ' + alvo)).opacity)"
        self.web.esperar("%s.join() === '0,1'" % opaco, "a resposta no lugar da pergunta")

    def test_teclado_anda_na_lista_abre_e_volta_para_o_mesmo_item(self):
        self.web.js("document.querySelector('.dc-alvo').focus()")
        for tecla in ("End", "ArrowUp", "ArrowUp"):
            self.web.tecla(tecla)
        self.assertEqual(self.web.js("document.activeElement.dataset.foco"), "apiso")
        self.web.tecla("Enter")
        self.assentar()
        self.assertEqual(self.web.js("[document.activeElement.tagName, document.activeElement.innerText, document.querySelector('.dc-lista').inert]"), ["H2", "Troco o piso antes da pintura?", True])
        self.web.tecla("Escape")
        self.web.esperar("document.querySelector('.dc-uma').hidden", "a decisão fechar")
        self.assertEqual(self.web.js("[document.activeElement.dataset.foco, document.getElementById('pn-decisoes').hidden]"), ["apiso", False])

    # Decisão aberta
    def test_aberta_mostra_os_campos_e_as_outras_do_coordenador(self):
        self.abrir("piso")
        self.assertRegex(self.web.texto(".dc-uma"), r"^Tasks Espera há 1 dia Trocar Troco o piso antes da pintura\? Recomendado Sim, o piso vem antes\. Responder com o recomendado Abrir o chat Deixar para depois Descartar"
                         r" Se sim A pintura começa na quinta\. Se não O rodapé precisa ser refeito depois\. Resposta inteira Buscando O piso novo solta pó\. Trocar o piso @12 Tasks também pergunta Uso o rodapé branco\? Deixar para depois Descartar$")
        self.web.clicar(".dc-tambem button")
        self.assentar()
        self.assertEqual(self.web.texto(".dc-uma h2"), "Uso o rodapé branco?")
        self.assertEqual(self.web.texto(".dc-resolve"), "Responder no chat")

    def test_resposta_atrasada_nunca_aparece_na_decisao_errada(self):
        self.abrir("muda")
        self.web.clicar(".dc-trocar")
        self.web.clicar(".pn-troca button", "Design")
        self.assentar()
        self.assertEqual(self.web.texto(".dc-uma h2"), "Pinto a sala de azul?")
        self.web.js("window.chega.muda('A rosa fica na frente.')")
        self.web.js("new Promise((fim) => setTimeout(fim, 100))")
        self.assertNotIn("rosa", self.web.texto(".dc-uma"))
        self.web.ver("Buscando", ".dc-resposta")
        self.web.js("window.chega.cor('O azul claro abre a sala.')")
        self.web.ver("O azul claro abre a sala.", ".dc-resposta")
        self.web.clicar(".dc-trocar")
        self.web.clicar(".pn-troca button", "Docs")
        self.web.ver("A rosa fica na frente.", ".dc-resposta")
        self.assertEqual(self.web.js("window.pedidos.map(([caminho]) => caminho)"), ["/api/decisoes/muda", "/api/decisoes/cor"])

    def test_mesma_pergunta_de_novo_no_mesmo_chat_e_outra_decisao(self):
        """Com o servidor de verdade: ele repete a chave quando o chat faz a mesma pergunta depois da resposta da pessoa."""
        dela, chave, vigia, _ = self.perguntar("A versão velha está pronta.\n\nPosso publicar?")
        self.web.js("document.querySelector('.dc-item[data-chave=\"%s\"] .dc-alvo').click()" % chave)
        self.web.ver("A versão velha está pronta.", ".dc-resposta")
        antes = self.web.js(dela + ".espera_desde")
        self.falar(("user", "Ainda não, corrija o texto"), ("assistant", "O texto novo está corrigido.\n\nPosso publicar?"))
        vigia.tick()  # a página não pede nada: é o aviso dele que traz a leitura nova
        self.web.esperar("%s && %s.espera_desde !== '%s'" % (dela, dela, antes), "a pergunta repetida", 20)
        self.assertEqual(self.web.js(dela + ".chave"), chave)
        self.web.ver("O texto novo está corrigido.", ".dc-resposta")
        self.assertNotIn("velha", self.web.texto(".dc-uma"))

    def test_abrir_antes_do_vigia_nao_junta_recomendacao_velha_e_resposta_nova(self):
        """Com o servidor de verdade: a leitura guardada venceu, a pergunta se repetiu e a pessoa abriu antes da volta do vigia."""
        dela, chave, _, guardadas = self.perguntar("A versão velha está pronta.\n\nRecomendo publicar a velha.\n\nPosso publicar?")
        self.web.js("""Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async (texto) => { window.copiado = texto; } } })""")
        self.assertEqual(self.web.js(dela + ".recomendacao"), "Recomendo publicar a velha.")
        antes = self.web.js(dela + ".espera_desde")
        self.falar(("user", "Ainda não, corrija o texto"), ("assistant", "O texto novo está corrigido.\n\nRecomendo publicar a nova.\n\nPosso publicar?"))
        guardadas._memory["decisoes"]["time"] -= 60  # mais de 30 segundos guardada
        guardadas.wait = 20
        self.assertEqual(self.web.js(dela + ".espera_desde"), antes)  # a tela ainda não sabe
        self.web.js("document.querySelector('.dc-item[data-chave=\"%s\"] .dc-alvo').click()" % chave)
        self.web.ver("O texto novo está corrigido.", ".dc-resposta")
        self.assertIn("Recomendo publicar a nova.", self.web.texto(".dc-resolve"))
        self.assertNotIn("velha", self.web.texto(".dc-uma"))
        self.web.clicar(".dc-resolve button", "Responder com o recomendado")
        self.web.esperar("window.copiado", "a cópia")
        self.assertEqual(self.web.js("window.copiado"), "Recomendo publicar a nova.")

    def da_equipe(self, chat):
        """O chat passa a ser de um coordenador: o avulso fica em "Outros chats"."""
        agente = agents.create(self.base.base, "claude", "casa", CHATS[chat], self.base.id["frete"])
        fronts.define(self.base.base, "+Loja", agent=agents.reference(agente))

    def falar(self, *falas):
        agora = datetime.datetime.now().astimezone()
        with (self.base.casa / ".claude/projects/exemplo" / (CHATS["duvida"] + ".jsonl")).open("a", encoding="utf-8") as saida:
            for n, (quem, texto) in enumerate(falas):
                mensagem = dict(role="user", content=texto) if quem == "user" else dict(role="assistant", stop_reason="end_turn", content=[dict(type="text", text=texto)])
                saida.write(json.dumps(dict(type=quem, timestamp=(agora + datetime.timedelta(milliseconds=n)).isoformat(), entrypoint="cli", message=mensagem,
                                            **(dict(origin=dict(kind="human")) if quem == "user" else {})), ensure_ascii=False, separators=(",", ":")) + "\n")

    def perguntar(self, texto):
        """O chat faz a pergunta e o painel, sem nada inventado, mostra o cartão dela."""
        dela = "app.decisoes.itens.find((item) => item.chat?.conversa === '%s')" % CHATS["duvida"]
        self.web.abrir("about:blank")
        self.da_equipe("duvida")
        self.falar(("user", "Prepare a versão"), ("assistant", texto))
        guardadas = self.base.servidor.RequestHandlerClass.board.screens
        vigia = self.base.servidor.decisions = Watch(self.base.base, dict(self.base.cfg, avisar_decisoes=False), self.base.url, changed=lambda: guardadas.drop("decisoes"))
        vigia.tick()  # no quadro de verdade, de 30 em 30 segundos
        guardadas.drop("decisoes")
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.web.esperar("(loadDecisions(), app.decisoes && %s)" % dela, "a pergunta chegar", 20)
        self.web.esperar("!app.decisoesCarregando", "a leitura acabar", 20)
        chave = self.web.js(dela + ".chave")
        self.web.js("Paineis.mesa.abrir('decisoes')")
        self.web.esperar("document.querySelector('.dc-item[data-chave=\"%s\"]')" % chave, "o cartão")
        return dela, chave, vigia, guardadas

    # O aviso do sistema (#1230).
    SINOS = "[...document.querySelectorAll('.aviso-decisoes')].map((sino) => sino.getAttribute('aria-pressed') + ' ' + sino.title.split(': ')[1] + ' ' + sino.getAttribute('aria-busy'))"
    LIGADO, DESLIGADO = "true ligado false", "false desligado false"

    def sinos(self, *esperados):
        self.web.esperar("JSON.stringify(%s) === %s" % (self.SINOS, json.dumps(json.dumps(list(esperados), separators=(",", ":")))), "os sinos ficarem " + repr(esperados))

    def com_servidor(self):
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url + "#perguntas")
        self.web.js("Paineis.mesa.abrir('decisoes')")

    def na_config(self):
        return json.loads(self.base.config.read_text(encoding="utf-8"))["tasks"].get("avisar_decisoes")

    def test_sino_liga_e_desliga_no_painel_e_na_tela(self):
        self.com_servidor()
        self.sinos(self.LIGADO, self.LIGADO)
        desenho = "document.querySelector('#pn-decisoes .aviso-decisoes path').getAttribute('d')"
        inteiro = self.web.js(desenho)
        self.web.clicar("#pn-decisoes .aviso-decisoes")
        self.sinos(self.DESLIGADO, self.DESLIGADO)
        self.assertIs(self.na_config(), False)
        self.assertNotEqual(self.web.js(desenho), inteiro)
        self.web.ver("Notificações de decisões desligadas neste PC.", "#feedback")
        self.com_servidor()  # continua depois de recarregar
        self.sinos(self.DESLIGADO, self.DESLIGADO)
        self.web.clicar("#edicao .aviso-decisoes")
        self.sinos(self.LIGADO, self.LIGADO)
        self.assertIs(self.na_config(), True)
        self.assertEqual(self.web.js("document.querySelector('#edicao .aviso-decisoes').getAttribute('aria-label')"), "Notificar decisões novas neste PC")

    def test_sino_ja_comeca_desligado_para_quem_tem_isso_gravado(self):
        self.sinos(self.LIGADO)  # a leitura do painel terminou: nada lê o arquivo enquanto ele é trocado
        self.web.abrir("about:blank")
        texto = json.dumps(dict(tasks=dict(machine="casa", avisar_decisoes=False)))
        self.base.config.write_text(texto, encoding="utf-8")
        self.com_servidor()
        self.sinos(self.DESLIGADO, self.DESLIGADO)
        self.assertEqual(self.base.config.read_text(encoding="utf-8"), texto)  # abrir a tela não grava nada

    def test_sino_volta_e_diz_o_motivo_se_nao_gravar(self):
        self.com_servidor()
        self.sinos(self.LIGADO, self.LIGADO)
        texto = self.base.config.read_text(encoding="utf-8")
        self.base.config.write_text("{", encoding="utf-8")
        self.web.clicar("#pn-decisoes .aviso-decisoes")
        self.web.ver("Não foi possível mudar as notificações: Não consegui ler a configuração deste PC", "#feedback")
        self.sinos(self.LIGADO, self.LIGADO)
        self.assertEqual(self.base.config.read_text(encoding="utf-8"), "{")
        self.base.config.write_text(texto, encoding="utf-8")
        self.web.erros.clear()  # o navegador registra a resposta 400, que é a esperada

    def test_sino_cabe_no_painel_estreito(self):
        self.largura(300)
        self.assertTrue(self.web.js("(() => { const cab = document.querySelector('#pn-decisoes .pn-cab'); return cab.scrollWidth <= cab.clientWidth + 1 && [...cab.children].every((no) => no.getBoundingClientRect().right <= cab.getBoundingClientRect().right + 1); })()"))
        self.assertGreater(self.web.js("document.querySelector('#pn-decisoes .pn-nome').getBoundingClientRect().width"), 50)

    def test_resposta_de_outra_pergunta_trava_ate_reler_a_lista(self):
        self.web.js("window.loadDecisions = () => new Promise((fim) => { window.leu = () => { window.reler(window.lidas.map((item) => item.chave === 'muda' ? { ...item, espera_desde: 'depois', recomendacao: 'Nos fundos.' } : item)); fim(); }; })")
        self.abrir("muda")
        self.web.js("window.chega.muda('Texto novo.', 'depois')")
        self.web.ver("A pergunta mudou. Lendo a nova.", ".dc-resolve")
        self.assertEqual(self.web.js("document.querySelectorAll('.dc-resolve button').length"), 0)
        self.assertNotIn("Texto novo.", self.web.texto(".dc-uma"))
        self.assertNotIn("Na frente, que pega sol.", self.web.texto(".dc-uma"))
        self.web.js("window.leu()")
        self.web.ver("Nos fundos.", ".dc-resolve")
        self.web.js("window.chega.muda('Texto novo.', 'depois')")
        self.web.ver("Texto novo.", ".dc-resposta")
        self.assertEqual(self.web.texto(".dc-resolve button"), "Responder com o recomendado")

    def test_lista_que_nao_muda_nao_deixa_responder(self):
        self.abrir("muda")
        self.web.js("window.chega.muda('Texto novo.', 'depois')")
        self.web.ver("A pergunta mudou, e a lista não foi lida de novo.", ".dc-resposta")
        self.assertEqual(self.web.js("document.querySelectorAll('.dc-resolve button').length"), 0)
        self.web.clicar(".dc-resposta button", "Tentar de novo")
        self.web.ver("Buscando", ".dc-resposta")

    def test_releitura_que_falha_avisa_uma_vez_so(self):
        self.abrir("muda")
        self.web.js("window.queda = { erro: 'sem rede' }; window.chega.muda('Texto novo.', 'depois')")
        self.web.ver("A pergunta mudou, e a lista não foi lida de novo.", ".dc-resposta")
        texto = self.web.texto("#pn-decisoes")
        self.assertEqual([texto.count(parte) for parte in ("Tentar de novo", "A pergunta mudou", "Lendo a nova", "Lista desatualizada")], [1, 1, 0, 0])
        self.web.clicar(".dc-resposta button", "Tentar de novo")
        self.web.ver("A pergunta mudou. Lendo a nova.", ".dc-resolve")
        self.assertNotIn("Tentar de novo", self.web.texto("#pn-decisoes"))
        self.web.clicar(".dc-recolhe")
        self.web.ver("Lista desatualizada", ".dc-velha")  # na lista, o aviso dela volta

    def test_pergunta_pela_ferramenta_nao_e_falha(self):
        """Com o servidor de verdade: o agente perguntou no meio da rodada, e a resposta inteira ainda não existe."""
        self.web.abrir("about:blank")
        self.da_equipe("pedido")
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        dela = "app.decisoes?.itens.find((item) => item.chat?.conversa === '%s')" % CHATS["pedido"]
        self.web.esperar(dela, "a pergunta chegar", 20)
        self.web.js("Paineis.mesa.abrir('decisoes')")
        cartao = ".dc-item[data-chave=\"%s\"] .dc-alvo" % self.web.js(dela + ".chave")
        self.web.esperar("document.querySelector('%s')" % cartao, "o cartão")
        self.web.js("document.querySelector('%s').click()" % cartao)
        self.web.ver("O agente está esperando você; a resposta inteira ainda não terminou.", ".dc-uma")
        self.web.ver("Qual tamanho da vitrine?", ".dc-uma h2")
        self.assertEqual(self.web.texto(".dc-resolve button"), "Responder no chat")
        for sobra in ("Tentar de novo", "Não carregou"):
            self.assertNotIn(sobra, self.web.texto(".dc-uma"))
        self.web.erros[:] = [erro for erro in self.web.erros if "404" not in erro]  # o navegador anota a resposta 404 esperada

    def test_resposta_no_ar_da_pergunta_antiga_nao_entra_na_nova(self):
        self.abrir("muda")
        self.web.js("window.velho = window.chega.muda")
        self.reler(".map((item) => item.chave === 'muda' ? { ...item, espera_desde: new Date().toISOString() } : item)")
        self.web.js("window.velho('Texto antigo.')")
        self.web.js("new Promise((fim) => setTimeout(fim, 100))")
        self.web.js("window.reler(app.decisoes.itens)")  # um desenho a mais: o texto antigo não pode ter ficado guardado na nova
        self.web.js("new Promise((fim) => setTimeout(fim, 1300))")
        self.assertNotIn("Texto antigo", self.web.texto(".dc-uma"))
        self.web.js("window.chega.muda('Texto novo.')")
        self.web.ver("Texto novo.", ".dc-resposta")

    def test_copiada_some_quando_a_recomendacao_muda(self):
        troca = ".map((item) => item.chave === 'muda' ? { ...item, recomendacao: '%s' } : item)"
        self.web.clicar(".dc-item[data-chave=muda] .dc-bt")
        self.web.ver("Copiada", ".dc-item[data-chave=muda]")
        self.sair()
        self.reler(troca % "Nos fundos.")
        self.web.ver("Responder", ".dc-item[data-chave=muda]")
        self.assertNotIn("Copiada", self.web.texto(".dc-lista"))
        self.abrir("muda")
        self.web.clicar(".dc-resolve button")
        self.web.ver("Copiada", ".dc-resolve")
        self.reler(troca % "Em um vaso.")
        self.web.ver("Em um vaso.", ".dc-bloco")
        self.assertEqual(self.web.texto(".dc-resolve button"), "Responder com o recomendado")

    def test_recusa_por_conteudo_da_empresa_esconde_os_campos(self):
        self.abrir("piso")
        self.web.js("window.falha.piso('Conteúdo da empresa: abra no computador do trabalho')")
        self.web.ver("Conteúdo da empresa", ".dc-resposta")
        for texto in ("Se sim", "Se não", "solta pó"):
            self.assertNotIn(texto, self.web.js("document.querySelector('.dc-uma').textContent"))

    def test_nao_carregou_tenta_de_novo_e_responder_segue_funcionando(self):
        self.abrir("muda")
        self.web.js("window.falha.muda('sem rede')")
        self.web.ver("Não carregou. Você já pode responder com o que está acima.", ".dc-resposta")
        self.web.clicar(".dc-resposta button", "Tentar de novo")
        self.web.ver("Buscando", ".dc-resposta")
        self.web.js("window.falha.muda('Conteúdo da empresa: abra no computador do trabalho')")
        self.web.ver("abra no computador do trabalho", ".dc-resposta")
        self.assertEqual(self.web.js("document.querySelectorAll('.dc-resposta button').length"), 0)
        self.web.clicar(".dc-resolve button", "Responder com o recomendado")
        self.web.ver("Copiada", ".dc-resolve")

    def test_decisao_respondida_em_outro_lugar_enquanto_aberta(self):
        self.abrir("muda")
        self.reler(".filter((item) => item.chave !== 'muda')")
        self.web.ver("Já não espera por você.", ".dc-resolve")
        self.assertEqual(self.web.texto(".dc-uma h2"), "Planto a rosa na frente ou nos fundos?")
        self.assertEqual(self.web.js("document.querySelectorAll('.dc-resolve button').length"), 0)
        self.assertEqual(self.web.js("document.querySelector('#pn-decisoes .pn-nome').textContent"), "Decisões 5")
        self.web.clicar(".dc-pe button", "Ver as outras")
        self.web.esperar("document.querySelector('.dc-uma').hidden && document.querySelectorAll('.dc-item').length === 4", "a lista sem ela")

    def test_atualizar_nao_perde_texto_foco_nem_rolagem(self):
        self.web.js("window.lidas[3].campos.sobre = 'O sol bate de manhã.'; window.reler()")
        self.abrir("muda")
        self.web.js("window.chega.muda('Linha comprida.\\n\\n'.repeat(40))")
        self.web.clicar(".dc-ler button")
        self.assentar()
        self.web.js("(() => { document.querySelector('.dc-rola').scrollTop = 300; const faixa = document.createRange(); faixa.selectNodeContents(document.querySelector('.dc-texto p')); getSelection().removeAllRanges(); getSelection().addRange(faixa); })()")
        self.web.js("document.querySelector('.dc-ler button').focus({ preventScroll: true })")
        self.reler()
        self.assertEqual(self.web.js("[document.querySelector('.dc-rola').scrollTop, document.activeElement.dataset.foco, String(getSelection()).trim()]"), [300, "inteira", "Linha comprida."])
        # O que se digita fora do painel também fica: a leitura nova não redesenha a página.
        self.web.escrever("#filtro", "vitrine")
        self.reler(".slice(1)")
        self.assertEqual(self.web.js("[document.activeElement.id, document.getElementById('filtro').value]"), ["filtro", "vitrine"])
        self.web.js("Paineis.mesa.painel({ id: 'outro', nome: 'Outro', montar(no) { no.append(no.ownerDocument.createElement('textarea')); } }); Paineis.mesa.abrir('outro')")
        self.web.clicar("#pn-outro textarea")
        self.web.chamar("Input.insertText", text="rascunho")
        self.reler(".slice(1)")
        self.assertEqual(self.web.js("[document.activeElement.tagName, document.activeElement.value]"), ["TEXTAREA", "rascunho"])

    def test_html_no_texto_nao_vira_codigo(self):
        mau = "<img src=x onerror='window.invadiu = 1'><script>window.invadiu = 1</script>"
        self.web.js("(() => { const mau = %s; window.lidas = window.lidas.map((item) => (item.chave !== 'piso' ? item : { ...item, texto: mau, recomendacao: mau, nome: mau, tarefa_titulo: mau, frente: { ...item.frente, nome: mau }, campos: { pergunta: mau, recomendacao: mau, se_sim: mau, se_nao: mau, sobre: mau } })); window.reler(); })()" % json.dumps(mau))
        self.web.ver("<img src=x", ".dc-lista")
        self.abrir("piso")
        self.web.js("window.chega.piso(%s)" % json.dumps(mau + "\n\n[clique](javascript:window.invadiu=1)"))
        self.web.ver("clique", ".dc-texto")
        self.web.clicar(".dc-trocar")
        self.web.ver("<img src=x", "#pn-decisoes .pn-troca")
        self.assertEqual(self.web.js("[document.querySelectorAll('#pn-decisoes :is(img, script, .dc-texto a)').length, window.invadiu ?? null]"), [0, None])

    # Responder
    def test_responder_so_copia_e_abre_o_chat(self):
        self.web.clicar(".dc-item[data-chave=muda] .dc-bt")
        self.web.ver("Copiada", ".dc-item[data-chave=muda]")
        self.web.ver("Cole no chat com Ctrl+V.", ".dc-item[data-chave=muda]")
        self.assertEqual(self.web.js("[window.copiado, window.abertos, window.pedidos]"), ["Na frente, que pega sol.", ["claude://exemplo/muda"], []])
        self.abrir("piso")
        self.web.ver("Abrir o chat", ".dc-pe")
        self.assertLess(self.web.js("(() => { const meio = (alvo) => { const r = document.querySelector(alvo).getBoundingClientRect(); return r.left + r.width / 2; }; return Math.abs(meio('.dc-pe .botao') - meio('.dc-resolve .botao')); })()"), 1)
        abaixo = "document.querySelector('.dc-resposta').getBoundingClientRect().top"
        antes = self.web.js(abaixo)
        self.web.clicar(".dc-resolve button")
        self.web.ver("Copiada. Cole no chat com Ctrl+V", ".dc-resolve")
        self.assertEqual(self.web.js(abaixo), antes)
        self.assertEqual(self.web.js("[window.copiado, window.abertos.length, document.activeElement.innerText]"), ["Sim, o piso vem antes.", 2, "Abrir o chat"])
        self.web.clicar(".dc-pe a", "Abrir o chat")
        self.assertEqual(self.web.js("[window.abertos.length, window.pedidos.filter(([, corpo]) => corpo).length]"), [3, 0])

    def test_nao_copiou_avisa_e_nao_tira_a_pessoa_da_tela(self):
        self.web.js("window.semCopia = true")
        self.abrir("muda")
        self.web.clicar(".dc-resolve button")
        self.web.ver("Não copiou. Copie o texto acima.", ".dc-resolve")
        self.assertEqual(self.web.js("window.abertos"), [])
        self.web.ver("Abrir o chat", ".dc-pe")

    def sem_link(self, resposta):
        """O chat 'muda' passa a ser aberto pelo servidor, que devolve `resposta`."""
        self.web.js("window.lidas[3].link = null")
        self.reler()
        self.web.js("window.pedir = window.chatRequest; window.chatRequest = async (caminho, corpo) => { if (!corpo) return window.pedir(caminho); window.pedidos.push([caminho, corpo]); return %s; }" % json.dumps(resposta))

    def test_chat_de_terminal_nao_apaga_o_que_foi_copiado(self):
        self.sem_link(dict(modo="comando", texto="claude --resume x"))
        self.web.clicar(".dc-item[data-chave=muda] .dc-bt")
        self.web.ver("O chat está no terminal", ".dc-item[data-chave=muda]")
        self.assertEqual(self.web.js("window.copiado"), "Na frente, que pega sol.")
        self.abrir("muda")
        self.web.clicar(".dc-resolve button")
        self.web.ver("Copiada. Cole no chat do terminal", ".dc-resolve")
        self.web.clicar(".dc-pe button", "Abrir o chat")
        self.web.esperar("window.pedidos.filter(([, corpo]) => corpo).length === 3", "o pedido do botão")
        self.web.ver("claude --resume x", ".dc-comando pre")
        self.assertEqual(self.web.js("window.copiado"), "Na frente, que pega sol.")
        self.web.clicar(".dc-comando button", "Copiar o comando")
        self.web.ver("Comando copiado", ".dc-comando")
        self.assertEqual(self.web.js("window.copiado"), "claude --resume x")
        self.assertEqual(self.web.texto(".dc-resolve button"), "Responder com o recomendado")  # a resposta saiu da área de transferência

    def test_chat_de_outro_computador_diz_isso(self):
        self.sem_link(dict(modo="aviso", texto="O histórico desta conversa não está nesta máquina."))
        self.web.clicar(".dc-item[data-chave=muda] .dc-bt")
        self.web.ver("O chat está em outro computador.", ".dc-item[data-chave=muda]")
        self.abrir("muda")
        self.web.clicar(".dc-resolve button")
        self.web.ver("Copiada. O chat está em outro computador", ".dc-resolve")
        self.assertNotIn("Cole no", self.web.texto("#pn-decisoes"))

    def test_clique_duplo_e_copia_lenta_valem_uma_vez(self):
        self.web.js("""window.copias = 0; Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: (texto) => { window.copias++; return new Promise((fim) => { window.terminar = fim; }); } } })""")
        x, y = self.web._ponto(".dc-item[data-chave=muda] .dc-bt", None)
        self.web._mouse("mouseMoved", x, y)
        for vez in (1, 2):
            for tipo in ("mousePressed", "mouseReleased"):
                self.web._mouse(tipo, x, y, button="left", clickCount=vez)
        self.web.js("document.querySelector('.dc-item[data-chave=muda] .dc-bt').click()")  # de novo, com a cópia ainda andando
        self.web.js("window.terminar()")
        self.web.ver("Copiada", ".dc-item[data-chave=muda]")
        self.assertEqual(self.web.js("[window.copias, window.abertos.length, document.querySelector('.dc-uma').hidden]"), [1, 1, True])
        self.web._mouse("mousePressed", x, y, button="left", clickCount=2)  # agora o botão já saiu: o segundo clique cai no cartão
        self.web._mouse("mouseReleased", x, y, button="left", clickCount=2)
        self.assertEqual(self.web.js("[window.abertos.length, document.querySelector('.dc-uma').hidden]"), [1, True])

    def test_copia_que_termina_com_outra_decisao_aberta_so_avisa(self):
        self.copia_lenta()
        for origem in ("aberta", "lista"):
            with self.subTest(origem=origem):
                if origem == "aberta":
                    self.abrir("piso")
                    self.web.clicar(".dc-resolve button")
                    self.web.clicar(".dc-recolhe")
                    self.web.esperar("document.querySelector('.dc-uma').hidden", "a lista")
                else:
                    self.web.clicar(".dc-item[data-chave=piso] .dc-bt")
                self.abrir("cor")
                self.web.js("document.querySelector('.dc-trocar').focus()")
                self.web.js("window.terminar()")
                self.web.ver("Resposta copiada, de Tasks: “Troco o piso antes da pintura?”", ".pn-recado")
                self.assertEqual(self.web.js("[window.copiado, window.abertos.length, document.activeElement.dataset.foco]"), ["Sim, o piso vem antes.", 0, "trocar"])
                self.web.ver("Pinto a sala de azul?", ".dc-uma h2")
                self.web.clicar(".dc-recolhe")
                self.web.esperar("document.querySelector('.dc-uma').hidden", "a lista")
                self.web.js("window.reler(window.lidas.map((item) => item.chave === 'piso' ? { ...item, espera_desde: '%s' } : item))" % origem)  # volta a ter o botão
                self.sair()
                self.web.esperar("document.querySelector('.dc-item[data-chave=piso] .dc-bt')", "o botão de volta")

    def test_decisao_que_muda_durante_a_copia_nao_abre_o_chat(self):
        self.web.js("""Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: () => new Promise((fim) => { window.terminar = fim; }) } })""")
        self.web.clicar(".dc-item[data-chave=muda] .dc-bt")
        self.web.js("window.reler(window.lidas.map((item) => item.chave === 'muda' ? { ...item, recomendacao: 'Nos fundos.' } : item)); window.terminar()")
        self.web.ver("Essa decisão mudou ou já não espera por você.", ".pn-recado")
        self.assertEqual(self.web.js("[window.abertos.length, document.querySelector('.dc-lista').innerText.includes('Copiada')]"), [0, False])

    def test_texto_copiado_e_uma_linha_sem_controle(self):
        self.web.js("window.lidas[3].recomendacao = 'Na\\u202e frente,\\r\\n  que\\tpega\\u0007 sol.\\u2066'; window.reler()")
        self.web.js("new Promise((fim) => setTimeout(fim, 1200))")
        self.web.clicar(".dc-item[data-chave=muda] .dc-bt")
        self.web.esperar("window.copiado", "a cópia")
        self.assertEqual(self.web.js("window.copiado"), "Na frente, que pega sol.")

    # A lista parada
    def test_lista_nao_muda_sob_o_mouse_nem_sob_o_foco(self):
        chaves = "[...document.querySelectorAll('.dc-item')].map((item) => item.dataset.chave).join()"
        antes = self.web.js(chaves)
        nova = "[{ ...window.lidas[0], chave: 'nova', prazo: '2000-01-01', frente: { ...window.lidas[0].frente, nome: '+Nova' } }, ...window.lidas.filter((item) => item.chave !== 'cor')]"
        x, y = self.web._ponto(".dc-item[data-chave=piso] .dc-alvo", None)
        self.web._mouse("mouseMoved", x, y)
        self.web.js("window.primeiras = window.lidas; window.reler(%s)" % nova)
        self.web.ver("Já não espera por você.", ".dc-item[data-chave=cor]")
        self.assertEqual(self.web.js(chaves), antes)
        self.assertEqual(self.web.js("document.querySelector('#pn-decisoes .pn-nome').textContent"), "Decisões 5")  # o número anda com a lista
        self.web._mouse("mouseMoved", 300, 500)
        self.web.esperar(chaves + ".startsWith('nova,')", "o novo entrar quando o mouse sai")
        self.web.js("window.reler(window.primeiras)")
        self.web.esperar("%s === '%s'" % (chaves, antes), "a lista de antes")
        self.web.js("document.querySelector('#pn-decisoes [data-fechar]').focus()")
        for _ in range(12):  # pelo teclado, para o foco ser o de quem anda pela tela
            if self.web.js("Boolean(document.querySelector('.dc-lista :focus-visible'))"):
                break
            self.web.tecla("Tab")
        self.web.js("window.reler(%s)" % nova)
        self.web.js("new Promise((fim) => setTimeout(fim, 1300))")
        self.assertEqual(self.web.js(chaves), antes)
        self.web.js("document.activeElement.blur()")
        self.web.esperar(chaves + ".startsWith('nova,')", "o novo entrar quando o foco sai")

    def test_cartao_nao_troca_de_texto_sob_o_mouse_e_o_clique_velho_nao_copia(self):
        cartao = ".dc-item[data-chave=muda]"
        x, y = self.web._ponto(cartao + " .dc-bt", None)
        self.web._mouse("mouseMoved", x, y)
        self.web.js("window.reler([...window.lidas.map((item) => item.chave === 'muda' ? { ...item, recomendacao: 'Nos fundos.' } : item), { ...window.lidas[3], chave: 'jardim2' }])")
        self.web.js("new Promise((fim) => setTimeout(fim, 1300))")
        self.assertIn("Na frente, que pega sol.", self.web.js("document.querySelector('%s').textContent" % cartao))
        self.assertNotIn("+1", self.web.texto(cartao))
        self.assertEqual(self.web.js("document.querySelector('#pn-decisoes .pn-nome').textContent"), "Decisões 6")
        for tipo in ("mousePressed", "mouseReleased"):
            self.web._mouse(tipo, x, y, button="left", clickCount=1)
        self.web.ver("Essa decisão mudou ou já não espera por você.", ".pn-recado")
        self.assertEqual(self.web.js("[window.copiado, window.abertos.length]"), [None, 0])
        self.assertIn("Nos fundos.", self.web.js("document.querySelector('%s').textContent" % cartao))
        for tipo in ("mousePressed", "mouseReleased"):
            self.web._mouse(tipo, x, y, button="left", clickCount=1)
        self.web.esperar("window.copiado === 'Nos fundos.'", "a recomendação nova ser copiada")
        self.sair()
        self.web.esperar("document.querySelector('#pn-decisoes .pn-nome').textContent === 'Decisões 7'", "o número acompanhar a lista")

    def test_clique_vale_para_o_cartao_em_que_apertou(self):
        x, y = self.web._ponto(".dc-item[data-chave=muda] .dc-alvo", None)
        self.web.js("document.querySelector('.dc-lista').dispatchEvent(new PointerEvent('pointerenter', { pointerType: 'touch' }))")  # no toque não há mouse parado em cima
        self.web._mouse("mousePressed", x, y, button="left", clickCount=1)
        self.web.js("document.querySelector('.dc-lista').dispatchEvent(new PointerEvent('pointerleave')); window.reler(window.lidas.filter((item) => item.chave !== 'prazo' && item.chave !== 'muda'))")
        self.web.js("new Promise((fim) => setTimeout(fim, 1300))")
        self.web._mouse("mouseReleased", x, y, button="left", clickCount=1)
        self.web.ver("Planto a rosa na frente ou nos fundos?", ".dc-uma h2")
        self.web.ver("Já não espera por você.", ".dc-resolve")

    def test_falha_de_leitura_com_lista_avisa(self):
        self.assertTrue(self.web.js("document.querySelector('.dc-velha').hidden"))
        self.web.js("window.queda = { erro: 'sem rede' }; window.reler()")  # vale também para a releitura que a página já tinha marcado
        self.web.ver("Lista desatualizada: a leitura falhou.", ".dc-velha")
        self.assertEqual(self.web.js("document.querySelectorAll('.dc-item').length"), 5)
        self.web.js("window.queda = null")
        self.web.clicar(".dc-velha button", "Tentar de novo")
        self.web.esperar("document.querySelector('.dc-velha').hidden", "o aviso sair")
        self.web.js("window.queda = { falhou: true }; window.reler()")
        self.web.ver("Lista desatualizada", ".dc-velha")

    def test_toque_mostra_antes_de_copiar(self):
        toque = "document.querySelector('.dc-item[data-chave=muda] .dc-bt').dispatchEvent(new PointerEvent('click', { bubbles: true, cancelable: true, pointerType: 'touch' }))"
        self.web.js(toque)
        self.assertEqual(self.web.js("[document.querySelector('.dc-item[data-chave=muda] .dc-bt').innerText, window.copiado]"), ["Copiar", None])
        self.web.js(toque)
        self.web.esperar("window.copiado === 'Na frente, que pega sol.'", "o segundo toque copiar")

    # Trocar
    def test_trocar_com_mouse_e_teclado(self):
        self.abrir("muda")
        x, y = self.web._ponto(".dc-trocar", None)
        self.web._mouse("mouseMoved", x, y)
        self.web.esperar("!document.querySelector('#pn-decisoes .pn-troca').hidden", "abrir com o mouse")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.pn-troca button')].map((item) => item.querySelector(':scope > span:not(.dc-ag)').firstChild.textContent + ' ' + item.getAttribute('aria-checked'))"),
                         ["Rotinas false", "Docs true", "Tasks false", "Design false", "IA false"])
        self.web._mouse("mouseMoved", 300, 500)
        self.web.esperar("document.querySelector('#pn-decisoes .pn-troca').hidden", "fechar sozinha")
        self.web.js("document.querySelector('.dc-trocar').focus()")
        for tecla in ("Enter", "End", "Enter"):
            self.web.tecla(tecla)
        self.assentar()
        self.assertEqual(self.web.js("[document.querySelector('.dc-uma h2').innerText, document.activeElement.className]"), ["Posso ligar a energia?", "dc-trocar"])
        self.web.ver("Pede permissão", ".dc-cab")
        self.assertEqual(self.web.js("document.querySelectorAll('.dc-cab .ap-pausa, .dc-resposta').length"), 1)

    def test_trocar_abre_a_decisao_que_o_texto_dizia(self):
        self.abrir("muda")
        self.web.clicar(".dc-trocar")
        self.reler(".map((item) => item.chave === 'cor' ? { ...item, chave: 'outra', texto: 'Outra?', campos: { pergunta: 'Outra?' } } : item)")
        self.web.clicar("#pn-decisoes .pn-troca button", "Design")
        self.web.ver("Essa decisão mudou ou já não espera por você.", ".pn-recado")
        self.assertEqual(self.web.texto(".dc-uma h2"), "Planto a rosa na frente ou nos fundos?")
        # Outra do mesmo coordenador passou à frente com o menu aberto: vale a que estava escrita.
        self.web.clicar(".dc-trocar")
        self.reler(".concat({ ...window.lidas[1], chave: 'urgente', prazo: '2000-01-01' })")
        self.web.clicar("#pn-decisoes .pn-troca button", "Tasks")
        self.assentar()
        self.web.js("window.chega.piso('É esta.')")
        self.web.ver("É esta.", ".dc-resposta")

    # Uma, nenhuma, sem leitura
    def test_uma_ja_nasce_aberta_e_nenhuma_diz_isso(self):
        self.web.js("window.reler(window.lidas.filter((item) => item.chave === 'muda')); Paineis.mesa.fechar('decisoes')")
        self.abrir_painel()
        self.web.ver("Planto a rosa", ".dc-uma")
        self.assertEqual(self.web.js("document.querySelectorAll('.dc-trocar, .dc-recolhe').length"), 0)
        self.web.js("document.querySelector('.dc-uma h2').focus()")
        self.web.tecla("Escape")  # não há lista para voltar: Esc fecha o painel
        self.assertTrue(self.web.js("document.getElementById('pn-decisoes').hidden"))
        self.web.js("window.reler([])")
        self.abrir_painel()
        self.web.ver("Nenhuma decisão esperando você", ".dc-vazio")
        self.assertEqual(self.web.js("document.querySelector('#pn-decisoes .pn-nome').textContent"), "Decisões")

    def test_sem_leitura_nao_diz_que_nao_ha_decisao(self):
        self.web.js("window.loadDecisions = async () => { app.decisoes = { itens: [], erro: 'sem rede' }; }; app.decisoes = null; Paineis.mesa.fechar('decisoes')")
        self.abrir_painel()
        self.web.ver("As decisões não foram lidas.", ".dc-vazio")
        self.web.js("window.loadDecisions = async () => window.reler()")
        self.web.clicar(".dc-vazio button", "Tentar de novo")
        self.web.esperar("document.querySelectorAll('.dc-item').length === 5", "a lista voltar")

    # Larguras, alturas e textos longos
    def test_cada_largura_e_altura_sem_corte_nem_vazamento(self):
        vaza = """(() => { const raiz = document.querySelector('.dc'), limite = raiz.getBoundingClientRect(); return [...raiz.querySelectorAll('.dc-uma:not([hidden]) *, .dc-lista *')].filter((no) => { const r = no.getBoundingClientRect(); return r.width && !no.closest('svg, .dc-lista[inert]') && (r.left < limite.left - 1 || r.right > limite.right + 1); }).map((no) => no.className || no.tagName); })()"""
        for largura, altura, classe, resposta in ((340, 430, "est", False), (400, 640, "est", False), (560, 760, "med", True), (560, 430, "med", False), (760, 640, "amp", True), (1050, 430, "amp", True)):
            with self.subTest(largura=largura):
                self.largura(largura, altura)
                self.assertEqual(self.web.js("[document.querySelector('.dc').className, document.querySelector('.dc-lista').classList.contains('nv-rec'), %s]" % vaza), ["dc " + classe, resposta, []])
                self.web.js("document.querySelector('.dc-item[data-chave=piso] .dc-alvo').click()")
                self.assentar()
                self.web.js("window.chega.piso('Uma frase com o motivo da troca do piso e o que muda na pintura. '.repeat(30))")
                self.web.ver("Ler inteira", ".dc-resposta")
                self.assertEqual(self.web.js(vaza), [])
                self.assertEqual(self.web.js("(() => { const texto = document.querySelector('.dc-texto').getBoundingClientRect(), ler = document.querySelector('.dc-ler').getBoundingClientRect(); return [texto.bottom <= ler.top + 1, Math.abs(texto.height / 22.5 - Math.round(texto.height / 22.5)) < 0.05]; })()"), [True, True])

    def test_mais_rola_e_some_no_fim(self):
        self.largura(340, 300)
        self.assertEqual(self.web.js("getComputedStyle(document.querySelector('.dc-mais')).visibility"), "visible")
        self.web.clicar(".dc-mais")
        self.web.esperar("document.querySelector('.dc-lista').scrollTop > 60", "a lista rolar")
        self.web.js("document.querySelector('.dc-lista').scrollTop = 9999")
        self.web.esperar("getComputedStyle(document.querySelector('.dc-mais')).visibility === 'hidden'", "o botão sumir no fim")

    def test_pergunta_adivinhada_longa_da_lugar_ao_titulo(self):
        longa = "Qual das opções fica melhor para a sala? " * 6
        self.web.js("(() => { const longa = %s; Object.assign(window.lidas[3], { texto: longa, campos: null }); Object.assign(window.lidas[1], { texto: longa, campos: null }); window.reler(); })()" % json.dumps(longa))
        self.web.ver("Conversa muda", ".dc-lista")
        self.web.ver("Trocar o piso", ".dc-lista")
        self.web.js("Object.assign(window.lidas[3], { nome: '%56 · +Docs', resumo: 'Qual delas fica?' }); window.reler()")
        self.web.ver("Qual delas fica?", ".dc-item[data-chave=muda]")  # o nome do coordenador não diz do que se trata
        self.abrir("muda")
        self.assertEqual(self.web.js("[document.querySelectorAll('.dc-uma h2 span').length, getComputedStyle(document.querySelector('.dc-uma h2')).fontSize]"), [6, "16.5px"])

    def test_pesos_de_letra_valem_sobre_a_regra_geral(self):
        self.abrir("piso")
        pesos = {".dc-quem.coord b": "700", ".dc-item .dc-q": "500", ".dc-bt": "500", ".dc-uma h2": "600", ".dc-cab-t b": "600", ".dc-resolve .botao.primario": "600", ".dc-trocar": "500", ".dc-bloco > span": "500", ".dc-seja b": "600", ".dc-seja span": "400", ".dc-resposta h3": "600", ".pn-conta": "500"}
        self.assertEqual(self.web.js("Object.fromEntries(%s.map((alvo) => [alvo, getComputedStyle(document.querySelector('#pn-decisoes ' + alvo)).fontWeight]))" % json.dumps(list(pesos))), pesos)

    def test_fechado_nao_pede_nada(self):
        self.web.clicar("#pn-decisoes [data-fechar]")
        self.web.js("window.lidas = window.lidas.slice(0, 1); window.reler(); document.querySelector('.dc-lista').dataset.antes = document.querySelectorAll('.dc-item').length")
        self.web.js("new Promise((fim) => setTimeout(fim, 1300))")
        self.assertEqual(self.web.js("[document.querySelectorAll('.dc-item').length, window.pedidos.length]"), [5, 0])


if __name__ == "__main__":
    unittest.main()
