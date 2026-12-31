"""Tela Calendário no navegador de verdade, com o servidor de verdade e uma leitura inventada; o relógio da página fica em 30/12/2026, 22h20.

    python skills/yabook/tests/telas/test_calendario.py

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
from tasks_runtime import calendar_data, team_screen

HOJE, AGORA = "2026-12-30", "2026-12-30 22:20"
RELOGIO = """(() => { const Real = Date, passo = Real.parse("2026-12-30T22:20:00-03:00") - Real.now();
  window.Date = class extends Real { constructor(...a) { if (a.length) super(...a); else super(Real.now() + passo); } static now() { return Real.now() + passo; } }; })()"""
LONGO = "Conferir se a entrega do adubo novo chegou inteira e guardar a nota junto com as outras do ano para a troca"


def soma(dia, n):
    return (datetime.date.fromisoformat(dia) + datetime.timedelta(days=n)).isoformat()


def frente(nome, cor, numero):
    return dict(id=nome.lower(), nome="+" + nome, cor=cor, numero=numero, papel="coordenador", pausada=False)


def rotina(id, nome, quando, estado="vai", quem="agente", onde="casa", dona="jardim", **extra):
    base = dict(id=id, nome=nome, quando=quando, quem=quem, quem_nome=dict(agente="Agente sozinho", pessoa="Pessoa")[quem], onde=onde, situacao="ativa", nota="", estado=estado,
                proxima=None, atrasada=None, agendador=None, ultima=None, ultima_falha=None, frente=dona, sem_dona=dona is None)
    return dict(base, **extra)


FALHA = dict(vez="vez-2", data="2026-12-30 08:03", estado="falhou", resultado="O saco estava vazio")
ROTINAS = [
    rotina("regar", "Regar", "todo-dia 07:00", ultima=dict(vez="vez-1", data="2026-12-30 09:40", estado="rodou_atrasada", resultado="Canteiro regado"),
           agendador=dict(onde="windows", ligada=True, proxima="2026-12-31 07:00", conferida_em="2026-12-30 20:00", em_dia=True)),
    rotina("adubo", "Conferir o adubo", "todo-dia 08:00", "marcada", ultima=FALHA, ultima_falha=FALHA),
    rotina("provar", "Provar as receitas", "todo-dia 06:00-23:30", "agora", onde="", dona="cozinha", atrasada="2026-12-29 06:00"),
    rotina("luzes", "Apagar as luzes", "todo-dia 23:00", "vai"),
    rotina("vigiar", "Vigiar a estufa", "a-cada 5min", None, dona=None),
    rotina("resumo", "Resumo da horta", "sex 09:00", "desligada", agendador=dict(onde="windows", ligada=False, proxima=None, conferida_em="2026-12-30 20:00", em_dia=True)),
    rotina("semente", "Contar as sementes", "seg 10:00", dona="cozinha"),
    rotina("compostagem", "Virar a compostagem", "qui 14:00"),
    rotina("forno", "Limpar o forno", "qua 22:00", "aguardando", quem="pessoa", dona=None),
]


def vezes(inicio, fim):
    """Os horários de cada rotina no período, com a situação que cabe a 30/12/2026, 22h20."""
    fixos = {("regar", HOJE): "rodou_atrasada", ("adubo", HOJE): "falhou", ("provar", HOJE): "agora", ("forno", HOJE): "aguardando", ("provar", "2026-12-29"): "sem_registro"}
    achadas, dia = [], inicio
    while dia <= fim:
        semana = datetime.date.fromisoformat(dia).weekday()
        for item in ROTINAS:
            quando, _, horas = item["quando"].partition(" ")
            if quando == "a-cada" or quando != "todo-dia" and ("seg", "ter", "qua", "qui", "sex", "sab", "dom")[semana] != quando:
                continue
            hora, _, ate = horas.partition("-")
            passou = dia < HOJE or dia == HOJE and hora < "22:20"
            estado = fixos.get((item["id"], dia)) or ("rodou" if passou else "desligada" if item["id"] == "resumo" else "marcada" if item["id"] in ("adubo", "provar") or dia > "2026-12-31" else "vai")
            feita = estado in ("rodou", "rodou_atrasada", "falhou")
            em = {"rodou_atrasada": "09:40", "falhou": "08:03"}.get(estado, hora)
            achadas.append(dict(rotina=item["id"], data=dia, hora=hora, ate=ate, estado=estado, vez="vez-%s-%s" % (item["id"], dia) if feita else None,
                                rodou_em="%s %s" % (dia, em) if feita else None, resultado="Canteiro regado" if feita else ""))
        dia = soma(dia, 1)
    return achadas


def prazo(id, numero, titulo, data, dona="jardim", papel="ativo"):
    return dict(id=id, numero=numero, titulo=titulo, nivel="tarefa", papel=papel, data=data, atrasado=data < HOJE, frente=dona, sem_dona=dona is None)


def lembrete(id, titulo, data, hora="", dona=None, lugar="casa"):
    return dict(id=id, titulo=titulo, texto=titulo + ". Levar a lista.", data=data, hora=hora, atrasado=data < HOJE, destino=dict(tipo="maquina", valor=lugar), card=None, frente=dona, sem_dona=dona is None)


def decisao(chave, titulo, prazo=None, equipe=True):
    return dict(chave=chave, titulo=titulo, origem="chat", desde="2026-12-30T18:00:00-03:00", prazo=prazo, card=None, equipe=equipe, frente="jardim", sem_dona=False)


PRAZOS = [prazo("terra", 9, "Comprar terra", "2026-12-22"), prazo("torneira", 14, "Trocar a torneira", HOJE, None), prazo("muda1", 21, "Pesquisa das mudas novas: escolher o lugar", "2027-01-02"),
          prazo("muda2", 22, "Pesquisa das mudas novas: medir o canteiro", "2027-01-02", "cozinha", "validacao"), prazo("cerca", 23, "Pintar a cerca", "2027-01-02"),
          prazo("vaso", 24, "Etiquetar os vasos", "2027-01-02"), prazo("sopa", 25, "Testar a sopa de abóbora", "2027-01-12", "cozinha")]
LEMBRETES = [lembrete("lb-1", "Ligar para o viveiro", "2026-12-26"), lembrete("lb-2", "Podar a roseira", "2026-12-31", "09:00", "jardim"), lembrete("lb-3", "Buscar a encomenda", "2027-01-07", "15:30", lugar="trabalho")]
LIMITES = [dict(conta="claude", nome="Claude pessoal", janela="semana", data="2027-01-02", hora="16:00", antiga=False), dict(conta="claude", nome="Claude pessoal", janela="5h", data="2026-12-31", hora="01:00", antiga=False)]
DECISOES = [decisao("a1", "Plantar limão ou laranja?", "2027-01-02"), decisao("a2", "Pode trocar o portão do jardim?"), decisao("a3", "Qual receita vai para o almoço?"), decisao("a4", "Guardar as fotos antigas?", equipe=False)]


def leitura(inicio, fim):
    """No formato de `calendar_data.reading`."""
    fontes = {nome: dict(lido=True, ocultos=0) for nome in ("frentes", "prazos", "rotinas", "lembretes", "limites", "decisoes")}
    fontes["prazos"]["ocultos"] = 1
    fontes["lembretes"]["ilegiveis"] = 0
    fontes["decisoes"].update(lendo=False, com_coordenadores=1, lido_em="2026-12-30T22:19:40-03:00", atualizando=False, falhou=False)
    visto = lambda item: inicio <= item["data"] <= fim or item["data"] < HOJE and item["data"] < inicio
    return copy.deepcopy(dict(inicio=inicio, fim=fim, hoje=HOJE, agora=AGORA, fontes=fontes, frentes=[frente("Jardim", "verde", 3), frente("Cozinha", "azul", 5)], rotinas=ROTINAS, vezes=vezes(inicio, fim),
                              lembretes=[item for item in LEMBRETES if visto(item)], prazos=[item for item in PRAZOS if visto(item)],
                              limites=[item for item in LIMITES if inicio <= item["data"] <= fim], decisoes=DECISOES))


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class CalendarioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = Navegador()
        cls.addClassCleanup(cls.web.fechar)
        cls.web.chamar("Page.addScriptToEvaluateOnNewDocument", source=RELOGIO)

    def setUp(self):
        base = Exemplo()
        self.base = base.__enter__()
        self.addCleanup(base.__exit__, None, None, None)
        self.addCleanup(self.web.abrir, "about:blank")
        self.pedidos, self.mudar, self.falhar, self.demora = [], lambda dados: None, False, 0
        troca = patch.object(calendar_data, "reading", self.ler)
        troca.start()
        self.addCleanup(troca.stop)
        self.web.erros.clear()
        self.tamanho_e_tema(1440, 900, "dark")

    def ler(self, _store, _cfg, inicio=None, fim=None, *_, **__):
        self.pedidos.append((inicio, fim))
        time.sleep(self.demora)
        if self.falhar is True or self.falhar and inicio in self.falhar:
            raise ValueError("falha inventada")
        dados = leitura(inicio, fim)
        self.mudar(dados)
        return dados

    def tearDown(self):
        falhou = not self._outcome.success
        pasta = os.environ.get("YABOOK_TELAS_IMAGENS") or (tempfile.mkdtemp(prefix="yabook-telas-falha-") if falhou else None)
        if pasta:
            self.web.imagem(Path(pasta) / (self._testMethodName + ".png"))
            if falhou:
                print("\nImagem da falha: %s" % pasta)
        if not falhou:
            self.assertEqual(self.web.erros, [], "o navegador registrou erros")

    # Apoio
    def tamanho_e_tema(self, largura, altura, tema):
        self.web.tamanho(largura, altura)
        self.web.chamar("Emulation.setEmulatedMedia", features=[dict(name="prefers-color-scheme", value=tema), dict(name="prefers-reduced-motion", value="reduce")])

    def abrir(self, espera=".cl-card"):
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url + "#prazos")
        self.web.esperar("document.querySelector(%r)" % espera, "o calendário")
        self.web.esperar("app.estado && document.getElementById('conteudo').getAttribute('aria-busy') === 'false'", "o estado do quadro")

    def texto(self, seletor):
        return self.web.js("(document.querySelector(%r)?.innerText || '').replace(/\\s+/g, ' ').trim()" % seletor)

    def dia(self, linha, n):
        """O texto da célula do dia `n` da semana (0 é segunda) em `.cl-auto` ou `.cl-fazer`."""
        return self.web.js("document.querySelectorAll('%s')[%d].innerText.replace(/\\s+/g, ' ').trim()" % (linha, n))

    # Semana
    def test_a_semana_separa_o_que_roda_sozinho_do_que_ha_para_fazer(self):
        self.abrir()
        self.assertEqual(self.texto(".cl-periodo"), "28 dez a 3 jan")
        self.assertEqual(self.texto(".cl-todo"), "Todo dia 6h às 23h30 Provar as receitas 7h Regar 8h Conferir o adubo 23h Apagar as luzes a cada 5 min Vigiar a estufa")
        self.assertEqual([self.dia(".cl-auto", n) for n in range(7)], ["Contar as sementes Rodou, 10h 4 registradas", "Provar as receitas Sem registro, 6h às 23h30 3 registradas", "Conferir o adubo Falhou, 8h03",
                         "Claude pessoal, 5 horas Renovação prevista para 1h Virar a compostagem Vai rodar, 14h", "Resumo da horta Desligada no computador, 9h", "Claude pessoal Renovação prevista para 16h", ""])
        self.assertEqual(self.dia(".cl-fazer", 0), "Nenhum card ou lembrete")
        self.assertEqual(self.dia(".cl-fazer", 2), "Sem dona 22h Limpar o forno Aguardando registro, 22h Sem dona Trocar a torneira Vence hoje")
        self.assertIn("ver mais 3", self.dia(".cl-fazer", 5))
        self.web.ver("cards e lembretes; as etapas dos planos ainda não aparecem aqui")

    def test_o_alto_diz_o_que_falta_hoje_o_atrasado_e_so_as_decisoes_da_equipe(self):
        self.abrir()
        hoje = self.texto(".cl-hoje")
        self.assertIn("quarta, 30 de dezembro · 1 falhou, 2 marcadas, 1 registrada", hoje)
        for texto in ("Provar as receitas Marcada até 23h30", "Limpar o forno Aguardando registro, 22h", "Apagar as luzes Vai rodar, 23h", "ver mais 1"):
            self.assertIn(texto, hoje)
        self.assertNotIn("Regar", hoje)
        self.assertIn("Conferir o adubo Último registro: falhou, 30/12 às 8h03", self.texto(".cl-atraso"))
        self.assertTrue(self.texto(".cl-voce").startswith("Precisam de você 3 Abrir Decisões"))
        self.web.clicar(".cl-atraso .cl-mais")
        self.web.ver("Comprar terra Atrasado 8 dias", "#painel")
        self.web.ver("Ligar para o viveiro Atrasado 4 dias", "#painel")

    def test_a_tela_nunca_diz_que_renovou_ou_que_esta_rodando(self):
        self.abrir()
        for tecla in ("s", "m"):
            self.web.tecla(tecla)
            self.web.esperar("!document.querySelector('.cl-osso')", "a leitura")
            self.assertNotRegex(self.texto(".cl"), r"Renovou|Rodando|Como começa")

    def test_a_decisao_abre_direto(self):
        self.abrir()
        self.web.js("window.pedida = null; window.showDecision = (chave) => { window.pedida = chave; }; 0")
        self.web.clicar(".cl-voce .cl-v", "Pode trocar o portão do jardim?")
        self.assertEqual(self.web.js("window.pedida"), "a2")

    # Mês
    def test_o_mes_abre_no_que_a_semana_termina_e_as_setas_andam_entre_os_dias(self):
        self.abrir()
        self.web.clicar(".contexto-opcao", "Mês")
        self.web.esperar("document.querySelectorAll('.cl-mi').length > 20", "o mês")
        self.assertEqual((self.texto(".cl-periodo"), self.pedidos[-1]), ("Janeiro de 2027", ("2026-12-28", "2027-01-31")))
        celula = lambda dia: self.web.js("document.querySelector('.cl-num[data-dia=\"%s\"]').parentElement.innerText.replace(/\\s+/g, ' ').trim()" % dia)
        self.assertEqual(celula("2026-12-29"), "29 1 sem registro, 3 registradas")
        self.assertEqual(celula("2027-01-04"), "4 5 marcadas")
        self.assertIn("1 falhou, 2 marcadas, 1 registrada", celula(HOJE))
        self.assertEqual(celula("2027-01-01"), "1 jan 4 marcadas, 1 desligada")
        self.assertIn("…escolher o lugar", celula("2027-01-02"))
        self.assertIn("ver mais", celula("2027-01-02"))
        self.web.js("document.querySelector('.cl-num[data-dia=\"2027-01-30\"]').focus()")
        foco = lambda: self.web.js("document.activeElement.dataset.dia")
        self.web.tecla("ArrowUp")
        self.assertEqual(foco(), "2027-01-23")
        self.web.tecla("ArrowDown")
        self.web.tecla("ArrowDown")
        self.assertEqual((foco(), self.texto(".cl-periodo")), ("2027-02-06", "Fevereiro de 2027"))
        self.web.esperar("!document.querySelector('.cl-osso')", "a leitura")
        self.web.tecla("Enter")
        self.web.ver("Sábado, 6 de fevereiro", "#painel")
        self.web.tecla("Escape")
        self.web.esperar("document.getElementById('painel').hidden", "a folha fechar")
        self.assertEqual(foco(), "2027-02-06")

    def test_o_teclado_troca_periodo_e_visao(self):
        self.abrir()
        for tecla, titulo in (("ArrowRight", "4 a 10 jan de 2027"), ("ArrowLeft", "28 dez a 3 jan"), ("ArrowLeft", "21 a 27 dez"), ("t", "28 dez a 3 jan"), ("m", "Janeiro de 2027"), ("ArrowRight", "Fevereiro de 2027"),
                              ("ArrowLeft", "Janeiro de 2027"), ("ArrowLeft", "Dezembro de 2026"), ("s", "30 nov a 6 dez")):
            self.web.tecla(tecla)
            self.assertEqual(self.texto(".cl-periodo"), titulo, tecla)

    # Detalhe e filtros
    def test_o_detalhe_diz_o_registro_e_a_conferencia_e_devolve_o_foco(self):
        self.abrir()
        self.web.js("document.querySelector('.cl-chip[data-item=\"r:regar\"]').focus()")
        self.web.tecla("Enter")
        self.web.ver("Regar", "#painel")
        folha = self.texto("#painel")
        for texto in ("Todo dia, às 7h", "Rodou atrasada, 30/12 às 9h40", "Ligada, conferida em 30/12 às 20h"):
            self.assertIn(texto, folha)
        self.assertNotIn("Como começa", folha)
        self.web.tecla("Escape")
        self.web.esperar("document.activeElement.dataset.item === 'r:regar'", "o foco voltar")

    def test_os_filtros_contam_o_que_nao_diz_a_frente_ou_o_lugar(self):
        self.abrir()
        self.web.escolher(".cl-barra select", "+Cozinha")
        self.assertEqual(self.texto(".cl-todo"), "Todo dia 6h às 23h30 Provar as receitas")
        self.assertRegex(self.texto(".cl-pe"), r"\d+ itens fora do filtro; 2 deles não dizem a frente ou o lugar\.")
        self.web.escolher(".cl-barra select", "Sem dona")
        self.assertIn("Limpar o forno", self.dia(".cl-fazer", 2))
        self.web.escolher(".cl-barra select", "Todas as frentes")
        self.web.clicar(".contexto-opcao", "Casa")
        self.assertIn("Podar a roseira", self.dia(".cl-fazer", 3))
        self.web.clicar(".contexto-opcao", "Trabalho")
        self.assertNotIn("Podar a roseira", self.dia(".cl-fazer", 3))

    # Estados
    def test_carregando_mostra_a_estrutura_e_a_falha_deixa_tentar(self):
        self.demora, self.falhar = 1, True
        self.abrir(".cl-osso")
        self.assertEqual(self.web.js("document.querySelectorAll('.cl-dia').length"), 7)
        self.web.ver("O Tasks não respondeu. Tente de novo.")
        self.web.js("window.retryLater = () => {}; clearTimeout(retries.calendario?.timer); 0")  # o clique é da pessoa: a tela não pode voltar antes
        self.demora, self.falhar = 0, False
        self.web.clicar(".cl-falha button", "Tentar de novo")
        self.web.esperar("document.querySelector('.cl-card')", "a leitura nova")
        self.assertTrue(all("/api/calendario" in erro for erro in self.web.erros), self.web.erros)
        self.web.erros.clear()

    def test_a_falha_de_uma_fonte_nao_vira_lista_vazia(self):
        def mudar(dados):
            for nome in ("prazos", "rotinas", "frentes"):
                dados["fontes"][nome]["lido"] = False
            dados.update(prazos=[], rotinas=[], vezes=[], lembretes=[], frentes=[])
        self.mudar = mudar
        self.abrir(".cl-aviso")
        self.assertIn("Sem leitura: rotinas, cards e frentes. O Tasks não respondeu. Tente de novo.", self.texto(".cl-aviso"))
        self.assertNotRegex(self.texto(".cl"), "Nenhum card ou lembrete|Nada mais|Nada atrasado")
        self.assertIn("Renovação prevista para 16h", self.texto(".cl"))

    def test_decisoes_ainda_sendo_lidas_nao_seguram_o_resto_nem_parecem_vazias(self):
        def mudar(dados):
            if len(self.pedidos) < 2:
                dados["fontes"]["decisoes"].update(lido=False, lendo=True)
                dados["decisoes"] = []
        self.mudar = mudar
        self.abrir()
        self.assertEqual(self.web.js("document.querySelectorAll('.cl-voce .cl-osso').length"), 2)
        self.assertNotRegex(self.texto(".cl"), "Nenhuma decisão|não foram lidas|Sem leitura")
        self.web.ver("Pode trocar o portão do jardim?", ".cl-voce")

    def test_card_sem_id_aparece_sem_link(self):
        def mudar(dados):
            dados["prazos"] = [dict(prazo(None, None, titulo, HOJE), frente=None) for titulo in ("Lavar o tanque", "Varrer a varanda")]
            dados["lembretes"] = [dict(lembrete("lb-9", "Avisar o vizinho", HOJE), destino=dict(tipo="tarefa", valor=None), card=dict(id=None, numero=None, titulo="Muro"))]
        self.mudar = mudar
        self.abrir()
        for titulo in ("Lavar o tanque", "Varrer a varanda", "Avisar o vizinho"):
            self.web.clicar(".cl-hoje .cl-mais, .cl-fazer .cl-mais")
            self.web.clicar("#painel .cl-card", titulo)
            self.web.ver("Quando Hoje", "#painel")
            self.assertEqual(self.web.js("[document.getElementById('painel-titulo').innerText, !!document.querySelector('#painel [data-card]')]"), [titulo, False])
            self.web.tecla("Escape")
            self.web.esperar("document.getElementById('painel').hidden", "a folha fechar")

    def test_todas_as_fontes_sem_leitura_e_falha_total_e_a_leitura_anterior_fica(self):
        def nenhuma(dados):
            for fonte in dados["fontes"].values():
                fonte["lido"] = False
            dados.update({nome: [] for nome in ("frentes", "rotinas", "vezes", "lembretes", "prazos", "limites", "decisoes")})
        self.mudar = nenhuma
        self.abrir(".cl-falha")
        self.web.ver("O Tasks não respondeu. Tente de novo.")
        self.web.js("window.retryLater = () => {}; clearTimeout(retries.calendario?.timer); 0")  # o clique é da pessoa: a tela não pode voltar antes
        self.mudar = lambda dados: None
        self.web.clicar(".cl-falha button", "Tentar de novo")
        self.web.esperar("document.querySelector('.cl-card')", "a leitura")
        self.mudar = nenhuma
        self.web.js("location.hash = 'quadro'; 0")
        self.web.esperar("document.querySelector('.quadro')", "o quadro")
        self.web.js("location.hash = 'prazos'; 0")
        self.web.ver("O Tasks não respondeu. Tente de novo. O que está na tela foi lido às 22h20.", ".cl-aviso")
        self.assertIn("Podar a roseira", self.texto(".cl"))

    def test_id_que_so_vale_na_resposta_liga_as_listas_e_nao_vai_para_a_preferencia(self):
        def mudar(dados):
            # Cada resposta numera do seu jeito: o mesmo #1 é outra frente na leitura seguinte.
            n = {"jardim": "#1", "cozinha": "#2"} if len(self.pedidos) % 2 else {"jardim": "#2", "cozinha": "#1"}
            for item in dados["frentes"]:
                item["id"] = n[item["id"]]
            for item in dados["rotinas"] + dados["prazos"] + dados["lembretes"] + dados["decisoes"]:
                item["frente"] = n.get(item["frente"])
            dados["rotinas"][0].update(id="#7", quem=None, quem_nome=None)
            for vez in dados["vezes"]:
                if vez["rotina"] == "regar":
                    vez.update(rotina="#7", vez=None)
            dados["decisoes"][0]["chave"] = None
            for limite in dados["limites"]:
                limite["conta"] = None
        self.mudar = mudar
        self.abrir()
        self.web.escolher(".cl-barra select", "+Cozinha")
        self.assertEqual(self.texto(".cl-todo"), "Todo dia 6h às 23h30 Provar as receitas")
        self.assertIsNone(self.web.js("localStorage.getItem('yabook.calendario.frente')"))
        self.web.js("document.activeElement.blur(); 0")  # dentro da lista, a seta troca a opção
        self.web.tecla("ArrowRight")
        self.web.esperar("!document.querySelector('.cl-osso')", "a outra leitura")
        self.assertEqual(self.texto(".cl-todo"), "Todo dia 6h às 23h30 Provar as receitas")
        self.assertIn("Provar as receitas", self.texto(".cl-hoje"))
        self.web.tecla("t")
        self.web.escolher(".cl-barra select", "Todas as frentes")
        self.assertEqual(self.web.js("document.querySelector('.cl-voce .cl-v').tagName"), "DIV")
        self.assertIn("Regar", self.dia(".cl-fazer", 0))
        self.assertEqual(self.web.js("[...document.querySelectorAll('.cl-card.dele')].filter((no) => no.innerText.includes('Regar')).length"), 0)

    def test_a_vez_atrasada_ou_em_outro_dia_mostra_a_hora_real_e_a_prevista(self):
        def mudar(dados):
            dados["rotinas"].append(rotina("virada", "Fechar a estufa", "qua 00:10"))
            dados["vezes"].append(dict(rotina="virada", data=HOJE, hora="00:10", ate="", estado="rodou", vez="vez-v", rodou_em="2026-12-29 23:50", resultado="Feito"))
            dados["rotinas"].append(rotina("podar", "Podar a cerca viva", "seg 09:00"))
            dados["vezes"].append(dict(rotina="podar", data="2026-12-28", hora="09:00", ate="", estado="rodou_atrasada", vez="vez-p", rodou_em="2026-12-29 11:00", resultado="Feito"))
            dados["fontes"]["lembretes"]["ilegiveis"] = 1
        self.mudar = mudar
        self.abrir()
        self.assertIn("Fechar a estufa Rodou: ter 23h50, prevista para 0h10", self.dia(".cl-auto", 2))
        self.assertIn("Podar a cerca viva Rodou atrasada: ter 11h, prevista para 9h", self.dia(".cl-auto", 0))
        self.web.ver("1 lembrete tem data que não se lê.")

    # Revisão do PR 1321
    def ir(self, *teclas):
        for tecla in teclas:
            self.web.tecla(tecla)
        self.web.esperar("!document.querySelector('.cl-sem .cl-osso, .cl-mes .cl-osso')", "a leitura")

    def visivel(self, sim):
        self.web.js("Object.defineProperty(document, 'hidden', { get: () => %s, configurable: true }); document.dispatchEvent(new Event('visibilitychange')); 0" % ("false" if sim else "true"))

    def apressar(self):
        self.web.js("window.setTimeout = ((real) => (faz, espera, ...a) => real(faz, (espera || 0) / 20, ...a))(window.setTimeout); 0")

    def test_item_sem_id_abre_ele_mesmo_com_dois_periodos_na_tela(self):
        def mudar(dados):
            for item in dados["prazos"] + dados["lembretes"]:
                item["id"] = None
            dados["decisoes"][2].update(prazo="2027-01-13")
            for item in dados["decisoes"]:
                item["chave"] = None
        self.mudar = mudar
        self.abrir()
        self.ir("ArrowRight", "ArrowRight")
        for onde, titulo in ((".cl-fazer .cl-card", "Testar a sopa de abóbora"), (".cl-fazer .cl-card", "Qual receita vai para o almoço?")):
            self.web.clicar(onde, titulo)
            self.web.esperar("!document.getElementById('painel').hidden", "a folha")
            self.assertEqual(self.texto("#painel-titulo"), titulo)
            self.web.tecla("Escape")
            self.web.esperar("document.getElementById('painel').hidden", "a folha fechar")
        self.web.clicar(".cl-atraso .cl-mais")
        for titulo in ("Comprar terra", "Ligar para o viveiro"):
            self.web.clicar("#painel .cl-lin", titulo)
            self.web.esperar("document.getElementById('painel-titulo').innerText === %r" % titulo, titulo)
            self.web.tecla("Escape")
            self.web.clicar(".cl-atraso .cl-mais")

    def test_voltar_para_a_aba_rele_hoje_e_o_pe_diz_a_leitura_mais_antiga(self):
        self.abrir()
        def mudar(dados):
            dados["agora"] = "2026-12-30 23:40"
            for vez in dados["vezes"]:
                if (vez["rotina"], vez["data"]) == ("luzes", HOJE):
                    vez.update(estado="rodou", rodou_em="2026-12-30 23:01")
        self.mudar = mudar
        self.ir("ArrowRight")
        self.assertIn("Lido às 22h20.", self.texto(".cl-pe"))
        self.pedidos.clear()
        self.visivel(True)
        self.web.ver("Lido às 23h40.", ".cl-pe")
        self.assertEqual(sorted(self.pedidos), [("2026-12-28", "2027-01-03"), ("2027-01-04", "2027-01-10")])
        self.assertNotIn("Apagar as luzes", self.texto(".cl-hoje"))

    def test_o_alto_que_falhou_avisa_em_outro_periodo_e_volta_sozinho(self):
        self.falhar = {"2026-12-28"}
        self.abrir(".cl-falha")
        self.ir("ArrowRight")
        self.web.ver("Hoje, Atrasado e Precisam de você não foram lidos. O Tasks não respondeu. Tente de novo.", ".cl-aviso")
        self.falhar = False
        self.web.ver("quarta, 30 de dezembro", ".cl-hoje")
        self.assertEqual(self.web.js("document.querySelectorAll('.cl-aviso').length"), 0)
        self.web.erros.clear()

    def test_filtro_que_esconde_diz_quantos_e_nunca_diz_que_nao_ha(self):
        self.mudar = lambda dados: dados.update(rotinas=[], vezes=[], lembretes=[], limites=[], decisoes=[])
        self.abrir()
        self.web.clicar(".contexto-opcao", "Casa")
        self.assertEqual(self.texto(".cl-atraso"), "Atrasado 1 fora do filtro")
        self.assertEqual(self.dia(".cl-fazer", 2), "1 fora do filtro")
        self.assertEqual(self.dia(".cl-fazer", 0), "Nenhum card ou lembrete")
        self.assertIn("6 itens fora do filtro; nenhum diz a frente ou o lugar.", self.texto(".cl-pe"))
        self.web.clicar(".cl-dia[data-dia='%s']" % HOJE)
        self.web.ver("1 fora do filtro", "#painel")
        self.web.tecla("Escape")
        self.ir("ArrowRight")
        self.assertIn("2 itens fora do filtro", self.texto(".cl-pe"))  # fora do período aberto: o atrasado e o de hoje

    def test_o_filtro_continua_a_vista_e_se_limpa_sem_a_leitura_das_frentes(self):
        self.abrir()
        for escolha in ("Sem dona", "+Cozinha"):
            self.mudar = lambda dados: None
            self.abrir()
            self.web.escolher(".cl-barra select", escolha)
            def mudar(dados):
                dados["fontes"]["frentes"]["lido"] = False
                dados["frentes"] = []
                for item in dados["rotinas"] + dados["prazos"] + dados["lembretes"] + dados["decisoes"]:
                    item.update(frente=None, sem_dona=False)
            self.mudar = mudar
            self.abrir(".cl-cel")
            self.assertTrue(self.web.js("document.querySelector('.cl-barra select')?.value"), escolha)
            self.assertNotRegex(self.texto(".cl"), "Nada atrasado|Nada mais marcado")
            self.assertIn("fora do filtro", self.dia(".cl-fazer", 2))
            self.web.clicar(".cl-barra .botao", "Limpar filtro")
            self.assertIn("Limpar o forno", self.dia(".cl-fazer", 2))
            self.assertNotIn("Limpar filtro", self.texto(".cl-barra"))

    def test_o_pe_conta_a_rotina_uma_vez(self):
        self.mudar = lambda dados: dados.update(rotinas=[item for item in dados["rotinas"] if item["id"] in ("provar", "vigiar")], vezes=[vez for vez in dados["vezes"] if vez["rotina"] == "provar"],
                                                prazos=[], lembretes=[], limites=[], decisoes=[])
        self.abrir(".cl-cel")
        self.web.clicar(".contexto-opcao", "Casa")
        self.assertIn("1 item fora do filtro, que não diz a frente ou o lugar.", self.texto(".cl-pe"))
        self.ir("m")
        self.assertIn("1 item fora do filtro, que não diz a frente ou o lugar.", self.texto(".cl-pe"))

    def test_aba_escondida_nao_pede(self):
        def mudar(dados):
            dados["fontes"]["decisoes"].update(lido=False, lendo=True)
            dados["decisoes"] = []
        self.mudar = mudar
        self.abrir()
        self.apressar()
        self.visivel(False)
        antes = len(self.pedidos)
        time.sleep(4)
        self.assertEqual(len(self.pedidos), antes)
        self.visivel(True)
        time.sleep(1)
        self.assertGreater(len(self.pedidos), antes)

    def test_decisoes_que_falham_param_depois_de_tres_tentativas(self):
        self.mudar = lambda dados: dados["fontes"]["decisoes"].update(atualizando=True, falhou=True)
        self.abrir()
        self.apressar()
        self.visivel(True)
        time.sleep(.3)
        antes = len(self.pedidos)
        time.sleep(6)
        self.assertLessEqual(len(self.pedidos) - antes, 3)
        self.web.ver("As decisões não foram atualizadas; são da leitura anterior.", ".cl-aviso")
        parou = len(self.pedidos)
        self.web.clicar(".cl-aviso .botao", "Tentar de novo")
        time.sleep(.3)
        self.assertGreater(len(self.pedidos), parou)

    def test_a_meia_noite_vira_o_dia_com_a_tela_parada(self):
        for outro in (False, True):
            with self.subTest(outro=outro):
                self.mudar = lambda dados: None
                self.abrir()
                if outro:
                    self.ir("ArrowRight")
                self.mudar = lambda dados: dados.update(hoje="2026-12-31", agora="2026-12-31 00:05")
                self.web.js("(() => { const Real = Date; window.Date = class extends Real { constructor(...a) { if (a.length) super(...a); else super(Real.now() + 6300000); } static now() { return Real.now() + 6300000; } }; })()")
                self.web.ver("quinta, 31 de dezembro", ".cl-hoje")
                self.web.ver("Lido às 0h05.", ".cl-pe")

    def test_prazo_novo_no_quadro_aparece_com_a_tela_aberta(self):
        self.abrir()
        self.mudar = lambda dados: dados["prazos"].append(prazo("novo", 77, "Regular o portão", "2026-12-29"))
        self.base.tarefas().edit(self.base.id["pessoal"], dict(prazo="2026-12-29"))
        self.web.ver("Regular o portão", ".cl-sem")

    def test_sem_a_parte_agentes_nao_ha_aviso_de_falha(self):
        def mudar(dados):
            dados["fontes"]["frentes"]["lido"] = False
            dados["frentes"] = []
            for item in dados["rotinas"] + dados["prazos"] + dados["lembretes"] + dados["decisoes"]:
                item.update(frente=None, sem_dona=False)
        self.mudar = mudar
        self.abrir()
        self.assertIn("Sem leitura: frentes.", self.texto(".cl-aviso"))
        with patch.object(team_screen, "available", lambda: False):
            self.abrir()
            self.assertEqual(self.texto(".cl-aviso"), "")

    def test_calendario_vem_logo_abaixo_do_quadro_e_a_escolha_da_pessoa_vale(self):
        menu = "[...document.querySelectorAll('#abas button[data-view]')].filter((no) => no.checkVisibility()).map((no) => no.dataset.view)"
        self.web.abrir(self.base.url + "#quadro")
        self.web.ver("Trocar a vitrine")
        self.assertEqual(self.web.js(menu)[:3], ["quadro", "prazos", "semana"])
        self.web.js("localStorage.setItem('yabook.menu.fixas', JSON.stringify(['quadro', 'documentos'])); 0")
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url + "#quadro")
        self.web.ver("Trocar a vitrine")
        self.assertEqual([nome for nome in self.web.js(menu) if nome != "perguntas"], ["quadro", "documentos"])

    def test_em_tela_baixa_nenhum_cartao_fica_cortado(self):
        self.tamanho_e_tema(1366, 630, "dark")
        self.abrir()
        medidas = self.web.js("[...document.querySelectorAll('.cl-fazer .cl-card, .cl-auto .cl-lin, .cl-t, .cl-v')].map((no) => [no.innerText.slice(0, 20), no.getBoundingClientRect().bottom, no.scrollWidth - no.clientWidth])")
        self.assertEqual([item for item in medidas if item[1] > 630 or item[2] > 0], [])
        self.assertLessEqual(self.web.js("document.querySelector('.cl-fazer').getBoundingClientRect().bottom"), 630)

    def test_a_busca_vale_para_cards_lembretes_rotinas_e_decisoes(self):
        self.abrir()
        def buscar(texto):
            self.web.js("(() => { const campo = document.getElementById('filtro'); campo.value = %r; campo.dispatchEvent(new Event('input', { bubbles: true })); })()" % texto)
            self.web.esperar("document.querySelector('.cl-barra').innerText.includes('Limpar filtro')", "a busca")
        self.assertTrue(self.web.js("document.getElementById('filtro').checkVisibility()"))
        for texto, onde, achado in (("torneira", ".cl-fazer", "Trocar a torneira"), ("@21", ".cl-fazer", "escolher o lugar"), ("roseira", ".cl-fazer", "Podar a roseira"), ("compostagem", ".cl-auto", "Virar a compostagem"), ("limão", ".cl-fazer", "Plantar limão")):
            buscar(texto)
            self.web.esperar("(() => { const nos = [...document.querySelectorAll('.cl-cel .cl-card, .cl-cel .cl-lin')]; return nos.length === 1 && nos[0].closest('%s') && nos[0].innerText.includes('%s'); })()" % (onde, achado), texto)
            self.assertIn("fora do filtro", self.texto(".cl-atraso"))
        self.web.clicar(".cl-barra .botao", "Limpar filtro")
        self.assertEqual(self.web.js("document.getElementById('filtro').value"), "")
        self.assertNotIn("fora do filtro", self.texto(".cl"))

    # Segunda revisão do PR 1321
    PARTIDAS = """(() => { const ruins = [], passeio = document.createTreeWalker(document.querySelector('.cl'), NodeFilter.SHOW_TEXT), faixa = document.createRange();
      while (passeio.nextNode()) { const no = passeio.currentNode; if (!no.parentElement.checkVisibility({ visibilityProperty: true }) || no.parentElement.closest('.sr-only, option')) continue;
        for (const achada of no.data.matchAll(/[\\p{L}\\d]+/gu)) { faixa.setStart(no, achada.index); faixa.setEnd(no, achada.index + achada[0].length); if (new Set([...faixa.getClientRects()].map((r) => Math.round(r.top))).size > 1) ruins.push(achada[0]); } }
      return ruins; })()"""
    SAEM = """(() => { const tela = document.getElementById('conteudo'), fim = tela.getBoundingClientRect().left + tela.clientWidth, ruins = tela.scrollWidth > tela.clientWidth ? ['a tela'] : [];
      for (const no of document.querySelectorAll('.cl-barra *, .cl-topo *, .cl-faixa *, .cl-todo, .cl-sem, .cl-mes')) if (no.checkVisibility() && no.getBoundingClientRect().right > fim + 1) ruins.push(no.className || no.tagName);
      for (const no of document.querySelectorAll('.cl-dia, .cl-t, .cl-bloco > header, .cl-cel, .cl-card, .cl-md')) if (no.scrollWidth > no.clientWidth + 1) ruins.push('passa de ' + no.className);
      return ruins; })()"""

    def test_com_painel_fixo_ao_lado_nenhuma_palavra_parte_e_nada_sai_da_borda(self):
        self.addCleanup(self.web.js, "localStorage.removeItem('yabook.mesa'); 0")
        for largura, modos in ((1366, dict(agentes="dir")), (1920, dict(agentes="esq", decisoes="dir")), (1366, dict(agentes="esq", decisoes="dir")), (1200, {}), (1920, {})):
            self.tamanho_e_tema(largura, 700, "dark")
            self.abrir()
            self.web.js("Paineis.mesa.padrao(); 0")
            for painel, modo in modos.items():
                self.web.js("Paineis.mesa.abrir('%s', { modo: '%s' }); 0" % (painel, modo))
            for tecla in ("s", "m"):
                with self.subTest(largura=largura, modos=modos, visao=tecla):
                    self.web.js("document.getElementById('conteudo').focus(); 0")
                    self.ir(tecla)
                    self.web.js("new Promise((fim) => setTimeout(fim, 400))")
                    self.assertEqual((self.web.js(self.PARTIDAS), self.web.js(self.SAEM)), ([], []))
                    hoje = self.web.js("(() => { const r = document.querySelector('.cl [aria-current=date]').getBoundingClientRect(), t = document.querySelector('.cl-sem, .cl-mes').getBoundingClientRect(); return r.left >= t.left - 1 && r.right <= t.right + 1; })()")
                    self.assertTrue(hoje, "o dia de hoje está à vista")
            self.web.js("Paineis.mesa.padrao(); document.getElementById('conteudo').focus(); 0")
            self.web.tecla("s")

    def test_a_falha_do_periodo_aberto_volta_sozinha(self):
        with self.subTest("já lida"):
            self.abrir()
            self.falhar = True
            self.visivel(True)
            self.web.ver("O Tasks não respondeu. Tente de novo.", ".cl-aviso")
            self.falhar = False
            self.web.esperar("!document.querySelector('.cl-aviso')", "o aviso sair sozinho")
        with self.subTest("ao abrir"):
            self.falhar = True
            self.abrir(".cl-falha")
            self.falhar = False
            self.web.esperar("document.querySelector('.cl-card')", "a leitura voltar sozinha")
        self.web.erros.clear()

    def test_falha_do_periodo_aberto_para_em_tres_e_a_mudanca_no_quadro_tenta_de_novo(self):
        self.abrir()
        self.apressar()
        self.falhar = True
        self.pedidos.clear()
        self.visivel(True)
        time.sleep(5)
        self.assertEqual(len(self.pedidos), 4)  # a da volta e três sozinhas
        self.falhar = False
        time.sleep(1)
        self.assertEqual(len(self.pedidos), 4)
        self.base.tarefas().edit(self.base.id["pessoal"], dict(proximo_passo="Medir a parede"))
        self.web.esperar("!document.querySelector('.cl-aviso')", "o aviso sair com a mudança no quadro")
        self.web.erros.clear()

    def test_muitas_rotinas_de_todo_dia_ficam_numa_linha_e_os_cartoes_inteiros(self):
        def mudar(dados):
            dados["rotinas"] += [rotina("td%d" % n, "Rotina diária número %d" % n, "todo-dia 1%d:00" % n) for n in range(7)] + [rotina("r%d" % n, "Rotina de exemplo número %d" % n, "qui 10:00") for n in range(5)]
            dados["vezes"] += [dict(rotina="r%d" % n, data="2026-12-31", hora="10:00", ate="", estado="marcada", vez=None, rodou_em=None, resultado="") for n in range(5)]
            dados["prazos"] += [prazo("z%d" % n, 40 + n, LONGO, "2026-12-31") for n in range(5)]
            dados["lembretes"] = []
        self.mudar = mudar
        self.tamanho_e_tema(1366, 630, "dark")
        self.abrir()
        self.web.js("new Promise((fim) => setTimeout(fim, 200))")
        self.assertLessEqual(self.web.js("document.querySelector('.cl-todo').offsetHeight"), 34)
        self.assertEqual(self.web.js("[...document.querySelectorAll('.cl-fazer .cl-card, .cl-fazer .cl-mais')].map((no) => [no.innerText.slice(0, 20), no.getBoundingClientRect().bottom]).filter(([, fim]) => fim > 630)"), [])
        vistas = self.web.js("[...document.querySelectorAll('.cl-chip')].filter((no) => no.checkVisibility({ visibilityProperty: true })).length")
        self.assertEqual(self.texto(".cl-todo .cl-mais"), "ver mais %d" % (12 - vistas))
        self.web.clicar(".cl-todo .cl-mais")
        self.web.esperar("document.querySelectorAll('#painel .cl-lin').length === 12", "as doze na folha")
        self.web.clicar("#painel .cl-lin", "Rotina diária número 6")
        self.web.ver("Todo dia, às 16h", "#painel")

    def test_a_contagem_de_hoje_aparece_inteira(self):
        for largura, altura in ((1366, 630), (1366, 900), (1920, 1080)):
            self.tamanho_e_tema(largura, altura, "dark")
            self.abrir()
            self.assertIn("1 falhou, 2 marcadas, 1 registrada", self.texto(".cl-hoje header"))
            self.assertEqual(self.web.js("(() => { const no = document.querySelector('.cl-hoje header > span'); return [no.scrollWidth > no.clientWidth, no.scrollHeight > no.clientHeight + 1]; })()"), [False, False], (largura, altura))

    def test_dia_cheio_titulo_longo_e_nada_de_rolagem_lateral(self):
        def mudar(dados):
            dados["prazos"] += [prazo("cheio%d" % n, 40 + n, LONGO, "2026-12-31") for n in range(9)]
            dados["rotinas"] += [rotina("r%d" % n, "Rotina de exemplo número %d" % n, "qui 10:00") for n in range(9)]
            dados["vezes"] += [dict(rotina="r%d" % n, data="2026-12-31", hora="10:00", ate="", estado="marcada", vez=None, rodou_em=None, resultado="") for n in range(9)]
        self.mudar = mudar
        for largura, altura in ((1366, 630), (1920, 1080)):
            self.tamanho_e_tema(largura, altura, "dark")
            self.abrir(".cl-cel, .cl-md")
            for tecla in ("s", "m"):
                self.web.tecla(tecla)
                self.web.esperar("!document.querySelector('.cl-osso')", "a leitura")
                self.assertLessEqual(self.web.js("(() => { const m = document.getElementById('conteudo'); return m.scrollWidth - m.clientWidth; })()"), 0, (largura, tecla))
        self.web.clicar(".cl-num[data-dia='2026-12-31']")
        self.web.ver("Rotina de exemplo número 8", "#painel")

    def test_dia_vazio(self):
        self.mudar = lambda dados: dados.update(prazos=[], rotinas=[], vezes=[], lembretes=[], limites=[], decisoes=[])
        self.abrir(".cl-cel")
        for texto in ("Nada mais marcado para hoje.", "Nada atrasado.", "Nenhuma decisão espera por você."):
            self.web.ver(texto)
        self.assertEqual(self.web.js("document.querySelectorAll('.cl-fazer .cl-vazio').length"), 7)

    def test_a_atualizacao_do_quadro_nao_rele_nem_tira_o_foco_a_rolagem_e_o_detalhe(self):
        self.tamanho_e_tema(1366, 630, "dark")
        self.abrir()
        self.web.clicar(".cl-card", "escolher o lugar")
        self.web.ver("Abrir card @21", "#painel")
        self.web.js("document.getElementById('conteudo').scrollTop = 120; window.no = document.querySelector('.cl-card'); no.focus({ preventScroll: true }); 0")
        lidas, antes = len(self.pedidos), self.web.js("app.estado.revisao")
        rolagem = self.web.js("document.getElementById('conteudo').scrollTop")
        self.base.tarefas().edit(self.base.id["pessoal"], dict(proximo_passo="Medir a parede"))
        self.web.esperar("app.estado.revisao !== '%s' && document.getElementById('conteudo').getAttribute('aria-busy') === 'false'" % antes, "a mudança")
        self.assertEqual(self.web.js("[document.activeElement === no, document.getElementById('conteudo').scrollTop, document.getElementById('painel').hidden]"), [True, rolagem, False])
        self.assertEqual(len(self.pedidos), lidas)

    def test_abre_na_hora_o_que_ja_foi_lido(self):
        self.abrir()
        self.web.js("location.hash = 'quadro'; 0")
        self.web.esperar("document.querySelector('.quadro')", "o quadro")
        self.demora = 1
        demora = self.web.js("""new Promise((pronto) => { const t = performance.now(); location.hash = 'prazos';
          const olhar = () => document.querySelector('.cl-card') ? pronto(performance.now() - t) : requestAnimationFrame(olhar); olhar(); })""")
        print("já lida: %d ms" % demora)
        self.assertLess(demora, 300)

    def test_uso_e_atividade_guarda_a_aba_rotinas(self):
        self.abrir()
        self.web.clicar(".cl-faixa .cl-mais", "Ver rotinas")
        self.web.ver("Testar a vitrine azul?", ".rotinas")
        self.assertEqual(self.texto("#visao-titulo"), "Uso e atividade")

    def test_o_texto_tem_contraste_no_escuro_e_no_claro(self):
        medir = """(() => { const tela = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
          const cor = (valores) => { tela.clearRect(0, 0, 1, 1); for (const v of valores) { tela.fillStyle = v; tela.fillRect(0, 0, 1, 1); } return [...tela.getImageData(0, 0, 1, 1).data]; };
          const luz = ([r, g, b]) => [r, g, b].map((c) => (c /= 255) <= .03928 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4).reduce((s, c, n) => s + c * [.2126, .7152, .0722][n], 0);
          let pior = [99];
          for (const no of document.querySelectorAll(".cl *, #painel *")) {
            if (![...no.childNodes].some((n) => n.nodeType === 3 && n.data.trim()) || !no.checkVisibility() || no.closest(":disabled, .sr-only")) continue;
            const fundos = []; for (let p = no; p; p = p.parentElement) fundos.unshift(getComputedStyle(p).backgroundColor);
            const a = luz(cor(fundos)), b = luz(cor([...fundos, getComputedStyle(no).color])), c = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
            if (c < pior[0]) pior = [c, no.className + " " + no.textContent.slice(0, 40)];
          }
          return pior; })()"""
        for tema in ("dark", "light"):
            self.tamanho_e_tema(1920, 1080, tema)
            self.abrir()
            self.web.clicar(".cl-fazer .cl-card")
            self.web.ver("Quando", "#painel")
            for tecla in ("s", "m"):
                self.web.js("document.getElementById('conteudo').focus()")
                self.web.tecla(tecla)
                self.web.esperar("!document.querySelector('.cl-osso')", "a leitura")
                pior = self.web.js(medir)
                print("contraste", tema, tecla, pior)
                self.assertGreaterEqual(pior[0], 4.5, pior)
            self.web.tecla("s")


if __name__ == "__main__":
    unittest.main()
