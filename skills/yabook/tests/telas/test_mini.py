"""A faixa mini no Quadro, num navegador de verdade: ligar, lugares, movimento, médio, responder, adiar, sem ligação, minimizar e teclado."""
import json
import time
import unittest

from exemplo import Exemplo
from mostras import Mostras
from navegador import Navegador, encontrar
from test_paineis import ABRIU, AGENTES
from test_painel_decisoes import DECISOES

CAIXA = "(() => { const r = document.querySelector('.mt').getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })()"
GUARDADO = "JSON.parse(localStorage['yabook.mini'])"
MEDIO = ".mm:not(.saindo)"
# Quantas vezes a página pediu cada endereço; o pedido segue para o servidor, ou falha com a ligação caída.
CONTAR = """(() => { const verdade = window.chatRequest; window.pedidos = []; window.caiu = false;
  window.chatRequest = (caminho, corpo) => { if (!corpo) pedidos.push(caminho.split('?')[0]); return caiu ? Promise.reject(new TypeError('caiu')) : verdade(caminho, corpo); }; })(); 0"""
CAIR = "caiu = true; document.getElementById('conexao').className = 'ponto offline'; document.getElementById('conexao').dataset.desde = new Date(new Date().setHours(14, 32, 0, 0)).toISOString(); 0"
# As marcas ficam na página: a decisão inventada não existe no servidor.
MARCAR = """(() => { const verdade = window.chatRequest; window.marcadas = [];
  window.chatRequest = async (caminho, corpo) => { if (caminho !== '/api/decisoes' || !corpo) return verdade(caminho, corpo);
    marcadas.push([corpo.chaves[0], corpo.marca]); return { marcas: { [corpo.chaves[0]]: corpo.marca } }; }; window.loadDecisions = async () => {}; })(); 0"""
COPIAR = """window.copiado = []; Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async (texto) => { copiado.push(texto); } } });
  window.links = []; document.addEventListener('click', (e) => { const a = e.target.closest('a[href]'); if (a) { e.preventDefault(); links.push(a.getAttribute('href')); } }, true); 0"""
