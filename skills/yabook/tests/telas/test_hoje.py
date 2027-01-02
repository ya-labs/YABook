"""Aba Hoje de Uso e atividade no navegador de verdade, com o servidor de verdade e uma leitura inventada; o relógio da página fica em 12/1/2027, 10h05.

    python skills/yabook/tests/telas/test_hoje.py

`YABOOK_TELAS_IMAGENS=<pasta>` guarda a imagem do fim de cada teste.
"""
import copy
import datetime
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from exemplo import Exemplo
from navegador import Navegador, encontrar
from tasks_runtime import calendar_data
from tasks_runtime.commands import Tasks

HOJE = "2027-01-12"
RELOGIO = """(() => { const Real = Date, passo = Real.parse("2027-01-12T10:05:00-03:00") - Real.now();
  window.Date = class extends Real { constructor(...a) { if (a.length) super(...a); else super(Real.now() + passo); } static now() { return Real.now() + passo; } }; })()"""
FRENTES = [dict(id=nome.lower(), nome="+" + nome, cor=cor, numero=n, papel="coordenador", pausada=False)
           for n, (nome, cor) in enumerate((("Tasks", "azul"), ("Design", "rosa"), ("Docs", "verde"), ("Memória", "roxo"), ("Comitê", "amarelo"), ("Projetos", "laranja")), 1)]
CARDS = [("ajuda", "Revisar o texto da página de ajuda", HOJE, "docs", "Cortar a parte repetida da instalação"), ("cores", "Aprovar as cores do gráfico", "2027-01-10", "design", ""),
         ("resumo", "Mandar o resumo de dezembro", "2027-01-08", "projetos", ""), ("atalhos", "Fechar a lista de atalhos", "2027-01-13", "tasks", "Conferir os do teclado"),
         ("guia", "Conferir os links do guia", "2027-01-15", "docs", ""), ("livre", "Desenhar o ícone de arquivo", "2027-01-15", None, "")]
MAIS_ATRASADAS = [("medir", "Medir o tempo de abertura", "2027-01-07", "tasks", ""), ("termos", "Rever a lista de termos", "2027-01-07", "docs", ""),
                  ("comentario", "Responder ao comentário do guia", "2027-01-05", "docs", ""), ("desenho", "Arquivar o desenho antigo", "2027-01-04", "design", "")]
LONGO = "Responder à votação do regimento e escrever por que o prazo de resposta precisa passar de dois para cinco dias úteis, com um exemplo de cada caso"


def lembrete(id, titulo, data, hora="", dona=None):
    return dict(id="lb-" + id, titulo=titulo, texto=titulo + ".", data=data, hora=hora, atrasado=data < HOJE, destino=dict(tipo="maquina", valor="casa"), card=None, frente=dona, sem_dona=dona is None)


LEMBRETES = [lembrete("notas", "Separar as notas antigas que podem sair", HOJE, dona="memória"), lembrete("aviso", "Testar o aviso de limite no celular", HOJE, "15:00", "tasks"),
             lembrete("foto", "Escolher a foto de capa do manual", HOJE, "09:30", "design"), lembrete("votacao", "Responder à votação do regimento", HOJE, "11:00", "comitê"),
             lembrete("etiqueta", "Comparar os dois modelos de etiqueta", "2027-01-13", "10:00", "design"), lembrete("ata", "Ler a ata da última reunião", "2027-01-15", "09:00", "comitê"),
             lembrete("projetos", "Listar os próximos projetos", "2027-01-18", "14:00", "projetos")]
ROTINAS = [(id, nome, hora) for id, nome, hora in (("copia", "Cópia de segurança", "06:00"), ("manha", "Resumo da manhã", "07:00"), ("links", "Conferir os links", "08:00"), ("memoria", "Arrumar a memória", "18:00"), ("fechar", "Fechar o dia", "23:00"))]


def rotina(id, nome, hora, **extra):
    return dict(dict(id=id, nome=nome, quando="todo-dia " + hora, quem="agente", quem_nome="Agente sozinho", onde="casa", situacao="ativa", nota="", estado="vai", proxima=None, atrasada=None, agendador=None,
                     ultima=None, ultima_falha=None, frente=None, sem_dona=True), **extra)


def soma(dia, n):
    return (datetime.date.fromisoformat(dia) + datetime.timedelta(days=n)).isoformat()


