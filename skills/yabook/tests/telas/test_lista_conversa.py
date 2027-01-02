"""A lista do painel Decisões em forma de conversa: em cima quem fala, no cartão só a pergunta. Tudo inventado."""
import json
import unittest

from exemplo import Exemplo
from navegador import Navegador, encontrar
from test_painel_decisoes import DECISOES, FIM

# `window.por(quantas, avulsas)`: perguntas de 20 a 140 letras, umas com recomendação, uma vencida, uma de permissão, e as dos outros chats.
DADOS = """(() => { const [cor, , , muda, , prazo] = window.lidas, dia = (n) => new Date(Date.parse(app.estado.hoje + "T12:00:00Z") + n * 86400000).toISOString().slice(0, 10);
  const linhas = [
    ["Corrigir o frete quando o pedido tem dois endereços de entrega", "Cobro um frete só ou um para cada endereço? Hoje o sistema soma os dois e o cliente reclama no fechamento do pedido, no caixa da loja nova?", "Cobre um para cada."],
    ["+Docs", "Posso trocar a capa?", ""],
    ["+Design", "Qual capa vai para a vitrine: a que mostra os preços ou a que mostra só as novidades da semana?", "A das novidades, porque os preços mudam toda semana e a vitrine ficaria velha antes da hora."],
    ["Desconto de aniversário some ao trocar a forma de pagamento", "Preciso da sua permissão para testar com a cópia dos dados de ontem.", ""],
    ["Etiqueta da estante sai cortada na impressora pequena", "Posso diminuir a letra do preço para caber o nome inteiro do produto?", ""],
    ["Relatório de vendas por vendedor não fecha com o caixa", "A diferença vem das trocas feitas no mesmo dia. Tiro as trocas do relatório ou mostro em uma linha separada, com o total embaixo?", "Mostre em uma linha separada."],
    ["Cadastro de cliente aceita telefone sem o código da cidade", "Bloqueio sem o código?", "Só avise, porque muito cliente antigo não tem o código e a fila do caixa pararia no sábado."],
    ["+Rotinas", "O resumo da semana sai na sexta à tarde ou na segunda cedo?", ""],
    ["Aviso de estoque baixo chega repetido no celular do gerente", "Junto os avisos em um só por dia, às 8h, ou aviso na hora só quando zerar?", ""]];
  const frentes = { "+Docs": muda.frente, "+Design": cor.frente, "+Rotinas": prazo.frente };
  window.fazer = (n, equipe = true) => { const [nome, texto, recomendacao] = linhas[n % 9], frente = n < 9 && frentes[nome] || null, chave = (equipe ? "e" : "a") + n, em = new Date(Date.now() - (200 - n * 5) * 3600000).toISOString();
    return { ...cor, chave, frente, equipe, texto, resumo: texto, recomendacao, campos: { pergunta: texto, recomendacao }, nome: (frente ? "Conversa" : nome.replace("+", "Loja ")) + (n > 8 ? " " + n : ""), chat: { agente: "claude", conversa: chave },
      espera: n % 9 === 3 ? "permissao" : null, em, espera_desde: em, prazo: n === 0 ? dia(-3) : n === 2 ? dia(1) : null }; };
  window.por = (quantas, avulsas = 0) => { const itens = [...Array(quantas).keys()].map((n) => window.fazer(n)); if (quantas > 2) itens.push({ ...window.fazer(2), chave: "e2b", em: new Date().toISOString(), prazo: null });
    window.reler([...itens, ...[...Array(avulsas).keys()].map((n) => window.fazer(n + 3, false))]); };
})()"""
# (O painel real não passa de 340 px para baixo: em 300, só o nome pode quase sumir.) O que sai do painel, encosta no que está à direita, some da linha do nome ou passa de duas linhas.
VAZA = """(() => { const caixa = (no) => no.getBoundingClientRect(), painel = caixa(document.querySelector('#pn-decisoes .dc')), fora = [];
  for (const no of document.querySelectorAll('#pn-decisoes .dc-lista *')) { const c = caixa(no); if (c.width && !no.closest('svg') && (c.left < painel.left || c.right > painel.right)) fora.push('sai ' + (no.className || no.tagName)); }
  for (const item of document.querySelectorAll('#pn-decisoes .dc-item')) { const nome = item.querySelector('.dc-quem b'), fim = item.querySelector('.dc-quem').lastElementChild, lado = item.querySelector('.dc-lado > *');
    if (lado && caixa(lado).left - caixa(fim).right < 8) fora.push('encosta ' + item.dataset.chave); if (painel.width >= 340 && caixa(nome).width < 24) fora.push('sem nome ' + item.dataset.chave);
    for (const p of item.querySelectorAll('.dc-fala p')) if (caixa(p).height > 43) fora.push('alto ' + item.dataset.chave); }
  return fora; })()"""
