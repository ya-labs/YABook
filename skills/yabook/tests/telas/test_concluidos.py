"""Coluna Concluído do Quadro: há quanto tempo cada card terminou e o período mostrado, com relógio fixo na página."""
import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from exemplo import Exemplo
from navegador import Navegador, encontrar

AGORA = "2026-03-10T15:00:00-03:00"
FEITOS = ("2026-03-10T14:59:40-03:00", "2026-03-10T14:48:00-03:00", "2026-03-10T14:30:00-00:00", "2026-03-09T18:20:00-03:00",
          "2026-03-04T00:10:00-03:00", "2025-11-20T09:00:00-03:00", None)
# O relógio anda só quando o teste manda; os temporizadores da página continuam de verdade.
RELOGIO = """(() => { const Real = Date; window.__agora = Real.parse(%s);
  window.Date = class extends Real { constructor(...campos) { campos.length ? super(...campos) : super(window.__agora); } static now() { return window.__agora; } }; })()"""
COLUNA = "[data-coluna=concluido]"


class ComDatas(Exemplo):
    def cards(self):
        super().cards()
        pasta = self.casa / "dados" / "eventos"
        pasta.mkdir(parents=True, exist_ok=True)
        with (pasta / "2026-03-exemplo.jsonl").open("a", encoding="utf-8") as saida:
            for n, quando in enumerate(FEITOS):
                if quando:
                    saida.write(json.dumps(dict(id="ev-exemplo-%d" % n, ts=quando, origem="agente", acao="mover", analisado=True,
                                                tarefa=self.id["feito%d" % n], de="andamento", para="concluido")) + "\n")


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class ConcluidosTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = Navegador()
        cls.addClassCleanup(cls.web.fechar)
        cls.web.chamar("Page.addScriptToEvaluateOnNewDocument", source=RELOGIO % json.dumps(AGORA))
        cls.web.chamar("Emulation.setTimezoneOverride", timezoneId="Asia/Tokyo")  # o dia é o de São Paulo em qualquer computador

    def setUp(self):
        base = ComDatas()
        self.base = base.__enter__()
        self.addCleanup(base.__exit__, None, None, None)
        self.addCleanup(self.web.abrir, "about:blank")
        self.web.erros.clear()
        self.abrir()

    def tearDown(self):
        if self._outcome.success:
            self.assertEqual(self.web.erros, [], "o navegador registrou erros")

    def abrir(self):
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.web.esperar("document.getElementById('conexao').classList.contains('vivo')", "a conexão ao vivo")

    def feitos(self):
        """[número do card de exemplo, texto do tempo] na ordem da tela."""
        return self.web.js("""[...document.querySelectorAll('%s .card')].map((card) => [
            card.querySelector('.card-titulo').textContent.match(/Entrega antiga (\\d+)/)?.[1] ?? card.querySelector('.card-titulo').lastChild.textContent,
            card.querySelector('.card-concluida')?.textContent.trim() ?? null])""" % COLUNA)

    def esperar_feitos(self, esperados):
        fim = time.monotonic() + 8
        while [nome for nome, _ in self.feitos()] != list(esperados) and time.monotonic() < fim:
            time.sleep(0.05)
        self.assertEqual([nome for nome, _ in self.feitos()], list(esperados))

    def periodo(self, nome):
        self.web.clicar(COLUNA + " .coluna-periodo button", nome)

    def relogio(self, quando):
        self.web.js("window.__agora = new Date(%s).getTime(); refreshChangeTimes()" % json.dumps(quando))

    def test_abre_em_hoje_e_troca_de_periodo_com_a_escolha_lembrada(self):
        self.assertEqual(self.feitos(), [["0", "agora"], ["1", "há 12 min"], ["2", "há 3 h"]])
        self.assertEqual(self.web.texto(COLUNA + " header .contador"), "7")
        self.assertEqual(self.web.texto(COLUNA + " .coluna-periodo"), "Hoje 3 7 dias 5 Todas")
        self.assertEqual(self.web.js("document.querySelector('%s .card-concluida').title" % COLUNA), "Concluída em 10/03/2026, 14:59")
        self.periodo("7 dias")
        self.esperar_feitos("01234")
        self.assertEqual(self.feitos()[3:], [["3", "ontem às 18:20"], ["4", "04 mar"]])
        self.periodo("Todas")
        self.esperar_feitos("0123456")
        self.assertEqual(self.feitos()[5:], [["5", "20 nov 2025"], ["6", None]])  # sem registro: no fim e sem data
        self.abrir()
        self.esperar_feitos("0123456")
        self.assertIsNone(self.web.js("document.querySelector('.coluna:not(%s) .card-concluida')" % COLUNA))

    def test_periodo_troca_pelo_teclado_e_mantem_o_foco(self):
        self.web.js("document.querySelector('%s .coluna-periodo button').focus()" % COLUNA)
        self.web.tecla("Tab")
        self.web.tecla("Enter")
        self.esperar_feitos("01234")
        self.assertEqual(self.web.js("[document.activeElement.dataset.focus, document.activeElement.getAttribute('aria-pressed')]"),
                         ["concluidos:semana", "true"])

    def test_tempo_anda_sem_redesenhar_e_o_dia_vira_a_meia_noite_de_sao_paulo(self):
        self.web.js("window.__quadro = document.querySelector('.quadro'); 0")
        self.relogio("2026-03-10T23:59:00-03:00")
        self.assertEqual([texto for _, texto in self.feitos()], ["há 8 h", "há 9 h", "há 12 h"])
        self.assertTrue(self.web.js("window.__quadro.isConnected"), "o relógio não troca o Quadro")
        self.relogio("2026-03-11T00:00:05-03:00")
        self.web.ver("Nada concluído hoje.", COLUNA)
        self.assertEqual(self.web.texto(COLUNA + " .coluna-periodo"), "Hoje 0 7 dias 4 Todas")
        self.web.clicar(COLUNA + " .coluna-nada button", "Ver os últimos 7 dias (4)")
        self.esperar_feitos("0123")
        self.assertEqual(self.feitos()[0], ["0", "ontem às 14:59"])

    def test_virada_do_dia_mantem_a_rolagem(self):
        self.web.tamanho(700, 420)
        self.addCleanup(self.web.tamanho, 1440)
        self.periodo("Todas")
        self.esperar_feitos("0123456")
        lugar = "[document.querySelector('.quadro').scrollLeft, document.querySelector('%s .itens').scrollTop]" % COLUNA
        self.web.js("document.querySelector('%s .itens').scrollTop = 90" % COLUNA)
        antes = self.web.js(lugar)
        self.assertGreater(min(antes), 0)
        self.relogio("2026-03-11T00:00:05-03:00")
        self.web.ver("ontem às 14:59", COLUNA)
        self.assertEqual(self.web.js(lugar), antes)

    def test_busca_e_filtro_acham_concluidos_de_qualquer_dia(self):
        self.web.escrever("#filtro", "Entrega antiga 5")
        self.esperar_feitos("5")
        self.web.ver("De qualquer dia", COLUNA)
        self.web.escrever("#filtro", "")
        self.esperar_feitos("012")
        self.web.js("applyBoardFilter('nivel', '-')")
        self.esperar_feitos("0123456")
        self.web.js("applyBoardFilter('nivel', '')")
        self.esperar_feitos("012")
        self.web.js("applyBoardFilter('chamados', 'ocultar')")  # só oculta: não é procura
        self.esperar_feitos("012")

    def test_card_levado_para_concluido_aparece_em_hoje_antes_e_depois_de_salvar(self):
        self.web.tamanho(2400)  # a coluna de destino à vista, longe da beira que rola o Quadro
        self.addCleanup(self.web.tamanho, 1440)
        self.web.clicar("#edicao button", "Editar")
        self.web.esperar("document.querySelector('.card[draggable]')", "o modo Editar")
        self.web.arrastar(".card .card-titulo", "Ajustar o relatório", COLUNA + " .itens", 0.5)
        self.web.ver("1 alteração no rascunho", "#edicao")
        self.assertEqual(self.feitos()[0], ["Ajustar o relatório", None])
        self.web.js("draftTask('%s', { relatorio_conclusao: 'Conferido.' })" % self.base.id["chamado"])
        self.web.clicar("#salvar")
        self.web.ver("Salvamento do quadro", "#painel")
        self.assertEqual(self.base.card("chamado")["coluna"], "concluido")
        self.web.esperar("document.querySelectorAll('%s .card-concluida').length === 4" % COLUNA, "a hora do card salvo")

    def test_todas_com_centenas_desenha_aos_poucos_e_o_card_fora_da_lista_abre(self):
        self.web.js("""app.estado = { ...app.estado, tarefas: [...app.estado.tarefas, ...Array.from({ length: 300 }, (_, n) => ({
            ...app.estado.tarefas.find((t) => t.titulo === 'Entrega antiga 5'), id: 'copia-' + n, numero: 5000 + n }))] }; render()""")
        self.periodo("Todas")
        self.web.esperar("document.querySelectorAll('%s .card').length === 30" % COLUNA, "os primeiros 30")
        self.assertEqual(self.web.texto(COLUNA + " header .contador"), "307")
        self.assertIn("307", self.web.js("document.querySelector('.borda-seg[title=\"Ir para Concluído\"]').getAttribute('aria-label')"))
        self.web.clicar(COLUNA + " .exibir-todas", "Mostrar mais 30 de 277")
        self.web.esperar("document.querySelectorAll('%s .card').length === 60" % COLUNA, "mais 30")
        self.web.js("openTask('%s')" % self.base.id["feito6"])
        self.web.ver("Entrega antiga 6", "#painel-titulo")


if __name__ == "__main__":
    unittest.main()
