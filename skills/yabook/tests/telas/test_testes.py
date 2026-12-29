"""Tela Testes no navegador de verdade: o programa dos duelos é falso, e os duelos são inventados.

    python -m unittest discover -s skills/yabook/tests/telas -p test_testes.py
"""
import datetime
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from exemplo import Exemplo
from navegador import Navegador, encontrar
from tasks_runtime import duels, fronts, routines, server

# Devolve o placar guardado ao lado do duelo, como o programa de verdade.
PROGRAMA = """import json, pathlib, sys
nome = sys.argv[2]
print(json.dumps({nome: [json.loads(pathlib.Path("duelos", nome, "placar.json").read_text(encoding="utf-8"))]}))
"""
ABERTOS = "[...document.querySelectorAll('.ts details[open] > summary')].map((no) => no.dataset.foco)"
LARGO = """[...document.querySelectorAll('.ts *')].filter((no) => no.getClientRects().length && no.clientWidth && no.scrollWidth > no.clientWidth + 1
  && getComputedStyle(no).display !== 'inline' && !no.matches('.halo, .volta, .agt-icone, .sr-only')).map((no) => no.className + ': ' + no.textContent.slice(0, 60))"""
FOCO = "document.activeElement.dataset.foco ?? null"
EFEITO = "O modo direto passou a ser o padrão do YABook."


def atras(horas):
    return (datetime.datetime.now().astimezone() - datetime.timedelta(hours=horas)).isoformat(timespec="seconds")


