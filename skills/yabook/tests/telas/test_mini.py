"""A faixa mini no Quadro, num navegador de verdade: ligar, lugares, médio, responder, minimizar e teclado."""
import json
import time
import unittest

from exemplo import Exemplo
from navegador import Navegador
from test_paineis import AGENTES
from test_painel_decisoes import DECISOES

CAIXA = "(() => { const r = document.querySelector('.mt').getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })()"


class FaixaMiniTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Exemplo().__enter__()
        cls.web = Navegador(1920, 1080)

    @classmethod
    def tearDownClass(cls):
        cls.web.fechar()
        cls.base.__exit__(None, None, None)

    def abrir(self, guardado={"ligada": True}, largura=1920, altura=1080):
        web = self.web
        web.tamanho(largura, altura)
        web.abrir(self.base.url)
        web.ver("Trocar a vitrine")
        web.js("localStorage.clear(); localStorage['yabook.mini'] = %s" % json.dumps(json.dumps(guardado)))
        web.abrir("about:blank")
        web.abrir(self.base.url)
        web.ver("Trocar a vitrine")
        time.sleep(.5)
        if guardado.get("ligada"):
            web.js(DECISOES + "; 0")
            web.js(AGENTES + "; 0")
            self.esperar("document.querySelectorAll('.mt-item').length > 4")
        return web

    def esperar(self, condicao):
        for _ in range(60):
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

    def test_sem_o_painel_mapa_nao_ha_grupo_mapa(self):
        web = self.abrir()
        self.assertEqual(web.js("[...document.querySelectorAll('.mt-secao')].map((n) => n.dataset.chave)"), ["agentes", "decisoes"])

    def test_o_mais_abre_o_medio_e_expandir_pede_o_painel(self):
        web = self.abrir()
        web.js("window.pedidos = []; addEventListener('mesa:abrir', (e) => pedidos.push(e.detail.id)); 0")
        web.clicar('.mt-abre[data-g="decisoes"]')
        self.esperar("document.querySelector('.mm .mm-dec')")
        self.assertEqual(web.js("document.querySelectorAll('.mm-dec').length"), web.js("Number(document.querySelector('.mt-conta.decisoes').textContent)"))
        web.clicar(".mm-painel")
        self.assertEqual(web.js("pedidos"), ["decisoes"])
        self.assertFalse(web.js("!!document.querySelector('.mm')"))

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
        self.assertFalse(web.js("!!document.querySelector('.mm')"))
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