def leitura(ids, inicio, fim, extras=()):
    """No formato de `calendar_data.reading`."""
    visto = lambda item: inicio <= item["data"] <= fim or item["data"] < HOJE and item["data"] < inicio
    vezes, dia = [], inicio
    while dia <= fim:
        for id, _, hora in ROTINAS:
            feita = dia == HOJE and hora < "10:05"
            vezes.append(dict(rotina=id, data=dia, hora=hora, ate="", estado="rodou" if feita else "vai", vez=None, rodou_em="%s %s" % (dia, hora) if feita else None, resultado=""))
        dia = soma(dia, 1)
    prazos = [dict(id=ids[id], numero=40 + n, titulo=titulo, nivel="tarefa", papel="ativo", data=data, atrasado=data < HOJE, frente=dona, sem_dona=dona is None) for n, (id, titulo, data, dona, _) in enumerate([*CARDS, *extras])]
    return copy.deepcopy(dict(inicio=inicio, fim=fim, hoje=HOJE, agora=HOJE + " 10:05", fontes={nome: dict(lido=True, ocultos=0) for nome in ("frentes", "prazos", "rotinas", "lembretes", "limites", "decisoes")},
                              frentes=FRENTES, rotinas=[rotina(*item) for item in ROTINAS], vezes=vezes, lembretes=[item for item in LEMBRETES if visto(item)], prazos=[item for item in prazos if visto(item)], limites=[], decisoes=[]))