CAIXAS = "[...document.querySelectorAll('.dc-item, .dc-outros')].slice(0, %d).map((no) => { const r = no.getBoundingClientRect(), fala = (no.querySelector('.dc-fala') || no.firstChild).getBoundingClientRect(); return [no.dataset.chave, r.left, r.top, r.height, fala.left, fala.top, fala.width].join(); })"
# O menor contraste do texto `no` com o que está atrás dele, em todas as cores de frente e paletas, no claro e no escuro.
CONTRASTE = """((no) => { const tela = document.createElement('canvas').getContext('2d', { willReadFrequently: true }), raiz = document.documentElement, dono = no.closest('.coord'), ruins = [];
  const pintar = (cor) => { tela.fillStyle = cor; tela.fillRect(0, 0, 1, 1); return tela.getImageData(0, 0, 1, 1).data; };
  const luz = (cor) => [.2126, .7152, .0722].reduce((soma, peso, n) => { const v = cor[n] / 255; return soma + peso * (v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); }, 0);
  for (const tema of ['light', 'dark']) for (const [paleta] of PALETTES) for (const cor of ['azul', 'verde', 'laranja', 'roxo', 'marrom', 'amarelo', 'vermelho', 'preto', 'branco', 'rosa', 'ciano', 'cinza', 'limao']) {
    raiz.dataset.theme = tema; raiz.dataset.palette = paleta; dono.dataset.cor = cor;
    const pais = []; for (let pai = no; pai; pai = pai.parentElement) pais.unshift(getComputedStyle(pai).backgroundColor);
    pais.forEach(pintar); const fundo = luz(tela.getImageData(0, 0, 1, 1).data), texto = luz(pintar(getComputedStyle(no).color)), valor = (Math.max(fundo, texto) + .05) / (Math.min(fundo, texto) + .05);
    if (valor < 4.5) ruins.push([tema, paleta, cor, +valor.toFixed(2)].join(' ')); }
  return ruins; })(document.querySelector("%s"))"""
