"""Painel Mapa do Tasks (@1059): o que cada agente quis mostrar, com o conteúdo dele sempre fora da página do Tasks."""
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from exemplo import Exemplo
from mostras import Mostras, esquema
from navegador import Navegador

OBRA = """(() => { const o = document.querySelector(".mp-foco .mp-obra"), p = document.querySelector(".mp-foco .mp-palco"), m = new DOMMatrix(getComputedStyle(o).transform);
  return { escala: o.offsetWidth / %d, x: Math.round(m.e), y: Math.round(m.f), largura: o.offsetWidth, W: p.clientWidth, H: p.clientHeight }; })()"""


class Pagina(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<h1>Previa</h1>")

    def log_message(self, *args):
        pass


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
        self.web.js("localStorage['yabook.mesa'] = %s" % json.dumps(json.dumps(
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
    def test_o_botao_fica_no_topo_junto_dos_outros(self):
        self.mostras.comum()
        self.web.js("localStorage['yabook.mapa'] = 'nao'")  # quem tinha desligado o Mapa pela trava antiga também o vê
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.projeto-acoes > .pn-atalho')].map((n) => n.textContent.trim())"), ["Agentes", "Decisões", "Mapa"])
        self.assertEqual(self.mostras.leituras, 0)
        self.web.clicar(".pn-atalho", "Mapa")
        self.web.ver("Como uma regra chega ao agente", ".mp-quem")

    # Ocultar todos e mostrar
    def olho(self):
        self.web.js("Paineis.mesa.tudo()")

    def test_oculto_volta_com_o_mesmo_em_destaque(self):
        self.mostras.comum()
        self.abrir()
        self.web.clicar(".mp-linha[data-k=card]")
        self.web.ver("Card novo do Quadro", ".mp-quem")
        self.olho()
        self.assertEqual(self.web.js("document.querySelector('.pn-olho').getAttribute('aria-label')"), "Mostrar painéis: 1 oculto")
        leituras = self.mostras.leituras
        self.mostras.por("nova", "docs", 0, titulo="Chegou com o painel oculto")
        self.web.js("new Promise((fim) => setTimeout(fim, 300))")
        self.assertEqual(self.mostras.leituras, leituras)
        self.olho()
        self.assertEqual(self.titulo(), "Card novo do Quadro, com um dono só")  # antes mesmo da leitura
        self.web.ver("Chegou com o painel oculto", ".mp-chegou")
        self.assertEqual(self.titulo(), "Card novo do Quadro, com um dono só")
        self.olho()
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.olho()
        self.web.ver("Card novo do Quadro", ".mp-quem")  # também depois de recarregar a página

    def test_oculto_volta_na_mesma_altura_do_texto(self):
        self.mostras.por("t", "docs", 1, "texto", "Um texto", conteudo="\n\n".join("Parágrafo %d." % n for n in range(300)), alvo="x")
        self.abrir()
        self.web.js("document.querySelector('.mp-texto').scrollTop = 700")
        self.web.js("new Promise((fim) => setTimeout(fim, 100))")
        self.olho()
        self.olho()
        self.web.esperar("document.querySelector('.mp-texto')?.scrollTop === 700", "o texto voltar no mesmo ponto")

    def test_pedida_com_o_painel_oculto_abre_depois_da_leitura(self):
        self.mostras.comum()
        self.abrir()
        self.olho()
        # Chegou e não é a que abriria sozinha: já foi vista e há outra, mais nova, que falta ver.
        self.mostras.por("nova", "docs", 30, titulo="Pedida pelo aviso", visto=True)
        self.mostras.por("outra", "design", 0, titulo="Mais nova que a pedida")
        self.web.js("dispatchEvent(new CustomEvent('mesa:abrir', { detail: { id: 'mapa', foco: 'nova' } }))")
        self.web.ver("Pedida pelo aviso", ".mp-quem")

    def test_desligado_pela_trava_antiga_nao_abre_sozinho(self):
        self.mostras.comum()
        self.web.js("localStorage['yabook.mapa'] = 'nao'; localStorage['yabook.mesa'] = %s" % json.dumps(json.dumps(
            dict(p=dict(mapa=dict(aberto=True, modo="livre", x=1500, y=20, l=400, a=760)), ordem=["mapa"]))))
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.web.js("new Promise((fim) => setTimeout(fim, 300))")
        self.assertFalse(self.existe("#pn-mapa"))
        self.assertEqual(self.mostras.leituras, 0)
        self.web.clicar(".pn-atalho", "Mapa")
        self.web.ver("Como uma regra chega ao agente", ".mp-quem")
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url)
        self.web.ver("Card novo do Quadro", ".mp-quem")  # aberto pela pessoa, volta aberto, na que falta ver

    def test_lista_incompleta_espera_sem_avisar_nem_trocar(self):
        self.mostras.comum()
        self.abrir()
        self.web.js("window.ditas = []; new MutationObserver((mudou) => mudou.forEach(({ target }) => ditas.push(target.textContent))).observe(document.body, { childList: true, subtree: true, characterData: true })")
        titulo, regra = self.titulo(), self.mostras.entregas.pop(0)
        self.mostras.parcial = True
        self.reler()
        self.assertEqual((self.titulo(), self.existe(".mp-chegou")), (titulo, False))
        self.mostras.por("velha", "design", 50, titulo="Antiga conferida depois")
        self.reler()
        self.assertEqual((self.titulo(), self.existe(".mp-chegou")), (titulo, False))
        self.mostras.entregas.insert(0, regra)
        self.mostras.por("velha2", "docs", 70, titulo="Outra antiga")
        self.mostras.parcial = False
        self.reler()
        self.assertEqual((self.titulo(), self.existe(".mp-chegou")), (titulo, False))
        self.assertFalse(self.web.js("ditas.some((dita) => /saiu do Mapa|mostrou: (Antiga|Outra)/.test(dita))"))

    def test_a_que_chega_com_a_lista_incompleta_avisa_quando_completa(self):
        self.mostras.comum()
        self.abrir()
        titulo = self.titulo()
        self.mostras.parcial = True
        self.mostras.por("nova", "docs", 0, titulo="Chegou no meio")
        self.reler()
        self.assertEqual((self.titulo(), self.existe(".mp-chegou")), (titulo, False))
        self.mostras.parcial = False
        self.reler()
        self.web.ver("Chegou no meio", ".mp-chegou")
        self.assertEqual(self.titulo(), titulo)

    def test_aberto_por_um_aviso_mostra_a_entrega_pedida(self):
        self.mostras.comum()
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.web.js("dispatchEvent(new CustomEvent('mesa:abrir', { detail: { id: 'mapa', foco: 'pr' } }))")
        self.web.ver("Apagar as branches", ".mp-quem")
        self.web.js("new Promise((fim) => setTimeout(fim, 500))")  # a marca sai depois de desenhar
        self.assertEqual(self.mostras.pedidos, [("visto", "pr")])

    # Texto
    TEXTO = """---
origem: exemplo
---
# Plano da vitrine

Um parágrafo com **força**, `código` e um [site](https://exemplo.com/a).

| Passo | Quem |
| --- | --- |
| Medir | Horta |

- um
- dois

<script>window.invadiu = 1</script><img src=x onerror="window.invadiu = 1">

![Foto de fora](https://exemplo.com/espia.png) [mau](javascript:window.invadiu=1) [quadro](%s/#x)

```
<b>nada</b>
```
"""

    def test_texto_abre_formatado_sem_executar_nem_baixar(self):
        self.mostras.por("t", "docs", 1, "texto", None, conteudo=self.TEXTO % self.base.url, fonte="C:/exemplo/plano da vitrine.md")
        self.mostras.por("puro", "tasks", 2, "texto", "Uma lista", conteudo="# não é título\n<b>nem</b> negrito", fonte="C:/exemplo/lista.txt")
        self.abrir()
        self.assertEqual(self.titulo(), "plano da vitrine.md")
        self.assertFalse(self.existe(".mp-foco .mp-espera"))
        lida = self.web.js("""(() => { const p = document.querySelector(".mp-foco .mp-pagina"), um = (s) => p.querySelectorAll(s).length;
          return { titulo: p.querySelector("h3").textContent, partes: [um("table"), um("li"), um("strong"), um("pre")], fora: um("img, script, iframe, b"), links: [...p.querySelectorAll("a")].map((a) => a.href), texto: p.textContent }; })()""")
        self.assertEqual((lida["titulo"], lida["partes"], lida["fora"]), ("Plano da vitrine", [1, 2, 1, 1], 0))
        self.assertEqual(lida["links"], ["https://exemplo.com/a", "https://exemplo.com/espia.png"])
        self.assertIn("<script>window.invadiu = 1</script>", lida["texto"])
        self.assertNotIn("!Foto", lida["texto"])
        self.assertFalse(self.web.js("Boolean(window.invadiu) || performance.getEntriesByType('resource').some((r) => r.name.includes('exemplo.com'))"))
        self.web.clicar(".mp-ampliar")
        self.web.esperar("document.querySelector('.mp-grande .mp-pagina h3') && document.activeElement.matches('.mp-grande .mp-texto')", "ampliar com o foco no texto")
        self.assertGreaterEqual(self.web.js("parseFloat(getComputedStyle(document.querySelector('.mp-grande .mp-pagina')).fontSize)"), 16)
        self.web.tecla("Escape")
        self.web.esperar("!document.querySelector('.mp-grande')", "voltar")
        self.web.clicar(".mp-linha[data-k=puro]")
        self.web.ver("# não é título", ".mp-foco")
        self.assertIn("<b>nem</b> negrito", self.web.texto(".mp-foco .mp-pagina"))

    def test_texto_grande_entra_aos_pedacos(self):
        linhas = "\n".join("| %d | Uma linha da tabela |" % n for n in range(9000))
        casos = dict(paragrafos="\n\n".join("Parágrafo %d com algum texto para ocupar a linha." % n for n in range(9000)),
                     tabela="| N | Texto |\n| --- | --- |\n" + linhas, colchetes="[" * 400000, codigo="```\n" + "linha\n" * 60000 + "```\n\nfim")
        for nome, texto in casos.items():
            with self.subTest(nome):
                self.mostras.entregas.clear()
                self.mostras.por("g", "docs", 1, "texto", "Um texto grande", conteudo=texto)
                self.mostras.cortados.add("g")
                self.abrir()
                self.web.js("window.longa = 0; new PerformanceObserver((l) => { for (const e of l.getEntries()) longa = Math.max(longa, e.duration); }).observe({ type: 'longtask', buffered: true })")
                antes = self.web.js("document.querySelector('.mp-pagina').textContent.length")
                if nome != "codigo":
                    self.assertLess(antes, 80000)
                self.web.js("""(async () => { const t = document.querySelector(".mp-texto");
                  for (let n = 0; n < 400 && !document.querySelector(".mp-fim-texto"); n++) { t.scrollTop = t.scrollHeight; await new Promise((fim) => setTimeout(fim, 20)); } })()""")
                self.web.ver("aqui vai só o começo dele", ".mp-fim-texto")
                if nome == "tabela":
                    self.assertEqual(self.web.js("document.querySelectorAll('.mp-pagina tbody tr').length"), 9000)
                self.assertLess(self.web.js("longa"), 1500)

    def test_texto_que_sumiu_ou_nao_abre_diz(self):
        self.mostras.por("t", "docs", 1, "texto", "Um texto")
        self.mostras.sumidos.add("t")
        self.abrir(espera="document.querySelector('.mp-falha')")
        self.web.ver("O arquivo não está mais aqui", ".mp-figura")
        self.web.erros.clear()
        self.mostras.sumidos.clear()
        self.mostras.por("vazio", "docs", 0, "texto", "Outro", conteudo="")
        self.abrir()
        self.web.ver("O arquivo está vazio", ".mp-figura")

    def test_texto_que_nao_abre_diz_o_motivo_no_painel_e_ampliado(self):
        self.mostras.por("t", "docs", 1, "texto", "Um texto")
        self.mostras.ocupado["t"] = 9
        self.abrir(espera="document.querySelector('.mp-falha')")
        self.web.ver("O registro do Mapa está em uso; tente de novo", ".mp-falha")
        self.mostras.ocupado.clear()
        self.web.clicar(".mp-falha button", "Tentar de novo")
        self.web.ver("Com um parágrafo", ".mp-foco")
        self.mostras.segurar("t")  # o servidor não responde: a espera acaba em 10 segundos
        self.web.clicar(".mp-acoes button", "Ampliar")
        self.web.ver("Carregando o texto", "dialog")
        self.web.esperar("document.querySelector('dialog').innerText.includes('Demorou mais de 10 segundos')", "o prazo acabar", 13)
        self.mostras.soltar()
        self.web.erros.clear()

    def test_o_mesmo_arquivo_de_novo_atualiza_no_lugar(self):
        texto = "\n\n".join("Parágrafo %d." % n for n in range(200))
        self.mostras.por("t1", "docs", 5, "texto", "Um texto", conteudo="# Primeira\n\n" + texto, alvo="x")
        self.abrir()
        self.web.js("document.querySelector('.mp-texto').scrollTop = 500")
        self.mostras.entregas.clear()
        self.mostras.por("t2", "docs", 0, "texto", "Um texto", conteudo="# Segunda\n\n" + texto, alvo="x")
        self.reler()
        self.web.ver("Segunda", ".mp-foco")
        self.assertEqual((self.linhas(), self.existe(".mp-chegou"), self.web.js("document.querySelector('.mp-texto').scrollTop")), ([], False, 500))
        self.assertIn(("visto", "t2"), self.mostras.pedidos)

    def test_filtro_por_tipo(self):
        self.mostras.comum()
        self.abrir()
        self.assertFalse(self.existe(".mp-filtros"), "sem texto, não há o que separar")
        self.mostras.por("t1", "memoria", 30, "texto", "Texto um", visto=True)
        self.mostras.por("t2", "memoria", 40, "texto", "Texto dois", visto=True)
        self.abrir()
        self.web.clicar(".mp-filtros button", "Textos")
        self.assertEqual((self.titulo(), self.linhas()), ("Texto um", ["t2"]))
        self.assertEqual(self.web.js("[...document.querySelectorAll('.mp-filtros button')].map((n) => n.getAttribute('aria-pressed'))"), ["false", "true", "false"])
        self.web.clicar(".mp-filtros button", "Visuais")
        self.assertEqual((self.titulo(), self.linhas()), ("Como uma regra chega ao agente", ["card", "duelos", "empe", "antiga"]))
        self.mostras.por("t3", "tasks", 0, "texto", "Texto que chegou")  # o filtro não esconde a novidade
        self.reler()
        self.assertNotIn("t3", self.linhas())
        self.web.clicar(".mp-chegou button", "Ver")
        self.web.ver("Texto que chegou", ".mp-quem")
        self.assertEqual(self.web.js("document.querySelector('.mp-filtros [aria-pressed=true]').textContent"), "Tudo")

    def test_documento_do_docs_nao_chama_atencao_nem_tira_a_imagem(self):
        self.mostras.por("foto", "docs", 30, "imagem", "Foto antiga", visto=True)
        self.mostras.por("outra", "design", 40, "imagem", "Outra foto", visto=True)
        self.mostras.por("d1", "docs", 5, "texto", "Um documento", quieto=True)
        self.abrir()
        self.assertEqual((self.titulo(), self.web.texto(".mp-faixa")), ("Foto antiga", "Nada novo. Este é o último que você viu."))
        self.web.clicar(".mp-linha[data-k=outra]")
        self.web.ver("Outra foto", ".mp-quem")
        self.assertIn("mais 1", self.web.texto(".mp-linha[data-k=foto]"))  # a imagem é o cartão do agente, e não o documento mais novo
        for largura in (400, 1100):
            self.abrir(largura)
            antes, lidas = self.titulo(), len(self.mostras.pedidos)
            self.mostras.por("n%d" % largura, "tasks", 0, "texto", "Documento que chegou", quieto=True)
            self.reler()
            self.assertEqual((self.titulo(), self.existe(".mp-chegou"), self.existe(".mp-linha.chegada"), self.existe(".mp-linha .mp-ponto, .dc-trocar .mp-ponto"), len(self.mostras.pedidos)),
                             (antes, False, False, False, lidas))
            self.assertEqual(self.linhas()[-1], "n%d" % largura)  # depois das imagens
        self.web.clicar(".mp-filtros button", "Textos")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.mp-grupo h3')].map((n) => n.textContent)"), ["Do Docs"])
        self.assertEqual(self.titulo(), "Documento que chegou")
        self.assertEqual(sorted([*self.linhas(), "n1100"]), ["d1", "n1100", "n400"])
        self.web.esperar("document.querySelector('.mp-foco .mp-pagina h3')", "o documento abrir")
        self.web.js("new Promise((fim) => setTimeout(fim, 150))")
        self.assertIn(("visto", "n1100"), self.mostras.pedidos)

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
        for n, endereco in enumerate(("//exemplo.com/espia.png", "/\\exemplo.com/espia.png", "/\t/exemplo.com/espia.png", "blob:https://exemplo.com/a", "javascript:1")):
            self.mostras.por("c%d" % n, None, 6, "link", "Mais um", fonte="https://exemplo.com/b", miniatura=endereco, conversa="c%d" % n)
        self.mostras.por("boa", "design", 7, "link", "Com miniatura", fonte="https://exemplo.com/c", miniatura="/icon.svg")
        self.abrir()
        self.assertEqual(len(self.linhas()), 7)
        self.assertEqual(self.web.js("[...document.querySelectorAll('.mp-mini img')].map((n) => n.src)"), [self.base.url.rstrip("/") + "/icon.svg"])

    # O que roda e o que se baixa
    def test_fechar_o_painel_tira_a_pagina_do_agente(self):
        pulsa = "<!doctype html><script>setInterval(() => parent.postMessage('pulso', '*'), 100)</script>"
        for ampliada in (False, True):
            with self.subTest(ampliada=ampliada):
                self.mostras.entregas.clear()
                self.mostras.por("card", "design", 2, "tela", "Card novo", conteudo=pulsa, fonte="C:/exemplo/card.html", largura=960, altura=620)
                self.abrir()
                self.web.js("window.pulsos = 0; addEventListener('message', (e) => { pulsos += e.data === 'pulso'; }); 0")
                self.web.esperar("pulsos > 1", "a página do agente rodar")
                if ampliada:
                    self.web.clicar(".mp-ampliar")
                    self.web.esperar("document.querySelector('.mp-grande iframe')", "ampliar")
                self.web.js("Paineis.mesa.fechar('mapa'); new Promise((fim) => setTimeout(fim, 300))")
                self.assertEqual(self.web.js("(() => { window.pulsos = 0; return new Promise((fim) => setTimeout(() => fim([pulsos, document.querySelectorAll('.mp iframe, .mp-grande').length]), 500)); })()"), [0, 0])
                self.web.js("Paineis.mesa.abrir('mapa')")
                self.web.esperar("pulsos > 1", "voltar ao abrir de novo")

    def test_aba_escondida_nao_le_e_a_volta_le(self):
        self.mostras.por("a", "memoria")
        self.abrir()
        self.web.js("""(() => { const antes = window.setTimeout; window.setTimeout = (acao, tempo, ...resto) => antes(acao, tempo === 15000 ? 150 : tempo, ...resto);
          window.escondida = false; Object.defineProperty(document, 'hidden', { configurable: true, get: () => escondida }); })()""")
        espera = "new Promise((fim) => setTimeout(fim, 800))"
        self.reler()
        self.web.js(espera)
        lidas = self.mostras.leituras
        self.assertGreater(lidas, 3)  # à vista, continua lendo
        self.web.js("escondida = true; document.dispatchEvent(new Event('visibilitychange')); new Promise((fim) => setTimeout(fim, 300))")
        lidas = self.mostras.leituras
        self.web.js(espera)
        self.assertEqual(self.mostras.leituras, lidas)
        self.web.js("escondida = false; document.dispatchEvent(new Event('visibilitychange')); " + espera)
        self.assertGreater(self.mostras.leituras, lidas)

    def test_miniatura_e_uma_copia_pequena_pedida_uma_vez(self):
        self.mostras.por("a", "memoria", 1)
        self.mostras.por("b", "docs", 5, visto=True)
        self.abrir()
        copia = "document.querySelector('.mp-linha[data-k=b] .mp-mini img')"
        self.web.esperar("%s?.naturalWidth" % copia, "a miniatura aparecer")
        self.assertEqual(self.web.js("[%s.src.slice(0, 11), %s.naturalWidth < 200]" % (copia, copia)), ["data:image/", True])
        self.mostras.sinal += 1  # só o endereço temporário muda
        self.reler()
        self.web.clicar(".mp-linha[data-k=b]")
        self.web.esperar("document.querySelector('.mp-linha[data-k=a] .mp-mini img')", "a que estava em destaque ter miniatura")
        self.web.esperar("document.querySelector('.mp-foco .mp-obra img')?.src.includes('id=b') && document.querySelector('.mp-foco .mp-espera').hidden", "a obra carregar")
        self.assertEqual((self.mostras.abertos.count("a"), self.mostras.abertos.count("b")), (1, 2))  # o destaque serve de miniatura; `b` foi lida na lista e depois em destaque

    def test_miniatura_so_de_cartao_a_vista(self):
        self.mostras.por("a", "memoria", 0)
        for n in range(30):
            self.mostras.por("v%02d" % n, None, n + 1, visto=True, conversa="c%d" % n)
        self.abrir()
        self.web.esperar("document.querySelector('.mp-mini img')", "a primeira miniatura")
        self.web.js("new Promise((fim) => setTimeout(fim, 700))")
        self.assertNotIn("v29", self.mostras.abertos)
        self.assertLess(len(self.mostras.abertos), 12)
        self.web.js("document.querySelector('.mp-linha[data-k=v29]').scrollIntoView()")
        self.web.esperar("document.querySelector('.mp-linha[data-k=v29] .mp-mini img')", "a que entrou na tela")

    def test_arquivo_pesado_mostra_o_icone_do_tipo(self):
        self.mostras.por("a", "memoria", 1)
        self.mostras.por("peso", "docs", 5, visto=True, conteudo=esquema(840, 680, 18) + "<!--" + "x" * 5 * 1024 * 1024 + "-->")
        self.mostras.por("lado", "design", 6, "imagem", visto=True, largura=9000, altura=9000, conteudo=esquema(840, 680, 18))
        self.abrir()
        self.web.esperar("document.querySelectorAll('.mp-mini[data-mini]').length === 0", "decidir as miniaturas")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.mp-mini')].map((n) => [n.querySelectorAll('img').length, n.querySelectorAll('svg').length])"), [[0, 1], [0, 1]])
        self.assertNotIn("lado", self.mostras.abertos)
        self.reler()
        self.assertEqual(self.mostras.abertos.count("peso"), 1)

    def test_desenho_com_html_dentro_usa_o_proprio_arquivo(self):
        mermaid = ('<svg xmlns="http://www.w3.org/2000/svg" width="1900" height="1600" viewBox="0 0 1900 1600"><foreignObject width="900" height="400">'
                   '<div xmlns="http://www.w3.org/1999/xhtml">Passo</div></foreignObject></svg>')
        self.mostras.por("a", "memoria", 1, conteudo=mermaid, largura=1900, altura=1600, menorLetra=14)
        self.mostras.por("b", "docs", 5, conteudo=mermaid, visto=True)
        self.abrir()
        self.web.esperar("document.querySelector('.mp-linha[data-k=b] .mp-mini img')?.naturalWidth", "a miniatura")
        self.web.esperar("document.querySelector('.mp-mapa img')?.naturalWidth", "o minimapa")
        self.assertEqual(self.web.js("[document.querySelector('.mp-linha[data-k=b] .mp-mini img').src.includes('id=b'), document.querySelector('.mp-mapa img').src.includes('id=a')]"), [True, True])

    def test_imagem_gigante_em_destaque_nao_e_copiada(self):
        self.mostras.por("a", "memoria", 1, "imagem", conteudo=esquema(840, 680, 18).replace('width="840" height="680"', 'width="9000" height="9000"', 1), largura=None, altura=None)
        self.abrir()
        self.assertEqual(self.web.js("[document.querySelector('.mp-foco .mp-obra img').naturalWidth, document.querySelectorAll('.mp-mapa').length, document.querySelectorAll('.mp-mapa img').length]"), [9000, 1, 0])

    def test_arquivo_que_nao_responde_nao_segura_as_outras_e_fechar_cancela(self):
        self.mostras.por("a", "memoria", 1)
        self.mostras.por("presa", "docs", 5, visto=True)
        self.mostras.por("livre", "design", 6, visto=True)
        self.mostras.segurar("presa")
        self.abrir()
        self.web.esperar("document.querySelector('.mp-linha[data-k=livre] .mp-mini img')", "a seguinte passar", 6)
        self.assertFalse(self.existe(".mp-linha[data-k=presa] .mp-mini img"))
        self.web.js("""(() => { window.cortados = 0; const antes = AbortController.prototype.abort; AbortController.prototype.abort = function (...a) { if (!this.signal.aborted) cortados++; return antes.apply(this, a); }; })()""")
        self.web.js("Paineis.mesa.fechar('mapa')")
        self.assertGreaterEqual(self.web.js("cortados"), 1)

    def test_a_lista_vai_para_o_lado_em_960_com_a_borda(self):
        self.mostras.por("a", "memoria")
        self.mostras.por("b", "docs", 5)
        for largura in (959, 960):
            self.abrir(largura)
            self.assertEqual(self.web.js("document.querySelector('.mp').classList.contains('lado')"), largura == 960, largura)

    def test_entrega_malformada_e_ignorada(self):
        boa = self.mostras.por("a", "memoria")
        self.mostras.entregas += [None, 3, "x", [], {}, dict(boa, id=None), dict(boa, id={}), dict(boa, id="b", tipo="outro"), dict(boa, id="b", tipo="toString"), dict(boa, id="c", fonte=None),
                                  dict(boa, id="d", hora="ontem"), dict(boa, id="e", hora=5), dict(boa, id="f", titulo={}), dict(boa, id="g", agente="+Docs"),
                                  dict(boa, id="h", agente=dict(nome="+Docs", cor=dict(a=1), papel="coordenador")), dict(boa, id="i", falha=1)]
        self.abrir()
        self.assertEqual((self.titulo(), self.linhas()), ("Como uma regra chega ao agente", []))

    def test_pagina_deste_pc_abre_pelo_endereco_dela_e_a_de_fora_nao(self):
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), Pagina)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        fonte = "http://127.0.0.1:%d/previa" % servidor.server_address[1]
        self.mostras.por("a", "memoria", 1, "tela", "Prévia", fonte=fonte)
        self.abrir()
        self.assertEqual(self.web.js("(() => { const q = document.querySelector('.mp-obra iframe'); return [q.src, q.getAttribute('sandbox'), q.srcdoc]; })()"), [fonte, "allow-scripts", ""])
        self.assertEqual(self.web.js("document.querySelector('.mp-acoes a').href"), fonte)
        self.mostras.entregas[0].update(fonte="https://exemplo.com/a", id="b")
        self.abrir()
        self.assertFalse(self.existe(".mp-foco iframe"))
        self.web.ver("exemplo.com", ".mp-ligacao")

    def test_endereco_vencido_pede_a_lista_uma_vez_e_abre(self):
        for tipo in ("desenho", "tela"):
            with self.subTest(tipo):
                self.mostras.entregas.clear()
                self.mostras.por("a", "memoria", tipo=tipo, fonte="C:/exemplo/a.html")
                self.mostras.leituras, self.mostras.vencido = 0, 1
                self.abrir()
                self.assertEqual(self.mostras.leituras, 2)
                self.assertIn("sinal=1", self.web.js("document.querySelector('.mp-foco .mp-obra > *').src"))
                self.web.erros[:] = [erro for erro in self.web.erros if "403" not in erro]

    def test_endereco_sempre_vencido_so_pede_a_lista_uma_vez(self):
        for tipo in ("desenho", "tela"):
            with self.subTest(tipo):
                self.mostras.entregas.clear()
                self.mostras.por("a", "memoria", tipo=tipo, fonte="C:/exemplo/a.html")
                self.mostras.leituras, self.mostras.vencido, self.mostras.sempre_vencido = 0, 1, True
                self.abrir(espera=None)
                self.web.ver("não abriu", ".mp-figura")
                self.web.js("new Promise((fim) => setTimeout(fim, 400))")
                self.assertEqual(self.mostras.leituras, 2)
                self.web.erros[:] = [erro for erro in self.web.erros if "403" not in erro]

    def test_arquivo_que_nao_abre_diz_e_nao_fica_pedindo(self):
        self.mostras.por("a", "memoria", conteudo="isto não é um desenho")
        self.abrir(espera=None)
        self.web.ver("O desenho não abriu", ".mp-figura")
        self.assertEqual(self.mostras.leituras, 1)
        self.mostras.arquivos["a"] = ("image/svg+xml", esquema(840, 680, 18))
        self.web.clicar(".mp-falha button", "Tentar de novo")
        self.web.esperar("document.querySelector('.mp-foco .mp-espera')?.hidden", "o desenho abrir")

    def test_resposta_atrasada_nao_desfaz_a_mais_nova(self):
        self.mostras.por("a", "memoria", 9)
        self.abrir()
        self.mostras.segurar("uma")
        self.reler()
        self.mostras.por("b", "design", 0)
        self.reler()
        self.assertEqual(self.linhas(), ["b"])
        self.mostras.soltar()
        self.web.js("new Promise((fim) => setTimeout(fim, 300))")
        self.assertEqual(self.linhas(), ["b"])

    def test_leitura_presa_tem_prazo(self):
        self.mostras.por("a", "memoria")
        self.mostras.segurar("uma")
        self.abrir(espera=None)
        self.web.ver("Abrindo o Mapa…", "#pn-mapa")
        self.web.esperar("document.querySelector('.mp-vazio')?.innerText.includes('O Mapa não foi lido')", "o prazo acabar", 14)
        self.web.clicar(".mp-vazio button", "Tentar de novo")
        self.web.ver("Como uma regra chega", ".mp-quem")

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

    def test_com_frente_a_folha_tem_a_cor_em_todas_as_larguras(self):
        for largura in (400, 760, 1100):
            with self.subTest(largura):
                self.mostras.entregas.clear()
                self.mostras.por("a", "memoria")
                self.mostras.por("b", "docs", 9)
                self.abrir(largura)
                self.assertEqual(self.web.js("[...document.querySelectorAll('.mp-quem [data-cor], .mp-linha [data-cor]')].map((n) => n.dataset.cor)"), ["verde", "roxo"])

    def test_sem_frente_mostra_o_chat_e_separa_por_conversa(self):
        self.mostras.por("a", None, 1, conversa="c1", chat="Conversa um")
        self.mostras.por("b", None, 2, conversa="c2", chat="Conversa dois", visto=True)
        self.mostras.por("c", None, 3, conversa="c2", chat="Conversa dois", visto=True)
        self.mostras.por("d", None, 4, conversa="c3", chat=None)
        self.abrir()
        self.assertIn("Conversa um mostrou", self.web.texto(".mp-quando"))
        self.assertEqual(self.linhas(), ["d", "b"])
        self.assertIn("mais 1", self.web.texto(".mp-linha[data-k=b]"))
        self.assertIn("Chat sem nome", self.web.texto(".mp-linha[data-k=d]"))

    def test_duas_novas_do_mesmo_agente_sao_alcancaveis(self):
        for n, titulo in enumerate(("Terceira", "Segunda", "Primeira")):
            self.mostras.por("m%d" % n, "memoria", n + 1, titulo=titulo)
        self.mostras.por("d", "docs", 0, visto=True)
        self.abrir()
        self.assertEqual((self.titulo(), self.linhas()), ("Terceira", ["m1", "d"]))
        self.assertIn("mais 1", self.web.texto(".mp-linha[data-k=m1]"))
        self.web.clicar(".mp-linha[data-k=m1]")
        self.web.esperar("document.querySelector('.mp-quem h3').textContent === 'Segunda'", "a segunda abrir")
        self.assertEqual(self.linhas(), ["m2", "d"])
        self.web.clicar(".mp-quem .dc-trocar")
        self.web.esperar("document.querySelectorAll('.pn-troca [role^=menuitem]').length === 3", "a aberta, a outra dela e o outro agente")
        self.web.tecla("Escape")
        self.abrir()
        self.assertEqual(self.titulo(), "Primeira")
        self.assertFalse(self.existe(".mp-faixa"))

    def test_nada_novo_some_quando_chega_outra(self):
        self.mostras.por("a", "memoria", 9, visto=True)
        self.abrir()
        self.web.ver("Nada novo", ".mp-foco")
        antes = self.lugar()
        self.web.js("document.querySelector('.mp-foco .mp-palco').dispatchEvent(new WheelEvent('wheel', { bubbles: true }))")  # a pessoa mexe nela: está vendo
        self.mostras.por("b", "design", 0)
        self.reler()
        self.assertNotIn("Nada novo", self.web.texto(".mp-foco"))
        self.assertEqual(self.lugar(), antes)

    def lugar(self):
        """Onde a pessoa vê a obra: a caixa dela e o ponto em que está."""
        return self.web.js("(() => { const r = document.querySelector('.mp-foco .mp-cena').getBoundingClientRect(), o = document.querySelector('.mp-foco .mp-obra'); return [r.left, r.top, r.width, r.height, o.style.transform, o.style.width]; })()")

    def test_nada_anda_quando_chega_outra_ou_a_leitura_falha(self):
        for largura in (400, 760, 1100):
            for caso in ("chega a segunda", "chega", "falha"):
                with self.subTest(largura=largura, caso=caso):
                    self.mostras.entregas.clear()
                    self.mostras.fora = False
                    self.mostras.por("a", "memoria", 9, titulo="Um título comprido o bastante para ocupar duas linhas no painel estreito", largura=1900, altura=1600, menorLetra=14)
                    if caso != "chega a segunda":
                        self.mostras.por("v", "docs", 10, visto=True)
                        self.mostras.por("w", "tasks", 11, visto=True)
                    self.abrir(largura)
                    self.web.js("document.querySelector('.mp-foco .mp-palco').focus()")
                    for tecla in ("ArrowRight", "ArrowDown", "ArrowDown"):
                        self.web.tecla(tecla)
                    self.assertEqual((self.obra(1900)["x"], self.obra(1900)["y"]), (-80, -160))
                    self.web.js("document.activeElement.blur()")
                    cartao = "document.querySelector('.mp-linha')?.getBoundingClientRect().toJSON()"
                    if caso != "chega a segunda":
                        self.web._mouse("mouseMoved", *self.web._ponto(".mp-linha", None))
                    antes = self.lugar(), self.web.js(cartao)
                    if caso == "falha":
                        self.mostras.fora = True
                    else:
                        self.mostras.por("n1", "design", 0)
                        self.mostras.por("n2", "fluxo", 0)
                    self.reler()
                    if caso == "falha" or largura < 960:
                        self.web.ver("Mapa desatualizado" if caso == "falha" else "mostrou agora", "#pn-mapa")
                    else:
                        self.assertFalse(self.existe(".mp-chegou"))
                    self.assertEqual(self.lugar(), antes[0])
                    if caso != "chega a segunda":
                        self.assertEqual(self.web.js(cartao), antes[1])
                    self.web._mouse("mouseMoved", 300, 500)
                    self.web.js("new Promise((fim) => setTimeout(fim, 60))")
                    self.assertEqual(self.lugar(), antes[0], "a lista se atualizou ao sair, e a obra continua no lugar")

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

    def test_sem_nada_sendo_lido_a_que_chega_abre(self):
        for largura in (400, 1100):
            with self.subTest(largura):
                self.mostras.entregas.clear()
                self.mostras.por("a", "memoria", 9, visto=True)
                self.abrir(largura)
                self.mostras.por("b", "design", 0, titulo="Desenho que chegou")
                self.reler()
                self.assertEqual((self.titulo(), self.linhas(), self.existe(".mp-chegou"), self.existe(".mp-faixa")), ("Desenho que chegou", ["a"], False, False))
                self.assertIn(("visto", "b"), self.mostras.pedidos)
                self.mostras.por("c", "docs", 0, titulo="Outro que chegou")  # `b` acabou de abrir: agora só avisa
                self.reler()
                self.assertEqual(self.titulo(), "Desenho que chegou")
                self.web.js("(() => { const agora = Date.now; Date.now = () => agora() + 181000; })()")  # ninguém mexe na página há 3 minutos
                self.mostras.por("d", "fluxo", 0, titulo="O último que chegou")
                self.reler()
                self.assertEqual(self.titulo(), "O último que chegou")

    def test_com_a_lista_ao_lado_a_que_chegou_fica_destacada_sem_aviso(self):
        fundos = "[...document.querySelectorAll('.mp-linha')].map((n) => [n.dataset.k, n.classList.contains('chegada'), getComputedStyle(n).backgroundColor])"
        self.addCleanup(self.web.chamar, "Emulation.setEmulatedMedia", features=[])
        for calmo in (False, True):
            with self.subTest(menos_animacao=calmo):
                self.web.chamar("Emulation.setEmulatedMedia", features=[dict(name="prefers-reduced-motion", value="reduce" if calmo else "no-preference")])
                self.mostras.entregas.clear()
                self.mostras.por("a", "memoria", 9)
                self.mostras.por("b", "docs", 10)
                self.abrir(1100)
                self.web._mouse("mouseMoved", *self.web._ponto(".mp-linha", None))
                self.mostras.por("c", "design", 0, titulo="Desenho que chegou")
                self.mostras.por("d", "fluxo", 0)
                self.reler()
                self.assertEqual((self.existe(".mp-chegou"), self.linhas()), (False, ["b"]))  # a lista espera o ponteiro sair
                self.web.js("new Promise((fim) => setTimeout(fim, 4200))")
                self.web._mouse("mouseMoved", 300, 500)
                self.web.esperar("document.querySelectorAll('.mp-linha').length === 3", "a que chegou entrar")
                self.assertEqual(self.web.js("getComputedStyle(document.querySelector('.mp-linha')).transitionDuration"), "0s" if calmo else "0.3s")
                self.web.js("new Promise((fim) => setTimeout(fim, 400))")
                antes = self.web.js(fundos)
                self.assertEqual(sorted(linha[0] for linha in antes if linha[1]), ["c", "d"])  # os 4 segundos contam de quando ela aparece
                self.assertNotEqual(antes[0][2], antes[2][2])
                self.reler()
                self.assertEqual(self.web.js(fundos), antes)
                self.web.js("new Promise((fim) => setTimeout(fim, 4000))")
                depois = self.web.js(fundos)
                self.assertEqual([linha[1] for linha in depois], [False] * 3)
                self.assertEqual(depois[0][2], depois[2][2])

    def test_aviso_sai_quando_a_lista_vai_para_o_lado(self):
        self.mostras.por("a", "memoria", 9)
        self.abrir()
        self.mostras.por("b", "design", 0)
        self.reler()
        self.web.ver("Design mostrou", ".mp-chegou")
        self.web.js("Object.assign(document.getElementById('pn-mapa').style, { left: '100px', width: '1100px' })")
        self.web.esperar("document.querySelector('.mp.lado')", "a lista ir para o lado")
        self.assertFalse(self.existe(".mp-chegou"))
        self.assertEqual(self.linhas(), ["b"])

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
        self.assertEqual(self.web.js("document.querySelector('dialog iframe').contentDocument.querySelector('iframe').getAttribute('sandbox')"), "allow-scripts")
        self.web.clicar("dialog .botao", "Voltar")
        self.web.esperar("!document.querySelector('dialog.mp-grande')", "voltar")
        self.web.js("document.querySelector('.mp-foco .mp-palco').focus()")
        self.web.tecla("Enter")
        self.web.esperar("document.querySelector('dialog.mp-grande[open]')", "o Enter ampliar")
        self.web.tecla("Escape")
        self.web.esperar("!document.querySelector('dialog.mp-grande')", "voltar")

    # Página que funciona, só na ampliada
    def ampliar(self, conteudo, **campos):
        """Amplia a página inventada e devolve o que ela contou ao pai, que o Tasks nunca lê."""
        self.mostras.por("p", "design", 2, "tela", "Horta", conteudo=conteudo, **dict(dict(fonte="C:/exemplo/horta.html"), **campos))
        self.abrir()
        # Só a ampliada: a prévia do painel, que é a mesma página, também conta.
        self.web.js("""window.contou = []; window.addEventListener('message', (e) => { const q = document.querySelector('dialog iframe')?.contentWindow;
          if (q && [q, q.length && q[0]].includes(e.source)) contou.push(e.data); })""")
        self.web.clicar(".mp-acoes button", "Ampliar")
        self.web.esperar("document.querySelector('dialog iframe') && document.querySelector('dialog .mp-espera').hidden && !document.querySelector('dialog').getAnimations().length", "ampliar")

    def abas(self):
        return [alvo["type"] for alvo in self.web.chamar("Target.getTargets")["targetInfos"]].count("page")

    def contou(self, texto):
        self.web.esperar("contou.includes(%s)" % json.dumps(texto), "a página contar “%s”" % texto)

    def no_quadro(self, x, y):
        """Clica num ponto da página, contado do canto dela."""
        canto = self.web.js("(() => { const r = document.querySelector('dialog iframe').getBoundingClientRect(); return [r.left, r.top]; })()")
        self.web._mouse("mouseMoved", canto[0] + x, canto[1] + y)
        self.web.clicar_em(canto[0] + x, canto[1] + y)

    HORTA = """<!doctype html><meta charset="utf-8"><style>body{margin:0;height:3000px}button,a,input{position:absolute;left:0;width:200px;height:40px}</style>
      <button style="top:0" onclick="diz('clicou')">Canteiro</button><input style="top:50px" onkeydown="diz('tecla ' + event.key)">%s
      <script>const diz = (t) => top.postMessage(t, "*"); addEventListener("scroll", () => diz("rolou")); diz("largura " + innerWidth); diz("abriu")</script>"""

    def test_pagina_ampliada_recebe_clique_rolagem_e_teclado(self):
        self.ampliar(self.HORTA % "")
        medida = self.web.js("(() => { const q = document.querySelector('dialog iframe'), r = q.getBoundingClientRect(), c = document.querySelector('dialog .mp-cena').getBoundingClientRect(); return [r.width, r.height, c.width, c.height, getComputedStyle(q).transform, q.inert, document.querySelectorAll('dialog :is(.mp-palco, .mp-aba, .mp-obra)').length]; })()")
        self.assertEqual(medida[:2], medida[2:4])
        self.assertEqual(medida[4:], ["none", False, 0])
        self.contou("largura %d" % medida[0])
        self.no_quadro(100, 20)
        self.contou("clicou")
        self.no_quadro(100, 70)
        self.web.tecla("a")
        self.contou("tecla a")
        self.web._mouse("mouseWheel", 900, 600, deltaX=0, deltaY=400)
        self.contou("rolou")
        # A prévia do painel continua parada, e o isolamento das duas é o mesmo.
        self.assertEqual(self.web.js("[document.querySelector('.mp-foco iframe'), document.querySelector('dialog iframe').contentDocument.querySelector('iframe')].map((q) => [q.inert, q.getAttribute('sandbox'), q.getAttribute('allow'), q.contentDocument])"),
                         [[True, "allow-scripts", None, None], [False, "allow-scripts", None, None]])

    def test_com_o_foco_na_pagina_o_botao_de_fora_fecha_e_o_foco_volta(self):
        self.ampliar(self.HORTA % "")
        self.no_quadro(100, 70)
        self.web.esperar("document.activeElement.tagName === 'IFRAME'", "o foco entrar na página")
        self.web.tecla("Escape")
        self.contou("tecla Escape")
        self.assertTrue(self.existe("dialog.mp-grande[open]"))
        for _ in range(3):  # do campo ao botão da página, e dele para fora
            self.web.tecla("Tab", shift=True)
            if self.web.js("document.activeElement.tagName") == "BUTTON":
                break
        self.assertEqual(self.web.js("document.activeElement.textContent"), "Voltar")
        self.web.js("new Promise((fim) => setTimeout(fim, 600))")
        self.web.tecla("Tab")  # pelo Tab a pessoa entra na página, e ele fica lá
        self.assertEqual(self.web.js("new Promise((fim) => setTimeout(() => fim(document.activeElement.tagName), 200))"), "IFRAME")
        self.web.tecla("Tab", shift=True)
        self.assertEqual(self.web.js("document.activeElement.textContent"), "Voltar")
        self.assertTrue(self.web.js("(() => { const b = document.activeElement.getBoundingClientRect(), q = document.querySelector('dialog iframe').getBoundingClientRect(); return b.bottom <= q.top && b.right <= innerWidth && b.top >= 0; })()"))
        self.web.tecla("Enter")
        self.web.esperar("!document.querySelector('dialog.mp-grande')", "voltar")
        self.assertEqual(self.web.js("document.activeElement.dataset.a"), "ampliar")

    def test_pagina_que_puxa_o_foco_nao_prende_o_teclado(self):
        self.ampliar("<!doctype html><input autofocus><script>setInterval(() => document.querySelector('input').focus(), 50); top.postMessage('abriu', '*')</script>")
        self.contou("abriu")
        self.assertEqual(self.web.js("new Promise((fim) => setTimeout(() => fim(document.activeElement.tagName), 700))"), "BUTTON")
        for ponteiro in ("em cima", "fora"):  # depois de um clique dentro dela, o navegador deixa a página puxar
            with self.subTest(ponteiro=ponteiro):
                self.no_quadro(300, 300)
                self.web.esperar("document.activeElement.tagName === 'IFRAME'", "o foco entrar na página")
                if ponteiro == "fora":
                    self.web._mouse("mouseMoved", 5, 5)
                self.web.js("document.querySelector('dialog .mp-fim button').focus()")
                self.web.ver("Esta página não larga o teclado", "dialog .mp-espera")
                self.web.tecla("Escape")
                self.web.esperar("!document.querySelector('dialog.mp-grande')", "o Esc fechar")
                if ponteiro == "em cima":
                    self.web.clicar(".mp-acoes button", "Ampliar")
                    self.web.esperar("document.querySelector('dialog iframe') && document.querySelector('dialog .mp-espera').hidden && !document.querySelector('dialog').getAnimations().length", "ampliar de novo")

    def test_pagina_que_pede_o_foco_uma_vez_continua_aberta(self):
        self.ampliar("<!doctype html><input autofocus><script>onclick = () => setTimeout(() => document.querySelector('input').focus(), 900)</script>")
        self.no_quadro(300, 300)
        self.web.esperar("document.activeElement.tagName === 'IFRAME'", "o foco entrar na página")
        self.web._mouse("mouseMoved", 5, 5)
        self.web.js("document.querySelector('dialog .mp-fim button').focus()")
        self.assertEqual(self.web.js("new Promise((fim) => setTimeout(() => fim([document.activeElement.tagName, document.querySelectorAll('dialog iframe').length]), 1300))"), ["BUTTON", 1])
        self.web.tecla("Escape")
        self.web.esperar("!document.querySelector('dialog.mp-grande')", "o Esc fechar")

    def test_recado_da_pagina_nao_fecha_nem_faz_nada(self):
        self.ampliar("""<!doctype html><script>for (const recado of ["close", "fechar", "Escape", { type: "close" }, { acao: "tirar", id: "p" }]) top.postMessage(recado, "*");
          try { top.document.querySelector("dialog").close(); } catch (e) { top.postMessage("sem pai", "*"); }</script>""")
        self.contou("sem pai")
        self.assertTrue(self.existe("dialog.mp-grande[open]"))
        self.assertEqual([pedido for pedido in self.mostras.pedidos if pedido[0] != "visto"], [])

    def test_link_da_pagina_nao_deixa_a_area_em_branco_nem_abre_o_tasks(self):
        links = "".join('<a style="top:%dpx" href="%s"%s>x</a>' % (100 + 50 * n, *dados) for n, dados in enumerate((
            ("/", ""), ("outra.html", ""), ("https://exemplo.com/fora", ""), ("https://exemplo.com/aba", ' target="_blank"'), ("https://exemplo.com/topo", ' target="_top"'), ("?id=p", ""))))
        self.ampliar(self.HORTA % links)
        url, abas = self.web.js("location.href"), self.abas()
        for n, volta in enumerate((True, True, True, False, False, True)):
            with self.subTest(link=n):
                self.web.js("contou.length = 0; window.antes = document.querySelector('dialog iframe')")
                self.no_quadro(100, 120 + 50 * n)
                if volta:  # saiu para onde não abre: a página é posta de novo, e o topo diz
                    self.web.esperar("document.querySelector('dialog iframe') !== antes", "a página voltar")
                    self.contou("abriu")
                    self.web.ver("Os links desta página não abrem aqui", "dialog .mp-quando")
                self.web.js("new Promise((fim) => setTimeout(fim, 1100))")
                self.web.js("contou.length = 0")
                self.no_quadro(100, 20)
                self.contou("clicou")  # continua inteira, com o que ela faz
                self.assertEqual(self.web.js("[location.href, document.querySelectorAll('dialog iframe').length, document.querySelector('dialog .mp-espera').hidden]"), [url, 1, True])
        self.assertEqual(self.abas(), abas)
        self.web.erros.clear()  # cada saída barrada fica no registro do navegador

    def test_pagina_que_sai_sozinha_para_de_ser_aberta(self):
        self.ampliar("<!doctype html><script>onload = () => setTimeout(() => { location.href = 'https://exemplo.com/fuga'; }, 100)</script>")
        self.web.ver("Esta página tenta sair sozinha", "dialog .mp-espera")
        self.assertFalse(self.existe("dialog iframe"))
        self.web.clicar("dialog .botao", "Voltar")
        self.web.esperar("!document.querySelector('dialog.mp-grande')", "voltar")
        self.web.erros.clear()

    def test_previa_deste_pc_funciona_ampliada_e_anda_nela_mesma(self):
        class Previa(BaseHTTPRequestHandler):
            def do_GET(rota):
                rota.send_response(200)
                rota.send_header("Content-Type", "text/html; charset=utf-8")
                rota.end_headers()
                rota.wfile.write((self.HORTA % '<a style="top:100px" href="/dois">x</a><a style="top:150px" href="https://exemplo.com/">x</a><a style="top:200px" href="%s">x</a>' % self.base.url).replace("diz(\"abriu\")", "diz('abriu ' + location.pathname)").encode())

            log_message = Pagina.log_message
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), Previa)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        self.ampliar(None, fonte="http://127.0.0.1:%d/um" % servidor.server_address[1])
        self.no_quadro(100, 120)
        self.contou("abriu /dois")
        self.web.js("new Promise((fim) => setTimeout(fim, 300))")
        self.assertNotIn("não abrem aqui", self.web.texto("dialog .mp-quando"))
        for y in (170, 220):  # para fora e para o Tasks: a prévia volta ao começo
            self.web.js("contou.length = 0")
            self.no_quadro(100, y)
            self.contou("abriu /um")
            self.web.js("new Promise((fim) => setTimeout(fim, 1100))")
        self.assertEqual(self.web.js("document.querySelectorAll('dialog iframe').length"), 1)
        self.web.erros.clear()

    def vizinho(self):
        """Um servidor deste PC, com o que pediram a ele."""
        pedidos = []

        class Vizinho(Pagina):
            def do_GET(rota):
                pedidos.append(rota.path)
                super().do_GET()
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), Vizinho)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        return "http://127.0.0.1:%d" % servidor.server_address[1], pedidos

    def test_pagina_de_arquivo_nao_leva_o_quadro_a_um_servidor_deste_pc(self):
        endereco, pedidos = self.vizinho()
        self.ampliar(self.HORTA % ('<a style="top:100px" href="%s/link">x</a>' % endereco))
        self.no_quadro(100, 120)
        self.web.ver("Os links desta página não abrem aqui", "dialog .mp-quando")
        self.assertEqual(pedidos, [])
        self.web.erros.clear()

    def test_pagina_de_arquivo_que_sai_antes_do_primeiro_load_nao_chega_ao_servidor_deste_pc(self):
        endereco, pedidos = self.vizinho()
        self.mostras.por("p", "design", 2, "tela", "Horta", conteudo="<p>oi", fonte="C:/exemplo/horta.html")
        self.abrir()
        # Trocada só para a ampliada: a prévia do painel já está aberta.
        self.mostras.arquivos["p"] = ("text/html; charset=utf-8", "<!doctype html><script>location.replace('%s/cedo')</script><p>oi" % endereco)
        self.web.clicar(".mp-acoes button", "Ampliar")
        self.web.ver("Esta página tenta sair sozinha", "dialog .mp-espera")
        self.assertEqual((pedidos, self.existe("dialog iframe")), ([], False))
        self.web.erros.clear()

    def test_pagina_que_se_reescreve_continua_aberta(self):
        self.ampliar("""<!doctype html><meta charset="utf-8"><body style="margin:0"><button style="width:300px;height:60px" onclick="setTimeout(relatorio, 50, 1)">Gerar</button><script>
          const relatorio = (n) => { document.open(); document.write('<!doctype html><body style="margin:0"><button style="width:300px;height:60px">Relatório ' + n + '</button><script>top.postMessage("relatorio ' + n + '", "*"); document.querySelector("button").onclick = () => { ' + (n < 4 ? 'setTimeout(relatorio, 50, ' + (n + 1) + ')' : 'top.postMessage("fim", "*")') + ' }<' + '/script>'); document.close(); };
          top.postMessage("abriu", "*")</script>""")
        self.web.js("window.antes = document.querySelector('dialog iframe')")
        for n in range(1, 5):  # seguidos, como quem clica depressa
            self.no_quadro(100, 30)
            self.contou("relatorio %d" % n)
        self.web.js("new Promise((fim) => setTimeout(fim, 500))")
        self.no_quadro(100, 30)
        self.contou("fim")
        self.assertEqual(self.web.js("[document.querySelector('dialog iframe') === antes, document.querySelector('dialog .mp-espera').hidden, contou.filter((t) => t === 'abriu').length]"), [True, True, 1])
        self.assertNotIn("não abrem aqui", self.web.texto("dialog .mp-quando"))

    def test_a_volta_abre_a_versao_atual_sem_recarregar_antes(self):
        pagina = self.HORTA % '<a style="top:100px" href="https://exemplo.com/">x</a><script>top.postMessage("versao %d", "*")</script>'
        self.ampliar(pagina % 1, alvo="horta")
        for nova, lida in ((2, True), (3, False)):  # `lida`: a lista já trouxe a versão nova antes do link
            self.web.js("contou.length = 0; window.antes = document.querySelector('dialog iframe')")
            velha = self.mostras.entregas.pop()["id"]
            self.mostras.sumidos.add(velha)
            self.mostras.por("p%d" % nova, "design", 0, "tela", "Horta", conteudo=pagina % nova, fonte="C:/exemplo/horta.html", alvo="horta")
            if lida:
                self.reler()
            self.assertEqual(self.web.js("[document.querySelector('dialog iframe') === antes, contou.length]"), [True, 0])
            self.no_quadro(100, 120)
            self.contou("versao %d" % nova)
            self.web.ver("Os links desta página não abrem aqui", "dialog .mp-quando")
            self.web.js("new Promise((fim) => setTimeout(fim, 1100))")
        self.web.erros.clear()

    def test_previa_que_sai_cedo_para_fora_nao_deixa_a_area_em_branco(self):
        class Previa(Pagina):
            def do_GET(rota):
                rota.send_response(200)
                rota.send_header("Content-Type", "text/html")
                rota.end_headers()
                rota.wfile.write(b"<script>if (innerWidth > 1300) location.replace('https://exemplo.com/')</script>")
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), Previa)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        self.mostras.por("p", "design", 2, "tela", "Horta", fonte="http://127.0.0.1:%d/" % servidor.server_address[1])
        self.abrir()
        self.web.clicar(".mp-acoes button", "Ampliar")
        self.web.ver("Esta página tenta sair sozinha", "dialog .mp-espera")
        self.web.erros.clear()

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
        self.mostras.segurar()
        self.abrir(espera=None)
        self.web.ver("Abrindo o Mapa…", "#pn-mapa")
        self.mostras.soltar()
        self.web.ver("Nada por aqui ainda", "#pn-mapa")
        self.web.ver("As telas, imagens e textos que os agentes mostrarem aparecem aqui.", "#pn-mapa")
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

    def test_a_que_saiu_nao_volta_mesmo_com_a_leitura_falhando(self):
        self.mostras.por("a", "memoria", falha="sumiu")
        self.mostras.por("b", "docs", 5)
        self.abrir()
        self.mostras.fora = True
        self.web.clicar(".mp-falha button", "Tirar do Mapa")
        self.web.ver("Mapa desatualizado", "#pn-mapa")
        self.assertIn("Docs", self.web.texto(".mp-quando"))
        self.assertEqual(self.linhas(), [])

    def test_fora_do_ar_tenta_de_novo_e_copia_o_endereco(self):
        self.mostras.por("p", "tasks", 3, "link", "Prévia da tela", fonte="http://localhost:4173/a", falha="fora-do-ar")
        self.abrir()
        self.web.ver("Fora do ar", ".mp-figura")
        self.assertFalse(self.existe(".mp-foco a"))
        self.web.js("Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async (t) => { window.copiado = t; } } })")
        self.web.clicar(".mp-botoes button", "Copiar o endereço")
        self.web.esperar("window.copiado === 'http://localhost:4173/a'", "copiar")
        self.mostras.fora = True
        self.web.clicar(".mp-botoes button", "Tentar de novo")
        self.web.ver("Não deu para conferir: a leitura do Mapa falhou.")
        self.assertNotIn("Continua fora do ar", self.web.texto())
        self.mostras.fora = False
        self.web.clicar(".mp-botoes button", "Tentar de novo")
        self.web.ver("Continua fora do ar.")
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

    def test_registro_preso_uma_vez_mantem_a_tela_e_tenta_de_novo_calado(self):
        self.mostras.por("a", "memoria")
        self.mostras.ocupado["lista"] = 1
        self.abrir(espera=None)
        self.web.js("window.avisos = 0; new MutationObserver(() => { avisos += !!document.querySelector('.mp .dc-velha:not([hidden]), .mp-vazio:not([hidden])'); }).observe(document.getElementById('pn-mapa'), { subtree: true, childList: true, attributes: true }); 0")
        self.web.ver("Como uma regra chega", ".mp-quem")
        self.mostras.ocupado["lista"] = 1
        self.mostras.por("b", "design", 0, titulo="Desenho que chegou")
        self.reler()
        self.assertEqual(self.titulo(), "Como uma regra chega ao agente")
        self.web.ver("Desenho que chegou", "#pn-mapa")  # sem esperar os 15 segundos da próxima leitura
        self.assertEqual(self.web.js("avisos"), 0)
        self.mostras.ocupado["lista"] = 2
        self.reler()
        self.web.ver("Mapa desatualizado", "#pn-mapa")
        self.web.esperar("!document.querySelector('.mp .dc-velha:not([hidden])')", "voltar sozinha", 20)
        self.web.erros.clear()  # o navegador registra cada 503

    def test_arquivo_preso_abre_sozinho_quando_solta(self):
        for tipo in ("desenho", "tela"):
            with self.subTest(tipo=tipo):
                self.mostras.entregas.clear()
                self.mostras.por("a", "memoria", tipo=tipo, fonte="C:/exemplo/a.html")
                self.mostras.ocupado["a"] = 2
                self.abrir()
                self.assertFalse(self.existe(".mp-falha"))
                self.assertTrue(self.existe(".mp-foco .mp-obra"))
        self.web.erros.clear()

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
