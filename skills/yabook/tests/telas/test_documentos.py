"""Tela Documentos (#1172) usada com mouse e teclado, com o servidor de verdade e uma pasta do Docs inventada.

    python -m unittest discover -s skills/yabook/tests/telas -p "test_documentos.py"
"""
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from exemplo import Exemplo
import docs_inventados
from navegador import Navegador, encontrar

TAMANHOS = ((1920, 1080), (1440, 900), (1366, 630))
PLANO, CORES, ROTA = "loja/plano-da-vitrine.md", "loja/cores-da-vitrine.md", "entregas/rota-curta.md"
TITULO = "document.querySelector('#doc-titulo')?.textContent === '%s'"
ROLO = "document.getElementById('conteudo').scrollTop"


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class DocumentosTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = Navegador()
        cls.addClassCleanup(cls.web.fechar)

    def setUp(self):
        base = Exemplo()
        self.base = base.__enter__()
        self.addCleanup(base.__exit__, None, None, None)
        self.addCleanup(self.web.abrir, "about:blank")
        self.docs = self.base.casa / "docs"
        self.numero = self.base.card("vitrine")["numero"]
        self.web.erros.clear()
        self.web.tamanho(1440)

    def tearDown(self):
        falhou = not self._outcome.success
        pasta = os.environ.get("YABOOK_TELAS_IMAGENS") or (tempfile.mkdtemp(prefix="yabook-telas-falha-") if falhou else None)
        if pasta:
            destino = Path(pasta) / (self._testMethodName + ".png")
            self.web.imagem(destino)
            if falhou:
                print("\nImagem da falha: %s" % destino)
        if not falhou:
            self.assertEqual(self.web.erros, [], "o navegador registrou erros")

    # Apoio
    def ligar(self, total=60, frentes=True):
        if frentes:
            docs_inventados.definir_frentes(self.base.base)
        docs_inventados.criar(self.docs, self.numero, total)
        self.base.cfg["plano"] = dict(docs=str(self.docs))

    def entrar(self, endereco="documentos", espera="!!document.querySelector('.doc-frente')"):
        self.web.abrir(self.base.url + "#" + endereco)
        self.web.esperar(espera, "a tela Documentos")
        self.web.esperar("document.getElementById('conexao').classList.contains('vivo')", "a conexão ao vivo")

    def ler(self, caminho=PLANO, titulo="Plano da vitrine", secao=""):
        self.entrar("documentos/pagina/" + caminho.replace("/", "%2F") + secao, TITULO % titulo + " && !!document.querySelector('.doc-doc .doc-texto')")

    def titulo(self, texto):
        self.web.esperar(TITULO % texto, "o documento " + texto)

    def foco(self):
        return self.web.js("document.activeElement.dataset.k || document.activeElement.id")

    # Entrada
    def test_entrada_mostra_as_frentes_o_que_mudou_e_o_que_falta_decidir(self):
        self.ligar()
        self.entrar()
        self.assertEqual(self.web.js("[...document.querySelectorAll('.doc-frente b')].map((no) => no.textContent)"),
                         ["Loja", "Entregas", "Horta", "Oficina", "Projetos", "Cozinha", "Organização", "Ideias", "Geral"])
        self.web.ver("Ainda sem frase", "#doc-principal")
        for fora in ("Desenvolvedor", "Abro mais", "Abertos há pouco", "Fixados"):
            self.assertNotIn(fora, self.web.texto(".doc-tela"))
        mudou = "[...document.querySelectorAll('#doc-lado section:first-child > ul li small')].map((no) => no.textContent.split(',')[0])"
        frentes = self.web.js(mudou)
        self.assertEqual(len(frentes), 5)
        self.assertLessEqual(max(map(frentes.count, frentes)), 2)
        self.assertEqual(self.web.js("[...document.querySelectorAll('#doc-lado .espera b')].map((no) => no.textContent)"), ["Qual cor usar na entrada?", "Sair antes do almoço?"])
        self.assertFalse(self.web.js("!!document.querySelector('.barra-filtro .filtro')"))

    def test_falta_decidir_mostra_so_perguntas_e_o_documento_mostra_tudo(self):
        self.ligar(8)
        for nome, itens in dict(notas=["Comprar tinta."], misto=["Comprar tinta.", "Pintar de verde?"]).items():
            for n in range(6 if nome == "notas" else 1):  # seis anotações mais novas não podem ocupar as vagas
                (self.docs / ("loja/plano-%s-%d.md" % (nome, n))).write_text("# Plano %s %d\n\n## Em aberto\n\n" % (nome, n) + "".join("- %s\n" % item for item in itens), encoding="utf-8")
        self.entrar()
        todas = self.web.js("[...document.querySelectorAll('#doc-lado .espera b')].map((no) => no.textContent)")
        self.assertIn("Pintar de verde?", todas)
        self.assertIn("Qual cor usar na entrada?", todas)
        self.assertNotIn("Comprar tinta.", todas)
        self.ler("loja/plano-misto-0.md", "Plano misto 0")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.doc-espera li')].map((no) => no.textContent)"), ["Comprar tinta.", "Pintar de verde?"])

    def test_sem_nenhuma_pergunta_o_bloco_some(self):
        self.ligar(8)
        for caminho in self.docs.rglob("plano*.md"):
            caminho.write_text(caminho.read_text(encoding="utf-8").replace("?", "."), encoding="utf-8")
        self.entrar()
        self.web.ver("Mudou nesta semana", "#doc-lado")
        self.assertNotIn("Falta você decidir", self.web.texto("#doc-lado"))

    def test_abre_no_lugar_le_inteiro_e_volta_ao_mesmo_ponto(self):
        self.ligar(120)
        self.entrar()
        self.web.clicar(".doc-frente", "Loja")
        self.web.clicar(".doc-linha", "Plano da vitrine")
        self.web.esperar("document.querySelectorAll('.doc-partes details').length === 6", "as partes")
        self.web.clicar(".doc-partes summary", "Quanto custa")
        self.web.ver("Lâmpada", ".doc-partes details[open]")
        self.assertEqual(self.web.js("document.querySelectorAll('.doc-painel').length"), 1)
        self.web.js("setPref('tema', 'light'), renderTheme(), 0")
        self.assertEqual(self.web.js("getComputedStyle(document.querySelector('a.doc-botao')).color"), "rgb(255, 255, 255)")
        self.web.js(ROLO + " = 260")
        self.web.clicar(".doc-acoes .doc-botao", "Ler inteiro")
        self.titulo("Plano da vitrine")
        self.assertEqual(self.web.js(ROLO), 0)
        self.assertEqual(self.foco(), "titulo")
        self.web.clicar(".doc-voltar", "Documentos")
        self.web.esperar("!!document.querySelector('.doc-partes') && Math.abs(%s - 260) < 40" % ROLO, "a entrada como estava")
        self.assertEqual(self.foco(), "inteiro:" + PLANO)
        self.web.js("history.forward()")
        self.titulo("Plano da vitrine")
        self.web.js("history.back()")
        self.web.esperar("!!document.querySelector('.doc-partes')", "a entrada pelo Voltar do navegador")

    def test_painel_da_frente_entra_embaixo_da_linha_de_cartoes(self):
        self.ligar(120)
        self.entrar()
        for tamanho in TAMANHOS:
            self.web.tamanho(*tamanho)
            self.web.clicar(".doc-frente", "Entregas")
            self.web.esperar("!!document.querySelector('.doc-painel')", "o painel")
            certo = """(() => { const c = document.querySelector('.doc-frente[aria-expanded="true"]').getBoundingClientRect(), p = document.querySelector('.doc-painel').getBoundingClientRect();
              return p.top - c.bottom < 20 && [...document.querySelectorAll('.doc-frente')].every((no) => no.getBoundingClientRect().bottom <= p.top || no.getBoundingClientRect().top >= p.bottom); })()"""
            self.web.esperar(certo, "o painel logo abaixo em %dx%d" % tamanho)
            self.assertFalse(self.web.js("document.getElementById('conteudo').scrollWidth > document.getElementById('conteudo').clientWidth"))
            self.web.clicar(".doc-frente", "Entregas")
            self.web.esperar("!document.querySelector('.doc-painel')", "o painel fechado")

    def test_pastas_sem_frase_comecam_uma_linha_nova(self):
        self.ligar(120)
        self.entrar()
        for tamanho in TAMANHOS:
            self.web.tamanho(*tamanho)
            topos = "[...document.querySelectorAll('.doc-frente%s')].map((no) => no.offsetTop)"
            self.assertLess(max(self.web.js(topos % ":not(.curta)")), min(self.web.js(topos % ".curta")), tamanho)
            self.assertLess(self.web.js("Math.max(...[...document.querySelectorAll('.doc-frente.curta')].map((no) => no.offsetHeight))"), 80)
        self.web.tamanho(1920, 1080)
        for frente in ("Cozinha", "Ideias"):  # a linha de cima fica com um vão: o painel entra depois dela mesmo assim
            self.web.clicar(".doc-frente", frente)
            self.web.esperar("""(() => { const c = document.querySelector('.doc-frente[aria-expanded="true"]'), p = document.querySelector('.doc-painel');
              return c.textContent.startsWith('%s') && p && p.offsetTop > c.offsetTop && p.offsetTop - c.offsetTop - c.offsetHeight < 20; })()""" % frente, "o painel de " + frente)

    def test_releitura_que_muda_a_lista_nao_mexe_na_rolagem(self):
        self.ligar(120)
        self.web.tamanho(1440, 900)
        self.entrar()
        self.web.clicar(".doc-frente", "Loja")
        self.web.esperar("!!document.querySelector('.doc-painel')", "o painel")
        self.web.js("document.getElementById('conteudo').scrollTop = 1e6, 0")
        antes = self.web.js(ROLO)
        self.assertGreater(antes, 100)
        (self.docs / "horta/novidade.md").write_text("# Muda nova no canteiro\n\nChegou hoje.\n", encoding="utf-8")
        self.web.js("window.agora = Date.now, Date.now = () => agora.call(Date) + 40000, document.dispatchEvent(new Event('visibilitychange')), 0")
        self.web.esperar("document.getElementById('doc-lado').textContent.includes('Muda nova no canteiro')", "a lista nova")
        self.assertTrue(self.web.js("!!document.querySelector('.doc-painel')"))
        self.assertAlmostEqual(self.web.js(ROLO), antes, delta=2)

    def test_titulo_escondido_sai_do_caminho_depois_de_recarregar(self):
        self.ligar()
        self.ler("loja/cores-da-vitrine.md", "Cores da vitrine")
        self.web.clicar(".doc-texto a", "plano")
        self.titulo("Plano da vitrine")
        self.web.ver("Cores da vitrine", ".doc-trilha")
        self.base.cfg["documentos_ocultos"] = ["Cores"]
        self.web.js("window.velha = 1, 0")
        self.web.chamar("Page.reload")
        self.web.esperar("!window.velha && window.Documentos?.pronta() && " + TITULO % "Plano da vitrine", "o plano de novo")
        self.assertNotIn("Cores", self.web.texto(".doc-trilha"))
        self.assertNotIn("Cores da vitrine", self.web.js("JSON.stringify(history.state)"))

    def test_metadados_antes_do_titulo_nao_tiram_o_nesta_pagina(self):
        self.ligar()
        (self.docs / "loja/com-dados.md").write_text("---\nautor: Ana\n---\n\n# Com dados\n\n" + "".join("## Parte %d\n\nTexto.\n\n" % n for n in range(1, 5)), encoding="utf-8")
        self.ler("loja/com-dados.md", "Com dados")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.doc-guia nav a')].map((no) => no.textContent)"), ["Parte 1", "Parte 2", "Parte 3", "Parte 4"])
        self.assertEqual(self.web.js("[...document.querySelectorAll('.doc-doc :is(h1,h2,h3,h4)')].filter((no) => no.textContent === 'Com dados').length"), 1)
        self.assertIn("Ana", self.web.js("document.querySelector('.doc-texto').textContent"))

    def test_endereco_invalido_leva_a_busca_e_nao_oferece_tentar_de_novo(self):
        self.ligar()
        self.entrar("documentos/pagina/loja%2Fcores.txt", "!!document.querySelector('.doc-aviso')")
        self.web.ver("Este endereço não leva a um documento", "#doc-principal")
        self.assertNotIn("Tentar de novo", self.web.texto("#doc-principal"))
        self.web.clicar(".doc-aviso .doc-botao", "Procurar o documento")
        self.web.esperar("document.activeElement.id === 'filtro'", "o foco na busca")
        self.web.erros[:] = [erro for erro in self.web.erros if "400" not in erro]  # a resposta esperada do servidor

    def test_ver_mais_poe_o_foco_na_primeira_linha_nova(self):
        self.ligar(200)
        self.entrar()
        self.web.clicar(".doc-frente", "Horta")
        self.web.clicar(".doc-assunto", "Outros")
        self.web.esperar("document.querySelectorAll('.doc-grupo.aberto .doc-linha').length === 5", "as cinco primeiras")
        self.web.clicar(".doc-grupo.aberto .doc-vermais")
        self.web.esperar("document.querySelectorAll('.doc-grupo.aberto .doc-linha').length > 6", "todas")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.doc-grupo.aberto .doc-linha')].indexOf(document.activeElement)"), 5)

    def test_planos_filtra_pela_situacao_e_estudos_traz_a_pasta_aprender(self):
        self.ligar()
        self.entrar()
        self.web.clicar(".doc-abas button", "Planos")
        self.web.clicar(".doc-filtros button", "Em planejamento")
        self.web.esperar("[...document.querySelectorAll('.doc-linha .doc-sit')].length > 0 && [...document.querySelectorAll('.doc-linha .doc-sit')].every((no) => no.textContent === 'em planejamento')", "só os em planejamento")
        self.web.clicar(".doc-filtros button", "Todos")
        self.web.clicar(".doc-velho summary", "Do passado")
        self.web.ver("Vitrine antiga", "#doc-principal")
        self.web.clicar(".doc-abas button", "Estudos")
        self.web.ver("Ler uma etiqueta", "#doc-principal")
        self.web.ver("Estudos das frentes", "#doc-principal")
        self.web.js("history.back()")
        self.web.esperar("document.querySelector('.doc-abas [aria-current]').textContent === 'Planos'", "a volta a Planos")

    # Busca
    def test_busca_pelo_teclado_abre_na_parte_do_trecho_e_volta(self):
        self.ligar()
        self.entrar()
        self.web.tecla("/")
        self.assertEqual(self.foco(), "filtro")
        self.web.chamar("Input.insertText", text="azul fundo")
        self.web.ver("Azul claro no fundo", "#doc-principal")
        self.web.tecla("ArrowDown")
        self.assertEqual(self.foco(), "achado:" + CORES)
        self.web.tecla("ArrowUp")
        self.assertEqual(self.foco(), "filtro")
        self.web.tecla("Enter")
        self.titulo("Cores da vitrine")
        self.web.esperar("document.querySelector('.doc-alvo')?.textContent === 'Tons frios'", "a parte do trecho")
        self.assertEqual(self.web.js("document.getElementById('filtro').value"), "")
        self.web.tecla("Escape")
        self.web.esperar("document.getElementById('filtro').value === 'azul fundo' && !!document.querySelector('.doc-linha mark')", "a busca de antes")
        self.web.js("document.getElementById('filtro').focus()")
        self.web.tecla("Escape")
        self.web.esperar("!document.getElementById('filtro').value && !!document.querySelector('.doc-frente')", "a busca limpa")

    def test_enter_logo_depois_de_digitar_abre_o_resultado_do_que_foi_escrito(self):
        self.ligar()
        self.entrar()
        self.web.escrever("#filtro", "rota curta")
        self.web.tecla("Enter")
        self.titulo("Rota curta")

    def test_busca_sem_resultado_e_busca_por_frente(self):
        self.ligar()
        self.entrar()
        self.web.escrever("#filtro", "zebra")
        self.web.ver("Nada com “zebra”", "#doc-principal")
        self.web.clicar("#doc-principal .doc-botao", "Limpar a busca")
        self.web.esperar("!!document.querySelector('.doc-frente')", "as frentes")
        self.web.escrever("#filtro", "colhe")
        self.web.clicar(".doc-achada", "Horta")
        self.web.esperar("document.querySelector('.doc-frente[aria-expanded=\"true\"] b')?.textContent === 'Horta'", "a frente aberta")
        self.assertEqual(self.web.js("document.getElementById('filtro').value"), "")

    def test_busca_deixa_o_passado_no_fim_e_folga_antes_da_seta(self):
        self.ligar()
        self.entrar()
        self.web.escrever("#filtro", "vitrine")
        self.web.ver("Vitrine antiga", "#doc-principal")
        velhas = self.web.js("[...document.querySelectorAll('.doc-linha')].map((no) => no.textContent.includes('passado'))")
        self.assertIn(True, velhas)
        self.assertEqual(velhas, sorted(velhas))
        for tamanho in TAMANHOS:
            self.web.tamanho(*tamanho)
            folga = self.web.js("Math.min(...[...document.querySelectorAll('.doc-linha')].filter((no) => no.querySelector('.doc-sit')).map((no) => no.querySelector('.doc-seta').getBoundingClientRect().left - no.querySelector('.doc-sit').getBoundingClientRect().right))")
            self.assertGreaterEqual(folga, 12, tamanho)

    def test_a_busca_volta_para_as_outras_telas(self):
        self.ligar()
        self.entrar()
        self.web.escrever("#filtro", "vitrine")
        self.web.esperar("!!document.querySelector('.doc-linha')", "os achados")
        self.web.clicar(".nav-item", "Quadro de tarefas")
        self.web.esperar("!!document.querySelector('.barra-filtro .filtro #filtro') && !!document.querySelector('.quadro')", "a busca no lugar dela")
        self.assertEqual(self.web.js("[document.querySelectorAll('#filtro').length, document.querySelectorAll('.doc-limpa').length, document.querySelector('.filtro kbd').hidden]"), [1, 0, False])
        self.assertIn("Quadro", self.web.js("document.title"))

    # Leitura
    def test_leitura_nao_executa_html_e_segue_o_card(self):
        self.ligar()
        self.ler(secao="/em-aberto")
        self.web.esperar("document.querySelector('.doc-alvo')?.textContent === 'Em aberto'", "a seção pedida")
        self.assertGreater(self.web.js(ROLO), 100)
        self.assertEqual(self.web.js("[document.querySelectorAll('.doc-tela :is(img, script, iframe)').length, window.invadiu ?? 0]"), [0, 0])
        self.assertIn("<script>", self.web.texto(".doc-doc .doc-texto"))
        self.assertEqual(self.web.js("[...document.querySelectorAll('.doc-doc a')].filter((no) => !/^(#documentos|https?:)/.test(no.getAttribute('href'))).length"), 0)
        self.web.ver("Em andamento", ".doc-tarefa")
        rolagem = self.web.js(ROLO)
        self.base.tarefas().edit(self.base.id["vitrine"], dict(coluna="testes"))
        self.web.esperar("[...document.querySelectorAll('[data-estado]')].every((no) => !no.innerText.includes('Em andamento'))", "a situação nova do card")
        self.assertEqual(self.web.js(ROLO), rolagem)
        self.web.clicar(".doc-doc .doc-texto .doc-tarefa")
        self.web.ver("Trocar a vitrine", "#painel")
        self.web.tecla("Escape")
        self.web.esperar("document.getElementById('painel').hidden", "o painel fechado")
        self.titulo("Plano da vitrine")

    def test_nesta_pagina_acompanha_a_leitura(self):
        self.ligar()
        atual = "document.querySelector('.doc-guia a[aria-current]').textContent"
        for tamanho in TAMANHOS:
            self.web.tamanho(*tamanho)
            self.ler()
            self.assertEqual(self.web.js(atual), "O que muda")
            for parte in ("Quanto custa", "Lâmpada", "Como fica pronto", "O que muda"):
                self.web.js("""(() => { const no = [...document.querySelectorAll('.doc-doc :is(h3, h4)')].find((no) => no.textContent === '%s'), r = document.getElementById('conteudo');
                  r.scrollTop += no.getBoundingClientRect().top - r.getBoundingClientRect().top - 100; })()""" % parte)
                self.web.esperar(atual + " === '%s'" % parte, "“%s” marcada em %dx%d" % (parte, *tamanho))
            self.web.js(ROLO + " = 1e6")
            self.web.esperar(atual + " === 'Em aberto'", "a última parte no fim")
        # Sem rolagem nenhuma: a janela muda e o texto acima cresce.
        self.web.clicar(".doc-guia nav a", "Quanto custa")
        self.web.esperar(atual + " === 'Quanto custa'", "a parte escolhida")
        time.sleep(0.6)
        self.web.js("document.getElementById('conteudo').style.overflowAnchor = 'none', document.querySelector('.doc-doc header').style.paddingBottom = '2000px', 0")
        self.web.esperar(atual + " === 'O que muda'", "a parte certa quando o texto muda de tamanho")

    def test_caminho_soma_passos_encolhe_o_meio_e_esc_volta_um(self):
        self.ligar()
        self.ler()
        for titulo in ("Cores da vitrine", "Plano da vitrine", "Rota curta"):
            passo = {"Plano da vitrine": "plano"}.get(titulo, titulo)
            self.web.clicar(".doc-doc .doc-texto a", passo)
            self.titulo(titulo)
        self.assertEqual(self.web.js("document.querySelectorAll('.doc-trilha > .aqui, .doc-trilha > button, .doc-trilha > details').length"), 4)
        self.web.clicar(".doc-meio summary")
        self.web.ver("Cores da vitrine", ".doc-meio")
        self.web.tecla("Escape")
        self.assertFalse(self.web.js("document.querySelector('.doc-meio').open"))
        self.web.js("document.activeElement.blur()")
        self.web.tecla("Escape")
        self.titulo("Plano da vitrine")
        self.web.tecla("Escape")
        self.titulo("Cores da vitrine")
        self.web.clicar(".doc-voltar")
        self.web.esperar("!!document.querySelector('.doc-frente')", "a entrada")

    def test_pagina_do_passado_leva_ao_que_vale_no_lugar(self):
        self.ligar()
        self.ler("loja/vitrine-antiga.md", "Vitrine antiga")
        self.web.ver("Guardado só para consulta. A madeira deu lugar ao vidro. No lugar dele vale Plano da vitrine.", ".doc-troca")
        self.assertFalse(self.web.js("!!document.querySelector('.doc-espera')"))
        self.web.clicar(".doc-troca a")
        self.titulo("Plano da vitrine")

    def test_fixar_guarda_o_que_ja_estava_fixado(self):
        self.ligar()
        self.web.abrir(self.base.url)
        self.web.js("localStorage.setItem('yabook.documentos.uso', JSON.stringify({ abertas: { 'x.md': [1] }, fixas: { '%s': 5 }, vistas: {} })), 0" % CORES)
        self.ler()
        self.web.clicar(".doc-contorno", "Fixar")
        self.web.ver("Fixado", ".doc-doc header")
        self.assertEqual(self.web.js("(() => { const uso = JSON.parse(localStorage.getItem('yabook.documentos.uso')); return [Object.keys(uso.fixas), uso.abertas]; })()"), [[CORES, PLANO], {"x.md": [1]}])
        self.web.clicar(".doc-voltar")
        self.web.esperar("[...document.querySelectorAll('#doc-lado section:last-child li b')].map((no) => no.textContent).join() === 'Plano da vitrine,Cores da vitrine'", "os dois fixados")

    # Origem
    def test_origem_volta_para_a_tela_de_onde_veio(self):
        self.ligar()
        self.web.abrir(self.base.url + "#mapa")
        self.web.esperar("document.documentElement.dataset.visao === 'mapa'", "o Mapa")
        self.web.js("location.hash = 'documentos/pagina/%s'" % PLANO.replace("/", "%2F"))
        self.titulo("Plano da vitrine")
        self.assertEqual(self.web.texto(".doc-voltar"), "Mapa")
        self.web.clicar(".doc-doc .doc-texto a", "Cores da vitrine")
        self.titulo("Cores da vitrine")
        self.web.clicar(".doc-voltar", "Mapa")
        self.web.esperar("document.documentElement.dataset.visao === 'mapa'", "a volta ao Mapa")

    def test_texto_que_chega_com_o_botao_apertado_nao_perde_o_clique(self):
        self.ligar()
        self.web.abrir(self.base.url + "#mapa")
        self.web.esperar("document.documentElement.dataset.visao === 'mapa'", "o Mapa")
        self.web.js("""window.pedido = window.fetch, window.fetch = (url, ...resto) => String(url).startsWith('/api/docs/pagina') ? new Promise((ok) => { window.responder = () => pedido(url, ...resto).then((r) => { ok(r); setTimeout(() => { window.chegou = true; }, 300); }); }) : pedido(url, ...resto), 0""")
        self.web.js("location.hash = 'documentos/pagina/%s'" % PLANO.replace("/", "%2F"))
        self.titulo("Plano da vitrine")
        self.web.esperar("!!window.responder && !!app.estado", "o pedido do texto")
        onde = self.web.js("(() => { const r = document.querySelector('.doc-voltar').getBoundingClientRect(); return { x: r.x + 20, y: r.y + 15 }; })()")
        rato = lambda tipo: self.web.chamar("Input.dispatchMouseEvent", type=tipo, button="left", clickCount=1, **onde)
        rato("mousePressed")
        self.web.js("responder(), 0")
        self.web.esperar("window.chegou", "a resposta")
        rato("mouseReleased")
        self.web.esperar("document.documentElement.dataset.visao === 'mapa'", "a volta ao Mapa")

    def test_texto_que_chega_com_o_espaco_apertado_nao_perde_o_clique(self):
        self.ligar()
        self.web.abrir(self.base.url + "#mapa")
        self.web.esperar("document.documentElement.dataset.visao === 'mapa'", "o Mapa")
        self.web.js("""window.pedido = window.fetch, window.fetch = (url, ...resto) => String(url).startsWith('/api/docs/pagina') ? new Promise((ok) => { window.responder = () => pedido(url, ...resto).then((r) => { ok(r); setTimeout(() => { window.chegou = true; }, 300); }); }) : pedido(url, ...resto), 0""")
        self.web.js("location.hash = 'documentos/pagina/%s'" % PLANO.replace("/", "%2F"))
        self.titulo("Plano da vitrine")
        self.web.esperar("!!window.responder && !!app.estado", "o pedido do texto")
        self.web.js("document.querySelector('.doc-voltar').focus(), 0")
        tecla = lambda tipo, **mais: self.web.chamar("Input.dispatchKeyEvent", type=tipo, key=" ", code="Space", windowsVirtualKeyCode=32, **mais)
        tecla("keyDown", text=" ")
        self.web.js("responder(), 0")
        self.web.esperar("window.chegou", "a resposta")
        tecla("keyUp")
        self.web.esperar("document.documentElement.dataset.visao === 'mapa'", "a volta ao Mapa")

    def test_soltar_fora_do_botao_mostra_o_texto_que_chegou(self):
        self.ligar()
        self.web.abrir(self.base.url + "#mapa")
        self.web.js("""window.pedido = window.fetch, window.fetch = (url, ...resto) => String(url).startsWith('/api/docs/pagina') ? new Promise((ok) => { window.responder = () => ok(pedido(url, ...resto)); }) : pedido(url, ...resto), 0""")
        self.web.js("location.hash = 'documentos/pagina/%s'" % PLANO.replace("/", "%2F"))
        self.titulo("Plano da vitrine")
        self.web.esperar("!!window.responder", "o pedido do texto")
        onde = self.web.js("(() => { const r = document.querySelector('#doc-titulo').getBoundingClientRect(); return { x: r.x + 20, y: r.y + 15 }; })()")
        self.web.chamar("Input.dispatchMouseEvent", type="mousePressed", button="left", clickCount=1, **onde)
        self.web.js("responder(), 0")
        self.web.chamar("Input.dispatchMouseEvent", type="mouseReleased", button="left", clickCount=1, x=5, y=5)
        self.web.esperar("!!document.querySelector('.doc-doc .doc-texto')", "o texto")

    def test_origem_no_card_reabre_o_card(self):
        self.ligar()
        self.base.tarefas().edit(self.base.id["caixa"], dict(proximo_passo="Ler o plano"))
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.web.clicar(".card .card-titulo", "Trocar a vitrine")
        self.web.ver("Trocar a vitrine", "#painel")
        self.web.js("""document.querySelector('#painel .painel-corpo, #painel').insertAdjacentHTML('beforeend', '<a id="teste" href="#documentos/pagina/%s">Plano</a>')""" % PLANO.replace("/", "%2F"))
        self.web.js("document.getElementById('teste').click()")
        self.titulo("Plano da vitrine")
        self.assertEqual(self.web.texto(".doc-voltar"), "Tarefa @%d" % self.numero)
        self.web.clicar(".doc-voltar")
        self.web.ver("Trocar a vitrine", "#painel")
        self.web.esperar("document.documentElement.dataset.visao === 'quadro'", "o Quadro")

    def test_origem_no_card_vale_com_a_pagina_travada(self):
        self.ligar()
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.web.clicar(".card .card-titulo", "Trocar a vitrine")
        self.web.ver("Trocar a vitrine", "#painel")
        self.web.js("""document.querySelector('#painel .painel-corpo, #painel').insertAdjacentHTML('beforeend', '<a id="teste" href="#documentos/pagina/%s">Plano</a>')""" % PLANO.replace("/", "%2F"))
        self.web.js("document.getElementById('teste').click(); for (const fim = performance.now() + 3500; performance.now() < fim;); 0")
        self.titulo("Plano da vitrine")
        self.assertEqual(self.web.texto(".doc-voltar"), "Tarefa @%d" % self.numero)

    def test_titulo_da_versao_antiga_sai_do_historico(self):
        self.ligar()
        self.ler()
        self.web.js("""(() => { const antes = history.state; antes.documentos.trilha = antes.documentos.trilha.map((passo) => ({ ...passo, t: 'Titulo guardado' })); history.replaceState(antes, ''); })(), 0""")
        self.web.js("window.velha = 1, 0")
        self.web.chamar("Page.reload")
        self.web.esperar("!window.velha && window.Documentos?.pronta() && " + TITULO % "Plano da vitrine", "o plano de novo")
        self.assertNotIn("Titulo guardado", self.web.js("JSON.stringify(history.state)"))

    def test_origem_num_painel_leva_o_nome_dele(self):
        self.ligar()
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        for painel in ("Decisões", "Agentes"):
            self.web.js("""(() => { const pn = [...document.querySelectorAll('.pn')].find((no) => no.querySelector('.pn-nome').textContent.trim() === '%s');
              pn.insertAdjacentHTML('beforeend', '<a class="teste" href="#documentos/pagina/%s">Plano</a>'); pn.querySelector('.teste').click(); })()""" % (painel, PLANO.replace("/", "%2F")))
            self.titulo("Plano da vitrine")
            self.assertEqual(self.web.texto(".doc-voltar"), painel)
            self.web.clicar(".doc-voltar")
            self.web.esperar("document.documentElement.dataset.visao === 'quadro'", "a tela de antes")

    def test_endereco_antigo_de_area_abre_a_frente(self):
        self.ligar()
        self.entrar("documentos/area/horta", "document.querySelector('.doc-frente[aria-expanded=\"true\"] b')?.textContent === 'Horta' && !!document.querySelector('.doc-painel')")
        self.entrar("documentos/area/aprender", "document.querySelector('.doc-abas [aria-current]')?.textContent === 'Estudos'")

    # Estados
    def test_sem_docs_no_computador_e_depois_com_ele(self):
        self.entrar("documentos", "!!document.querySelector('.doc-aviso')")
        self.web.ver("Os documentos não estão neste computador", "#doc-principal")
        self.web.js("Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async (texto) => { window.copiado = texto; } } }), 0")
        self.web.clicar(".doc-aviso .doc-botao", "Copiar o pedido")
        self.web.ver("Copiado", ".doc-copiado")
        self.assertIn("pasta do Docs", self.web.js("window.copiado"))
        self.ligar()
        self.web.abrir("about:blank")
        self.entrar()

    def test_nenhuma_frente_mostra_as_pastas_e_frente_vazia_avisa(self):
        self.ligar(frentes=False)
        self.base.base.root  # a frente Loja do exemplo continua; as outras pastas aparecem com o próprio nome
        self.entrar()
        self.web.ver("Entregas", "#doc-principal")
        shutil.rmtree(self.docs / "loja")
        self.web.abrir("about:blank")
        self.entrar()
        self.web.clicar(".doc-frente", "Loja")
        self.web.ver("Nenhum documento ainda.", ".doc-painel")

    def test_documento_que_sumiu_leva_o_titulo_a_busca(self):
        self.ligar()
        self.ler(ROTA, "Rota curta")
        self.web.clicar(".doc-voltar")
        self.web.esperar("!!document.querySelector('.doc-frente')", "a entrada")
        self.web.js("location.hash = 'documentos/pagina/loja%2Fcores-de-inverno.md'")
        self.web.ver("Este documento não está mais aqui", "#doc-principal")
        self.web.clicar(".doc-aviso .doc-botao", "Procurar de novo")
        self.web.esperar("document.getElementById('filtro').value === 'cores de inverno'", "o título na busca")
        self.web.erros[:] = [erro for erro in self.web.erros if "404" not in erro]  # a resposta esperada do servidor

    def test_falha_de_leitura_tenta_de_novo_e_nao_apaga_o_que_ja_esta_na_tela(self):
        self.ligar()
        self.web.abrir(self.base.url)
        self.web.js("setPref('documentos.usa', '1'), 0")
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.web.esperar("Documentos.pronta()", "a leitura adiantada")
        self.web.js("window.pedido = window.fetch, window.fetch = (url, ...resto) => String(url).startsWith('/api/docs') ? Promise.reject(new Error('caiu')) : pedido(url, ...resto), 0")
        self.web.js("location.hash = 'documentos'")
        self.web.esperar("!!document.querySelector('.doc-frente')", "as frentes já lidas")
        self.web.js("location.hash = 'documentos/pagina/%s'" % PLANO.replace("/", "%2F"))
        self.web.ver("Não consegui ler este documento", "#doc-principal")
        self.web.js("window.fetch = pedido, 0")
        self.web.clicar(".doc-aviso .doc-botao", "Tentar de novo")
        self.web.esperar("!!document.querySelector('.doc-doc .doc-texto')", "o texto")

    def test_primeira_leitura_que_falha_tem_tentar_de_novo(self):
        self.ligar()
        posto = self.web.chamar("Page.addScriptToEvaluateOnNewDocument", source="window.pedido = window.fetch; window.fetch = (url, ...resto) => String(url).startsWith('/api/docs') ? Promise.reject(new Error('caiu')) : pedido(url, ...resto);")
        self.addCleanup(self.web.chamar, "Page.removeScriptToEvaluateOnNewDocument", identifier=posto["identifier"])
        self.entrar("documentos", "!!document.querySelector('.doc-aviso')")
        self.web.ver("Não consegui ler os documentos", "#doc-principal")
        self.web.js("window.fetch = pedido, 0")
        self.web.clicar(".doc-aviso .doc-botao", "Tentar de novo")
        self.web.esperar("!!document.querySelector('.doc-frente')", "as frentes")

    # Medidas
    def test_nada_corta_nem_rola_para_o_lado_nos_tamanhos_e_nos_temas(self):
        self.ligar(120)
        for tema in ("light", "dark"):
            for tamanho in TAMANHOS:
                self.web.tamanho(*tamanho)
                for endereco, espera in (("documentos", "!!document.querySelector('.doc-frente')"), ("documentos/pagina/" + PLANO.replace("/", "%2F"), "!!document.querySelector('.doc-doc .doc-texto')")):
                    with self.subTest(tema=tema, tamanho=tamanho, endereco=endereco):
                        self.entrar(endereco, espera)
                        self.web.js("setPref('tema', '%s'), renderTheme(), 0" % tema)
                        fora = self.web.js("""(() => { const r = document.getElementById('conteudo'), largura = r.getBoundingClientRect().right;
                          return [r.scrollWidth > r.clientWidth, [...document.querySelectorAll('.doc-tela :is(b, small, h2, h3, button, a)')].filter((no) => no.checkVisibility() && !no.closest('.documento-tabela, pre') && no.getBoundingClientRect().right > largura + 1).length]; })()""")
                        self.assertEqual(fora, [False, 0])


if __name__ == "__main__":
    unittest.main()