class Duelos:
    """Pasta dos duelos inventados."""

    def __init__(self, casa):
        self.raiz = casa / ".local/share/yabook/duelo"
        (self.raiz / "duelos").mkdir(parents=True)
        (self.raiz / "duelo.py").write_text(PROGRAMA, encoding="utf-8")
        self.gravar("jeitos/jeitos.json", dict(A=dict(nome="Regra no fim"), B=dict(nome="Regra no começo")))
        self.gravar("projetos/loja/projeto.json", dict(tarefas={"1": dict(issue="issues/1.md"), "2": dict(issue="issues/2.md")}))
        for n, titulo in ((1, "Achar a regra de commit"), (2, "Trocar o formato da data")):
            (self.raiz / "projetos/loja/issues").mkdir(exist_ok=True)
            (self.raiz / ("projetos/loja/issues/%d.md" % n)).write_text("# %s (#%d)\n\nTexto." % (titulo, n), encoding="utf-8")

    def gravar(self, nome, valor):
        destino = self.raiz / nome
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(json.dumps(valor, ensure_ascii=False), encoding="utf-8")

    def duelo(self, nome, titulo, pares=9, prontos=0, criado=30, **campos):
        grupos = [dict(tarefa="loja/%d" % (n % 2 + 1), rodada=n, ordem=["A", "B"]) for n in range(1, pares + 1)]
        self.gravar("duelos/%s/duelo.json" % nome, dict(dict(titulo=titulo, pergunta="O lugar da regra na página muda o resultado?", criado=atras(criado), jeitos=["A", "B"],
                                                              rodadas=1, tarefas=["loja/1", "loja/2"], contrato={}, grupos=grupos), **campos))
        for n in range(1, prontos + 1):
            self.par(nome, n)

    def par(self, nome, n, aprovadas=(9, 9)):
        for jeito, certas in zip("AB", aprovadas):
            self.gravar("duelos/%s/resultados/loja_%d-%s-r%d.json" % (nome, n % 2 + 1, jeito, n), dict(equivalente_usd=0.5, julgado="x", passou=n <= certas))

    def placar(self, nome, veredito, custo=-0.3, tempo=-0.12, base=(9, 9), novo=(9, 9), porque=()):
        lado = lambda par: dict(entregas=par[1], julgadas=par[1], aprovadas=par[0])
        self.gravar("duelos/%s/placar.json" % nome, dict(base="A", des="B", veredito=veredito, porque=list(porque), aviso="só tarefas de código", lados=dict(A=lado(base), B=lado(novo)),
                    medidas=dict(equivalente_usd=dict(dif=custo, de=0.6, para=round(0.6 * (1 + custo), 4)), api_seg=dict(dif=tempo, de=100, para=100 * (1 + tempo)))))

    def terminado(self, nome, titulo, horas, veredito="venceu", efeito=None, **placar):
        self.placar(nome, veredito, **placar)  # antes das entregas: a conta feita no meio da gravação já acha o placar novo
        self.duelo(nome, titulo, prontos=9, criado=horas + 3, concluido=atras(horas), **({} if efeito is None else dict(efeito=efeito)))
        for n in range(1, 10):  # as entregas dizem o mesmo que o placar
            self.par(nome, n, (placar.get("base", (9, 9))[0], placar.get("novo", (9, 9))[0]))

    def comum(self):
        """O caso de todo dia: um rodando, o último resultado e outros seis antes."""
        self.duelo("indice", "Índice curto contra índice completo", prontos=4, criado=1)
        self.terminado("revisor", "Revisor curto", 2, efeito=EFEITO, porque=["o ganho se repetiu em todas as tarefas", "o revisor leu menos antes de responder"])
        self.terminado("plano", "Plano em tópicos ou em texto", 26, "inconclusivo", efeito="Nada muda.", custo=-0.04, novo=(8, 9), porque=["a faixa de custo ou de tempo do modelo inclui zero ou piora"])
        self.terminado("lugar", "Regra no começo", 50, custo=0.2, tempo=0.1, base=(6, 9))
        self.terminado("voltas", "Uma volta de revisão", 75, custo=0, tempo=-0.4)
        self.duelo("parou", "Busca por palavra", prontos=3, criado=120)
        self.duelo("nulo", "Busca por assunto", prontos=3, criado=130, invalido="mudou no meio do duelo: juiz loja/1")
        self.terminado("resumo", "Resumo antes do plano", 200, "inconclusivo", novo=(7, 9), porque=["o desafiante aprovou menos entregas"])
        for nome, horas in (("parou", 110), ("nulo", 120)):
            self.envelhecer(nome, horas)

    def envelhecer(self, nome, horas):
        momento = time.time() - horas * 3600
        for item in ("duelo.json", "resultados"):
            os.utime(self.raiz / "duelos" / nome / item, (momento, momento))


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class TestesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = Navegador()
        cls.addClassCleanup(cls.web.fechar)

    def setUp(self):
        base = Exemplo()
        self.base = base.__enter__()
        self.addCleanup(base.__exit__, None, None, None)
        self.addCleanup(self.web.abrir, "about:blank")
        self.roda, self.textos = "indice", {}
        for troca in (patch.object(duels, "_running", lambda raiz, pastas: next((pasta for pasta in pastas if pasta.name == self.roda), None)),
                      patch.object(server, "duel_texts", lambda cfg: self.textos)):
            troca.start()
            self.addCleanup(troca.stop)
        duels._full.clear()
        self.duelos = Duelos(self.base.casa)
        self.web.erros.clear()
        self.web.tamanho(1920, 1080)
        self.esperados = 0

    def tearDown(self):
        if not self._outcome.success:
            destino = Path(os.environ.get("YABOOK_TELAS_IMAGENS") or tempfile.mkdtemp(prefix="yabook-telas-falha-")) / (self._testMethodName + ".png")
            self.web.imagem(destino)
            print("\nImagem da falha: %s" % destino)
        else:
            self.assertEqual(len(self.web.erros), self.esperados, self.web.erros)

    def calcular(self):
        """Deixa os placares prontos: sem isso, a tela os espera chegar, e o tempo depende da máquina."""
        fim = time.monotonic() + 30
        while duels.overview(self.base.cfg, wait=False).get("calculando"):
            self.assertLess(time.monotonic(), fim, "a conta dos placares não terminou")
            time.sleep(0.05)

    def abrir(self, espera=".ts-ultimo"):
        self.calcular()
        self.web.abrir("about:blank")
        # aberta de novo, a tela mostra a leitura guardada até a nova chegar; aqui interessa a nova
        self.quadro().screens.drop("testes")
        self.web.abrir(self.base.url + "#testes")
        self.web.esperar("document.querySelector(%s)" % json.dumps(espera), espera)

    def quadro(self):
        return self.base.servidor.RequestHandlerClass.board

    def ver_na_faixa(self, texto):
        """A releitura descansa entre uma e outra: no computador ocupado, a tela leva mais que a espera comum."""
        self.web.esperar("document.querySelector('.ts-faixa')?.innerText.includes(%s)" % json.dumps(texto), texto, 60)

    def observador(self):
        routines.define(self.base.base, "casa", "Observador da semana", "qua 20:00", "agente")

    # Conteúdo ---------------------------------------------------------------
    def test_o_dia_comum_diz_o_que_roda_o_que_concluiu_quem_testa_e_o_que_vem(self):
        self.duelos.comum()
        self.observador()
        fronts.define(self.base.base, "Métricas", color="marrom")
        self.textos = {"prox": dict(id="prox", nome="Uma pergunta por vez", situacao="a seguir")}
        self.abrir()
        faixa = self.web.texto(".ts-agora")
        for texto in ("Testando agora", "Índice curto contra índice completo", "4 de 9 prontos", "Fazendo: Trocar o formato da data"):
            self.assertIn(texto, faixa)
        ultimo = self.web.texto(".ts-ultimo")
        for texto in ("Regra no começo venceu", "30% mais barato", "Também 12% mais rápido, com os mesmos acertos.", "Custo de cada entrega", "Os dois acertaram 9 de 9.", "O que mudou no YABook " + EFEITO, "Ver por quê"):
            self.assertIn(texto, ultimo)
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ts-ultimo .ts-lado')].map((no) => [no.querySelector('b').innerText, no.querySelector('i').style.width])"),
                         [["Regra no começo", "70%"], ["Regra no fim", "100%"]])
        self.assertNotIn("US$", self.web.texto(".ts"))
        linhas = self.web.texto(".ts-lista")
        self.assertIn("Sem diferença clara: a diferença de custo ou de tempo pode ser sorte", linhas)
        self.assertIn("Ganhou de Regra no fim: aprovou mais, 9 de 9 contra 6 de 9, mas saiu 20% mais caro e 10% mais lento", linhas)
        lado = self.web.texto(".ts-coluna")
        for texto in ("Métricas Testando", "Próxima sem hora", "Observador da semana", "Última sem registro", "Uma pergunta por vez Na fila, sem hora"):
            self.assertIn(texto, lado)
        self.assertRegex(lado, r"Observador da semana (Hoje|Amanhã|\d\d/\d\d), 20:00")
        self.assertEqual(self.web.js("document.querySelector('.ts-coluna .agt-icone').dataset.cor"), "marrom")
        self.assertNotRegex(self.web.js("[...document.querySelectorAll('.ts button')].map((no) => no.innerText).join()"), r"(?i)rodar|parar|continuar|retomar")
        self.assertNotRegex(self.web.texto(".ts"), r"Memória|Cliente YABook|(?i:chamado)|NaN|undefined|null")

    def test_o_antigo_parado_vai_para_a_lista_e_o_recente_fica_em_agora(self):
        self.duelos.comum()
        self.roda = None
        self.duelos.envelhecer("indice", 1)
        self.duelos.duelo("caiu", "Uma pergunta por vez", prontos=2, invalido="mudou no meio do duelo: juiz loja/2")
        self.abrir()
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ts-agora .ts-fx-nome > b')].map((no) => no.innerText)"),
                         ["Uma pergunta por vez", "Índice curto contra índice completo"])
        self.assertIn("Não valeu: algo mudou no meio", self.web.texto(".ts-agora"))
        self.assertIn("Parou: o programa fechou no meio", self.web.texto(".ts-agora"))
        self.web.clicar(".ts-todos", "Ver todos")
        self.assertIn("Sem diferença clara: Regra no começo aprovou menos entregas", self.web.texto(".ts-lista"))  # nome não perde a maiúscula
        self.assertIn("Parou: o programa fechou no meio, com 3 de 9 prontos", self.web.texto(".ts-lista"))
        self.assertIn("Não valeu: algo mudou no meio", self.web.texto(".ts-lista"))

    def test_a_frase_da_vitoria_le_bem_em_todas_as_combinacoes(self):
        """(custo, tempo, aprovadas do outro lado) -> a linha da lista e o complemento do último resultado."""
        casos = (((0.2, 0.1, 6), "aprovou mais, 9 de 9 contra 6 de 9, mas saiu 20% mais caro e 10% mais lento", "9 de 9 contra 6 de 9, mas saiu 20% mais caro e 10% mais lento."),
                 ((0.2, 0, 6), "aprovou mais, 9 de 9 contra 6 de 9, mas saiu 20% mais caro", "9 de 9 contra 6 de 9, mas saiu 20% mais caro."),
                 ((0, 0.1, 6), "aprovou mais, 9 de 9 contra 6 de 9, mas foi 10% mais lento", "9 de 9 contra 6 de 9, mas foi 10% mais lento."),
                 ((0.2, -0.1, 6), "aprovou mais, 9 de 9 contra 6 de 9, e foi 10% mais rápido, mas saiu 20% mais caro", "9 de 9 contra 6 de 9, e foi 10% mais rápido, mas saiu 20% mais caro."),
                 ((0, -0.1, 6), "aprovou mais, 9 de 9 contra 6 de 9, e foi 10% mais rápido", "9 de 9 contra 6 de 9, e foi 10% mais rápido."),
                 ((0, 0, 6), "aprovou mais, 9 de 9 contra 6 de 9", "9 de 9 contra 6 de 9."),
                 ((-0.3, -0.1, 9), "30% mais barato e 10% mais rápido, com os mesmos acertos", "Também 10% mais rápido, com os mesmos acertos."),
                 ((-0.3, 0.1, 9), "30% mais barato, com os mesmos acertos, mas foi 10% mais lento", "Com os mesmos acertos, mas foi 10% mais lento."),
                 ((0.2, -0.1, 9), "10% mais rápido, com os mesmos acertos, mas saiu 20% mais caro", "Com os mesmos acertos, mas saiu 20% mais caro."),
                 ((-0.3, 0.1, 6), "30% mais barato, mas foi 10% mais lento", "Mas foi 10% mais lento."),
                 ((0, 0, 9), "diferença abaixo de 1%, com os mesmos acertos", "Com os mesmos acertos."),
                 ((0, 0.1, 9), "diferença abaixo de 1%, com os mesmos acertos, mas foi 10% mais lento", "Com os mesmos acertos, mas foi 10% mais lento."),
                 ((0.2, 0.1, 9), "sem ganho de custo ou tempo, com os mesmos acertos, mas saiu 20% mais caro e 10% mais lento", "Com os mesmos acertos, mas saiu 20% mais caro e 10% mais lento."),
                 ((-0.3, 0, 6), "30% mais barato", None))
        for (custo, tempo, outro), linha, complemento in casos:
            for nome, horas in (("um", 2), ("dois", 9)):
                self.duelos.terminado(nome, "Teste", horas, custo=custo, tempo=tempo, base=(outro, 9))
            self.abrir()
            self.assertEqual(self.web.texto(".ts-res-txt > span"), "Ganhou de Regra no fim: " + linha)
            self.assertEqual(self.web.js("document.querySelector('.ts-tambem')?.innerText ?? null"), complemento)

    def test_efeito_ausente_vazio_de_outro_tipo_ou_comprido(self):
        for efeito in (None, "", 7, ["x"]):
            self.duelos.terminado("um", "Revisor curto", 2, efeito=efeito)
            self.duelos.terminado("dois", "Regra curta", 9, efeito=efeito)
            self.abrir()
            self.assertNotIn("O que mudou no YABook", self.web.texto(".ts-ultimo"), efeito)
            self.web.clicar(".ts-res summary")
            self.web.ver("O que mudou no YABook: sem registro", ".ts-res")
            self.web.clicar(".ts-res summary")
        self.duelos.terminado("um", "Revisor curto", 2, efeito="Frase comprida sem fim " * 20 + "palavrasemespaco" * 12)
        for largura, altura in ((1920, 1080), (1366, 630), (390, 800)):
            self.web.tamanho(largura, altura)
            self.abrir()
            self.assertEqual(self.web.js(LARGO), [], largura)
            self.assertTrue(self.web.js("document.getElementById('conteudo').scrollWidth <= document.getElementById('conteudo').clientWidth"), largura)

    def test_sem_nada_e_sem_resultado(self):
        self.abrir(".ts-quieta")
        self.assertIn("Nada rodando agora, e nenhum resultado registrado", self.web.texto(".ts-agora"))
        self.assertIn("Métricas Compara dois jeitos de trabalhar Última sem registro Próxima sem data", self.web.texto(".ts-principal"))
        self.assertIn("Nenhum teste marcado.", self.web.texto(".ts-coluna"))
        self.duelos.duelo("indice", "Índice curto", pares=3, prontos=1)
        self.web.ver("O primeiro sai quando terminarem as 2 tarefas que faltam.", ".ts-principal")

    def test_ilegivel_mostra_so_a_contagem(self):
        self.duelos.comum()
        self.duelos.gravar("duelos/quebrado/duelo.json", dict(jeitos=["A", "B"], grupos=[dict(x=1)]))
        self.abrir()
        self.web.ver("Não consegui ler 1 teste.", ".ts-antes")
        self.assertNotIn("quebrado", self.web.texto(".ts"))

    def test_enquanto_a_conta_corre_nenhum_outro_vira_o_ultimo(self):
        self.duelos.terminado("antigo", "Regra curta", 9)
        self.calcular()
        self.duelos.terminado("novo", "Revisor curto", 2)
        com_espera = threading.Event()
        with patch.object(duels, "_score", lambda raiz, pasta, conta=duels._score: com_espera.wait(20) and conta(raiz, pasta)):
            self.web.abrir(self.base.url + "#testes")
            self.web.ver("Fazendo a conta dos resultados", ".ts-principal")
            self.web.ver("Terminou: a conta está sendo feita", ".ts-lista")
            self.assertFalse(self.web.js("!!document.querySelector('.ts-ultimo')"))
            com_espera.set()
            self.web.esperar("document.querySelector('.ts-ultimo')", "a conta chegar sozinha", 25)

    def test_duelo_json_quebrado_entra_na_conta(self):
        self.duelos.comum()
        quebrado = self.duelos.raiz / "duelos/cortado/duelo.json"
        quebrado.parent.mkdir()
        quebrado.write_text('{"titulo": "Cortado no me', encoding="utf-8")
        self.abrir()
        self.web.ver("Não consegui ler 1 teste.", ".ts-antes")

    def test_efeito_enorme_e_cortado_e_fica_inteiro_na_dica(self):
        noventa, enorme = "x" * 90, "mudou tudo " * 2900
        self.duelos.terminado("um", "Revisor curto", 2, efeito=noventa)
        self.duelos.terminado("dois", "Regra curta", 9, efeito=enorme)
        self.abrir()
        self.assertEqual(self.web.js("[document.querySelector('.ts-efeito b').innerText, document.querySelector('.ts-efeito > span').title]"), [noventa, ""])
        self.web.clicar(".ts-res summary")
        texto, dica, alto = self.web.js("(() => { const no = document.querySelector('.ts-efeito-l'); return [no.innerText, no.title, no.offsetHeight]; })()")
        self.assertTrue(texto.endswith("…") and len(texto) < 150, texto)
        self.assertEqual(dica, enorme.strip())
        self.assertLess(alto, 80)
        self.duelos.terminado("um", "Revisor curto", 2, efeito=enorme)
        self.web.tamanho(1366, 630)
        self.abrir()
        self.assertTrue(self.web.js("document.querySelector('.ts-efeito b').innerText.endsWith('…')"))
        self.assertEqual(self.web.js("document.querySelector('.ts-efeito > span').title"), enorme.strip())
        self.assertLess(self.web.js("document.querySelector('.ts-ultimo').offsetHeight"), 500)

    # Uso ----------------------------------------------------------------------
    def test_abre_no_lugar_com_mouse_e_teclado(self):
        self.duelos.comum()
        self.abrir()
        self.web.clicar(".ts-ultimo .ts-acao", "Ver por quê")
        self.web.ver("US$ 0,42 em Regra no começo", "#ts-porque")
        self.assertEqual(self.web.js(FOCO), "ultimo:revisor")
        self.web.tecla("Enter")
        self.web.esperar("document.getElementById('ts-porque').hidden && document.querySelector('.ts-ultimo .ts-acao').innerText === 'Ver por quê'", "o Enter recolher")
        self.assertEqual(self.web.js(FOCO), "ultimo:revisor")
        self.web.clicar(".ts-res summary")
        self.web.clicar(".ts-faixa summary")
        self.web.ver("Já gastou US$ 4,00", ".ts-faixa")
        self.assertEqual(self.web.js(ABERTOS), ["agora:indice", "antes:plano"])
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ts-res')].filter((no) => no.getClientRects().length).length"), 5)
        self.web.clicar(".ts-todos")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ts-res')].filter((no) => no.getClientRects().length).length"), 6)
        self.web.js("document.activeElement.blur(); document.getElementById('conteudo').focus()")
        self.web.tecla("Tab")
        self.assertEqual(self.web.js("[%s, getComputedStyle(document.activeElement).outlineStyle]" % FOCO), ["agora:indice", "solid"])
        self.web.tecla("Enter")
        self.web.esperar("!document.querySelector('.ts-faixa[open]')", "o Enter fechar")

    def test_atualizar_ao_vivo_mantem_o_aberto_a_rolagem_e_o_foco(self):
        self.duelos.comum()
        self.web.tamanho(1366, 630)
        self.abrir()
        self.web.clicar(".ts-ultimo .ts-acao")
        self.web.clicar(".ts-todos")
        self.web.clicar(".ts-faixa summary")
        self.web.clicar(".ts-res summary", "Regra no começo")
        self.web.js("window.linha = document.querySelector('.ts-res[open]'); document.getElementById('conteudo').scrollTop = 260; 0")
        rolagem, foco, abertos = (self.web.js(x) for x in ("document.getElementById('conteudo').scrollTop", FOCO, ABERTOS))
        self.assertGreater(rolagem, 0)
        self.assertEqual(foco, "antes:lugar")
        self.duelos.par("indice", 5)
        self.ver_na_faixa("5 de 9 prontos")
        self.assertEqual([self.web.js(x) for x in ("document.getElementById('conteudo').scrollTop", FOCO, ABERTOS)], [rolagem, foco, abertos])
        self.assertFalse(self.web.js("document.getElementById('ts-porque').hidden"))
        self.assertTrue(self.web.js("window.linha.isConnected"), "a linha que não mudou foi redesenhada")
        self.web.js("document.querySelector('.ts-faixa summary').focus()")
        self.duelos.par("indice", 6)
        self.ver_na_faixa("6 de 9 prontos")
        self.assertEqual(self.web.js(FOCO), "agora:indice")

    def test_falha_tenta_de_novo_e_guarda_a_ultima_leitura(self):
        self.duelos.comum()
        self.calcular()
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.web.js("window.pedir = window.fetch; window.fetch = (rota, ...resto) => (window.cai && String(rota).includes('/api/testes') ? Promise.reject(new Error('fora do ar')) : window.pedir(rota, ...resto)); window.cai = true; location.hash = '#testes'")
        self.web.ver("Não consegui ler os testes", ".ts-aviso")
        self.web.clicar(".ts-acao", "Tentar de novo")
        self.web.esperar("document.querySelector('.ts-acao')?.innerText === 'Tentar de novo'", "o botão voltar depois de outra falha")
        self.assertEqual(self.web.js(FOCO), "de-novo")
        self.web.js("window.cai = false")
        self.web.clicar(".ts-acao", "Tentar de novo")
        self.web.ver("venceu", ".ts-ultimo")
        self.web.js("window.cai = true; render()")
        self.web.ver("Não consegui atualizar. Lido hoje,", ".ts-lido")
        self.web.ver("venceu", ".ts-ultimo")

    def test_cabe_nas_tres_janelas_no_claro_e_no_escuro(self):
        self.duelos.comum()
        self.observador()
        self.abrir()
        destino = os.environ.get("YABOOK_TELAS_IMAGENS")
        for largura, altura in ((1920, 1080), (1440, 900), (1366, 630)):
            for tema in ("dark", "light"):
                self.web.tamanho(largura, altura)
                self.web.js("document.documentElement.dataset.theme = %s" % json.dumps(tema))
                self.assertEqual(self.web.js(LARGO), [], (largura, tema))
                self.assertTrue(self.web.js("document.getElementById('conteudo').scrollWidth <= document.getElementById('conteudo').clientWidth"), (largura, tema))
                if destino:
                    self.web.imagem(Path(destino) / ("testes-%d-%s.png" % (largura, "escuro" if tema == "dark" else "claro")))


if __name__ == "__main__":
    unittest.main()