MIRA = "(() => { const b = document.querySelectorAll('.mm [data-a=responder]')[1], r = b.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2, b.getAttribute('aria-label').replace('Responder com o recomendado: ', '')]; })()"
# Uma decisão com prazo vencido, que entra em primeiro.
CHEGA = """(() => { const novo = structuredClone(app.decisoes), nova = structuredClone(novo.itens.find((i) => i.recomendacao && i.equipe !== false));
  Object.assign(nova, { chave: 'nova-1', prazo: '2020-01-01', recomendacao: 'CHEGOU AGORA', frente: { ...nova.frente, nome: '+Recem' } }); novo.itens.push(nova); app.decisoes = novo; })(); 0"""


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class FaixaMiniTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Exemplo().__enter__()
        cls.mostras = Mostras(cls.base)
        cls.mostras.__enter__()
        cls.mostras.comum()
        cls.web = Navegador(1920, 1080)

    @classmethod
    def tearDownClass(cls):
        cls.web.fechar()
        cls.mostras.__exit__()
        cls.base.__exit__(None, None, None)

    def abrir(self, guardado={"ligada": True}, largura=1920, altura=1080):
        web = self.web
        web.tamanho(largura, altura)
        web.chamar("Emulation.setEmulatedMedia", features=[])
        web.abrir(self.base.url)
        web.ver("Trocar a vitrine")
        web.js("localStorage.clear(); localStorage['yabook.mini'] = %s" % json.dumps(json.dumps(guardado)))
        web.abrir("about:blank")
        web.abrir(self.base.url)
        web.ver("Trocar a vitrine")
        if guardado.get("ligada"):
            # o que o servidor de exemplo devolve não pode chegar depois do que o teste inventa
            self.esperar("app.decisoes && !app.decisoesCarregando && document.querySelector('.mt') && !document.querySelector('.mt-osso')")
            web.js(DECISOES + "; 0")
            web.js(AGENTES + "; 0")
            # Em janela baixa a faixa troca ícones pelo número: por isso a espera não conta ícones.
            self.esperar("Number(document.querySelector('.mt-conta.decisoes')?.textContent) === decisionsWaiting() && document.querySelector('.mt-secao[data-chave=agentes]:not(.vazia)')")
        return web

    def esperar(self, condicao):
        for _ in range(100):
            if self.web.js("!!(%s)" % condicao):
                return
            time.sleep(.1)
        self.fail("não aconteceu: " + condicao)

    def tearDown(self):
        self.assertEqual(self.web.erros, [])

    def test_comeca_desligada_e_liga_no_menu_do_painel(self):
        web = self.abrir({})
        self.assertFalse(web.js("!!document.querySelector('.mt')"))
        web.js("window.Paineis.mesa.abrir('agentes'); 0")
        self.esperar("document.querySelector('.pn-onde')")
        web.js("document.querySelector('.pn [data-mais]').focus()"); web.clicar(".pn [data-mais]")
        web.clicar(".pn-menu button", "Faixa mini no Quadro")
        self.esperar("document.querySelector('.mt-abre[data-g=agentes]')")
        self.assertTrue(web.js("JSON.parse(localStorage['yabook.mini']).ligada"))
        web.js("document.querySelector('.pn [data-mais]').focus()"); web.clicar(".pn [data-mais]")
        web.clicar(".pn-menu button", "Encolher para a faixa")
        self.esperar("!window.Paineis.mesa.lista().some((p) => p.aberto)")

    def test_liga_na_barra_de_cima_e_lembra(self):
        web = self.abrir({})
        self.assertEqual(web.js("document.querySelector('.mt-liga').getAttribute('aria-pressed')"), "false")
        web.clicar(".mt-liga")
        self.esperar("document.querySelector('.mt')")
        self.assertEqual(web.js(GUARDADO + ".lado"), "direita")
        web.abrir("about:blank")
        web.abrir(self.base.url)
        self.esperar("document.querySelector('.mt:not([hidden])') && document.querySelector('.mt-liga').getAttribute('aria-pressed') === 'true'")
        web.js("location.hash = 'semana'; 0")
        self.esperar("document.querySelector('.mt').hidden && !document.querySelector('.mt-liga').offsetWidth")
        web.js("location.hash = 'quadro'; 0")
        self.esperar("!document.querySelector('.mt').hidden")
        web.clicar(".mt-liga")
        self.esperar("!document.querySelector('.mt') && !%s.ligada" % GUARDADO)

    def test_desligada_nao_pede_nada_e_nao_deixa_nada(self):
        web = self.abrir({})
        time.sleep(1)
        self.assertEqual(web.js("performance.getEntriesByType('resource').filter((item) => /tela-agentes|mostras/.test(item.name)).length"), 0)
        self.assertEqual(web.js("document.querySelectorAll('.mt, .mm').length"), 0)

    def test_cabe_na_janela_nos_cinco_lugares(self):
        for largura, altura in ((1920, 1080), (1366, 630)):
            for lado in ("direita", "esquerda", "cima", "baixo", "solto"):
                with self.subTest(lado=lado, altura=altura):
                    web = self.abrir({"ligada": True, "lado": lado, "x": 600, "y": 200} if lado == "solto" else {"ligada": True, "lado": lado}, largura, altura)
                    x0, y0, x1, y1 = web.js(CAIXA)
                    self.assertGreaterEqual(x0, 0)
                    self.assertGreaterEqual(y0, 0)
                    self.assertLessEqual(x1, largura)
                    self.assertLessEqual(y1, altura)
                    self.assertEqual(web.js("document.querySelectorAll('.mt').length"), 1)

    def test_conta_o_mesmo_que_os_paineis(self):
        web = self.abrir()
        self.assertEqual(web.js("[...document.querySelectorAll('.mt-secao')].map((n) => n.dataset.chave)"), ["agentes", "decisoes", "mapa"])
        self.assertEqual(web.js("Number(document.querySelector('.mt-conta.decisoes').textContent)"), web.js("decisionsWaiting()"))
        novas = sum(not entrega["visto"] for entrega in self.mostras.entregas)
        self.assertEqual(web.js("Number(document.querySelector('.mt-conta.mapa').textContent)"), novas)
        web.js("app.decisoes = { ...app.decisoes, itens: app.decisoes.itens.map((item, i) => (i ? item : { ...item, equipe: false, nome: 'Chat avulso' })) }; 0")
        self.esperar("Number(document.querySelector('.mt-conta.decisoes').textContent) === decisionsWaiting()")  # os outros chats não contam
        web.clicar('.mt-abre[data-g="decisoes"]')
        web.clicar(".mm-fora")
        self.esperar("[...document.querySelectorAll('.mm-dec')].some((no) => no.textContent.includes('Chat avulso'))")

    def test_o_mais_abre_o_medio_e_expandir_pede_o_painel(self):
        web = self.abrir()
        web.js("window.pedidos = []; addEventListener('mesa:abrir', (e) => pedidos.push(e.detail.id)); 0")
        web.clicar('.mt-abre[data-g="decisoes"]')
        self.esperar("document.querySelector('.mm .mm-dec')")
        self.assertEqual(web.js("document.querySelectorAll('.mm-dec').length"), web.js("Number(document.querySelector('.mt-conta.decisoes').textContent)"))
        web.clicar(".mm-painel")
        self.assertEqual(web.js("pedidos"), ["decisoes"])
        self.esperar("!document.querySelector('.mm')")

    def test_abre_o_painel_oculto_e_o_da_janela_propria(self):
        web = self.abrir()
        web.js("window.Paineis.mesa.abrir('decisoes'); window.Paineis.mesa.abrir('agentes'); window.Paineis.mesa.tudo(); 0")
        self.esperar("!window.Paineis.mesa.lista().some((p) => p.visivel)")
        web.clicar('.mt-abre[data-g="decisoes"]')
        web.clicar(".mm-painel")
        self.esperar("window.Paineis.mesa.lista().filter((p) => p.visivel).length === 2")
        self.assertEqual(web.js("[...document.querySelectorAll('.pn:not([hidden])')].sort((a, b) => b.style.zIndex - a.style.zIndex)[0].id"), "pn-decisoes")
        web.js("window.Paineis.mesa.fechar('agentes'); 0")
        self.addCleanup(web.js, "documentPictureInPicture?.window?.close()")
        web.clicar(".pn:not([hidden]) [data-mais]")
        web.clicar(".pn-menu button", "Abrir em janela própria")
        self.esperar(ABRIU + "?.document.getElementById('pn-decisoes')")
        web.clicar('.mt-item[data-g="decisoes"]')
        web.clicar(".mm-painel")
        self.esperar(ABRIU + "?.document.querySelector('.dc-uma:not([hidden]) h2')")
        self.assertFalse(web.js("!!document.getElementById('pn-decisoes')"))

    def test_responder_copia_e_nao_copia_o_que_mudou(self):
        web = self.abrir()
        web.js("window.copiado = []; navigator.clipboard.writeText = async (t) => { copiado.push(t); }; 0")
        web.clicar('.mt-abre[data-g="decisoes"]')
        self.esperar("document.querySelector('[data-a=responder]')")
        web.clicar('[data-a="responder"]')
        self.esperar("copiado.length")
        self.assertEqual(web.js("copiado"), ["Sim, 3 latas."])
        # o quadro lê de novo e a mesma chave passa a perguntar outra coisa: o clique no botão já desenhado não copia
        self.abrir()
        web.js("window.copiado = []; navigator.clipboard.writeText = async (t) => { copiado.push(t); }; 0")
        web.clicar('.mt-abre[data-g="decisoes"]')
        self.esperar("document.querySelector('[data-a=responder]')")
        web.js("""(() => { const botao = document.querySelector('[data-a=responder]'), novo = structuredClone(app.decisoes);
          novo.itens.find((i) => i.recomendacao === 'Sim, 3 latas.').recomendacao = 'Outra coisa.'; app.decisoes = novo; botao.click(); })()""")
        self.esperar("document.querySelector('.sr-only[role=status]')?.textContent.startsWith('Essa decisão mudou')")
        self.assertEqual(web.js("copiado"), [])
        self.esperar("document.querySelector('.mm').textContent.includes('Outra coisa.')")

    def test_deixar_para_depois_descartar_e_desfazer(self):
        web = self.abrir()
        web.js(MARCAR)
        for rotulo, marca in (("Deixar para depois", "depois"), ("Descartar", "descartada")):
            with self.subTest(marca=marca):
                antes = web.js("decisionsWaiting()")
                web.clicar('.mt-item[data-g="decisoes"]')
                chave = web.js("document.querySelector('.mm [data-a=marcar]').dataset.k")
                web.clicar(".mm button", rotulo)
                self.esperar("Number(document.querySelector('.mt-conta.decisoes').textContent) === %d" % (antes - 1))
                self.assertEqual(web.js("marcadas.at(-1)"), [chave, marca])
                web.clicar("#feedback button", "Desfazer")
                self.esperar("Number(document.querySelector('.mt-conta.decisoes').textContent) === %d" % antes)
                self.assertTrue(web.js("!!document.querySelector('%s')" % MEDIO))  # o Desfazer não fecha o médio
                web.tecla("Escape")
                self.esperar("!document.querySelector('.mm')")

    def test_deixar_para_depois_nao_marca_a_pergunta_que_mudou(self):
        web = self.abrir()
        web.js(MARCAR)
        web.clicar('.mt-item[data-g="decisoes"]')
        self.esperar("document.querySelector('[data-a=marcar]')")
        web.js("""(() => { const botao = document.querySelector('[data-a=marcar]'), novo = structuredClone(app.decisoes);
          novo.itens.find((i) => i.chave === botao.dataset.k).espera_desde = new Date().toISOString(); app.decisoes = novo; botao.click(); })()""")
        self.esperar("document.querySelector('.sr-only[role=status]') && document.getElementById('feedback').textContent.startsWith('Essa decisão mudou')")
        self.assertEqual(web.js("marcadas"), [])

    def test_a_lista_nao_anda_sob_o_mouse_nem_sob_o_foco(self):
        for lado in ("direita", "baixo"):
            with self.subTest(lado=lado):
                web = self.abrir({"ligada": True, "lado": lado})
                web.js(COPIAR)
                web.clicar('.mt-abre[data-g="decisoes"]')
                self.esperar("document.querySelectorAll('.mm [data-a=responder]').length > 2 && !document.querySelector('.mm').getAnimations().length")
                self.esperar("!document.getElementById('conexao').classList.contains('offline') && document.getElementById('conexao').classList.length > 1")  # a ligação de verdade não chega depois
                x, y, resposta = web.js(MIRA)
                web._mouse("mouseMoved", x - 2, y)
                web._mouse("mouseMoved", x, y)
                web.js(CHEGA)
                web.js("app.equipe = { ...app.equipe, dados: structuredClone(app.equipe.dados) }; document.getElementById('conexao').className = 'ponto offline'; 0")
                self.esperar("document.querySelector('.mt-conta.decisoes').textContent === String(decisionsWaiting()) && document.querySelector('.mt-rede')")
                self.assertEqual(web.js(MIRA), [x, y, resposta])
                web._mouse("mousePressed", x, y, button="left", clickCount=1)
                web._mouse("mouseReleased", x, y, button="left", clickCount=1)
                self.esperar("copiado.length && links.length")
                self.assertEqual(web.js("copiado"), [resposta])
                web._mouse("mouseMoved", 700, 400)
                self.esperar("document.querySelector('.mm-dec [data-a=responder]').getAttribute('aria-label').endsWith('CHEGOU AGORA')")
                self.esperar("document.querySelector('.mm-rede')")
        web = self.abrir()
        web.js("document.querySelector('.mt-abre[data-g=decisoes]').focus()")
        web.tecla("Enter")
        self.esperar("document.querySelector('.mm:focus-within')")
        antes = web.js("[...document.querySelectorAll('.mm-dec')].map((no) => no.dataset.chave)")
        web.js(CHEGA)
        self.esperar("document.querySelector('.mt-conta.decisoes').textContent === String(decisionsWaiting())")
        self.assertEqual(web.js("[...document.querySelectorAll('.mm-dec')].map((no) => no.dataset.chave)"), antes)

    def test_a_que_sumiu_avisa_no_lugar(self):
        web = self.abrir()
        web.clicar('.mt-abre[data-g="decisoes"]')
        self.esperar("document.querySelector('.mm-dec') && !document.querySelector('.mm').getAnimations().length")
        x, y, _ = web.js(MIRA)
        web._mouse("mouseMoved", x, y)
        chaves = "[...document.querySelectorAll('.mm-dec')].map((no) => no.dataset.chave)"
        antes = web.js(chaves)
        web.js("app.decisoes = { ...app.decisoes, itens: app.decisoes.itens.filter((i) => i.chave !== '%s') }; 0" % antes[0])
        self.esperar("document.querySelector('.mm-dec').textContent.includes('Já não espera por você.')")
        self.assertEqual((web.js(chaves), web.js("document.querySelector('.mm-dec [data-a=responder]')?.closest('.mm-dec').dataset.chave !== '%s'" % antes[0])), (antes, True))
        web._mouse("mouseMoved", 700, 400)
        self.esperar("document.querySelector('.mm-dec').dataset.chave !== '%s'" % antes[0])

    def test_copia_sempre_o_que_esta_escrito(self):
        muda = """(() => { const novo = structuredClone(app.decisoes), alvo = novo.itens.find((i) => i.chave === document.querySelector('.mm [data-a=responder]').dataset.k);
          alvo.recomendacao = 'RECOMENDACAO NOVA'; alvo.espera_desde = new Date().toISOString(); app.decisoes = novo; %s
          const b = document.querySelector(`.mm [data-a=responder][data-k="${CSS.escape(alvo.chave)}"]`), tela = b.getAttribute('aria-label').replace('Responder com o recomendado: ', ''); b.click(); return tela; })()"""
        # a leitura chega e outro clique redesenha antes da conferência: na tela já está a nova
        web = self.abrir()
        web.js(COPIAR)
        web.clicar('.mt-abre[data-g="decisoes"]')
        self.esperar("document.querySelector('.mm [data-a=responder]')")
        tela = web.js(muda % "document.querySelectorAll('.mm .mm-ver')[1].click(); document.querySelector('.mm [data-a=lista]').click();")
        self.esperar("copiado.length")
        self.assertEqual((tela, web.js("copiado")), ("RECOMENDACAO NOVA", ["RECOMENDACAO NOVA"]))
        # nada redesenhou: na tela está a antiga, então avisa, não copia e mostra a nova
        web = self.abrir()
        web.js(COPIAR)
        web.clicar('.mt-abre[data-g="decisoes"]')
        self.esperar("document.querySelector('.mm [data-a=responder]')")
        self.assertNotEqual(web.js(muda % ""), "RECOMENDACAO NOVA")
        self.esperar("document.getElementById('feedback').textContent.startsWith('Essa decisão mudou') && document.querySelector('.mm-corpo').textContent.includes('RECOMENDACAO NOVA')")
        self.assertEqual(web.js("copiado"), [])

    def test_a_aberta_que_deixa_de_esperar_diz_isso(self):
        web = self.abrir()
        web.clicar('.mt-item[data-g="decisoes"]')
        self.esperar("document.querySelector('.mm [data-a=marcar]')")
        pergunta = web.js("document.querySelector('.mm-q').textContent")
        web.js("(() => { const k = document.querySelector('.mm [data-a=marcar]').dataset.k; app.decisoes = { ...app.decisoes, itens: app.decisoes.itens.filter((i) => i.chave !== k) }; })(); 0")
        self.esperar("document.querySelector('.mm-saiu')?.textContent === 'Já não espera por você.'")
        self.assertEqual((web.js("document.querySelector('.mm-q').textContent"), web.js("document.querySelectorAll('.mm-aberta button').length")), (pergunta, 0))
        web.clicar(".mm button", "Ver a lista")
        self.esperar("!document.querySelector('.mm-aberta') && document.querySelector('.mm-dec')")

    def test_tecla_segurada_vale_uma_vez(self):
        web = self.abrir()
        web.js(MARCAR + "; " + COPIAR)
        web.clicar('.mt-item[data-g="decisoes"]')
        self.esperar("document.querySelector('.mm [data-marca=descartada]')")
        web.js("document.querySelector('.mm [data-marca=descartada]').focus()")
        for repete in (False,) + (True,) * 8:
            web.chamar("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", windowsVirtualKeyCode=13, text="\r", autoRepeat=repete)
            time.sleep(.08)
        web.chamar("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)
        self.assertEqual((web.js("marcadas.map((m) => m[1])"), web.js("copiado")), (["descartada"], []))

    def test_a_esquerda_nao_cobre_os_filtros(self):
        web = self.abrir({"ligada": True, "lado": "esquerda"}, 1366, 630)
        web.js("app.decisoes = { itens: Array.from({ length: 40 }, (_, i) => ({ ...lidas[0], chave: 'n' + i, frente: { ...lidas[0].frente, nome: '+F' + i } })) }; 0")
        self.esperar("document.querySelector('.mt-conta.decisoes').textContent === '40'")
        self.assertEqual(web.js("""(() => { const f = document.querySelector('.mt').getBoundingClientRect(); return [...document.querySelectorAll('.barra-filtro > *, .projeto-acoes > *')].filter((no) => no.offsetWidth).filter((no) => {
          const r = no.getBoundingClientRect(); return r.left < f.right && f.left < r.right && r.top < f.bottom && f.top < r.bottom; }).length; })()"""), 0)
        self.assertLessEqual(web.js(CAIXA)[3], 630)

    def test_o_porque_volta_depois_da_falha_de_rede(self):
        web = self.abrir()
        web.js("""(() => { const verdade = window.chatRequest; window.queda = true; window.conferidas = 0; window.chatRequest = async (caminho, corpo) => { if (!caminho.startsWith('/api/decisoes/')) return verdade(caminho, corpo);
          conferidas++; if (queda) throw new TypeError('Failed to fetch');
          return { texto: 'x', espera_desde: app.decisoes.itens.find((i) => i.chave === decodeURIComponent(caminho.split('/').pop())).espera_desde }; };
          const novo = structuredClone(app.decisoes); for (const item of novo.itens) if (item.campos) item.campos.sobre = 'O motivo guardado.'; app.decisoes = novo; })(); 0""")
        web.clicar('.mt-item[data-g="decisoes"]')
        self.esperar("conferidas")
        web.js("app.decisoes = { ...app.decisoes }; 0")
        time.sleep(1.5)
        self.assertEqual((web.js("conferidas"), web.js("document.querySelector('.mm-sobre')")), (1, None))  # sem laço e sem mostrar
        web.js("window.queda = false; 0")
        web.tecla("Escape")
        self.esperar("!document.querySelector('.mm')")
        web.clicar('.mt-item[data-g="decisoes"]')
        self.esperar("document.querySelector('.mm-sobre')?.textContent === 'O motivo guardado.'")

    def test_o_porque_so_aparece_depois_de_conferido(self):
        web = self.abrir()
        web.js("""(() => { const verdade = window.chatRequest; window.chatRequest = async (caminho, corpo) => { if (!caminho.startsWith('/api/decisoes/')) return verdade(caminho, corpo);
          if (window.empresa) throw new Error('Conteúdo da empresa: abra no computador do trabalho');
          return { texto: 'x', espera_desde: app.decisoes.itens.find((i) => i.chave === decodeURIComponent(caminho.split('/').pop())).espera_desde }; }; window.empresa = true; })(); 0""")
        web.js("(() => { const novo = structuredClone(app.decisoes); for (const item of novo.itens) if (item.campos) item.campos.sobre = 'O motivo guardado.'; app.decisoes = novo; })(); 0")
        web.clicar('.mt-item[data-g="decisoes"]')
        time.sleep(1)
        self.assertNotIn("O motivo guardado.", web.js("document.querySelector('.mm').textContent"))
        web.js("window.empresa = false; 0")
        web.clicar(".mm-outra:not([aria-current])")
        self.esperar("document.querySelector('.mm-sobre')?.textContent === 'O motivo guardado.'")

    def test_sem_ligacao_diz_desde_quando_e_tenta_de_novo(self):
        web = self.abrir()
        web.js(CONTAR)
        web.js(CAIR)
        self.esperar("document.querySelector('.mt.sem-ligacao .mt-rede')")
        self.assertGreater(web.js("document.querySelectorAll('.mt-item').length"), 4)  # o que tinha chegado fica
        web.clicar('.mt-item[data-g="decisoes"]')
        self.esperar("document.querySelector('.mm-rede')?.textContent.includes('Sem ligação desde 14:32')")
        self.assertTrue(web.js("[...document.querySelectorAll('.mm [data-a=marcar]')].every((no) => no.disabled)"))
        web.js("pedidos.length = 0; 0")
        web.clicar(".mm-rede button", "Tentar de novo")
        self.esperar("document.querySelector('.mm-rede button').textContent === 'Tentar de novo' && pedidos.length >= 3")
        self.assertEqual(web.js("document.querySelectorAll('.mm-aberta').length"), 1)
        web.js("caiu = false; document.getElementById('conexao').className = 'ponto vivo'; 0")
        self.esperar("!document.querySelector('.mt-rede') && !document.querySelector('.mm-rede')")

    def test_carregando_e_vazia(self):
        web = self.abrir()
        web.js("window.chatRequest = () => new Promise(() => {}); app.equipe = undefined; app.decisoes = null; 0")
        self.esperar("document.querySelectorAll('.mt-osso').length >= 4 && !document.querySelector('.mt-conta.decisoes')")
        web.clicar('.mt-abre[data-g="decisoes"]')
        self.esperar("document.querySelector('.mm-lendo') && document.querySelector('.mm-n').textContent === 'Carregando'")
        web.js("app.decisoes = { itens: [] }; app.equipe = { dados: { outros: [], orquestradores: [], coordenadores: [] }, esperas: [], em: Date.now() }; 0")
        self.esperar("document.querySelector('.mm-vazio')?.textContent === 'Ninguém precisa de você.'")
        self.assertEqual(web.js("document.querySelectorAll('.mt-secao.vazia').length"), 2)

    def test_primeira_leitura_que_falha_nao_diz_ninguem(self):
        web = self.abrir()
        web.js("app.decisoes = { itens: [], erro: 'caiu' }; 0")
        self.esperar("document.querySelector('.mt-secao[data-chave=decisoes] .mt-falhou')")
        web.clicar('.mt-abre[data-g="decisoes"]')
        self.esperar("document.querySelector('.mm-vazio')?.textContent === 'As decisões não foram lidas.' && document.querySelector('.mm-rede button')")

    def test_muitos_viram_mais_e_o_medio_rola(self):
        for largura, altura in ((1920, 1080), (1366, 630)):
            for lado in ("direita", "cima"):
                with self.subTest(altura=altura, lado=lado):
                    web = self.abrir({"ligada": True, "lado": lado}, largura, altura)
                    web.js("app.decisoes = { itens: Array.from({ length: 40 }, (_, i) => ({ ...lidas[0], chave: 'n' + i, frente: { ...lidas[0].frente, nome: '+F' + i } })) }; 0")
                    self.esperar("document.querySelector('.mt-conta.decisoes').textContent === '40'")
                    x0, y0, x1, y1 = web.js(CAIXA)
                    self.assertTrue(x0 >= 0 and y0 >= 0 and x1 <= largura and y1 <= altura)
                    web.clicar('.mt-abre[data-g="decisoes"]')
                    self.esperar("document.querySelectorAll('.mm-dec').length === 40")
                    self.assertTrue(web.js("(() => { const c = document.querySelector('.mm-corpo'), r = document.querySelector('.mm').getBoundingClientRect(); return c.scrollHeight > c.clientHeight && r.bottom <= innerHeight && r.top >= 0 && r.left >= 0; })()"))

    def test_troca_de_formato_anima_e_respeita_reduzir_movimento(self):
        web = self.abrir()
        web.js("document.querySelector('.mt-pega').focus()")
        web.tecla("ArrowUp", shift=True)
        self.assertEqual(web.js("[document.querySelectorAll('.mt.sombra').length, document.querySelector('.mt').getAnimations().some((a) => a.effect.getTiming().duration === 180 && a.effect.getTiming().delay === 120)]"), [1, True])
        self.esperar("!document.querySelector('.mt.sombra') && !document.querySelector('.mt').getAnimations().length")
        web.chamar("Emulation.setEmulatedMedia", features=[dict(name="prefers-reduced-motion", value="reduce")])
        web.tecla("ArrowRight", shift=True)
        self.assertEqual(web.js(GUARDADO + ".lado"), "direita")
        self.assertEqual(web.js("document.querySelectorAll('.mt.sombra').length + document.querySelector('.mt').getAnimations({ subtree: true }).length"), 0)
        web.clicar('.mt-abre[data-g="decisoes"]')
        self.assertEqual(web.js("document.querySelector('.mm').getAnimations().length"), 0)
        web.tecla("Escape")
        self.assertFalse(web.js("!!document.querySelector('.mm')"))

    def test_arrastar_encosta_com_contorno_continuo_e_volta_ao_recarregar(self):
        web = self.abrir()
        x0, y0, x1, _ = web.js(CAIXA)
        x, y = x0 + 22, y0 + 14
        web._mouse("mouseMoved", x, y)
        web._mouse("mousePressed", x, y, button="left", clickCount=1)
        for passo in range(1, 7):
            web._mouse("mouseMoved", x + (900 - x) * passo / 6, y + (20 - y) * passo / 6, button="left", buttons=1)
        self.assertEqual(web.js("getComputedStyle(document.querySelector('.mt-alvo')).borderTopStyle"), "solid")
        web._mouse("mouseReleased", 900, 20, button="left", clickCount=1)
        self.esperar("%s.lado === 'cima' && document.querySelector('.mt.deitada') && !document.querySelector('.mt-alvo')" % GUARDADO)
        web.abrir("about:blank")
        web.abrir(self.base.url)
        self.esperar("document.querySelector('.mt.deitada')?.dataset.lado === 'cima'")

    def test_nao_fica_por_baixo_do_botao_dos_paineis(self):
        for lado, oculto in (("baixo", False), ("cima", True)):
            with self.subTest(lado=lado):
                web = self.abrir({"ligada": True, "lado": lado})
                web.js("window.Paineis.mesa.abrir('agentes'); 0")
                if oculto:
                    web.js("window.Paineis.mesa.tudo(); 0")
                self.esperar("""(() => { const b = [...document.querySelectorAll('.pn-olho:not([hidden])')].find((no) => no.offsetWidth)?.getBoundingClientRect(), f = document.querySelector('.mt').getBoundingClientRect();
                  return b && (b.right <= f.left || f.right <= b.left || b.bottom <= f.top || f.bottom <= b.top); })()""")

    def test_le_so_o_que_mostra_e_deixa_o_painel_ler(self):
        web = self.abrir({"ligada": False})
        web.js(CONTAR)
        web.clicar(".mt-liga")
        self.esperar("app.equipe?.dados && Paineis.mapa.ultima()")
        self.assertEqual(sorted(set(web.js("pedidos.filter((p) => /tela-agentes|mostras/.test(p))"))), ["/api/mostras", "/api/tela-agentes", "/api/tela-agentes/esperas"])
        web.js("window.Paineis.mesa.abrir('mapa'); 0")
        self.esperar("pedidos.filter((p) => p === '/api/mostras').length >= 2")  # agora o painel lê
        web.js("pedidos.length = 0; Paineis.mini.ligar(false); Paineis.mini.ligar(true); 0")
        time.sleep(1)
        self.assertNotIn("/api/mostras", web.js("pedidos"))

    def test_minimizada_o_clique_passa_e_o_botao_traz_de_volta(self):
        web = self.abrir()
        web.clicar(".mt-min")
        self.esperar("document.querySelector('.mt.apagada')")
        self.assertEqual(web.js("getComputedStyle(document.querySelector('.mt')).pointerEvents"), "none")
        self.assertTrue(web.js("document.querySelector('.mt-secao').inert"))
        web.clicar(".mt-min")
        self.esperar("!document.querySelector('.mt.apagada')")

    def test_teclado_move_deita_abre_e_volta(self):
        web = self.abrir()
        web.js("document.querySelector('.mt-pega').focus()")
        web.tecla("ArrowLeft")
        self.assertEqual(web.js("JSON.parse(localStorage['yabook.mini']).lado"), "solto")
        web.tecla("ArrowUp", shift=True)
        self.assertEqual(web.js("JSON.parse(localStorage['yabook.mini']).lado"), "cima")
        web.tecla("r")
        self.assertFalse(web.js("document.querySelector('.mt').classList.contains('deitada')"))
        web.js("document.querySelector('.mt-abre[data-g=agentes]').focus()")
        web.tecla("Enter")
        self.esperar("document.querySelector('.mm')?.contains(document.activeElement)")
        web.tecla("Escape")
        self.esperar("!document.querySelector('.mm')")
        self.assertEqual(web.js("document.activeElement.dataset.g"), "agentes")

    def test_parada_nao_redesenha_nem_pede_de_novo(self):
        web = self.abrir()
        time.sleep(1.5)
        web.js("window.mexidas = 0; new MutationObserver((l) => { mexidas += l.length; }).observe(document.querySelector('.mt'), { subtree: true, childList: true, characterData: true, attributes: true }); 0")
        time.sleep(3)
        self.assertEqual(web.js("mexidas"), 0)

    def test_o_quadro_refeito_nao_refaz_a_faixa(self):
        web = self.abrir()
        time.sleep(1.5)
        web.js("window.mexidas = 0; new MutationObserver((l) => { mexidas += l.length; }).observe(document.querySelector('.mt'), { subtree: true, childList: true, characterData: true, attributes: true }); 0")
        web.js("render(true)")
        time.sleep(1.5)
        self.assertEqual(web.js("mexidas"), 0)


if __name__ == "__main__":
    unittest.main()