UM = "document.querySelector('.dc-item[data-chave=%s] %s')"


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class ListaConversaTest(unittest.TestCase):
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

    def abrir(self, largura, altura, janela=(1440, 900), dados="window.por(9, 4)"):
        web = self.web
        web.tamanho(*janela)
        web.abrir(self.base.url)
        lugar = dict(p=dict(decisoes=dict(aberto=False, modo="livre", x=300, y=60, l=largura, a=altura)), ordem=["decisoes"])
        web.js("localStorage.clear(); localStorage['yabook.mesa'] = %s" % json.dumps(json.dumps(lugar)))
        web.abrir("about:blank")
        web.abrir(self.base.url)
        web.ver("Trocar a vitrine")
        web.esperar("app.decisoes && !app.decisoesCarregando", "a primeira leitura do servidor")
        web.js(DECISOES)
        web.js(DADOS)
        self.dados(dados)

    def dados(self, dados):
        self.web.js("Paineis.mesa.fechar('decisoes'); %s; Paineis.mesa.abrir('decisoes')" % dados)
        self.web.esperar("document.querySelector('.dc-item, .dc-calma') && " + FIM, "a lista")

    def apontar(self, alvo):
        self.web._mouse("mouseMoved", *self.web._ponto(alvo, None))

    def esperar_leitura(self):
        self.web.js("new Promise((fim) => setTimeout(fim, 1300))")  # a conferência é de um em um segundo

    def test_nada_vaza_nem_encosta_em_nenhuma_largura(self):
        for janela, alto in (((1366, 630), 500), ((1920, 1080), 900)):
            self.abrir(740, alto, janela)
            for quantas in (1, 9, 40):
                self.dados("window.por(%d, 4)" % quantas)
                self.web.clicar(".dc-outros")
                for largura in (300, 340, 400, 499, 500, 620, 679, 680, 740):
                    with self.subTest(janela=janela, quantas=quantas, largura=largura):
                        self.web.js("document.querySelector('#pn-decisoes .dc').style.width = '%dpx'" % largura)
                        self.web.js("new Promise((fim) => requestAnimationFrame(() => requestAnimationFrame(fim)))")
                        self.assertEqual(self.web.js("[document.querySelector('#pn-decisoes .dc').offsetWidth, document.querySelectorAll('.dc-item').length]"), [largura, quantas + 4])
                        self.assertEqual(self.web.js(VAZA), [])

    def test_quem_fala_em_cima_e_so_a_pergunta_no_cartao(self):
        self.abrir(400, 800)
        nomes = self.web.js("[...document.querySelectorAll('.dc-item')].slice(0, 4).map((item) => [...item.querySelectorAll('.dc-quem > *')].map((no) => no.innerText))")
        self.assertRegex(nomes[0][0], r"^Venceu em \d\d/\d\d")
        self.assertEqual([nomes[0][1:], *nomes[1:]], [["Corrigir o frete quando o pedido tem dois endereços de entrega"], ["Até amanhã", "Design", "+1"], ["Docs"], ["Pede permissão", "Desconto de aniversário some ao trocar a forma de pagamento"]])
        self.assertEqual(self.web.js(UM % ("e1", ".dc-fala") + ".innerText.trim()"), "Posso trocar a capa?")
        self.assertRegex(self.web.js(UM % ("e2", ".dc-alvo") + ".getAttribute('aria-label')"), r"^Design, até amanhã, mais 1 pergunta, Qual capa vai")
        cor = "getComputedStyle(%s).color"
        self.assertNotEqual(self.web.js(cor % (UM % ("e1", ".dc-quem b"))), self.web.js(cor % (UM % ("e2", ".dc-quem b"))))  # cada coordenador na cor dele
        self.assertEqual(self.web.js(cor % (UM % ("e4", ".dc-quem b"))), self.web.js(cor % (UM % ("e4", ".dc-esq small"))))  # título de chat, neutro
        self.web.js("window.reler(window.lidas.map((item) => item.chave === 'e3' ? { ...item, prazo: '2020-01-01' } : item))")
        self.web.esperar("document.querySelector('.dc-item').dataset.chave === 'e3'", "a de prazo mais velho subir")
        self.assertIn("Pede permissão", self.web.texto(".dc-item[data-chave=e3] .dc-quem"))  # com os dois, vale a permissão
        self.assertNotIn("Venceu", self.web.texto(".dc-item[data-chave=e3] .dc-quem"))

    def test_apontar_copiar_e_sair_da_lista_nao_movem_nada(self):
        for largura in (400, 560, 740):
            with self.subTest(largura=largura):
                self.abrir(largura, 800)
                antes = self.web.js(CAIXAS % 20)
                self.apontar(".dc-item[data-chave=e2] .dc-bt")  # a resposta é mais longa que a linha
                self.web.esperar("getComputedStyle(%s).opacity === '1'" % (UM % ("e2", ".dc-rec")), "a resposta aparecer")
                self.assertEqual(self.web.js(CAIXAS % 20), antes)
                self.web.clicar(".dc-item[data-chave=e6] .dc-bt")
                self.web.ver("Copiada", ".dc-item[data-chave=e6]")
                self.assertIn("Cole no chat com Ctrl+V.", self.web.texto(".dc-item[data-chave=e6]"))
                self.assertNotIn("Bloqueio", self.web.texto(".dc-item[data-chave=e6]"))
                self.assertEqual(self.web.js(CAIXAS % 20), antes)
                self.web.js("window.reler(window.lidas.filter((item) => item.chave !== 'e0'))")
                self.web.ver("Já não espera por você.", ".dc-item[data-chave=e0]")
                self.assertEqual(self.web.js(CAIXAS % 20), antes)

    def test_outros_chats_avisa_permissao_e_abrir_nao_muda_as_de_cima(self):
        self.abrir(560, 900, (1440, 1000), "window.por(6, 4)")
        self.assertEqual(self.web.texto(".dc-outros"), "Outros chats 4 1 pede permissão")
        self.assertTrue(self.web.js("document.querySelector('.dc-lista').classList.contains('nv-rec')"))
        antes = self.web.js(CAIXAS % 7)
        self.web.clicar(".dc-outros")
        self.assertEqual(self.web.js("document.querySelectorAll('.dc-item').length"), 10)
        self.assertGreater(self.web.js("document.querySelector('.dc-lista').scrollHeight - document.querySelector('.dc-lista').clientHeight"), 0)
        self.assertEqual(self.web.js(CAIXAS % 7), antes)
        self.assertEqual(self.web.texto(".dc-outros"), "Outros chats 4")
        self.web.tecla("Enter")  # o foco continua na linha
        self.assertEqual(self.web.js("[document.querySelectorAll('.dc-item').length, document.activeElement.dataset.a]"), [6, "outros"])

    def test_so_outros_chats_abre_sem_tirar_a_linha_do_lugar(self):
        self.abrir(400, 640, dados="window.por(0, 4)")
        antes = self.web.js("document.querySelector('.dc-outros').getBoundingClientRect().top")
        self.web.ver("Nenhuma decisão esperando você", ".dc-lista .dc-calma")
        self.web.clicar(".dc-outros")
        self.assertEqual(self.web.js("[document.querySelector('.dc-outros').getBoundingClientRect().top, document.querySelectorAll('.dc-item').length]"), [antes, 4])

    def test_barra_de_rolagem_cabe_e_o_cartao_nao_muda_de_largura(self):
        self.abrir(400, 800, dados="window.por(3)")
        largura = "document.querySelector('.dc-fala').offsetWidth"
        sem = self.web.js("[document.querySelector('.dc-lista').offsetWidth - document.querySelector('.dc-lista').clientWidth, %s]" % largura)
        self.dados("window.por(40)")
        com = self.web.js("[document.querySelector('.dc-lista').offsetWidth - document.querySelector('.dc-lista').clientWidth, %s]" % largura)
        self.assertEqual((sem[0], com[0] > 0, com[1]), (0, True, sem[1]))
        self.assertLessEqual(self.web.js("document.querySelector('.dc-lista').getBoundingClientRect().right - document.querySelector('#pn-decisoes .dc').getBoundingClientRect().right"), 0)

    def test_rolagem_e_foco_ficam_quando_os_dados_atualizam(self):
        self.abrir(400, 600, dados="window.por(40, 4)")
        self.web.js("document.querySelector('.dc-alvo').focus()")
        for _ in range(12):
            self.web.tecla("ArrowDown")
        onde = "[document.activeElement.dataset.foco, document.querySelector('.dc-lista').scrollTop]"
        antes = self.web.js(onde)
        self.assertGreater(antes[1], 300)
        self.web.js("window.reler([{ ...window.fazer(1), chave: 'nova', prazo: '2020-01-01', frente: { ...window.fazer(1).frente, nome: '+Nova' } }, ...JSON.parse(JSON.stringify(window.lidas))])")
        self.esperar_leitura()
        self.assertEqual(self.web.js(onde), antes)
        self.web.tecla("End")
        self.web.tecla("Enter")
        self.web.esperar("document.activeElement.matches('.dc-uma h2') && " + FIM, "a decisão abrir")
        self.web.tecla("Escape")
        self.assertEqual(self.web.js("document.activeElement.dataset.foco"), "ae39")

    def test_deixada_para_depois_da_lugar_a_outra_do_mesmo_coordenador(self):
        self.abrir(400, 800)
        self.apontar(".dc-item[data-chave=e1] .dc-alvo")
        self.web.js("window.reler(window.lidas.map((item) => ['e2', 'e4'].includes(item.chave) ? { ...item, marca: 'depois' } : item))")
        self.web.esperar("!document.querySelector('.dc-item[data-chave=e2], .dc-item[data-chave=e4]')", "as adiadas saírem")
        self.web._mouse("mouseMoved", 5, 500)
        self.web.esperar("document.querySelector('.dc-item[data-chave=e2b]')", "a outra do Design entrar")
        self.assertEqual(self.web.texto(".dc-item[data-chave=e2b] .dc-quem"), "Design")

    def test_chat_avulso_nao_repete_o_titulo_no_cartao(self):
        self.abrir(400, 800, dados="window.reler([window.fazer(1), { ...window.fazer(4, false), texto: 'Qual das opções fica melhor? '.repeat(9), campos: null, resumo: 'Qual fica melhor?' }])")
        self.web.clicar(".dc-outros")
        self.assertEqual(self.web.texto(".dc-item[data-chave=a4] .dc-fala"), "Qual fica melhor?")
        self.web.clicar(".dc-item[data-chave=a4] .dc-alvo")
        self.web.clicar(".dc-trocar")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.pn-troca button')].map((no) => no.innerText.split('\\n').filter(Boolean))"), [["Docs"], ["Etiqueta da estante sai cortada na impressora pequena"]])
        self.assertEqual(self.web.js("new Set([...document.querySelectorAll('.pn-troca button')].map((no) => no.getBoundingClientRect().left)).size"), 1)  # uma linha por decisão

    def test_trocar_com_titulos_longos_nao_rola_para_o_lado(self):
        for largura in (340, 400, 740):
            with self.subTest(largura=largura):
                self.abrir(largura, 700)
                self.web.clicar(".dc-item[data-chave=e0] .dc-alvo")
                self.web.clicar(".dc-trocar")
                self.assertEqual(self.web.js("(() => { const caixa = document.querySelector('#pn-decisoes .pn-troca'); return [caixa.scrollWidth - caixa.clientWidth, caixa.children.length]; })()"), [0, 9])

    def test_coordenador_de_cor_neutra_nao_parece_titulo_de_chat(self):
        self.abrir(400, 800, dados="window.reler([...['preto', 'branco', 'cinza', null].map((cor, n) => ({ ...window.fazer(1), chave: 'n' + n, frente: { ...window.fazer(1).frente, nome: '+N' + n, cor } })), window.fazer(4)])")
        letra = "[...document.querySelectorAll('.dc-quem b')].map((no) => [getComputedStyle(no).fontWeight, getComputedStyle(no).color === getComputedStyle(document.body).color])"
        self.assertEqual(self.web.js(letra), [["700", True]] * 4 + [["500", False]])

    def test_nome_colorido_se_le_com_o_mouse_em_cima_e_marcado_no_trocar(self):
        self.abrir(400, 800, dados="window.reler([1, 2, 3].map((n) => window.fazer(n)))")
        self.web.js("document.head.append(Object.assign(document.createElement('style'), { textContent: '* { transition: none !important }' })); 0")
        nome = ".dc-item[data-chave=e1] .dc-quem b"
        with self.subTest("parado"):
            self.assertEqual(self.web.js(CONTRASTE % nome), [])
        self.apontar(".dc-item[data-chave=e1] .dc-alvo")
        with self.subTest("com o mouse em cima"):
            self.assertTrue(self.web.js("document.querySelector('.dc-item[data-chave=e1]').matches(':hover')"))
            self.assertEqual(self.web.js(CONTRASTE % nome), [])
        self.web.clicar(".dc-item[data-chave=e1] .dc-alvo")
        self.web.clicar(".dc-trocar")
        self.web.js("new Promise((fim) => setTimeout(fim, 300))")
        for estado, onde in (("marcado", "[aria-checked=true]"), ("com o mouse em cima", "[aria-checked=false]"), ("marcado e com o mouse em cima", "[aria-checked=true]")):
            alvo = ".pn-troca button%s .coord" % onde
            if "mouse" in estado:
                self.apontar(alvo)
            with self.subTest("Trocar, " + estado):
                self.assertEqual(self.web.js(CONTRASTE % alvo), [])

    def test_aviso_de_copia_que_falhou_nao_move_os_cartoes(self):
        for largura in (340, 400, 740):
            with self.subTest(largura=largura):
                self.abrir(largura, 800, dados="window.reler([1, 2, 4, 5].map((n) => ({ ...window.fazer(n), texto: 'Posso?', campos: { pergunta: 'Posso?', recomendacao: 'Sim.' }, recomendacao: 'Sim.' })))")
                antes = self.web.js(CAIXAS % 9)
                self.web.js("window.semCopia = true")
                self.web.clicar(".dc-item[data-chave=e1] .dc-bt")
                self.web.ver("Não copiou", ".dc-item[data-chave=e1]")
                self.assertEqual(self.web.js(CAIXAS % 9), antes)

    def test_trocar_nao_diz_so_conversa(self):
        self.abrir(400, 800, dados="window.reler([{ ...window.fazer(1), nome: '%56 · Conversa' }, { ...window.fazer(2), nome: 'Conversa sem nome' }, { ...window.fazer(7), nome: 'Conversa do mês' }])")
        self.web.clicar(".dc-item[data-chave=e1] .dc-alvo")
        self.web.clicar(".dc-trocar")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.pn-troca button')].map((no) => no.innerText.split('\\n').filter(Boolean))"), [["Design"], ["Docs"], ["Rotinas", "Conversa do mês"]])

    def test_lendo_guarda_o_lugar_sem_texto(self):
        self.abrir(400, 640)
        self.web.js("Paineis.mesa.fechar('decisoes'); window.loadDecisions = () => new Promise(() => {}); app.decisoes = null; Paineis.mesa.abrir('decisoes')")
        self.web.esperar("document.querySelectorAll('.dc-lendo .dc-vazia').length === 3", "o lugar das decisões")
        self.assertEqual(self.web.js("[document.querySelector('.dc-lendo').innerText.trim(), document.querySelector('.dc-lendo').getAttribute('aria-label')]"), ["", "Lendo as decisões"])
        self.web.js("window.reler()")
        self.web.esperar("document.querySelector('.dc-lista .dc-item') && !document.querySelector('.dc-vazia')", "a lista no lugar")


if __name__ == "__main__":
    unittest.main()