class Tela(unittest.TestCase):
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
        falhou = not self._outcome.success
        pasta = os.environ.get("YABOOK_TELAS_IMAGENS") or (tempfile.mkdtemp(prefix="yabook-telas-falha-") if falhou else None)
        if pasta:
            self.web.imagem(Path(pasta) / (self._testMethodName + ".png"))
            if falhou:
                print("\nImagem da falha: %s" % pasta)
        if not falhou:
            self.assertEqual(self.web.erros, [], "o navegador registrou erros")

    def abrir(self, largura=1920, altura=1080, tema="dark", **preferencias):
        self.web.tamanho(largura, altura)
        self.web.abrir(self.base.url)
        self.web.js("localStorage.clear(); localStorage.setItem('yabook.tema', '%s'); localStorage.setItem('yabook.paleta', 'ya-labs')" % tema)
        for nome, valor in preferencias.items():
            self.web.js("setPref('%s', '%s')" % (nome.replace("_", "."), valor))
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url + "#semana")
        self.pronta()

    def pronta(self):
        self.web.esperar("document.querySelector('.hj-dia small') && !document.querySelector('.hj .cl-osso')", "a aba Hoje")

    def textos(self, seletor):
        return self.web.js("[...document.querySelectorAll('%s')].filter((no) => no.checkVisibility()).map((no) => no.textContent.trim())" % seletor)

    def faixa(self):
        return self.textos(".hj-dia small")


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class HojeTest(Tela):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.web.chamar("Page.addScriptToEvaluateOnNewDocument", source=RELOGIO)

    def setUp(self):
        super().setUp()
        tarefas, self.extras = Tasks(self.base.base, self.base.cfg, origem="agente"), []
        self.ids = {id: tarefas.add("tarefa", titulo, coluna="andamento", prazo=data, **(dict(proximo_passo=passo) if passo else {}))["id"] for id, titulo, data, _, passo in [*CARDS, *MAIS_ATRASADAS]}
        self.pedidos, self.mudar, self.falhar, self.demora = [], lambda dados: None, False, 0
        troca = patch.object(calendar_data, "reading", self.ler)
        troca.start()
        self.addCleanup(troca.stop)

    def ler(self, _store, _cfg, inicio=None, fim=None, *_, **__):
        self.pedidos.append((inicio, fim))
        time.sleep(self.demora)
        if self.falhar:
            raise ValueError("falha inventada")
        dados = leitura(self.ids, inicio, fim, self.extras)
        self.mudar(dados)
        return dados

    def vazio(self, dados, tambem=()):
        for lista in ("prazos", "lembretes"):
            dados[lista] = [item for item in dados[lista] if item["data"] not in (HOJE, *tambem) and not ("sem_atraso" in tambem and item["atrasado"])]

    # A faixa e a ordem
    def test_dia_cheio_em_ordem_com_o_atrasado_em_cima(self):
        self.abrir()
        self.assertEqual(self.pedidos[0], (HOJE, "2027-01-18"))
        self.assertEqual(self.faixa(), ["5 tarefas", "2 tarefas", "livre", "3 tarefas", "livre", "livre", "1 tarefa"])
        self.assertEqual(self.textos(".hj-hora"), ["9h30", "11h", "15h", "vence hoje", "sem hora"])
        self.assertEqual(self.textos(".hj-tarde h3"), ["Atrasado 2"])
        self.assertEqual(self.textos(".hj-tarde em"), ["desde domingo, 10", "desde sexta, 8"])
        self.assertEqual(self.textos(".hj-tarefa .hj-sub"), ["Design", "Comitê", "Tasks", "Docs", "Memória"])
        self.assertEqual(self.textos(".hj-rot"), ["Próximo passo"])
        self.assertIn("Cortar a parte repetida da instalação", " ".join(self.textos(".hj-passo")))
        self.assertEqual(self.textos(".hj-sinal"), ["rodou"] * 3 + ["vai rodar"] * 2)
        alturas = self.web.js("[...document.querySelectorAll('.hj-tarefa')].map((no) => no.offsetHeight)")
        self.assertTrue(all(72 <= altura <= 96 for altura in alturas), alturas)
        self.web.js("Paineis.mesa.abrir('agentes', {modo: 'dir'})")
        self.web.esperar("!document.querySelector('.hj-rot').checkVisibility()", "com o painel, sem próximo passo")

    def test_outro_dia_nao_mostra_atrasado_nem_o_que_rodou(self):
        self.abrir()
        self.web.clicar(".hj-dia", "Sex")
        self.assertEqual(self.textos(".hj-tit h2"), ["Para fazer na sexta, 15"])
        self.assertEqual(self.textos(".hj-hora"), ["9h", "vence no dia", "vence no dia"])
        self.assertEqual(self.textos(".hj-tarefa .hj-sub"), ["Comitê", "Docs", "Sem dona"])
        self.assertEqual(self.textos(".hj-tarde"), [])
        self.assertEqual(set(self.textos(".hj-sinal")), {"vai rodar"})
        self.assertEqual(self.web.js("document.querySelectorAll('.hj-dia[aria-pressed=true]').length"), 1)
        self.web.tecla("ArrowRight")
        self.web.tecla("Enter")
        self.assertEqual(self.textos(".hj-livre strong"), ["Sábado, 16, está livre"])
        self.assertEqual(self.textos(".hj-depois h3 b"), ["na segunda, 18"])
        self.web.clicar(".hj-depois .botao", "Ver o dia")
        self.assertEqual(self.textos(".hj-tit h2"), ["Para fazer na segunda, 18"])
        self.assertEqual(self.web.js("document.activeElement.dataset.dia"), "2027-01-18")

    def test_dia_livre_mostra_o_proximo_dia_com_tarefa(self):
        self.mudar = lambda dados: self.vazio(dados, ("2027-01-13", "sem_atraso"))
        self.abrir()
        self.assertEqual(self.faixa()[:2], ["livre", "livre"])
        self.assertEqual(self.textos(".hj-livre strong"), ["Hoje está livre"])
        self.assertEqual(self.textos(".hj-depois h3 b"), ["na sexta, 15"])
        self.assertEqual(len(self.textos(".hj-depois .hj-tarefa")), 3)
        self.assertEqual(self.web.js("document.querySelector('.hj-livre .botao').classList.contains('primario')"), True)

    def test_so_atrasadas_ganham_o_corpo_e_a_faixa_nao_diz_livre(self):
        self.extras, self.mudar = MAIS_ATRASADAS, self.vazio
        self.abrir()
        self.assertEqual(self.faixa()[0], "6 atrasadas")
        self.assertEqual(self.textos(".hj-livre strong"), ["Fora as atrasadas, hoje está livre"])
        self.assertEqual(len(self.textos(".hj-tarde li")), 4)
        self.web.clicar(".hj-mais", "Ver as outras 2")
        self.assertEqual(len(self.textos(".hj-tarde li")), 6)
        self.assertEqual(self.textos(".hj-mais"), [])

    def test_atrasado_mostra_dois_e_o_resto_no_botao(self):
        self.extras = MAIS_ATRASADAS[:1]
        self.abrir()
        self.assertEqual(len(self.textos(".hj-tarde li")), 2)
        self.web.clicar(".hj-mais", "Ver a outra")
        self.assertEqual(len(self.textos(".hj-tarde li")), 3)

    # Roda sozinho
    def test_rotina_que_falhou_sobe_com_o_motivo_da_leitura(self):
        def mudar(dados):
            vez = next(vez for vez in dados["vezes"] if vez["rotina"] == "links" and vez["data"] == HOJE)
            vez.update(estado="falhou", resultado="Ficou sem internet no meio")
            next(vez for vez in dados["vezes"] if vez["rotina"] == "fechar" and vez["data"] == HOJE)["estado"] = "desligada"
            dados["rotinas"][0]["ultima_falha"] = dict(vez=None, data="2027-01-11 06:02", estado="falhou", resultado="")  # falhou ontem e ainda não tem registro bom
        self.mudar = mudar
        self.abrir()
        linhas = self.web.js("[...document.querySelectorAll('.hj-sozinho li')].map((li) => [li.querySelector('time').textContent, li.querySelector('.n').textContent, li.querySelector('.hj-sinal').textContent, li.querySelector('p')?.textContent || null])")
        self.assertEqual(linhas[0], ["8h", "Conferir os links", "falhou", "Ficou sem internet no meio"])
        self.assertEqual(linhas[1], ["11/01", "Cópia de segurança", "falhou", None])
        self.assertEqual(linhas[-1][2], "desligada")

    # Falha e leitura
    def test_falha_de_leitura_diz_e_tenta_de_novo(self):
        self.falhar = True
        self.abrir()
        self.assertEqual(self.faixa(), ["–"] * 7)
        self.assertEqual(self.web.js("document.querySelectorAll('.hj-dia small [aria-label=\"sem leitura\"]').length"), 7)
        self.assertEqual(self.textos(".hj-falha[role=alert] strong"), ["Não deu para ler as tarefas"])
        self.assertNotIn("livre", self.web.js("document.querySelector('.hj').textContent"))
        self.falhar = False
        self.web.clicar(".hj-falha .botao", "Tentar de novo")
        self.web.esperar("document.querySelectorAll('.hj-tarefa').length === 5", "a leitura voltar")
        self.web.erros.clear()  # o navegador registra a resposta com erro

    def test_sem_uma_das_leituras_o_dia_sem_nada_nao_e_livre(self):
        def mudar(dados):
            dados["fontes"]["lembretes"]["lido"], dados["lembretes"] = False, []
        self.mudar = mudar
        self.abrir()
        self.assertEqual(self.faixa()[:3], ["1 tarefa", "1 tarefa", "–"])
        self.assertIn("Não deu para ler os lembretes.", self.web.js("document.querySelector('.hj-recado').textContent"))
        self.web.clicar(".hj-dia", "Qui")
        self.assertEqual(self.textos(".hj-livre strong"), ["Não deu para ler os lembretes"])

    def test_carregando_nao_diz_livre(self):
        self.demora = 1
        self.web.tamanho(1440, 900)
        self.web.abrir(self.base.url)
        self.web.js("localStorage.clear()")
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url + "#semana")
        self.web.esperar("document.querySelector('.hj .cl-osso')", "o lugar das tarefas")
        self.assertNotIn("livre", self.web.js("document.querySelector('.hj').textContent"))
        self.pronta()

    def test_o_que_o_servidor_esconde_continua_escondido(self):
        def mudar(dados):
            dados["fontes"]["prazos"]["ocultos"] = 1
            dados["prazos"][0].update(id=None, numero=None, titulo=None, frente=None, sem_dona=False)
        self.mudar = mudar
        self.abrir()
        self.assertIn("Sem título", self.textos(".hj-nome"))
        self.assertEqual(self.textos(".hj-pe"), ["1 item não aparece neste PC."])

    # Abas e preferência
    def test_hoje_e_a_primeira_aba_e_a_padrao(self):
        self.abrir()
        self.assertEqual(self.textos(".semana-abas button")[0], "Hoje")
        self.web.clicar(".semana-abas button", "Rotinas")
        self.web.ver("Rotinas")
        self.assertEqual(self.web.js("document.querySelector('.filtro').hidden"), True)
        self.web.clicar(".semana-abas button", "Hoje")
        self.pronta()
        self.assertEqual(len(self.textos(".hj-tarefa")), 5)

    def test_quem_guardou_a_aba_limites_cai_em_hoje(self):
        self.abrir(semana_aba="limites")
        self.assertEqual(self.textos(".semana-abas button[aria-pressed=true]"), ["Hoje"])
        self.assertEqual(len(self.textos(".hj-tarefa")), 5)
        self.assertNotIn("Limites", self.web.js("document.getElementById('conteudo').textContent"))

    def test_busca_filtra_as_tarefas(self):
        self.abrir()
        self.web.js("searchBoard('atalhos')")
        self.web.esperar("document.querySelectorAll('.hj-tarefa').length === 1", "só a tarefa achada")
        self.assertEqual(self.faixa()[:3], ["nenhuma", "1 tarefa", "nenhuma"])
        self.assertEqual(self.textos(".hj-livre strong"), ["Nenhuma tarefa com essa busca"])

    # Nome inteiro, continuação e o card
    def test_nome_comprido_aparece_inteiro_pelo_teclado_e_esc_fecha(self):
        self.mudar = lambda dados: dados["lembretes"][3].update(titulo=LONGO) if dados["lembretes"][3]["id"] == "lb-votacao" else None
        self.abrir(1366, 630)
        self.web.js("Paineis.mesa.abrir('agentes', {modo: 'dir'}); document.querySelector('.hj-tarefa').focus()")
        self.web.esperar("document.querySelector('.hj-partes').clientWidth < 700", "o painel tomar o lugar dele")
        self.web.tecla("Tab")
        self.web.esperar("!document.querySelector('.hj-balao').hidden", "o nome inteiro")
        self.assertEqual(self.textos(".hj-balao"), [LONGO])
        r = self.web.js("(() => { const r = document.querySelector('.hj-balao').getBoundingClientRect(); return [r.left, r.top, innerWidth - r.right, innerHeight - r.bottom]; })()")
        self.assertTrue(all(valor >= 0 for valor in r), r)
        self.web.tecla("Escape")
        self.assertEqual(self.web.js("document.querySelector('.hj-balao').hidden"), True)

    def test_lista_maior_que_a_tela_diz_quantas_faltam(self):
        self.extras = MAIS_ATRASADAS
        self.abrir(1366, 630)
        aviso = "document.querySelector('.hj-continua')"
        self.assertRegex(self.web.js(aviso + ".textContent"), r"^Mais \d tarefas?$")
        escondidas = self.web.js("(() => { const pe = %s.getBoundingClientRect().top + 12; return [...document.querySelectorAll('.hj-tarefa')].filter((no) => no.getBoundingClientRect().bottom > pe + 8).length; })()" % aviso)
        self.assertEqual(self.web.js(aviso + ".textContent").split()[1], str(escondidas))
        self.web.js("document.getElementById('conteudo').scrollTop = 9999")
        self.web.esperar(aviso + ".hidden", "no fim, o aviso some")
        self.assertEqual(self.web.js("(() => { const r = [...document.querySelectorAll('.hj-tarefa')].at(-1).getBoundingClientRect(); return r.bottom <= innerHeight; })()"), True)

    def test_clicar_abre_o_card_e_o_lembrete(self):
        self.abrir()
        self.web.clicar(".hj-tarefa", "Revisar o texto")
        self.web.esperar("document.querySelector('#painel.aberto')?.textContent.includes('Revisar o texto da página de ajuda')", "o card")
        self.web.js("closePanel()")
        self.web.clicar(".hj-tarefa", "Escolher a foto")
        self.web.esperar("document.querySelector('#painel.aberto .cl-folha')?.textContent.includes('Hoje, às 9h30')", "o lembrete")

    def test_cabe_em_toda_largura_e_nos_dois_temas(self):
        for largura, altura in ((1920, 1080), (1440, 900), (1366, 630), (800, 700), (400, 800)):
            for tema in ("dark", "light"):
                with self.subTest(largura=largura, tema=tema):
                    self.abrir(largura, altura, tema)
                    for modo in ("", "dir", "esq"):
                        if modo and largura > 1000:
                            self.web.js("Paineis.mesa.abrir('agentes', {modo: '%s'}); new Promise((f) => setTimeout(f, 300))" % modo)
                        fora = self.web.js("(() => { const lado = document.getElementById('conteudo').getBoundingClientRect(); return [...document.querySelectorAll('.hj *')].filter((no) => no.checkVisibility() && !no.closest('.sr-only, .hj-continua, .hj-dias') && (no.getBoundingClientRect().right > lado.right + 1 || no.scrollWidth > no.clientWidth + 1 && getComputedStyle(no).overflow === 'visible' && getComputedStyle(no).display !== 'inline')).map((no) => no.className + ' ' + no.textContent.slice(0, 30)); })()")
                        self.assertEqual(fora, [], modo)


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class PorTest(Tela):
    """Com a leitura de verdade: o que a tela grava é o que o servidor devolve."""

    def setUp(self):
        super().setUp()
        self.tarefas = Tasks(self.base.base, self.base.cfg, origem="agente")
        self.id = self.tarefas.add("tarefa", "Trocar o texto do botão", coluna="andamento")["id"]
        self.abrir(1440, 900)
        self.hoje = self.web.js("document.querySelector('.hj-dia.hoje').dataset.dia")

    def card(self, id):
        return self.base.base.get(id)["data"]

    def por(self, texto):
        self.web.js("document.querySelector('[data-acao=por]').click()")
        self.web.esperar("document.querySelector('.hj-por')", "a janela de pôr")
        self.web.js("(() => { const no = document.querySelector('.hj-por input'); no.value = '%s'; no.dispatchEvent(new Event('input')); })()" % texto)

    def desfazer(self, aviso="Desfeito."):
        self.web.clicar("#feedback button", "Desfazer")
        self.web.esperar("document.getElementById('feedback').textContent === '%s'" % aviso, aviso)

    def test_por_um_card_sem_data_e_desfazer(self):
        antes = self.card(self.id)
        self.por("botão")
        self.web.clicar(".hj-por .hj-ops .op", "Trocar o texto do botão")
        self.web.esperar("document.querySelector('.hj-tarefa.nova')?.textContent.includes('Trocar o texto do botão')", "a tarefa no dia")
        self.assertEqual(str(self.card(self.id)["prazo"]), self.hoje)
        self.desfazer()
        depois = self.card(self.id)
        self.assertEqual({k: v for k, v in depois.items() if k != "atualizada"}, {k: v for k, v in antes.items() if k != "atualizada"})
        self.assertEqual(self.web.js("[...document.querySelectorAll('.hj-tarefa')].some((no) => no.textContent.includes('Trocar o texto do botão'))"), False)

    def test_criar_sem_dona_e_desfazer_arquiva_sem_apagar(self):
        self.por("Regar os vasos")
        self.assertEqual(self.web.js("document.querySelector('.hj-novo select').value"), "")
        self.web.tecla("Enter")
        self.web.esperar("document.querySelector('.hj-tarefa.nova')?.textContent.includes('Regar os vasos')", "a tarefa criada")
        novo = next(item["data"] for item in self.base.base.list() if item["data"]["titulo"] == "Regar os vasos")
        self.assertEqual((str(novo["prazo"]), novo.get("frente_dona")), (self.hoje, None))
        self.assertIn("Sem dona", self.web.js("document.querySelector('.hj-tarefa.nova').textContent"))
        self.desfazer()
        self.assertEqual(self.card(novo["id"])["coluna"], "arquivado")

    def test_criar_com_frente_escolhida(self):
        self.por("Podar a roseira")
        self.web.js("(() => { const no = document.querySelector('.hj-novo select'); no.value = [...no.options].find((item) => item.textContent === 'Loja').value; document.querySelector('.hj-novo .op').click(); })()")
        self.web.esperar("document.querySelector('.hj-tarefa.nova')?.textContent.includes('Loja')", "a tarefa na frente")

    def test_desfazer_nao_passa_por_cima_de_quem_mexeu_depois(self):
        self.por("Regar os vasos")
        self.web.tecla("Enter")
        self.web.esperar("document.querySelector('#feedback button')", "o desfazer")
        novo = next(item["data"]["id"] for item in self.base.base.list() if item["data"]["titulo"] == "Regar os vasos")
        self.tarefas.edit(novo, dict(descricao="Só os da varanda."))
        self.desfazer("O card mudou depois. Nada foi desfeito.")
        self.assertEqual(self.card(novo)["descricao"], "Só os da varanda.")

    def test_esc_e_clicar_fora_fecham_sem_gravar(self):
        self.por("Regar")
        self.web.tecla("Escape")
        self.assertEqual(self.web.js("[!document.querySelector('.hj-por'), document.activeElement.dataset.acao]"), [True, "por"])
        self.por("Regar")
        self.web._mouse("mousePressed", 400, 800, button="left", clickCount=1)
        self.web._mouse("mouseReleased", 400, 800, button="left", clickCount=1)
        self.web.esperar("!document.querySelector('.hj-por')", "fechar")


if __name__ == "__main__":
    unittest.main()
