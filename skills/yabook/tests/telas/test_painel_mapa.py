"""Painel Mapa do Tasks (@1059): o que cada agente quis mostrar, com o conteúdo dele sempre fora da página do Tasks."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from exemplo import Exemplo
from mostras import Mostras
from navegador import Navegador

OBRA = """(() => { const o = document.querySelector(".mp-foco .mp-obra"), p = document.querySelector(".mp-foco .mp-palco"), m = new DOMMatrix(getComputedStyle(o).transform);
  return { escala: o.offsetWidth / %d, x: Math.round(m.e), y: Math.round(m.f), largura: o.offsetWidth, W: p.clientWidth, H: p.clientHeight }; })()"""


class PainelMapaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = Navegador()
        cls.addClassCleanup(cls.web.fechar)

    def setUp(self):
        base = Exemplo()
        self.base = base.__enter__()
        self.addCleanup(base.__exit__, None, None, None)
        self.mostras = Mostras(self.base)
        self.mostras.__enter__()
        self.addCleanup(self.mostras.__exit__)
        self.addCleanup(self.web.abrir, "about:blank")
        self.web.erros.clear()
        self.web.tamanho(1920, 1080)
        self.web.abrir(self.base.url)
        self.web.js("localStorage.clear()")

    def tearDown(self):
        if not self._outcome.success:
            destino = Path(os.environ.get("YABOOK_TELAS_IMAGENS") or tempfile.mkdtemp(prefix="yabook-telas-falha-")) / (self._testMethodName + ".png")
            self.web.imagem(destino)
            print("\nImagem da falha: %s" % destino)
        else:
            self.assertEqual(self.web.erros, [], "o navegador registrou erros")

    # Apoio
    def abrir(self, largura=400, altura=760, espera="[...document.querySelectorAll('.mp-foco .mp-espera')].every((n) => n.hidden) && !document.querySelector('.mp-osso:not(.mp-espera *)')"):
        """Abre a página de novo, com o painel já aberto no tamanho pedido."""
        self.web.js("localStorage['yabook.mapa'] = 'sim'; localStorage['yabook.mesa'] = %s" % json.dumps(json.dumps(
            dict(p=dict(mapa=dict(aberto=True, modo="livre", x=1900 - largura, y=20, l=largura, a=altura)), ordem=["mapa"]))))
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.web.esperar("document.getElementById('pn-mapa') && !document.getElementById('pn-mapa').hidden", "o painel abrir")
        if espera:
            self.web.esperar(espera, "a obra carregar")
        self.assertEqual(self.web.js("document.getElementById('pn-mapa').offsetWidth"), largura)

    def reler(self):
        """Uma leitura nova, como a que o relógio do painel faz."""
        antes = self.mostras.leituras
        self.web.js("document.dispatchEvent(new Event('visibilitychange'))")
        for _ in range(100):
            if self.mostras.leituras > antes:
                break
            self.web.js("new Promise((fim) => setTimeout(fim, 20))")
        self.assertGreater(self.mostras.leituras, antes)
        self.web.js("new Promise((fim) => setTimeout(fim, 120))")

    def obra(self, largura=840):
        return self.web.js(OBRA % largura)

    def titulo(self):
        return self.web.texto(".mp-quem h3")

    def linhas(self):
        return self.web.js("[...document.querySelectorAll('.mp-linha')].map((n) => n.dataset.k)")

    def existe(self, seletor):
        return self.web.js("[...document.querySelectorAll(%s)].some((n) => n.checkVisibility())" % json.dumps(seletor))

    def dono_do_foco(self):
        return self.web.js("document.activeElement.className.split(' ')[0]")

    # Entrada
    def test_o_botao_fica_escondido_ate_os_dados_entrarem(self):
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.pn-atalho')].map((n) => n.textContent.trim()).filter((t) => t.includes('Mapa')).length"), 0)
        self.assertFalse(self.web.js("!!document.getElementById('pn-mapa')"))
        self.assertEqual(self.mostras.leituras, 0)

    def test_mapa_sim_no_endereco_liga_e_nao_desliga(self):
        self.web.abrir(self.base.url + "/?mapa=sim")
        self.web.esperar("document.getElementById('pn-mapa')", "o painel existir")
        self.web.abrir(self.base.url + "/?mapa=nao")
        self.web.ver("Trocar a vitrine")
        self.assertFalse(self.web.js("!!document.getElementById('pn-mapa')"))

    def test_aberto_por_um_aviso_mostra_a_entrega_pedida(self):
        self.mostras.comum()
        self.web.abrir(self.base.url + "/?mapa=sim")
        self.web.ver("Trocar a vitrine")
        self.web.js("dispatchEvent(new CustomEvent('mesa:abrir', { detail: { id: 'mapa', foco: 'pr' } }))")
        self.web.ver("Apagar as branches", ".mp-quem")
        self.assertEqual(self.mostras.pedidos, [("visto", "pr")])

    # Conteúdo não confiável
    def test_svg_do_agente_entra_como_imagem_e_nao_executa(self):
        mau = ('<svg xmlns="http://www.w3.org/2000/svg" width="840" height="680" onload="parent.invadiu=1"><script>window.top.invadiu = 1; document.title = "INVADIDA"</script>'
               '<foreignObject width="400" height="200"><img xmlns="http://www.w3.org/1999/xhtml" src="x" onerror="window.top.invadiu=1"/></foreignObject></svg>')
        self.mostras.por("mau", "memoria", conteudo=mau, titulo="<img src=x onerror=window.invadiu=1>Título", fonte="C:/exemplo/<b>mau</b>.svg")
        self.abrir()
        self.assertEqual(self.web.js("[...document.querySelector('.mp-foco .mp-obra').children].map((n) => n.tagName)"), ["IMG"])
        self.assertFalse(self.web.js("Boolean(window.invadiu)"))
        self.assertEqual(self.titulo(), "<img src=x onerror=window.invadiu=1>Título")
        self.assertEqual(self.web.js("document.querySelectorAll('.mp-quem img, .mp svg script, .mp foreignObject').length"), 0)

    def test_tela_do_agente_fica_num_quadro_sem_a_origem_do_tasks(self):
        self.mostras.por("card", "design", 2, "tela", "Card novo", fonte="C:/exemplo/card.html", largura=960, altura=620)
        self.abrir()
        self.assertEqual(self.web.js("document.querySelector('.mp-obra iframe').getAttribute('sandbox')"), "allow-scripts")
        self.assertIsNone(self.web.js("document.querySelector('.mp-obra iframe').contentDocument"))
        self.web.js("new Promise((fim) => setTimeout(fim, 300))")
        self.assertNotEqual(self.web.js("document.title"), "INVADIDA")
        self.assertIsNone(self.web.js("localStorage.getItem('x')"))
        self.assertNotEqual(self.web.js("document.activeElement.tagName"), "IFRAME")
        self.assertFalse(self.existe(".mp-acoes a"), "o arquivo de uma tela aberto em outra aba teria a origem do Tasks")

    def test_link_so_abre_endereco_http_de_fora_do_tasks(self):
        for fonte in ("javascript:alert(1)", "data:text/html,oi", "file:///C:/x.html", self.base.url + "/api/mostras/arquivo?id=a", self.base.url.replace("127.0.0.1", "localhost")):
            with self.subTest(fonte):
                self.mostras.entregas.clear()
                self.mostras.por("l", "fluxo", 1, "link", "Um endereço", fonte=fonte)
                self.abrir()
                self.assertFalse(self.existe(".mp-foco a"))
                self.web.ver("Copiar o", ".mp-foco")

    def test_miniatura_de_fora_nao_e_pedida(self):
        self.mostras.por("a", "memoria")
        self.mostras.por("b", "docs", 5, "link", "Outro", fonte="https://exemplo.com/a", miniatura="https://exemplo.com/espia.png")
        self.mostras.por("c", "design", 6, "link", "Mais um", fonte="https://exemplo.com/b", miniatura="//exemplo.com/espia.png")
        self.abrir()
        self.assertEqual(self.web.js("document.querySelectorAll('.mp-mini img').length"), 0)

    # Destaque, lista e visto
    def test_destaque_e_a_nova_mais_recente_e_cada_agente_tem_um_cartao(self):
        self.mostras.comum()
        self.mostras.por("vista", "docs", 0, titulo="Vista agora", visto=True)
        self.abrir()
        self.assertEqual(self.titulo(), "Como uma regra chega ao agente")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.mp-grupo')].map((n) => n.innerText.replace(/\\s+/g, ' ').trim())"), ["Novos 2", "Já vistos 3"])
        self.assertEqual(self.linhas(), ["card", "pr", "vista", "duelos", "previa"])
        self.assertIn("mais 1", self.web.js("document.querySelector('.mp-linha[data-k=vista] small').textContent"))
        self.assertNotIn("Anteriores", self.web.texto("#pn-mapa"))

    def test_sem_nenhuma_nova_abre_a_ultima_vista(self):
        self.mostras.comum()
        for entrega in self.mostras.entregas:
            entrega["visto"] = True
        self.web.js("localStorage['yabook.mapa.ultima'] = 'duelos'")
        self.abrir()
        self.assertEqual(self.titulo(), "Resultado dos duelos de hoje")
        self.web.ver("Nada novo. Este é o último que você viu.", ".mp-foco")
        self.assertEqual(self.mostras.pedidos, [])

    def test_mostrar_marca_como_visto_so_a_que_esta_em_destaque(self):
        self.mostras.comum()
        self.abrir()
        self.assertEqual(self.mostras.pedidos, [("visto", "regra")])
        self.web.clicar(".mp-linha[data-k=pr]")
        self.web.ver("Apagar as branches", ".mp-quem")
        self.web.js("new Promise((fim) => setTimeout(fim, 150))")
        self.assertEqual(self.mostras.pedidos, [("visto", "regra"), ("visto", "pr")])

    def test_cor_da_folha_vem_da_frente_ou_do_agente(self):
        self.mostras.por("a", "memoria")
        self.mostras.entregas[0]["agente"] = dict(nome="+Memória", cor="verde", papel="coordenador")
        self.mostras.por("b", "docs", 9)
        self.abrir()
        self.assertEqual(self.web.js("document.querySelector('.mp-quem [data-cor]')?.dataset.cor"), "verde")
        self.web.js("app.estado.frentes = [{ id: 'f', numero: 7, nome: '+Docs', cor: 'roxo', papel: 'coordenador', cards: [] }]")
        self.reler()
        self.assertEqual(self.web.js("document.querySelector('.mp-linha [data-cor]')?.dataset.cor"), "roxo")

    # Chegou outra
    def test_chegou_outra_avisa_e_nao_troca_a_obra(self):
        self.mostras.por("a", "memoria", 9)
        self.abrir()
        self.mostras.por("b", "design", 0, titulo="Desenho que chegou")
        self.reler()
        self.assertEqual(self.titulo(), "Como uma regra chega ao agente")
        self.web.ver("Desenho que chegou", ".mp-chegou")
        self.assertEqual(self.linhas(), ["b"])
        self.assertNotIn(("visto", "b"), self.mostras.pedidos)
        self.web.clicar(".mp-chegou button", "Ver")
        self.web.esperar("document.querySelector('.mp-quem h3').textContent === 'Desenho que chegou'", "a que chegou abrir")
        self.assertFalse(self.existe(".mp-chegou"))

    def test_chegou_outra_nao_cobre_o_botao_do_pr(self):
        self.mostras.por("l", "fluxo", 5, "link", "Um PR", fonte="https://github.com/exemplo/loja/pull/912")
        self.abrir(760)
        self.mostras.por("b", "design", 0)
        self.reler()
        self.web.ver("Design mostrou", ".mp-chegou")
        self.assertGreaterEqual(self.web.js("document.querySelector('.mp-chegou').getBoundingClientRect().top - document.querySelector('.mp-ligacao a').getBoundingClientRect().bottom"), 0)

    def test_dispensar_o_aviso_deixa_a_entrega_na_lista(self):
        self.mostras.por("a", "memoria", 9)
        self.abrir()
        self.mostras.por("b", "design", 0)
        self.reler()
        self.web.clicar(".mp-chegou [data-a=dispensar]")
        self.assertFalse(self.existe(".mp-chegou"))
        self.reler()
        self.assertFalse(self.existe(".mp-chegou"), "o mesmo aviso não volta")
        self.assertEqual(self.linhas(), ["b"])

    def test_lista_nao_anda_sob_o_ponteiro(self):
        self.mostras.por("a", "memoria", 9)
        self.mostras.por("b", "docs", 10)
        self.abrir()
        x, y = self.web._ponto(".mp-linha", None)
        self.web._mouse("mouseMoved", x, y)
        self.mostras.por("c", "design", 0)
        self.reler()
        self.assertEqual(self.linhas(), ["b"])
        self.web.ver("Design mostrou", ".mp-chegou")
        self.web._mouse("mouseMoved", 300, 500)
        self.web.esperar("document.querySelectorAll('.mp-linha').length === 2", "a lista se atualizar ao sair")
        self.assertEqual(self.linhas(), ["c", "b"])

    # 12 px
    def test_de_perto_a_menor_letra_fica_com_12_px_desde_o_comeco(self):
        self.mostras.por("a", "memoria")
        self.abrir()
        obra = self.obra()
        self.assertAlmostEqual(obra["escala"] * 18, 12, delta=0.05)
        self.assertEqual((obra["x"], obra["y"]), (0, 0))
        self.web.clicar(".mp-acoes button", "Ver inteiro")
        obra = self.obra()
        self.assertLessEqual(obra["largura"], obra["W"] + 1)
        self.assertLess(obra["escala"] * 18, 12)
        self.assertFalse(self.existe(".mp-aba"))
        self.assertFalse(self.existe(".mp-mapa"))
        self.web.clicar(".mp-acoes button", "De perto")
        self.assertAlmostEqual(self.obra()["escala"] * 18, 12, delta=0.05)

    def test_quando_se_le_mostra_inteira_e_sem_o_botao(self):
        self.mostras.por("a", "memoria", largura=600, altura=400, menorLetra=24)
        self.abrir()
        obra = self.obra(600)
        self.assertGreaterEqual(obra["escala"] * 24, 12)
        self.assertLessEqual(obra["largura"], obra["W"] + 1)
        self.assertFalse(self.existe(".mp-acoes [data-a=modo]"))
        self.assertTrue(self.existe(".mp-acoes [data-a=ampliar]"))

    def test_sem_medida_no_servidor_usa_a_da_propria_imagem(self):
        self.mostras.por("a", "memoria", largura=None, altura=None, menorLetra=None)
        self.abrir()
        self.assertAlmostEqual(self.obra()["escala"] * 16, 12, delta=0.05)

    def test_mudar_a_largura_refaz_a_conta(self):
        self.mostras.por("a", "memoria", largura=700, altura=420, menorLetra=16)
        self.abrir(400)
        self.assertTrue(self.existe(".mp-acoes [data-a=modo]"))
        self.web.js("document.getElementById('pn-mapa').style.width = '760px'")
        self.web.esperar("![...document.querySelectorAll('.mp-acoes [data-a=modo]')].length", "a obra caber inteira")
        obra = self.obra(700)
        self.assertGreaterEqual(obra["escala"] * 16, 12)

    # Andar
    def test_abas_andam_somem_no_fim_e_passam_o_foco(self):
        self.mostras.por("a", "memoria", altura=1000)
        self.abrir()
        self.assertEqual(self.web.js("[...document.querySelectorAll('.mp-aba')].filter((n) => n.checkVisibility()).map((n) => n.className.split(' ')[1]).sort().join('')"), "bd")
        self.web.js("document.querySelector('.mp-aba.d').focus()")
        self.web.clicar(".mp-aba.d")
        obra = self.obra()
        self.assertAlmostEqual(obra["x"], obra["W"] - obra["largura"], delta=1)
        self.assertFalse(self.existe(".mp-aba.d"))
        self.assertEqual(self.web.js("document.activeElement.className"), "mp-aba e")

    def test_arrastar_anda_e_nao_amplia_e_o_minimapa_acompanha(self):
        self.mostras.por("a", "memoria")
        self.abrir()
        antes = self.web.js("parseFloat(document.querySelector('.mp-mapa i').style.left)")
        x, y = self.web._ponto(".mp-foco .mp-palco", None)
        self.web._mouse("mousePressed", x, y, button="left", clickCount=1)
        self.web._mouse("mouseMoved", x - 60, y, button="left", buttons=1)
        self.web._mouse("mouseReleased", x - 60, y, button="left", clickCount=1)
        self.assertEqual(self.obra()["x"], -60)
        self.assertFalse(self.web.js("!!document.querySelector('dialog[open]')"))
        self.assertGreater(self.web.js("parseFloat(document.querySelector('.mp-mapa i').style.left)"), antes)
        caixa = self.web.js("document.querySelector('.mp-mapa').getBoundingClientRect().toJSON()")
        self.web.clicar_em(caixa["left"] + 2, caixa["top"] + 2)
        self.assertEqual(self.obra()["x"], 0)

    def test_setas_andam_80_e_a_dica_aparece_no_teclado(self):
        self.mostras.por("a", "memoria")
        self.mostras.por("b", "docs", 4)
        self.abrir()
        self.web.js("document.querySelector('.mp-quem .dc-trocar').focus()")
        self.web.tecla("Tab")
        self.assertEqual(self.dono_do_foco(), "mp-palco")
        self.assertEqual(self.web.js("getComputedStyle(document.querySelector('.mp-foco .mp-dica')).visibility"), "visible")
        self.assertIn("Setas andam · Enter amplia", self.web.texto(".mp-foco .mp-dica"))
        self.web.tecla("ArrowRight")
        self.assertEqual(self.obra()["x"], -80)

    def test_roda_so_segura_a_rolagem_enquanto_anda(self):
        self.mostras.por("a", "memoria", altura=1000)
        self.abrir()
        roda = "(() => { const e = new WheelEvent('wheel', { deltaY: %d, bubbles: true, cancelable: true }); document.querySelector('.mp-foco .mp-palco').dispatchEvent(e); return e.defaultPrevented; })()"
        self.assertTrue(self.web.js(roda % 5))
        self.assertEqual(self.obra()["y"], -5)
        self.web.js(roda % 5000)
        self.assertFalse(self.web.js(roda % 5000), "no fim, a rolagem passa adiante")

    # Ampliar
    def test_ampliar_abre_alterna_e_devolve_o_foco(self):
        self.mostras.por("a", "memoria", largura=3000, altura=2400, menorLetra=16)
        self.abrir()
        self.web.clicar(".mp-acoes button", "Ampliar")
        self.web.esperar("document.querySelector('dialog.mp-grande[open]') && document.querySelector('dialog .mp-espera').hidden && !document.querySelector('dialog').getAnimations().length", "ampliar")
        self.assertEqual(self.web.js("(() => { const r = document.querySelector('dialog').getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; })()"), [24, 24, 1872, 1032])
        larga = "document.querySelector('dialog .mp-obra').offsetWidth"
        perto = self.web.js(larga)
        self.assertAlmostEqual(perto, 2250, delta=1)
        self.web.js("document.querySelector('dialog .mp-palco').focus()")
        self.web.tecla("Enter")
        self.assertLess(self.web.js(larga), 1872)
        self.web.tecla("Enter")
        self.assertEqual(self.web.js(larga), perto)
        self.web.tecla("Escape")
        self.web.esperar("!document.querySelector('dialog.mp-grande')", "voltar")
        self.assertEqual(self.dono_do_foco(), "mp-palco")
        self.assertTrue(self.web.js("!document.getElementById('pn-mapa').hidden"), "o Esc fecha só o Ampliar")

    def test_enter_e_clique_ampliam_e_voltar_fecha(self):
        self.mostras.por("card", "design", 2, "tela", "Card novo", largura=960, altura=620)
        self.abrir()
        self.web.clicar(".mp-foco .mp-palco")
        self.web.esperar("document.querySelector('dialog.mp-grande[open]') && !document.querySelector('dialog').getAnimations().length", "ampliar")
        self.assertEqual(self.web.js("document.querySelector('dialog iframe').getAttribute('sandbox')"), "allow-scripts")
        self.web.clicar("dialog .botao", "Voltar")
        self.web.esperar("!document.querySelector('dialog.mp-grande')", "voltar")
        self.web.js("document.querySelector('.mp-foco .mp-palco').focus()")
        self.web.tecla("Enter")
        self.web.esperar("document.querySelector('dialog.mp-grande[open]')", "o Enter ampliar")
        self.web.tecla("Escape")
        self.web.esperar("!document.querySelector('dialog.mp-grande')", "voltar")

    # Trocar e teclado
    def test_trocar_lista_todos_e_o_foco_volta_para_ele(self):
        self.mostras.comum()
        self.abrir()
        self.assertIn("há novidade", self.web.js("document.querySelector('.mp-quem .dc-trocar').textContent"))
        self.web.clicar(".mp-quem .dc-trocar")
        self.web.esperar("document.querySelectorAll('.pn-troca [role^=menuitem]').length === 6", "os seis agentes")
        self.web.clicar(".pn-troca [role^=menuitem]", "Fluxo Git")
        self.web.ver("#912", ".mp-ligacao")
        self.assertEqual(self.dono_do_foco(), "dc-trocar")

    def test_escolher_na_lista_larga_leva_o_foco_ao_desenho(self):
        self.mostras.comum()
        self.abrir(1100)
        self.assertFalse(self.existe(".dc-trocar"))
        self.web.clicar(".mp-linha[data-k=duelos]")
        self.web.ver("Resultado dos duelos", ".mp-quem")
        self.assertEqual(self.dono_do_foco(), "mp-palco")

    def test_esc_fecha_trocar_depois_o_aviso_depois_o_modo(self):
        self.mostras.por("a", "memoria", 9)
        self.mostras.por("z", "docs", 12)
        self.abrir()
        self.web.clicar(".mp-acoes button", "Ver inteiro")
        self.mostras.por("b", "design", 0)
        self.reler()
        self.web.js("document.querySelector('.mp-quem .dc-trocar').focus()")
        self.web.tecla("Enter")
        self.web.esperar("document.querySelector('.mp-quem .dc-trocar').getAttribute('aria-expanded') === 'true'", "o Trocar abrir")
        self.web.tecla("Escape")
        self.assertEqual(self.web.js("document.querySelector('.mp-quem .dc-trocar').getAttribute('aria-expanded')"), "false")
        self.assertTrue(self.existe(".mp-chegou"))
        self.web.tecla("Escape")
        self.assertFalse(self.existe(".mp-chegou"))
        self.assertIn("De perto", self.web.texto(".mp-acoes"))
        self.web.tecla("Escape")
        self.assertIn("Ver inteiro", self.web.texto(".mp-acoes"))

    # PR e prévia
    def test_pr_e_previa_mostram_o_numero_e_o_endereco(self):
        for fonte, numero, onde, botao in (("https://github.com/exemplo/loja/pull/912", "#912", "pull request", "Abrir no GitHub"), ("http://localhost:4173/agentes", ":4173", "Prévia neste PC", "Abrir a prévia")):
            with self.subTest(fonte):
                self.mostras.entregas.clear()
                self.mostras.por("l", "fluxo", 1, "link", "Um endereço", fonte=fonte)
                self.abrir()
                texto = self.web.texto(".mp-ligacao")
                for parte in (numero, onde, botao, fonte):
                    self.assertIn(parte, texto)
                self.assertEqual(self.web.js("(() => { const a = document.querySelector('.mp-ligacao a'); return [a.href, a.rel, a.target]; })()"), [fonte, "noopener noreferrer", "_blank"])
                self.assertFalse(self.existe(".mp-acoes"))

    # Estados
    def test_abrindo_e_vazio(self):
        self.web.js("localStorage['yabook.mapa'] = 'sim'")
        self.mostras.segurar()
        self.abrir(espera=None)
        self.web.ver("Abrindo o Mapa…", "#pn-mapa")
        self.mostras.soltar()
        self.web.ver("Nada por aqui ainda", "#pn-mapa")
        self.web.ver("O que um agente quiser te mostrar aparece aqui sozinho.", "#pn-mapa")
        self.assertFalse(self.existe(".mp-corpo"))

    def test_carregando_a_obra(self):
        self.mostras.por("a", "memoria", largura=None, altura=None)
        self.mostras.segurar("a")
        self.abrir(espera=None)
        self.web.ver("Carregando o desenho…", ".mp-figura")
        self.assertEqual(self.web.js("document.querySelector('.mp-foco .mp-cena').offsetHeight"), 300)
        self.assertTrue(self.web.js("document.querySelector('.mp-acoes [data-a=ampliar]').disabled"))
        self.mostras.soltar()
        self.web.esperar("document.querySelector('.mp-foco .mp-espera').hidden", "a obra carregar")

    def test_sem_titulo_diz_o_tipo_e_o_nome_do_arquivo(self):
        for n, (titulo, tipo, esperado) in enumerate((("", "desenho", "Desenho sem título"), ("print 3", "imagem", "Imagem sem título"), ("fluxo.html", "tela", "Tela sem título"), ("Sem título", "desenho", "Desenho sem título"))):
            with self.subTest(titulo):
                self.mostras.entregas.clear()
                self.mostras.por("t%d" % n, "docs", 1, tipo, titulo, fonte="C:\\exemplo\\fluxo.html")
                self.abrir()
                self.assertEqual(self.titulo(), esperado)
                self.assertIn("fluxo.html", self.web.texto(".mp-quando"))

    def test_arquivo_que_sumiu_pode_sair_do_mapa(self):
        self.mostras.por("a", "memoria", falha="sumiu", fonte="C:/exemplo/regra.svg")
        self.mostras.por("b", "docs", 5)
        self.abrir()
        self.web.ver("O arquivo não está mais aqui", ".mp-figura")
        self.web.ver("C:/exemplo/regra.svg", ".mp-figura")
        self.assertEqual(self.web.js("document.querySelectorAll('.mp-foco img, .mp-foco iframe').length"), 0)
        self.web.clicar(".mp-falha button", "Tirar do Mapa")
        self.web.esperar("document.querySelector('.mp-quem small, .mp-quando').textContent.startsWith('Docs')", "a outra tomar o lugar")
        self.assertIn(("tirar", "a"), self.mostras.pedidos)
        self.assertEqual(self.linhas(), [])

    def test_fora_do_ar_tenta_de_novo_e_copia_o_endereco(self):
        self.mostras.por("p", "tasks", 3, "link", "Prévia da tela", fonte="http://localhost:4173/a", falha="fora-do-ar")
        self.abrir()
        self.web.ver("Fora do ar", ".mp-figura")
        self.assertFalse(self.existe(".mp-foco a"))
        self.web.js("Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async (t) => { window.copiado = t; } } })")
        self.web.clicar(".mp-botoes button", "Copiar o endereço")
        self.web.esperar("window.copiado === 'http://localhost:4173/a'", "copiar")
        self.mostras.entregas[0]["falha"] = None
        self.web.clicar(".mp-botoes button", "Tentar de novo")
        self.web.ver("Abrir a prévia", ".mp-figura")

    def test_leitura_que_falha_diz_e_mantem_o_que_havia(self):
        self.mostras.por("a", "memoria")
        self.mostras.fora = True
        self.abrir(espera=None)
        self.web.ver("O Mapa não foi lido", "#pn-mapa")
        self.mostras.fora = False
        self.web.clicar(".mp-vazio button", "Tentar de novo")
        self.web.ver("Como uma regra chega", ".mp-quem")
        self.mostras.fora = True
        self.reler()
        self.web.ver("Mapa desatualizado", "#pn-mapa")
        self.assertEqual(self.titulo(), "Como uma regra chega ao agente")

    def test_releitura_igual_nao_mexe_na_obra(self):
        self.mostras.comum()
        self.abrir()
        self.web.js("window.obra = document.querySelector('.mp-foco .mp-obra')")
        self.web.clicar(".mp-aba.d")
        antes = self.obra()
        self.reler()
        self.assertTrue(self.web.js("window.obra === document.querySelector('.mp-foco .mp-obra')"))
        self.assertEqual(self.obra(), antes)

    # Medidas, nos dois temas
    def test_cabe_nas_larguras_e_janelas_no_claro_e_no_escuro(self):
        self.mostras.comum()
        for entrega in self.mostras.entregas[1:]:
            entrega["visto"] = True  # a mesma obra em destaque nas doze aberturas
        for janela in ((1920, 1080), (1366, 630)):
            for largura in (400, 760, 1100):
                for tema in ("dark", "light"):
                    with self.subTest(janela=janela, largura=largura, tema=tema):
                        self.web.tamanho(*janela)
                        self.web.js("localStorage['yabook.tema'] = '%s'" % tema)
                        self.mostras.entregas[0]["visto"] = False
                        self.abrir(largura, min(760, janela[1] - 40))
                        lida = self.web.js("""(() => { const p = document.getElementById("pn-mapa"), r = p.getBoundingClientRect(), f = document.querySelector(".mp-foco").getBoundingClientRect(), l = document.querySelector(".mp-outros").getBoundingClientRect();
                          const vaza = [...p.querySelectorAll("*")].filter((n) => { const c = n.getBoundingClientRect(); return c.width && !n.closest(".mp-cena, .mp-mapa, .pn-cab, .mp-mini, .sr-only, .pn-borda") && (c.right > r.right + 1 || c.left < r.left - 1); }).map((n) => n.className);
                          return { vaza, tema: document.documentElement.dataset.theme, lado: l.left >= f.right - 1, embaixo: l.top >= f.bottom - 1, obra: document.querySelector(".mp-foco .mp-cena").offsetHeight, linha: document.querySelector(".mp-linha").getBoundingClientRect().top < r.bottom }; })()""")
                        self.assertEqual(lida["vaza"], [])
                        self.assertEqual(lida["tema"], tema)
                        self.assertEqual((lida["lado"], lida["embaixo"]), (largura >= 960, largura < 960))
                        self.assertGreaterEqual(lida["obra"], 180)
                        self.assertTrue(lida["linha"], "a lista precisa aparecer sem rolar")


if __name__ == "__main__":
    unittest.main()
