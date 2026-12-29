"""Telas do Tasks usadas como uma pessoa usaria, em navegador de verdade e com dados de exemplo.

Fica fora da suíte comum, que não entra nesta pasta. Precisa do Chrome, do Edge ou do Chromium:

    python -m unittest discover -s skills/yabook/tests/telas

`YABOOK_TELAS_IMAGENS=<pasta>` guarda a imagem do fim de cada teste; sem ela, só a falha deixa imagem.
"""
import contextlib
import datetime
import io
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from exemplo import CHATS, Exemplo, dia
import yabook_tasks as cli
from tasks_runtime import agents, fronts, routines, team, tree
from navegador import Navegador, encontrar
from test_paineis import AGENTES

ABERTO = "!document.getElementById('painel').hidden && !document.querySelector('#painel.fechando')"
FECHADO = "document.getElementById('painel').hidden"


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class TelasTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = Navegador()
        cls.addClassCleanup(cls.web.fechar)

    def setUp(self):
        base = Exemplo()
        self.base = base.__enter__()
        self.addCleanup(base.__exit__, None, None, None)
        self.addCleanup(self.web.abrir, "about:blank")  # antes de o servidor parar, para a página não registrar a queda
        self.web.erros.clear()
        self.web.dialogos.clear()
        self.web.tamanho(1440)
        self.web.abrir(self.base.url)  # porta nova a cada teste: preferências e rascunho começam vazios
        self.web.ver("Trocar a vitrine")
        self.web.esperar("document.getElementById('conexao').classList.contains('vivo')", "a conexão ao vivo")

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
    def titulos(self, coluna=None):
        """Cards à vista, na ordem da tela; os épicos têm coluna própria e ficam de fora."""
        onde = "[data-coluna=%s]" % coluna if coluna else ".coluna:not(.coluna-epicos)"
        return self.web.js("[...document.querySelectorAll('%s .card .card-titulo')].map((node) => [...node.childNodes].filter((n) => n.className !== 'card-chave').map((n) => n.textContent).join('').trim())" % onde)

    def esperar_titulos(self, esperados, coluna=None):
        fim = time.monotonic() + 8
        while sorted(self.titulos(coluna)) != sorted(esperados) and time.monotonic() < fim:
            time.sleep(0.05)
        self.assertEqual(sorted(self.titulos(coluna)), sorted(esperados))

    def ir(self, tela):
        self.web.clicar(".nav-item", tela)
        self.web.esperar("document.querySelector('.nav-item[aria-current]').innerText.includes(%r)" % tela, "a tela " + tela)

    def abrir_card(self, titulo):
        self.web.clicar(".card .card-titulo", titulo)
        self.web.ver("Relacionamentos", "#painel")

    def editar_card(self, titulo):
        self.abrir_card(titulo)
        self.web.clicar("#painel button", "Editar")
        self.web.ver("Editar tarefa", "#painel")

    def salvar(self):
        self.web.clicar("#salvar")
        self.web.ver("Salvamento do quadro", "#painel")

    def agente_grava(self):
        """Outra ponta grava nos dados, e a tela se atualiza sozinha."""
        antes = self.web.js("app.estado.revisao")
        self.base.tarefas().edit(self.base.id["pessoal"], dict(proximo_passo="Medir a parede"))
        self.web.esperar("app.estado.revisao !== '%s' && document.getElementById('conteudo').getAttribute('aria-busy') === 'false'" % antes,
                         "a tela receber a mudança")

    # Quadro e card
    def test_quadro_mostra_os_cards_nas_colunas_e_abre_o_card(self):
        self.assertEqual(self.titulos("pronto"), ["Corrigir o caixa"])
        self.assertEqual(self.titulos("testes"), ["Revisar o cadastro"])
        self.web.ver("8 abertas · 1 épico")
        self.web.clicar(".grupo-espera-titulo", "Em espera")
        self.web.ver("Aguardando: Resposta da transportadora", "[data-coluna=backlog]")
        self.web.clicar(".exibir-todas")
        self.web.esperar("document.querySelectorAll('[data-coluna=concluido] .card').length === 7", "todas as concluídas")
        self.abrir_card("Trocar a vitrine")
        for texto in ("Mostrar os produtos novos", "Escolher as fotos", "exemplo/loja#11", "1h 30min", "Qual cor usar na vitrine?"):
            self.web.ver(texto, "#painel")
        self.web.clicar("#painel button", "Reforma da loja")
        self.web.ver("Histórias (2)", "#painel")
        self.web.tecla("Escape")
        self.web.esperar(FECHADO, "o card fechar")

    def test_frente_com_cor_repetida_fica_igual_a_uma_comum_no_card(self):
        desenho = """(() => { const no = document.querySelector('.card-frente'), itens = [no, ...no.querySelectorAll('*')], props = [...getComputedStyle(no)];
          return itens.map((item) => { const estilo = getComputedStyle(item); return [...item.attributes].map((campo) => campo.name + '=' + campo.value).join() + props.map((nome) => estilo.getPropertyValue(nome)).join('|'); }); })()"""
        self.dar_dono_e_issue()
        vistos = [self.web.js(desenho)]
        self.web.js("app.estado = { ...app.estado, frentes: app.estado.frentes.map((frente) => ({ ...frente, cor: 'azul-quadrado' })) }; document.querySelector('.card-frente').remove(); render()")
        self.web.ver("Tasks", ".card-frente")
        vistos.append(self.web.js(desenho))
        self.assertIn("data-cor=azul", vistos[0][0])
        self.assertEqual(*vistos)

    def test_teclado_abre_o_card_e_devolve_o_foco(self):
        foco = "document.activeElement.dataset.id"
        self.web.js("document.querySelector('.card[data-id=%s]').focus()" % self.base.id["caixa"])
        self.agente_grava()
        self.assertEqual(self.web.js(foco), self.base.id["caixa"])  # a atualização não tira a pessoa do lugar
        self.web.tecla("Enter")
        self.web.ver("Corrigir o caixa", "#painel-titulo")
        self.web.tecla("Escape")
        self.web.esperar(FECHADO, "o card fechar")
        self.assertEqual(self.web.js(foco), self.base.id["caixa"])
        self.web.tecla("2", alt=True)
        self.web.ver("Pegar agora")

    def test_arrastar_o_card_e_salvar_grava_a_coluna(self):
        self.web.clicar("#edicao button", "Editar")
        self.web.esperar("document.querySelector('.card[draggable]')", "o modo Editar")
        self.web.arrastar(".card .card-titulo", "Corrigir o caixa", "[data-coluna=andamento] .itens", 0.9)
        self.web.ver("1 alteração no rascunho", "#edicao")
        self.assertIn("Corrigir o caixa", self.titulos("andamento"))
        self.assertEqual(self.base.card("caixa")["coluna"], "pronto")  # rascunho ainda não grava
        self.salvar()
        self.assertEqual(self.base.card("caixa")["coluna"], "andamento")

    def test_descartar_volta_ao_que_estava_gravado(self):
        self.web.clicar("#edicao button", "Editar")
        self.web.esperar("document.querySelector('.card[draggable]')", "o modo Editar")
        self.web.arrastar(".card .card-titulo", "Corrigir o caixa", "[data-coluna=andamento] .itens", 0.9)
        self.web.ver("1 alteração no rascunho", "#edicao")
        self.web.clicar("#descartar")
        self.esperar_titulos(["Corrigir o caixa"], "pronto")
        self.assertEqual(self.web.dialogos, ["Descartar as alterações não salvas?"])

    def test_texto_digitado_no_card_nao_se_perde_ao_fechar(self):
        self.editar_card("Calcular o frete")
        self.web.escrever("#painel input[name=titulo]", "Calcular o frete por peso")
        self.web.escrever("#painel textarea[name=proximo_passo]", "Pedir a tabela")
        self.web.tecla("Escape")
        self.web.esperar(FECHADO, "o card fechar")
        self.web.ver("1 alteração no rascunho", "#edicao")
        self.web.ver("Calcular o frete por peso", "[data-coluna=backlog]")
        self.salvar()
        self.assertEqual((self.base.card("frete")["titulo"], self.base.card("frete")["proximo_passo"]),
                         ("Calcular o frete por peso", "Pedir a tabela"))

    def test_apagar_o_que_digitou_desfaz_o_rascunho(self):
        self.editar_card("Calcular o frete")
        self.web.escrever("#painel textarea[name=proximo_passo]", "Engano")
        self.web.ver("Descartar", "#painel-descartar")
        self.web.escrever("#painel textarea[name=proximo_passo]", "")
        self.web.ver("Sair", "#painel-descartar")
        self.assertEqual(self.web.js("draftCount()"), 0)

    def test_data_pela_metade_nao_apaga_o_prazo(self):
        self.editar_card("Calcular o frete")
        self.web.js("document.querySelector('#painel input[name=prazo]').focus()")
        self.web.tecla("Backspace")  # apaga só a primeira parte da data
        self.assertTrue(self.web.js("document.querySelector('#painel input[name=prazo]').validity.badInput"))
        self.assertEqual(self.web.js("draftCount()"), 0)
        self.web.js("(() => { const campo = document.querySelector('#painel input[name=prazo]'); campo.value = '';"
                    " campo.dispatchEvent(new Event('input', { bubbles: true })); })()")
        self.assertIsNone(self.web.js("app.rascunho.tarefas['%s'].campos.prazo" % self.base.id["frete"]))  # limpar de propósito ainda vale
        self.assertEqual(self.web.js("draftCount()"), 1)

    def test_card_mudado_por_outra_ponta_nao_e_sobrescrito(self):
        self.editar_card("Calcular o frete")
        self.web.escrever("#painel input[name=titulo]", "Meu título")
        self.base.tarefas().edit(self.base.id["frete"], dict(titulo="Título do agente"))
        self.web.tecla("Escape")
        self.web.ver("repositório mudou", "#edicao")
        self.web.clicar("#salvar")
        self.web.ver("Nada foi gravado", "#painel")
        self.web.ver("Meu título", "#painel")  # o que a pessoa escreveu aparece para refazer
        self.assertEqual(self.base.card("frete")["titulo"], "Título do agente")
        self.assertTrue(all("409" in erro for erro in self.web.erros), self.web.erros)
        self.web.erros.clear()

    def test_voltar_do_navegador_nao_deixa_o_card_sobre_outra_tela(self):
        self.ir("Semana")
        self.web.clicar(".pegar-agora button", "Corrigir o caixa")
        self.web.ver("Relacionamentos", "#painel")
        self.web.js("history.back()")
        self.web.ver("Quadro de tarefas", "#visao-titulo")
        self.web.esperar(FECHADO, "o card fechar")

    # Filtros
    def test_busca_filtros_e_contexto_mostram_so_o_pedido(self):
        todos = self.titulos()
        self.web.tecla("/")
        self.web.chamar("Input.insertText", text="caixa")
        self.esperar_titulos(["Corrigir o caixa"])
        self.web.escrever("#filtro", "#13")
        self.esperar_titulos(["Revisar o cadastro"])
        self.web.escrever("#filtro", "transportadora inexistente")
        self.esperar_titulos([])
        self.web.clicar("#limpar-filtros")
        self.esperar_titulos(todos)
        self.web.clicar(".contexto-opcao", "Trabalho")
        self.esperar_titulos(["Corrigir o caixa", "Trocar a vitrine", "Ajustar o relatório"])
        self.web.clicar(".contexto-opcao", "Tudo")
        self.web.clicar("#alternar-filtros")
        self.web.escolher("select[aria-label=Assunto]", "Loja")
        self.esperar_titulos(["Corrigir o caixa", "Trocar a vitrine"])
        self.web.ver("Assunto: Loja", "#filtros-ativos")
        self.web.clicar(".filtro-ativo-remover")
        self.esperar_titulos(todos)
        self.web.clicar("#abrir-planos")
        self.web.clicar("#painel .frente-nome", "Loja")
        self.esperar_titulos(["Corrigir o caixa", "Trocar a vitrine", "Revisar o cadastro"])

    def test_filtro_salvo_volta_com_um_clique_e_depois_de_recarregar(self):
        todos = self.titulos()
        self.web.clicar("#alternar-filtros")
        self.web.escolher("select[aria-label=Prioridade]", "P2")
        self.esperar_titulos(["Corrigir o caixa"])
        self.web.escrever("input[name=nome]", "Urgentes")
        self.web.tecla("Enter")
        self.web.ver("Urgentes", "#filtros-salvos")
        self.web.clicar("#limpar-filtros")
        self.esperar_titulos(todos)
        self.web.chamar("Page.reload")
        self.web.clicar(".filtro-salvo-aplicar", "Urgentes")
        self.esperar_titulos(["Corrigir o caixa"])
        self.web.clicar(".filtro-salvo-aplicar", "Urgentes")
        self.esperar_titulos(todos)

    def test_nome_do_filtro_continua_quando_um_agente_grava(self):
        self.web.clicar("#alternar-filtros")
        self.web.clicar("input[name=nome]")
        self.web.chamar("Input.insertText", text="Meu fil")
        self.agente_grava()
        self.web.chamar("Input.insertText", text="tro")
        self.assertEqual(self.web.js("document.querySelector('input[name=nome]').value"), "Meu filtro")

    def test_ocultar_um_card_e_mostrar_de_novo(self):
        todos = self.titulos()
        self.web.clicar("#alternar-filtros")
        self.web.clicar(".quadro-ocultas summary")
        self.web.escrever("#quadro-ocultas-busca", "caixa")
        self.web.clicar(".quadro-ocultas-item", "Corrigir o caixa")
        self.web.ver("1 card oculto", "#filtros-ativos")
        self.assertNotIn("Corrigir o caixa", self.titulos())
        self.web.clicar(".filtro-ativo-remover")
        self.esperar_titulos(todos)

    # Card do Quadro
    def dar_dono_e_issue(self):
        """O dono vem do servidor em `task.dono`; aqui ele é posto na página, com a frente e um plano de exemplo."""
        self.web.js("""(() => { const task = app.estado.tarefas.find((t) => t.id === %r);
            task.dono = "f1"; task.issue = ["exemplo/loja#7"];
            app.estado = { ...app.estado, frentes: [{ id: "f1", nome: "Tasks", cor: "azul", papel: "coordenador", rotulo: "Tasks-1",
              titulo: "Um plano com um título bem comprido para cortar com reticências", cards: [{ id: task.id }] }] };
            render(); })()""" % self.base.id["caixa"])
        self.web.ver("Tasks", ".card-frente")

    def test_rolar_o_quadro_nao_refaz_o_trilho_nem_mede_o_conteudo_dos_cards(self):
        self.estreitar()
        self.assertEqual(self.web.js("getComputedStyle(document.querySelector('.quadro')).flexBasis"), "0px")
        mudancas = self.web.js("""(async () => { const q = document.querySelector('.quadro'); let n = 0;
            q.scrollLeft = 2; await new Promise((r) => setTimeout(r, 200));
            const o = new MutationObserver((l) => { n += l.filter((m) => m.type === 'childList').length; });
            o.observe(document.querySelector('.borda-aviso'), { childList: true, subtree: true });
            for (let i = 0; i < 8; i++) { q.scrollLeft += 1; await new Promise((r) => requestAnimationFrame(r)); }
            o.disconnect(); return n; })()""")
        self.assertEqual(mudancas, 0)

    def test_o_foco_do_teclado_fica_fora_do_esmaecido(self):
        ruim = """(() => { const q = document.querySelector('.quadro'), card = document.activeElement.closest('.card');
            if (!card || !q.contains(card)) return null;
            const c = card.getBoundingClientRect(), b = q.getBoundingClientRect();
            const esq = parseFloat(q.style.getPropertyValue('--esm-e')), dir = parseFloat(q.style.getPropertyValue('--esm-d'));
            return c.width + 112 <= b.width && (c.left < b.left + esq - 1 || c.right > b.right - dir + 1) ? card.dataset.id : ''; })()"""
        for largura in (375, 1366, 1440):
            self.web.tamanho(largura, 700)
            self.web.js("document.querySelector('.quadro').scrollLeft = 0; document.querySelector('.quadro .card').focus()")
            vistos, fora = 0, []
            for _ in range(80):
                self.web.tecla("Tab")
                time.sleep(0.05)
                achado = self.web.js(ruim)
                vistos += achado is not None
                if achado:
                    fora.append(achado)
            self.assertGreater(vistos, 8, "o Tab anda pelos cards")
            self.assertEqual(fora, [], "largura %d" % largura)

    def test_o_esmaecido_do_quadro_nao_passa_para_os_cards(self):
        self.estreitar()
        self.assertEqual(self.web.js("""[getComputedStyle(document.querySelector('.quadro')).getPropertyValue('--esm-d'),
            getComputedStyle(document.querySelector('.quadro .card')).getPropertyValue('--esm-d')]"""), ["56px", "0px"])

    def test_o_x_do_filtro_ativo_se_le_em_todas_as_paletas(self):
        self.web.clicar("#alternar-filtros")
        self.web.escolher("select[aria-label=Prioridade]", "P2")
        self.web.escrever("input[name=nome]", "Urgentes")
        self.web.tecla("Enter")
        self.web.esperar("document.querySelector('.filtro-salvo.ativo')", "o filtro salvo e ativo")
        baixos = self.web.js("""(async () => {
            const tela = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
            const pintar = (cores) => { for (const cor of ['#fff', ...cores]) { tela.fillStyle = cor; tela.fillRect(0, 0, 1, 1); } return [...tela.getImageData(0, 0, 1, 1).data].slice(0, 3); };
            const luz = (p) => [.2126, .7152, .0722].reduce((s, peso, i) => { const v = p[i] / 255; return s + peso * (v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); }, 0);
            const ruins = [];
            for (const [paleta] of PALETTES) for (const tema of ['light', 'dark']) {
              document.documentElement.dataset.palette = paleta; document.documentElement.dataset.theme = tema;
              await new Promise((r) => setTimeout(r, 250));
              const x = document.querySelector('.filtro-salvo.ativo .filtro-salvo-excluir'), fundos = [];
              for (let n = x; n; n = n.parentElement) fundos.unshift(getComputedStyle(n).backgroundColor);
              const [a, b] = [luz(pintar([...fundos, getComputedStyle(x).color])), luz(pintar(fundos))].sort((m, n) => n - m);
              if ((a + .05) / (b + .05) < 4.5) ruins.push([paleta, tema, ((a + .05) / (b + .05)).toFixed(2)]);
            }
            return ruins; })()""")
        self.assertEqual(baixos, [])

    def test_o_foco_devolvido_pelo_codigo_nao_rola_o_quadro_nem_a_coluna(self):
        self.web.tamanho(900, 340)
        posicao = """(() => { const q = document.querySelector('.quadro'), c = document.querySelector('.coluna[data-coluna="%s"] .itens');
            return [q.scrollLeft, c.scrollTop]; })()"""
        lista = "[...document.querySelectorAll('.coluna .itens')].find((n) => n.scrollHeight > n.clientHeight + 40 && n.querySelector('.card'))"
        self.web.esperar(lista, "uma coluna rolável")
        self.esperar_quadro_parado()
        coluna = self.web.js(lista + ".closest('.coluna').dataset.coluna")
        ficar_longe = """(() => { const q = document.querySelector('.quadro'), c = document.querySelector('.coluna[data-coluna="%s"] .itens');
            c.scrollTop = 1e6; q.scrollLeft = 600; })()""" % coluna
        self.web.js("document.querySelector('.coluna[data-coluna=\"%s\"] .card').click()" % coluna)
        self.web.esperar("document.querySelector('#painel:not([hidden])')", "o card aberto")
        self.web.tecla("Escape")
        self.web.js(ficar_longe)
        antes = self.web.js(posicao % coluna)
        self.assertGreater(antes[0], 100)
        self.web.js("document.querySelector('.coluna[data-coluna=\"%s\"] .card').focus({ preventScroll: true })" % coluna)
        self.agente_grava()
        self.assertEqual(self.web.js(posicao % coluna), antes, "a atualização")
        self.web.js("document.activeElement.blur(); document.querySelector('.coluna[data-coluna=\"%s\"] .card').focus({ preventScroll: true })" % coluna)
        self.web.tecla("Escape")
        time.sleep(0.2)
        self.assertEqual(self.web.js(posicao % coluna), antes, "o foco devolvido depois do Esc")

    def test_shift_tab_tambem_tira_o_card_do_esmaecido(self):
        self.web.tamanho(375, 700)
        self.web.js("document.querySelector('.quadro').scrollLeft = 1e6; [...document.querySelectorAll('.quadro .card')].at(-1).focus({ preventScroll: true })")
        vistos = 0
        for _ in range(30):
            self.web.tecla("Tab", shift=True)
            time.sleep(0.05)
            fora = self.web.js("""(() => { const q = document.querySelector('.quadro'), card = document.activeElement.closest('.card');
                if (!card || !q.contains(card)) return null;
                const c = card.getBoundingClientRect(), b = q.getBoundingClientRect();
                return c.width + 112 <= b.width && (c.left < b.left + parseFloat(q.style.getPropertyValue('--esm-e')) - 1
                  || c.right > b.right - parseFloat(q.style.getPropertyValue('--esm-d')) + 1); })()""")
            vistos += fora is not None
            self.assertNotEqual(fora, True)
        self.assertGreater(vistos, 3)

    def test_a_coluna_rolada_ate_o_fim_nao_sobe_na_atualizacao(self):
        self.web.tamanho(900, 340)
        lista = "[...document.querySelectorAll('.coluna .itens')].find((n) => n.scrollHeight > n.clientHeight + 20)"
        self.web.esperar(lista, "uma coluna rolável")
        antes = self.web.js("(() => { const n = %s; n.scrollTop = 1e6; return [n.closest('.coluna').dataset.coluna, n.scrollTop]; })()" % lista)
        self.agente_grava()
        self.assertEqual(self.web.js("document.querySelector('.coluna[data-coluna=\"%s\"] .itens').scrollTop" % antes[0]), antes[1])

    def esperar_quadro_parado(self):
        self.web.js("""new Promise((pronto) => { let timer; const alvo = document.getElementById('conteudo');
            const observador = new MutationObserver(() => arma());
            const arma = () => { clearTimeout(timer); timer = setTimeout(() => { observador.disconnect(); pronto(true); }, 1500); };
            observador.observe(alvo, { childList: true, subtree: true }); arma(); })""")

    def mudar_card(self, **campos):
        self.web.js("""(() => { const task = app.estado.tarefas.find((t) => t.id === %r); Object.assign(task, %s); render(); })()"""
                    % (self.base.id["caixa"], json.dumps(campos)))

    def test_a_linha_da_issue_termina_no_texto_e_mantem_o_foco_na_atualizacao(self):
        self.dar_dono_e_issue()
        card = ".card[data-id=%s]" % self.base.id["caixa"]
        self.web.js("app.estado.tarefas.find((t) => t.id === %r).issue = ['https://github.com/exemplo/loja/issues/7']; render()" % self.base.id["caixa"])
        self.assertFalse(self.web.js("""(() => { const s = document.querySelector('%s .card-situacao'); s.scrollIntoView({ block: 'center', inline: 'center' });
            const link = s.querySelector('.card-issue-linha').getBoundingClientRect(), b = s.getBoundingClientRect();
            return !!document.elementFromPoint(b.right - 6, link.top + link.height / 2)?.closest('a'); })()""" % card), "o vazio à direita abre o card")
        self.web.js("document.querySelector('%s a.card-issue-linha').focus()" % card)
        self.web.js("render(true)")
        self.web.esperar("document.activeElement.matches('%s .card-issue-linha')" % card, "o foco na linha da issue")

    def test_o_nome_do_coordenador_so_corta_quando_falta_espaco(self):
        self.dar_dono_e_issue()
        self.assertTrue(self.web.js("""(() => { const c = document.querySelector('.card[data-id=%s]');
            const nome = c.querySelector('.frente-nome'), plano = c.querySelector('.plano-nome');
            return nome.scrollWidth <= nome.clientWidth && plano.scrollWidth > plano.clientWidth; })()""" % self.base.id["caixa"]))

    def test_prioridade_herdada_nao_tem_tracejado_e_alinha_com_a_normal(self):
        """Cada prioridade nos dois cards, normal e herdada, com o desenho de verdade da página."""
        medidas = self.web.js("""(() => { const base = app.estado.tarefas.find((t) => t.id === %r), vistos = {};
            for (const enxuto of [true, false]) for (const n of [1, 2, 3, 4, 5]) vistos[(enxuto ? "enxuto" : "completo") + n] = [false, true].map((herdada) => {
              const no = card({ ...base, prioridade: herdada ? null : n, prioridade_regra: herdada ? { valor: n, motivo: "herdada do épico" } : null }, { enxuto });
              document.querySelector(".coluna .itens").append(no);
              const selo = no.querySelector(".card-prioridade"), e = getComputedStyle(selo);
              const visto = { alto: selo.offsetHeight, largo: selo.getBoundingClientRect().width, borda: e.borderTopWidth === "0px" ? "none" : e.borderTopStyle, contorno: e.outlineStyle, fundo: e.backgroundColor, sombra: e.boxShadow, cor: e.color, espaco: e.paddingLeft, dica: selo.title };
              no.remove(); return visto; });
            return vistos; })()""" % self.base.id["caixa"])
        self.assertEqual(len(medidas), 10)
        for caso, (normal, herdada) in medidas.items():
            with self.subTest(caso):
                self.assertIn("pela regra: herdada do épico", herdada.pop("dica"))
                normal.pop("dica")
                self.assertEqual((normal["alto"], normal["largo"]), (herdada["alto"], herdada["largo"]))
                self.assertNotIn("dashed", (herdada["borda"], herdada["contorno"]))
                if caso[-1] in "12":
                    self.assertTrue(herdada["contorno"] == "solid" or herdada["sombra"].endswith("0px 0px 0px 1px inset"), herdada)
                    self.assertEqual(herdada["fundo"], "rgba(0, 0, 0, 0)")
                    self.assertNotEqual(normal["fundo"], herdada["fundo"])
                else:
                    self.assertEqual(normal, herdada)

    def test_card_confidencial_bloqueado_nao_mostra_o_nome_do_plano(self):
        self.dar_dono_e_issue()
        card = ".card[data-id=%s]" % self.base.id["caixa"]
        self.mudar_card(confidencial="bloqueado")
        chip = "document.querySelector('%s .card-plano-nome')" % card
        self.assertEqual(self.web.js(chip + ".innerText.trim()"), "Tasks-1")
        self.assertIn("um título bem comprido", self.web.js(chip + ".title"))

    def test_card_sobe_o_tamanho_encurta_o_plano_e_nao_mostra_repositorio_como_codigo(self):
        self.dar_dono_e_issue()
        card = ".card[data-id=%s]" % self.base.id["caixa"]
        self.web.js("app.estado = { ...app.estado, frentes: [{ ...app.estado.frentes[0], titulo: '$112: núcleo e skill' }] }")
        self.mudar_card(size=2, prioridade=None, prioridade_regra=None, prazo=None, pai=None)
        partes = ("(() => { const c = document.querySelector('%s'); return [c.querySelector('.plano-nome').innerText,"
                  " !!c.querySelector('.card-situacao > .size-numero'), !!c.querySelector('.card-pe')]; })()" % card)
        self.assertEqual(self.web.js(partes), ["Núcleo e skill", True, False])
        self.assertIn("$112: núcleo e skill", self.web.js("document.querySelector('%s .card-plano-nome').title" % card))
        self.mudar_card(issue=[], codigo="EXEMPLO/loja", size=None)
        self.assertNotIn("EXEMPLO/loja", self.web.js("document.querySelector('%s').innerText" % card))

    def test_card_mostra_dono_plano_e_issue_e_o_teclado_chega_neles(self):
        self.dar_dono_e_issue()
        card = ".card[data-id=%s]" % self.base.id["caixa"]
        linhas = "[...document.querySelector(%r).children].map((n) => n.className.split(' ').pop())" % card
        self.assertEqual(self.web.js(linhas)[:3], ["card-topo", "card-titulo", "card-situacao"])
        self.assertEqual(self.web.js("document.querySelector('%s .card-issue-linha').innerText.trim()" % card), "loja #7")
        self.web.js("document.querySelector('%s .card-plano-nome').focus()" % card)
        self.web.tecla("Enter")
        self.web.ver("Tasks", "#filtros-ativos")
        self.assertTrue(self.web.js(FECHADO), "o plano filtra sem abrir o card")
        self.esperar_quadro_parado()  # uma releitura por trás redesenha o Quadro e fecharia o menu
        self.web.js("document.querySelector('%s .card-issue-linha').focus()" % card)
        self.web.tecla("F10", shift=True)
        self.web.ver("Filtrar este repositório", "#menu-codigo-tarefa")
        self.web.clicar("#menu-codigo-tarefa button", "Ocultar")
        self.esperar_titulos([t for t in ["Trocar a vitrine", "Ajustar o relatório", "Revisar o estoque"] if t in self.titulos()])
        self.assertNotIn("Corrigir o caixa", self.titulos())

    def test_a_atualizacao_espera_o_trilho_ser_solto(self):
        self.estreitar()
        self.esperar_quadro_parado()  # uma releitura por trás ainda troca o Quadro logo após abrir
        x, y = self.web.js("(() => { const b = document.querySelector('.borda-faixa').getBoundingClientRect(); return [b.left + 20, b.top + b.height / 2]; })()")
        self.web.js("window.__ev = []; for (const t of ['pointerdown', 'pointermove', 'pointerup', 'pointercancel', 'lostpointercapture'])"
                    " document.querySelector('.borda-faixa').addEventListener(t, (e) => window.__ev.push(t + ' ' + e.buttons), true);"
                    " window.__q = document.querySelector('.quadro')")
        self.web._mouse("mouseMoved", x, y)
        self.web._mouse("mousePressed", x, y, button="left", clickCount=1)
        self.web._mouse("mouseMoved", x + 120, y, button="left", buttons=1)
        self.web.js("render(true)")
        time.sleep(0.3)
        meio = self.web.js(self.ROLAGEM)
        self.web._mouse("mouseMoved", x + 400, y, button="left", buttons=1)
        time.sleep(0.2)
        self.assertTrue(self.web.js("window.__q === document.querySelector('.quadro')"), "o Quadro não é trocado no meio do arrasto: %s"
                        % self.web.js("[app.draggingTrack, app.renderHeld, window.__ev]"))
        self.assertGreater(self.web.js(self.ROLAGEM), meio, "o arrasto segue rolando")
        self.web._mouse("mouseReleased", x + 400, y, button="left", clickCount=1)
        self.web.esperar("window.__q !== document.querySelector('.quadro')", "a atualização entrar ao soltar")

    def test_card_sobre_coluna_longa_perto_da_beira_rola_o_quadro(self):
        self.web.tamanho(900, 480)
        self.esperar_quadro_parado()  # uma releitura por trás troca o Quadro e o botão
        self.web.clicar("#edicao button", "Editar")
        self.web.esperar("document.querySelector('.card[draggable]')", "o modo Editar")
        x, y = self.web._ponto(".card .card-titulo", "Corrigir o caixa")
        self.web._mouse("mouseMoved", x, y)
        self.web._mouse("mousePressed", x, y, button="left", clickCount=1)
        # Uma coluna longa fica atravessada na beira direita, com o card arrastado sobre os cards dela.
        ex, ey, antes = self.web.js("""(() => { const q = document.querySelector('.quadro');
            const lista = [...q.querySelectorAll('.coluna .itens')].find((n) => n.scrollHeight > n.clientHeight
              && n.offsetParent && n.getBoundingClientRect().left > q.getBoundingClientRect().left + 300);
            const borda = q.getBoundingClientRect(), b = lista.getBoundingClientRect();
            q.scrollLeft += b.left + b.width / 2 - borda.right;
            const agora = lista.getBoundingClientRect(); return [borda.right - 30, agora.top + agora.height / 2, q.scrollLeft]; })()""")
        for passo in range(12):
            self.web._mouse("mouseMoved", ex, ey + passo % 2, button="left", buttons=1)
            time.sleep(0.03)
        self.assertGreaterEqual(self.web.js(self.ROLAGEM), antes + 100)
        self.web._mouse("mouseReleased", ex, ey, button="left", clickCount=1)

    # Borda do Quadro
    ROLAGEM = "document.querySelector('.quadro').scrollLeft"

    def estreitar(self):
        self.web.tamanho(900)
        self.web.esperar("!document.querySelector('.borda-aviso').hidden", "o trilho das colunas")

    def segurar_na_beira(self, lado):
        """Segura o card arrastado junto da beira até o Quadro parar de rolar."""
        x, y = self.web.js("(() => { const b = document.querySelector('.quadro').getBoundingClientRect();"
                           " return [b.%s, b.top + b.height / 2]; })()" % ("right - 8" if lado > 0 else "left + 8"))
        fim, anterior, igual = time.monotonic() + 10, None, 0
        while time.monotonic() < fim and igual < 8:
            self.web._mouse("mouseMoved", x, y + igual % 2, button="left", buttons=1)
            time.sleep(0.05)
            atual = self.web.js(self.ROLAGEM)
            igual, anterior = (igual + 1, atual) if atual == anterior else (0, atual)
        return x, y

    def test_card_arrastado_ate_a_beira_rola_o_quadro_nos_dois_lados(self):
        self.estreitar()
        self.web.clicar("#edicao button", "Editar")
        self.web.esperar("document.querySelector('.card[draggable]')", "o modo Editar")
        maximo = self.web.js("(() => { const q = document.querySelector('.quadro'); return q.scrollWidth - q.clientWidth; })()")
        self.assertGreater(maximo, 100)
        x, y = self.web._ponto(".card .card-titulo", "Corrigir o caixa")
        self.web._mouse("mouseMoved", x, y)
        self.web._mouse("mousePressed", x, y, button="left", clickCount=1)
        self.segurar_na_beira(1)
        self.assertTrue(self.web.js("!!document.querySelector('.card.arrastando')"), "o card está sendo arrastado")
        self.assertGreater(self.web.js(self.ROLAGEM), maximo - 2)
        x, y = self.segurar_na_beira(-1)
        self.assertLess(self.web.js(self.ROLAGEM), 2)
        self.web._mouse("mouseReleased", x, y, button="left", clickCount=1)

    MAXIMO = "(() => { const q = document.querySelector('.quadro'); return q.scrollWidth - q.clientWidth; })()"
    # A atividade chega no meio da rolagem, com algo novo; o Quadro só pode ser trocado depois.
    LEITURA = """new Promise((fim, erro) => { const q = window.__q = document.querySelector('.quadro'), inicio = q.scrollLeft, ate = performance.now() + 5000;
        q.addEventListener('scroll', () => { window.__ultima = q.scrollLeft; });
        const pedir = window.__pedir = window.__pedir || api; api = (rota, ...resto) => rota === '/api/conversas' ? Promise.resolve({ conversas: { ['n' + performance.now()]: { ultimo: '2026-01-01' } } }) : pedir(rota, ...resto);
        activityKey = (dados) => JSON.stringify(dados);
        const passo = () => { if (Math.abs(q.scrollLeft - inicio) > 20) loadActivity().then(() => fim([q.isConnected, app.renderHeld])); else if (performance.now() > ate) erro(new Error('não rolou')); else requestAnimationFrame(passo); };
        %s; passo(); })"""

    def test_leitura_no_meio_da_rolagem_nao_a_interrompe(self):
        self.estreitar()
        self.esperar_quadro_parado()
        maximo = self.web.js(self.MAXIMO)
        self.assertGreater(maximo, 200)
        for nome, iniciar, fim in (("clique", "document.querySelector('.borda-seg:last-child').click()", maximo),
                                   ("teclado", "document.querySelector('.borda-seg').focus()", 0)):
            with self.subTest(nome):
                if nome == "teclado":
                    self.web.js("window.__meio = null; (%s).then((r) => { window.__meio = r; }); 0" % (self.LEITURA % iniciar))
                    self.web.tecla("Enter")
                    self.web.esperar("window.__meio", "a leitura no meio da rolagem")
                    meio = self.web.js("window.__meio")
                else:
                    meio = self.web.js(self.LEITURA % iniciar)
                self.assertEqual(meio, [True, True], "o Quadro continua, com a atualização guardada")
                self.web.esperar("!window.__q.isConnected", "a atualização entrar depois da rolagem")
                self.assertAlmostEqual(self.web.js("window.__ultima"), fim, delta=2)
                self.assertAlmostEqual(self.web.js(self.ROLAGEM), fim, delta=2)
                self.esperar_quadro_parado()

    def test_roda_do_mouse_no_meio_da_rolagem_solta_a_atualizacao(self):
        self.estreitar()
        self.esperar_quadro_parado()
        x, y = self.web.js("(() => { const b = document.querySelector('.quadro').getBoundingClientRect(); return [b.left + b.width / 2, b.top + 12]; })()")
        self.assertEqual(self.web.js(self.LEITURA % "document.querySelector('.borda-seg:last-child').click()"), [True, True])
        self.web.chamar("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=-200, deltaY=0)
        self.web.esperar("!window.__q.isConnected && !app.boardScrolling && !app.renderHeld", "a atualização entrar")

    def test_sem_o_aviso_de_fim_a_atualizacao_entra_pelo_tempo_maximo(self):
        self.estreitar()
        self.esperar_quadro_parado()
        self.web.js("window.addEventListener('scrollend', (e) => e.stopImmediatePropagation(), true)")
        self.assertEqual(self.web.js(self.LEITURA % "document.querySelector('.borda-seg:last-child').click()"), [True, True])
        self.web.esperar("!window.__q.isConnected", "o tempo máximo")

    def test_o_que_a_pessoa_pede_nao_espera_a_rolagem(self):
        self.estreitar()
        self.esperar_quadro_parado()
        self.assertEqual(self.web.js(self.LEITURA % "document.querySelector('.borda-seg:last-child').click()"), [True, True])
        self.assertFalse(self.web.js("render(); [window.__q.isConnected, app.boardScrolling, app.renderHeld].some(Boolean)"))

    def test_trilho_mostra_as_colunas_e_leva_ate_elas_pelo_clique_e_pelo_teclado(self):
        self.estreitar()
        colunas = self.web.js("document.querySelectorAll('.quadro > .coluna').length")
        self.assertEqual(self.web.js("document.querySelectorAll('.borda-seg').length"), colunas)
        esmaece = "['--esm-e', '--esm-d'].map((v) => document.querySelector('.quadro').style.getPropertyValue(v))"
        self.assertEqual(self.web.js(esmaece), ["0px", "56px"])
        self.assertTrue(self.web.js("document.querySelector('.borda-ponta.antes').disabled"))
        self.web.clicar(".borda-ponta.depois")
        self.web.esperar(self.ROLAGEM + " > 0", "o Quadro rolar pela ponta")
        self.web.js("document.querySelector('.borda-seg:last-child').focus()")
        self.web.tecla("Enter")
        self.web.esperar("document.querySelector('.borda-seg:last-child').getAttribute('aria-current') === 'true'", "a última coluna à vista")
        self.web.esperar("document.querySelector('.quadro').style.getPropertyValue('--esm-d') === '0px'", "o fim sem esmaecer")
        self.ir("Semana")
        self.web.esperar("!document.querySelector('.borda-aviso') && !document.getElementById('conteudo').classList.contains('borda')", "a borda sair")

    # Abas: o que não é outra aba não some enquanto lê
    CARREGANDO = "!!document.querySelector('#conteudo .carregando')"

    def test_trocar_de_secao_e_voltar_nao_tira_a_pagina_da_tela(self):
        pagina = self.base.casa / "docs" / "loja" / "guia.md"
        pagina.parent.mkdir(parents=True, exist_ok=True)
        pagina.write_text("# Guia\n\n## Primeira\n\nTexto um.\n\n## Segunda\n\nTexto dois.\n", encoding="utf-8")
        self.base.cfg["plano"] = dict(docs=str(self.base.casa / "docs"))
        self.web.js("location.hash = 'documentos/pagina/loja%2Fguia.md'")
        self.web.ver("Texto um.", ".doc-texto")
        self.atrasar("/api/docs", 2)
        for troca in ("location.hash = 'documentos/pagina/loja%2Fguia.md/segunda'", "history.back()"):
            self.web.js(troca)
            time.sleep(0.4)
            self.assertFalse(self.web.js(self.CARREGANDO), troca)
            self.assertTrue(self.web.js("!!document.querySelector('.doc-texto')"), troca)
            time.sleep(2)

    def test_trocar_o_periodo_das_metricas_mantem_a_lista_para_o_teclado(self):
        self.web.js("location.hash = 'metricas'")
        self.web.ver("Análises", "#visao-titulo")
        self.web.esperar("!!document.querySelector('#conteudo select')", "as Métricas")
        self.atrasar("/api/metricas", 2)
        self.web.js("""(() => { const s = document.querySelector('#conteudo select'); s.focus(); s.value = '30';
            s.dispatchEvent(new Event('change', { bubbles: true })); })()""")
        time.sleep(0.4)
        self.assertFalse(self.web.js(self.CARREGANDO))
        self.assertEqual(self.web.js("document.activeElement.tagName"), "SELECT")

    def esperar_leitura_por_tras(self):
        self.web.esperar("['/api/semana?', '/api/ficha?semana=1', '/api/rotinas?'].every((t) =>"
                         " [...screens].some(([p, e]) => p.includes(t) && e.data !== undefined))", "as abas lidas por trás")

    ROTINAS = ".semana-abas button", "Rotinas"
    NOVA = "Pintar o balcão?"

    def decidir_por_fora(self):
        routines.register(self.base.base, "casa", "Ideias do dia", "Mais uma ideia", decision=self.NOVA)

    def test_decisao_gravada_por_fora_aparece_sozinha_na_aba_ja_lida(self):
        self.ir("Semana")
        self.web.clicar(*self.ROTINAS)
        self.web.ver("Testar a vitrine azul?")
        self.web.clicar(".semana-abas button", "Limites")
        self.web.ver("Conta exemplo 40% usado na semana", ".limites-topo")
        self.esperar_leitura_por_tras()
        self.atrasar("/api/rotinas", 1.5)
        antes = self.web.js("app.estado.revisao")
        self.decidir_por_fora()
        self.web.esperar("app.estado.revisao !== %r" % antes, "o estado novo chegar")
        time.sleep(0.3)  # a leitura da aba está no ar
        self.web.clicar(*self.ROTINAS)
        self.web.ver(self.NOVA)

    def test_dois_cliques_na_aba_durante_a_releitura_mostram_o_dado_novo(self):
        self.ir("Semana")
        self.web.ver("Conta exemplo 40% usado na semana", ".limites-topo")
        self.esperar_leitura_por_tras()
        self.atrasar("/api/rotinas", 1.5)
        antes = self.web.js("app.estado.revisao")
        self.decidir_por_fora()
        self.web.esperar("app.estado.revisao !== %r" % antes, "o estado novo chegar")
        self.web.clicar(*self.ROTINAS)
        self.web.clicar(*self.ROTINAS)
        self.web.ver(self.NOVA)

    def test_releitura_que_falha_avisa_e_se_recupera(self):
        self.ir("Semana")
        self.web.clicar(*self.ROTINAS)
        self.web.ver("Testar a vitrine azul?")
        self.web.js("""(() => { const original = window.fetch; window.__falhar = true;
            window.fetch = (url, opcoes) => String(url).includes('/api/rotinas') && window.__falhar
              ? Promise.reject(new TypeError('sem rede')) : original(url, opcoes); })()""")
        self.decidir_por_fora()
        self.web.esperar("!!document.getElementById('leitura-falhou')", "o aviso da releitura")
        self.web.js("window.__falhar = false")
        self.web.ver(self.NOVA)
        self.web.esperar("!document.getElementById('leitura-falhou')", "o aviso sair")

    def test_a_leitura_por_tras_respeita_o_limite_guardado(self):
        self.ir("Semana")
        self.web.ver("Conta exemplo 40% usado na semana", ".limites-topo")
        self.esperar_leitura_por_tras()
        self.web.js("screens.delete([...screens.keys()].find((k) => k.includes('rotinas'))); for (let i = 0; screens.size < 40; i++) screens.set('/api/historico?' + i, {}); render()")
        self.web.esperar("[...screens.keys()].some((k) => k.includes('rotinas'))", "as Rotinas lidas de novo")
        time.sleep(0.5)
        self.assertLessEqual(self.web.js("screens.size"), 40)

    # Semana e ficha
    def test_semana_mostra_limites_atividade_e_rotinas(self):
        self.ir("Semana")
        self.web.ver("Conta exemplo 40% usado na semana", ".limites-topo")
        self.web.ver("@3 Corrigir o caixa", ".pegar-agora")
        self.web.ver("Prazo: @2 Trocar a vitrine", ".plano-card.hoje")
        self.web.clicar(".semana-abas button", "Rotinas")
        self.web.ver("Testar a vitrine azul?")
        self.web.clicar("#conteudo button", "Já decidi")
        self.web.esperar("!document.getElementById('conteudo').innerText.includes('Testar a vitrine azul?')", "a decisão sair da lista")
        self.web.clicar(".semana-abas button", "Atividade")
        self.web.ver("2h 45min", ".dia-card.hoje .dia-horas")
        self.web.clicar(".dia-card.hoje .dia-topo button")
        self.web.ver("Ficha de horas", "#visao-titulo")
        self.web.ver("30min capturado + 2h 15min informado", ".ficha-indicadores")
        self.web.clicar("#conteudo button", "Dia anterior")
        self.web.ver("%s/%s" % (dia(-1)[8:], dia(-1)[5:7]), ".ficha-periodo")

    def atrasar(self, trecho, segundos):
        """Segura na página as respostas cujo endereço contém `trecho`: o servidor lento de verdade."""
        self.web.js("""(() => { const original = window.fetch; window.__pedidos = [];
            window.fetch = (url, opcoes) => { window.__pedidos.push(String(url));
              if (!String(url).includes(%r)) return original(url, opcoes);
              return new Promise((resolve) => setTimeout(() => resolve(original(url, opcoes)), %d)); }; })()""" % (trecho, segundos * 1000))

    def marcada(self, aba):
        return "[...document.querySelectorAll('.semana-abas button')].some((b) => b.innerText === %r && b.getAttribute('aria-pressed') === 'true')" % aba

    def test_o_clique_na_aba_responde_antes_do_servidor_e_vale_o_ultimo(self):
        self.atrasar("/api/semana?", 3)
        self.ir("Semana")
        self.web.ver("Conta exemplo 40% usado na semana", ".limites-topo")
        self.web.clicar(".semana-abas button", "Atividade")
        self.web.esperar(self.marcada("Atividade") + " && !!document.querySelector('#conteudo .carregando')",
                         "a aba marcada e o Carregando", 1)
        self.web.clicar(".semana-abas button", "Rotinas")
        self.web.ver("Testar a vitrine azul?")
        time.sleep(3.5)  # a resposta atrasada da Atividade chega e não pode trocar a tela
        self.assertTrue(self.web.js(self.marcada("Rotinas")))
        self.assertFalse(self.web.js("!!document.querySelector('.semana-grade')"))
        self.web.ver("Testar a vitrine azul?")

    def test_as_outras_abas_da_semana_sao_lidas_antes_do_clique(self):
        self.atrasar("nada", 0)
        self.ir("Semana")
        pedidos = "['/api/semana?', '/api/ficha?semana=1', '/api/rotinas?'].every((t) => window.__pedidos.some((p) => p.includes(t)))"
        self.web.esperar(pedidos, "as outras abas lidas por trás")
        time.sleep(1)
        antes = self.web.js("window.__pedidos.length")
        self.web.clicar(".semana-abas button", "Atividade")
        self.web.esperar("!!document.querySelector('.semana-grade')", "a Atividade já lida", 0.3)
        self.web.clicar(".semana-abas button", "Rotinas")
        self.web.ver("Testar a vitrine azul?")
        self.assertEqual(self.web.js("window.__pedidos.length"), antes, "trocar de aba já lida não pede de novo")

    def test_a_aba_das_analises_avisa_enquanto_carrega(self):
        self.atrasar("/api/revisoes", 2)
        self.web.js("location.hash = 'metricas'")
        self.web.ver("Análises", "#visao-titulo")
        self.web.esperar("document.getElementById('conteudo').getAttribute('aria-busy') === 'false'", "as Métricas")
        self.web.clicar(".contexto-opcao", "Revisões")
        self.web.esperar("!!document.querySelector('#conteudo .carregando')", "o Carregando das Revisões", 1)

    def test_ficha_desconsidera_uma_janela(self):
        self.ir("Ficha de horas")
        self.web.ver("30min capturado", ".ficha-indicadores")
        self.web.clicar("#edicao button", "Editar")
        self.web.clicar(".janela-acoes button", "Desconsiderar")
        self.web.ver("1 alteração no rascunho", "#edicao")
        self.salvar()
        self.web.ver("15min capturado", ".ficha-indicadores")

    def test_detalhe_aberto_e_rolagem_ficam_quando_um_agente_grava(self):
        self.web.tamanho(1440, 500)
        self.ir("Ficha de horas")
        self.web.clicar(".ficha-detalhes summary", "Como ler os tempos")
        self.web.clicar(".ficha-detalhes summary", "Janelas de atividade")
        rolagem = "(document.getElementById('conteudo').scrollTop = 150, document.getElementById('conteudo').scrollTop)"
        antes = self.web.js(rolagem)
        self.assertGreater(antes, 0)
        self.agente_grava()
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ficha-detalhes[open] > summary')].map((node) => node.innerText.trim().split('\\n')[0])"),
                         ["Como ler os tempos", "Janelas de atividade"])
        self.assertEqual(self.web.js("document.getElementById('conteudo').scrollTop"), antes)

    def test_abrir_um_complemento_nao_abre_os_outros_na_atualizacao(self):
        reservado = self.base.casa / "reservado" / "tarefas"
        reservado.mkdir(parents=True)
        for apelido in ("vitrine", "chamado"):
            (reservado / (self.base.id[apelido] + ".md")).write_text("Nota de " + apelido, encoding="utf-8")
        self.base.cfg["confidential"] = str(reservado.parent)
        self.ir("Ficha de horas")
        self.web.esperar("document.querySelectorAll('.ficha-complemento').length === 2", "os dois complementos")
        self.web.clicar(".ficha-complemento summary")
        self.agente_grava()
        self.assertEqual(self.web.js("[...document.querySelectorAll('.ficha-complemento')].map((node) => node.open)"), [True, False])

    # Conversas
    def test_conversas_le_marca_como_lida_e_abre_a_tarefa(self):
        self.ir("Conversas")
        self.web.ver("Relatório ajustado.", ".chats-colunas")
        self.assertEqual(self.web.js("document.querySelectorAll('.chat-coluna').length"), 1)  # abre em Trabalho
        self.web.clicar(".chats-recortes button", "Tudo")
        for texto in ("Qual tamanho da vitrine?", "Pinho serve."):
            self.web.ver(texto, ".chats-colunas")
        self.assertEqual(self.web.texto(".chats-recortes"), "Trabalho1 Pessoal2 Tudo3")
        self.web.clicar(".chat-coluna[aria-label='Relatório da loja'] button", "Marcar como lida")
        self.web.esperar("document.querySelector('.chats-recortes').innerText.replace(/\\s+/g, '') === 'TrabalhoPessoal2Tudo2'", "a conversa sair da espera")
        self.web.clicar(".chats-topo button", "Lista completa de conversas")
        self.web.ver("Já lidas · 1", ".chats-lista")
        self.web.tecla("Escape")
        self.web.clicar(".chat-coluna button", "Abrir a conversa Dúvida sobre a estante")
        self.web.ver("Comando copiado", "#feedback")
        self.web.clicar(".chat-coluna button", "Abrir a task @6")
        self.web.ver("Ajustar o relatório", "#painel-titulo")
        self.web.ver("Relatório da loja", "#painel")

    def test_conversa_rolada_nao_volta_ao_comeco_na_atualizacao(self):
        self.ir("Conversas")
        self.web.ver("Relatório ajustado.", ".chats-colunas")
        caixa = "document.querySelector('.chat-mensagens')"
        self.web.js("%s.scrollTop += 300" % caixa)
        antes = self.web.js(caixa + ".scrollTop")
        historico = self.base.casa / ".claude/projects/exemplo" / (CHATS["relatorio"] + ".jsonl")
        with historico.open("a", encoding="utf-8") as saida:
            saida.write('{"type":"system"}\n')
        self.agente_grava()
        self.assertEqual(self.web.js(caixa + ".scrollTop"), antes)

    # Decisões
    def test_decisao_abre_o_card_e_sai_da_lista_quando_resolvida(self):
        # As duas perguntas vêm do coordenador de uma frente; a vitrine sai do plano, que neste PC a esconderia.
        base, chat = self.base.base, CHATS["pedido"]
        coordenador = agents.reference(agents.create(base, "claude", "casa", chat, None))
        fronts.define(base, "+Obra", agent=coordenador)
        fronts.define(base, "Loja", plan=dict(frente="Loja", assunto="loja", documentos=[], cards=[dict(card=self.base.card("teste")["numero"], titulo="x")]))
        pergunta = next(card["id"] for card in tree.index_of(base.view()).values() if card.get("tipo") == "pergunta")
        self.base.tarefas().edit(pergunta, dict(perguntado_por=dict(provedor="claude", conversa=chat)))
        self.web.abrir(self.base.url)  # a página já estava aberta: abre de novo com a frente e a pergunta criadas
        self.web.ver("Trocar a vitrine")
        self.web.clicar(".nav-mais")
        self.ir("Decisões")
        self.web.ver("Qual cor usar na vitrine?", ".decisoes")
        espera = "document.querySelectorAll('section[aria-label=Decisões] > .decisoes .decisao').length === %d"
        self.web.esperar(espera % 2, "a pergunta do card e a do chat")
        lados = "new Set([...document.querySelectorAll('.decisao')].map((node) => node.getBoundingClientRect().top)).size"
        self.assertEqual(self.web.js(lados), 1)  # cartões lado a lado
        contador = "document.querySelector('[data-view=perguntas] .contador').textContent === '%d'"
        self.assertEqual(self.web.js("document.title"), "Decisões · YABook Tasks")  # o número fica só no menu
        self.web.js("location.hash = 'quadro'")
        self.web.esperar("document.querySelector('[data-view=perguntas] .contador').offsetParent && "
                         "document.querySelector('[data-view=perguntas] .contador').textContent === '2'", "o número no menu, fora da tela")
        self.web.js("location.hash = 'perguntas'")
        self.web.esperar(espera % 2, "a volta para as decisões")
        self.web.clicar(".decisao button", "Abrir o card")
        self.web.ver("Relacionamentos", "#painel")
        self.web.tecla("Escape")
        self.web.esperar(FECHADO, "o card fechar")
        self.web.clicar(".decisao-corpo", "Qual cor usar na vitrine?")
        self.web.clicar(".decisao.aberta button", "Já resolvi")
        self.web.esperar(espera % 1, "a decisão sair")
        self.web.esperar(contador % 1, "o número baixar")
        self.web.clicar(".decisoes-outras button", "Já resolvi: 1")
        self.web.clicar(".decisao.marcada button", "Trazer de volta")
        self.web.esperar(espera % 2, "a decisão voltar")
        self.web.clicar(".decisao button", "Deixar para depois")
        self.web.esperar(espera % 1, "a decisão ir para depois")
        self.web.ver("Deixada para depois.", "#feedback")  # a gravação terminou: só então reler
        self.web.js("app.decisoes = null; render()")  # vale também em outro navegador
        self.web.ver("Deixadas para depois", ".decisoes-secao")
        self.web.esperar(contador % 1, "o número contar só as que esperam")
        self.web.clicar(".decisoes-secao button", "Trazer de volta")
        self.web.esperar(espera % 2, "a decisão voltar de depois")

    def test_situacao_dos_pcs_aparece_no_rodape_com_destaque_quando_ha_aviso(self):
        self.assertTrue(self.web.js("document.getElementById('pcs-texto').hidden"))
        agora = datetime.datetime.now().astimezone().isoformat()
        arquivo = self.base.casa / "dados/situacao/casa.json"
        arquivo.parent.mkdir()
        for avisos, texto in (([], "Casa em dia às"), ([dict(repositorio="docs", codigo="divergiu", desde=agora)],
                                                      "Casa: Docs mudou nos dois PCs e falta juntar")):
            arquivo.write_text(json.dumps(dict(sincronizacao=dict(em=agora, em_dia=agora, avisos=avisos))), encoding="utf-8")
            self.web.ver(texto, "#pcs-texto")
            self.assertEqual(self.web.js("document.getElementById('pcs-texto').classList.contains('alerta')"), bool(avisos))
        self.assertTrue(self.web.js("document.getElementById('pcs-texto').getBoundingClientRect().height > 0"))

    def test_agentes_troca_a_pergunta_e_rele_sem_mover_a_tela_nem_reiniciar_a_luz(self):
        self.web.js("""(() => {
          const agora = new Date(Date.now() - 60000).toISOString(), nomes = ["Loja", "Casa", "Curso", "Plantas"];
          const pessoa = (numero, turno) => ({ numero, turno, referencia: "$" + numero, desde: agora, ultimo: agora, abertos: turno ? ["Medir a parede"] : [], mensagem: { texto: "Oi", em: agora } });
          const dados = { orquestradores: [{ nome: "Orquestrador de casa", ...pessoa(1, false) }], outros: [], lido_em: agora,
            coordenadores: nomes.map((nome, n) => ({ frente: "+" + nome, cor: ["azul", "verde", "rosa", "preto"][n], numero: 10 + n, fila: [], agente: pessoa(10 + n, n > 1), desenvolvedores: [] })) };
          const espera = (nome, pergunta) => ({ chave: nome, frente: "+" + nome, agente: "", pergunta, texto: pergunta, recomendacao: "", em: agora, link: "" });
          const respostas = { "/api/tela-agentes": dados, "/api/tela-agentes/conversas": { conversas: [] }, "/api/tela-agentes/entregas": { entregas: null },
            "/api/tela-agentes/esperas": { esperas: [espera("Loja", "Troco a vitrine?"), espera("Casa", "Pinto a parede inteira de azul, ou só a do fundo? ".repeat(9))] } };
          window.leituras = 0;
          const pedir = chatRequest, ler = api;
          chatRequest = (rota, ...resto) => { if (!respostas[rota]) return pedir(rota, ...resto); leituras += 1; return Promise.resolve(structuredClone(respostas[rota])); };
          api = (rota, ...resto) => rota !== "/api/uso" ? ler(rota, ...resto) : Promise.resolve({ contas: [{ nome: "Conta", estado: "sem_dados" }] });
          app.equipe = null;
          location.hash = "agentes";
        })()""")
        self.web.ver("Troco a vitrine?", ".agt-ficha")
        self.web.esperar("document.querySelector('.agt-icone.gira').getAnimations({ subtree: true }).every((luz) => luz.startTime !== null) && !app.equipe.andando"
                         " && document.getAnimations().every((item) => item.playState !== 'running' || item.effect.getTiming().iterations === Infinity)", "a luz girando e a tela parada")
        estado = """(() => { const luzes = [...document.querySelectorAll('.agt-quatro .agt-icone')].flatMap((icone) => icone.getAnimations({ subtree: true }));
          return [luzes.length, new Set(luzes.map((luz) => luz.startTime)).size, luzes[0].startTime, document.querySelector('.agt-solto').getBoundingClientRect().top]; })()"""
        self.web.js("window.icone = document.querySelector('.agt-quatro .agt-icone'); 0")
        antes = self.web.js(estado)
        self.assertEqual(antes[:2], [4, 1])
        self.web.clicar(".agt-quem", "Casa")
        self.web.ver("Pinto a parede inteira", ".agt-ficha")
        self.assertEqual(self.web.js(estado), antes)
        self.web.tecla("ArrowUp")
        self.web.ver("Troco a vitrine?", ".agt-ficha")
        lidas = self.web.js("leituras")
        self.web.js("app.equipe.em = 0; teamAgain()")
        self.web.esperar("leituras > %d && !app.equipe.andando" % (lidas + 3), "a releitura")
        self.assertEqual(self.web.js(estado), antes)
        self.assertEqual(self.web.js("[icone.isConnected, document.activeElement.innerText.includes('Loja')]"), [True, True])
        self.web.clicar(".agt-quatro button", "Curso")
        self.web.ver("Fazendo agora", "#painel")

    def test_agentes_mostra_o_cargo_assumido_na_tela_ja_aberta(self):
        base, casa = self.base.base, self.base.casa
        (casa / "config.json").write_text(json.dumps(dict(tasks=dict(root=str(base.root), machine="casa"))), encoding="utf-8")
        dono, gente = agents.create(base, "claude", "casa", "c-dono", None), agents.create(base, "claude", "casa", CHATS["antiga"], self.base.id["pessoal"])
        conversa = casa / ".claude/projects/exemplo" / (CHATS["antiga"] + ".jsonl")  # em turno: a equipe só aparece com alguém trabalhando
        conversa.write_text(json.dumps(dict(type="user", timestamp=datetime.datetime.now().astimezone().isoformat(), message=dict(role="user", content="Comece")),
                                       separators=(",", ":")) + "\n", encoding="utf-8")
        fronts.define(base, "Loja", agent=agents.reference(dono))
        fronts.create_plan(base, "Loja", "$%d: telas" % gente["numero"])
        fronts.link(base, "Loja", 2, self.base.id["pessoal"])

        def cargo(*nome):
            with patch("tasks_runtime.sync_worker.schedule"), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["--config", str(casa / "config.json"), "agente", "cargo", "$%d" % gente["numero"], *nome]), 0)

        def reler(texto):
            # com uma leitura em andamento, pedir outra não faz nada; com o computador ocupado, cada uma demora
            self.web.esperar("!app.equipe.andando", "a leitura em andamento terminar", 60)
            self.web.js("app.equipe.em = 0; teamAgain()")
            self.web.esperar("document.querySelector('.agt-membro .agt-cargo')?.innerText.toLowerCase().includes(%s)" % json.dumps(texto.lower()), "o cargo " + texto, 60)

        self.web.js("location.hash = 'agentes'")
        self.web.esperar("document.querySelector('.agt-equipe > summary')", "a equipe", 60)
        self.web.clicar(".agt-equipe > summary")
        self.web.ver("Desenvolvedor · telas", ".agt-membro .agt-cargo")
        desenho = "document.querySelector('.agt-membro .agt-icone svg').innerHTML"
        antes = self.web.js(desenho)
        cargo("desenhista", "de", "telas")
        reler(team.NAMES["desenhista"])
        self.assertEqual(self.web.js("document.querySelector('.agt-membro .agt-cargo').innerText"), team.NAMES["desenhista"])  # sem repetir "telas"
        self.assertNotEqual(self.web.js(desenho), antes)
        self.assertTrue(self.web.js("document.querySelector('.agt-equipe').open"))
        self.assertIn("1 na fila", self.web.texto(".agt-membro"))
        self.assertEqual(self.web.js("(() => { const face = app.equipeTela.model.everyone.find((item) => item.item).item.desenvolvedores[0];"
                                     " return frontTag({ papel: 'desenvolvedor', nome: '+Loja', numero: 1, cor: 'azul', cargo: face.cargo }).title; })()"), team.NAMES["desenhista"] + " do +Loja")
        self.web.clicar(".agt-frente > button, .agt-vagas button", "Loja")
        self.web.ver("Equipe", "#painel")
        self.assertNotIn("Desenvolvedores", self.web.texto("#painel"))
        self.web.tecla("Escape")
        cargo("desenvolvedor")
        reler("Desenvolvedor · telas")
        self.assertEqual(self.web.js(desenho), antes)

    def test_agentes_cabe_na_janela_e_abrir_o_chat_usa_o_botao_do_tema(self):
        self.web.js("location.hash = 'agentes'")
        self.web.esperar("document.querySelector('.agt-tela')", "a tela Agentes")
        for contas in (1, 2, 3):
            for nome in ("Casa", "Claude da empresa de exemplo com nome bem comprido"):
                self.web.js(AGENTES + "; app.equipe.uso.contas = Array.from({ length: %d }, (_, n) => ({ ...app.equipe.uso.contas[1], conta: 'c' + n, nome: %s + ' ' + n,"
                                      " leitura: { lido: new Date(Date.now() - 9e6).toISOString() } })); render()" % (contas, json.dumps(nome)))
                self.web.esperar("document.querySelectorAll('.agt-uso').length === %d && document.querySelector('.agt-uso').innerText.includes(%s)" % (contas, json.dumps(nome)), "as contas")
                for largura in (1024, 1280, 1366, 1440, 1536, 1600, 1700, 1920):
                    self.web.tamanho(largura, 900)
                    sobra = self.web.js("(() => { const tela = document.getElementById('conteudo'), direita = tela.getBoundingClientRect().left + tela.clientWidth;"
                                        " return [tela.scrollWidth - tela.clientWidth, [...document.querySelectorAll('.agt-uso, .agt-orq')].filter((item) => item.getBoundingClientRect().right > direita).length]; })()")
                    self.assertEqual(sobra, [0, 0], (contas, nome, largura))
        cores = """((no) => { const prova = document.createElement('i'); prova.style.cssText = 'background: var(--tema-plano-acao); color: var(--tema-plano-acao-texto)'; no.after(prova);
          const [a, b] = [no, prova].map((item) => [getComputedStyle(item).backgroundColor, getComputedStyle(item).color].join()); prova.remove(); return [no.innerText.startsWith('Abrir o chat'), a === b]; })(document.querySelector('%s'))"""
        self.assertEqual(self.web.js(cores % ".agt-ficha .botao.primario"), [True, True])

    def test_agentes_abre_a_equipe_a_fila_e_o_card_e_continua_aberto_na_releitura(self):
        self.web.js("""(() => {
          const agora = new Date(Date.now() - 60000).toISOString(), card = app.estado.tarefas.find((item) => item.titulo === "Trocar a vitrine");
          const pessoa = (numero, turno, mais) => ({ numero, turno, proprio: turno, referencia: "$" + numero, desde: agora, ultimo: agora, abertos: [], ajudantes: [], ...mais });
          const dados = { orquestradores: [], outros: [pessoa(45, false)], lido_em: agora, coordenadores: [{ frente: "+Loja", cor: "azul", numero: 1, fila: [], filas_livres: [], agente: pessoa(1, false),
            desenvolvedores: [pessoa(8, true, { area: "telas", fila: [{ id: card.id, numero: card.numero, titulo: card.titulo, etapa: "Pronto para dev", fazendo: false }, { id: "outro", numero: 99, titulo: "Pintar a placa", etapa: "Em andamento", fazendo: true }] }),
              ...[9, 10, 11].map((numero) => pessoa(numero, false, { area: "", fila: [{ id: "c" + numero, numero, titulo: "Varrer", etapa: "Pronto para dev", fazendo: false }] }))] }] };
          const respostas = { "/api/tela-agentes": dados, "/api/tela-agentes/conversas": { conversas: [] }, "/api/tela-agentes/entregas": { entregas: null },
            "/api/tela-agentes/esperas": { esperas: [{ chave: "a", agente: "$45", frente: null, texto: "Posso?", em: agora }] } };
          const pedir = chatRequest; window.leituras = 0;
          chatRequest = (rota, ...resto) => { if (!respostas[rota]) return pedir(rota, ...resto); leituras += 1; return Promise.resolve(structuredClone(respostas[rota])); };
          app.equipe = null;
          location.hash = "agentes";
        })()""")
        self.web.ver("Ninguém espera você agora.", ".agt-precisam")
        self.assertTrue(self.web.js("document.querySelector('.agt-solto').getBoundingClientRect().top < document.querySelector('.agt-precisam').getBoundingClientRect().top"))
        self.assertFalse(self.web.js("document.querySelector('.agt-frente > button .agt-icone').classList.contains('gira')"))
        self.assertEqual(self.web.js("document.querySelector('.agt-total').innerText.replace(/\\s+/g, ' ').trim()"), "5 tarefas 1 fazendo 4 prontas para dev")
        self.web.clicar(".agt-equipe > summary", "Equipe: 1 de 4 trabalhando")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.agt-membros .agt-fila li')].length"), 5)
        self.web.clicar(".agt-membro > summary", "Desenvolvedor · telas")
        self.web.ver("Trocar a vitrine", ".agt-dentro")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.agt-membro[open] h4')].map((item) => item.innerText.replace(/\\s+/g, ' ').trim())"), ["Fazendo 1", "Pronto para dev 1"])
        colunas = "(() => { const topos = [...document.querySelectorAll('.agt-membros > .agt-membro')].map((item) => Math.round(item.getBoundingClientRect().top)); return topos.map((topo) => topos.indexOf(topo)); })()"
        self.assertEqual(self.web.js(colunas), [0, 0, 0, 3])
        for largura, esperado in ((1000, [0, 0, 2, 2]), (420, [0, 1, 2, 3])):
            self.web.tamanho(largura, 900)
            self.web.esperar("JSON.stringify(%s) === '%s'" % (colunas, str(esperado).replace(" ", "")), "as colunas em %d" % largura)
            self.assertTrue(self.web.js("document.querySelector('.agt-membros').scrollWidth <= document.querySelector('.agt-membros').clientWidth"))
        self.web.tamanho(1440, 900)
        lidas = self.web.js("leituras")
        self.web.js("app.equipe.em = 0; teamAgain()")
        self.web.esperar("leituras > %d && !app.equipe.andando" % (lidas + 3), "a releitura")
        abertos = "[document.querySelectorAll('.agt-equipe[open]').length, document.querySelectorAll('.agt-membro[open]').length, document.querySelectorAll('.agt-membros .agt-fila li').length]"
        self.assertEqual(self.web.js(abertos), [1, 1, 5])
        self.web.js("app.refreshedAt = 0; 0")
        self.agente_grava()  # outro agente grava: o quadro relê e a tela se redesenha
        self.assertEqual(self.web.js(abertos), [1, 1, 5])
        self.esconder(True)
        lidas = self.web.js("leituras")
        self.web.js("changedOutside(); teamAgain()")
        self.assertEqual(self.web.js("leituras"), lidas, "pediu com a aba escondida")
        self.esconder(False)
        self.web.esperar("leituras > %d && !app.equipe.andando" % (lidas + 3), "a releitura na volta para a aba")
        self.assertEqual(self.web.js(abertos), [1, 1, 5])
        self.web.clicar(".agt-fila button", "Trocar a vitrine")
        self.web.ver("Trocar a vitrine", "#painel")

    def test_agentes_com_uma_equipe_aberta_poe_os_outros_coordenadores_a_direita(self):
        self.web.js("""(() => {
          const agora = new Date(Date.now() - 60000).toISOString(), pessoa = (numero) => ({ numero, turno: true, proprio: true, referencia: "$" + numero, desde: agora, ultimo: agora, abertos: [], ajudantes: [] });
          const fila = (numero, total) => Array.from({ length: total }, (_, n) => ({ id: `c${numero}-${n}`, numero: n + 1, titulo: "Varrer a loja", etapa: "Pronto para dev", fazendo: false }));
          const dados = { orquestradores: [], outros: [], lido_em: agora, coordenadores: ["Loja", "Casa", "Curso"].map((nome, n) => ({ frente: "+" + nome, cor: "azul", numero: n + 1, fila: [], filas_livres: [],
            agente: pessoa(n + 1), desenvolvedores: [{ ...pessoa(20 + n), fila: fila(n, 9) }] })) };
          const respostas = { "/api/tela-agentes": dados, "/api/tela-agentes/conversas": { conversas: [] }, "/api/tela-agentes/entregas": { entregas: null }, "/api/tela-agentes/esperas": { esperas: [] } };
          const pedir = chatRequest; window.leituras = 0;
          chatRequest = (rota, ...resto) => { if (!respostas[rota]) return pedir(rota, ...resto); leituras += 1; return Promise.resolve(structuredClone(respostas[rota])); };
          app.equipe = null;
          location.hash = "agentes";
        })()""")
        self.web.ver("Ninguém espera você agora.", ".agt-precisam")
        lugar = """(() => { const [a, b, c] = [...document.querySelectorAll('.agt-frente')].map((item) => item.getBoundingClientRect());
          return [b.left >= a.right && b.top === a.top, c.left === b.left && c.top > b.top && c.top - b.bottom < 20, c.bottom <= a.bottom]; })()"""
        self.web.clicar(".agt-equipe > summary", "Equipe: 1 de 1 trabalhando")
        self.web.clicar(".agt-membro > summary", "$20")
        self.web.esperar("JSON.stringify(%s) === '[true,true,true]'" % lugar, "os outros dois à direita, um embaixo do outro")
        lidas = self.web.js("leituras")
        self.web.js("app.equipe.em = 0; teamAgain()")
        self.web.esperar("leituras > %d && !app.equipe.andando" % (lidas + 3), "a releitura")
        self.assertEqual(self.web.js(lugar), [True, True, True])
        self.web.js("document.querySelectorAll('.agt-equipe').forEach((item) => { item.open = true; }); 0")
        self.web.esperar("document.querySelector('.agt-quatro').dataset.lado === ''", "todas abertas, sem coluna ao lado")
        self.web.js("document.querySelectorAll('.agt-equipe').forEach((item) => { item.open = false; }); 0")
        self.web.esperar("new Set([...document.querySelectorAll('.agt-frente')].map((item) => item.getBoundingClientRect().top)).size === 1", "todas fechadas, na mesma linha")

    def test_agentes_mostra_o_codigo_do_chamado_no_lugar_do_numero(self):
        self.web.js("""(() => {
          const agora = new Date(Date.now() - 60000).toISOString();
          const pessoa = (numero, chamado) => ({ numero, chamado, turno: true, proprio: true, referencia: "$" + numero + "@casa", desde: agora, ultimo: agora, abertos: [], ajudantes: [], card: null, titulo: "" });
          const dados = { orquestradores: [], coordenadores: [], lido_em: agora, outros: [pessoa(41, "111222"), pessoa(42)] };
          const respostas = { "/api/tela-agentes": dados, "/api/tela-agentes/conversas": { conversas: [] }, "/api/tela-agentes/entregas": { entregas: null }, "/api/tela-agentes/esperas": { esperas: [] } };
          const pedir = chatRequest;
          chatRequest = (rota, ...resto) => respostas[rota] ? Promise.resolve(structuredClone(respostas[rota])) : pedir(rota, ...resto);
          app.equipe = null;
          location.hash = "agentes";
        })()""")
        self.web.clicar(".agt-outros > summary", "Outros agentes (2)")
        nomes = self.web.js("[...document.querySelectorAll('.agt-outros b')].map((item) => item.textContent).sort()")
        self.assertEqual(nomes, ["$42", "111222"])
        self.web.js("[...document.querySelectorAll('.agt-outros button')].find((item) => item.textContent.includes('111222')).click()")
        self.web.esperar("document.querySelector('.agt-topo h2')?.textContent === '111222'", "o painel só com o código")

    def test_aviso_de_lembrete_espera_o_painel_fechar_e_nao_se_repete(self):
        self.web.js("""(() => { window.avisados = []; postReminder = async (corpo) => { avisados.push(...(corpo.ids || [])); return {}; };
          const pedir = api; window.lista = [];
          api = (rota, ...resto) => rota === "/api/lembretes" ? Promise.resolve({ lembretes: structuredClone(lista) }) : pedir(rota, ...resto); })()""")
        novo = "lista.push({ id: '%s', texto: '%s', destino: { tipo: 'maquina', valor: 'qualquer' } }); loadReminders()"
        aviso = "document.querySelectorAll('.aviso-lembrete').length"
        self.abrir_card("Trocar a vitrine")
        self.web.js(novo % ("a", "Regar as plantas"))
        self.web.esperar("document.getElementById('sino-contador').textContent === '1'", "o sino contar")
        self.assertEqual(self.web.js("[%s, avisados.join()]" % aviso), [0, "a"])
        self.web.tecla("Escape")
        self.web.ver("Regar as plantas", ".aviso-lembrete")
        self.assertGreater(self.web.js("document.querySelector('.aviso-lembrete').getBoundingClientRect().top"), 700)
        self.abrir_card("Trocar a vitrine")  # o aviso já na tela sai e volta uma vez
        self.assertEqual(self.web.js(aviso), 0)
        self.web.tecla("Escape")
        self.web.ver("Regar as plantas", ".aviso-lembrete")
        self.web.clicar(".aviso-lembrete button[aria-label='Dispensar aviso']")
        self.abrir_card("Trocar a vitrine")
        self.web.tecla("Escape")
        self.web.esperar(FECHADO, "o painel fechado")
        self.web.js("loadReminders()")
        self.assertEqual(self.web.js("[%s, avisados.join()]" % aviso), [0, "a"])
        self.web.clicar("#sino")  # chegou com a lista aberta: a pessoa já viu
        self.web.js(novo % ("b", "Lavar o carro"))
        self.web.ver("Lavar o carro", "#painel")
        self.web.tecla("Escape")
        self.web.esperar(FECHADO, "o painel fechado")
        self.assertEqual(self.web.js(aviso), 0)

    def test_aviso_de_lembrete_nao_cobre_painel(self):
        self.web.tamanho(1440)
        self.web.js("""(() => { postReminder = async () => ({}); const pedir = api, lista = [{ id: 'a', texto: 'Regar as plantas', destino: { tipo: 'maquina', valor: 'qualquer' } }];
          api = (rota, ...resto) => rota === "/api/lembretes" ? Promise.resolve({ lembretes: lista }) : pedir(rota, ...resto); loadReminders(); })()""")
        self.web.ver("Regar as plantas", ".aviso-lembrete")
        lugar = """(() => { const no = document.querySelector('.aviso-lembrete'), r = no.getBoundingClientRect(), p = [...document.querySelectorAll('.pn:not([hidden])')].map((pn) => pn.getBoundingClientRect());
          return [no.checkVisibility(), Math.round(innerWidth - r.right), p.some((b) => r.left < b.right && r.right > b.left && r.top < b.bottom && r.bottom > b.top)]; })()"""
        canto = self.web.js(lugar)
        self.assertEqual([canto[0], canto[2]], [True, False])
        por = "(() => { const mesa = Paineis.mesa; mesa.fechar('agentes'); mesa.fechar('decisoes'); %s })()"
        for modo in ("livre", "dir"):
            with self.subTest(modo=modo):
                self.web.js(por % "mesa.abrir('agentes')")
                self.web.clicar("#pn-agentes .pn-onde button[data-modo=%s]" % modo)
                self.web.js("""(() => { const pn = document.getElementById('pn-agentes'); if ('%s' !== 'livre') return;
                  Object.assign(pn.style, { left: innerWidth - pn.offsetWidth - 8 + 'px', top: innerHeight - pn.offsetHeight - 8 + 'px' }); window.dispatchEvent(new Event('mesa:mudou')); })()""" % modo)
                visivel, direita, cobre = self.web.js(lugar)
                self.assertEqual([visivel, cobre], [True, False])
                self.assertGreater(direita, canto[1] + 300)
        self.web.tamanho(700)  # sem espaço ao lado do painel, espera
        self.web.esperar("!document.querySelector('.aviso-lembrete')?.checkVisibility()", "o aviso esperar o painel sair")
        self.web.js("Paineis.mesa.fechar('agentes')")
        self.assertEqual(self.web.js(lugar)[::2], [True, False])
        self.web.tamanho(1440)
        self.web.esperar("%s[1] === %d" % (lugar, canto[1]), "o aviso voltar ao canto")

    def sem_espaco_para_o_aviso(self, *lembretes):
        """Janela de 700 px com o painel Agentes aberto e os lembretes pendentes no servidor."""
        self.web.tamanho(700)
        self.web.js("""(() => { postReminder = async () => ({}); const pedir = api; window.lista = %s;
          api = (rota, ...resto) => rota === "/api/lembretes" ? Promise.resolve({ lembretes: structuredClone(lista) }) : pedir(rota, ...resto); })()""" % json.dumps(
            [dict(id=texto, texto=texto, destino=dict(tipo="maquina", valor="qualquer")) for texto in lembretes]))
        self.web.js("Paineis.mesa.abrir('agentes'); loadReminders()")
        self.web.esperar("document.getElementById('sino-contador').textContent === '%d'" % len(lembretes), "o sino contar")
        self.assertFalse(self.web.js("!!document.querySelector('.aviso-lembrete')?.checkVisibility()"))

    def test_aviso_sem_espaco_nao_se_perde_ao_recarregar(self):
        self.sem_espaco_para_o_aviso("Regar as plantas")
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url)
        self.web.ver("Trocar a vitrine")
        self.sem_espaco_para_o_aviso("Regar as plantas")
        self.web.js("Paineis.mesa.fechar('agentes')")
        self.web.ver("Regar as plantas", ".aviso-lembrete")

    def test_aviso_sem_espaco_conta_tambem_o_lembrete_que_chega_depois(self):
        self.sem_espaco_para_o_aviso("Regar as plantas")
        self.web.js("lista.push({ ...lista[0], id: 'b', texto: 'Lavar o carro' }); loadReminders()")
        self.web.esperar("document.getElementById('sino-contador').textContent === '2'", "o sino contar os dois")
        self.web.js("Paineis.mesa.fechar('agentes')")
        self.web.ver("2 lembretes novos", ".aviso-lembrete")
        self.web.clicar(".aviso-lembrete button[aria-label='Dispensar aviso']")
        self.web.js("Paineis.mesa.abrir('agentes'); Paineis.mesa.fechar('agentes'); loadReminders()")
        self.assertEqual(self.web.js("document.querySelectorAll('.aviso-lembrete').length"), 0)

    def test_leitura_antiga_de_lembretes_nao_apaga_a_nova(self):
        self.web.js("""(() => { postReminder = async () => ({}); const pedir = api, espera = []; window.soltar = (n, lista) => espera[n]({ lembretes: lista });
          api = (rota, ...resto) => rota === "/api/lembretes" ? new Promise((ok) => espera.push(ok)) : pedir(rota, ...resto); loadReminders(); loadReminders(); })()""")
        self.web.js("soltar(1, [{ id: 'a', texto: 'Regar as plantas', destino: { tipo: 'maquina', valor: 'qualquer' } }])")
        self.web.ver("Regar as plantas", ".aviso-lembrete")
        self.web.js("soltar(0, [])")
        self.assertEqual(self.web.js("new Promise((fim) => setTimeout(() => fim(document.getElementById('sino-contador').textContent), 100))"), "1")
        self.abrir_card("Trocar a vitrine")
        self.web.tecla("Escape")
        self.web.ver("Regar as plantas", ".aviso-lembrete")

    def test_leitura_nova_que_falha_nao_descarta_a_antiga_boa(self):
        self.web.js("""(() => { postReminder = async () => ({}); const pedir = api, espera = []; window.soltar = (n, lista) => espera[n][lista ? 0 : 1](lista ? { lembretes: lista } : new Error('sem rede'));
          api = (rota, ...resto) => rota === "/api/lembretes" ? new Promise((...fim) => espera.push(fim)) : pedir(rota, ...resto); loadReminders(); loadReminders(); })()""")
        self.web.js("soltar(1, null)")
        self.web.js("soltar(0, [{ id: 'a', texto: 'Regar as plantas', destino: { tipo: 'maquina', valor: 'qualquer' } }])")
        self.web.ver("Regar as plantas", ".aviso-lembrete")
        self.assertEqual(self.web.js("document.getElementById('sino-contador').textContent"), "1")

    # Conteúdo guardado
    def esconder(self, escondida):
        self.web.js("Object.defineProperty(document, 'hidden', { configurable: true, get: () => %s });"
                    "document.dispatchEvent(new Event('visibilitychange')); 0" % ("true" if escondida else "false"))

    def test_lembrete_novo_avisa_com_a_aba_escondida_e_dentro_do_intervalo_das_outras_leituras(self):
        self.web.js("""(() => { postReminder = async () => ({}); const pedir = api; window.lista = [];
          api = (rota, ...resto) => rota === "/api/lembretes" ? Promise.resolve({ lembretes: structuredClone(lista) }) : pedir(rota, ...resto); })()""")
        novo = "lista.push({ id: '%s', texto: '%s', destino: { tipo: 'maquina', valor: 'qualquer' } }); "
        self.esconder(True)
        self.web.js(novo % ("a", "Regar as plantas") + "changedOutside()")
        self.web.ver("Regar as plantas", ".aviso-lembrete")
        self.esconder(False)
        self.web.js(novo % ("b", "Lavar o carro") + "app.backgroundAt = Date.now(); refresh()")
        self.web.esperar("document.getElementById('sino-contador').textContent === '2'", "o sino contar os dois")

    def test_conversas_atividade_e_fila_sao_lidas_quando_a_aba_volta(self):
        self.web.chamar("Page.addScriptToEvaluateOnNewDocument",
                        source="window.EventSource = class extends EventSource { constructor(...a) { super(...a); window.__fonte = this; } };")
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url)
        self.web.esperar("window.__fonte && document.getElementById('conexao').classList.contains('vivo')", "a conexão ao vivo")
        self.ir("Conversas")
        time.sleep(1)
        self.web.js("window.__pedidos = []; const pedir = window.fetch;"
                    "window.fetch = (url, options) => { window.__pedidos.push(String(url)); return pedir(url, options); }; 0")
        self.esconder(True)
        self.web.js("__fonte.dispatchEvent(new Event('conversas')); __fonte.dispatchEvent(new Event('fila')); 0")
        time.sleep(0.5)
        lidos = "['/api/conversas', '/api/conversas/lista', '/api/fila'].filter((rota) => window.__pedidos.includes(rota))"
        self.assertEqual(self.web.js(lidos), [], "pediu com a aba escondida")
        self.esconder(False)
        self.web.esperar(lidos + ".length === 3", "conversas, atividade e fila")

    def test_analises_nao_fica_com_numero_velho_com_o_foco_no_periodo(self):
        self.web.js("""(() => { window.horas = 3; const pedir = window.fetch;
          window.fetch = async (url, options) => {
            const resposta = await pedir(url, options);
            if (!String(url).startsWith("/api/metricas")) return resposta;
            const dados = await resposta.json();
            Object.assign(dados, { dias: 2, de: "2026-01-01", ate: "2026-01-02" });
            dados.tarefas.horas = window.horas;
            return new Response(JSON.stringify(dados));
          }; })()""")
        self.web.js("location.hash = 'metricas'; 0")
        self.web.ver("horas capturadas", ".metricas-grade")
        numero = "document.querySelector('.metrica-numero strong').textContent"
        self.assertEqual(self.web.js(numero), "3")
        self.web.js("document.querySelector('.metricas select').focus(); horas = 8; generation += 1; render(true); 0")
        self.web.esperar(numero + " === '8'", "o número novo")
        self.assertTrue(self.web.js("document.activeElement.matches('.metricas select')"), "o foco saiu do filtro")

    def test_falha_na_releitura_aparece_com_a_hora_do_dado_guardado(self):
        self.ir("Ficha de horas")
        self.web.ver("30min capturado", ".ficha-indicadores")
        self.web.js("window.__fetch = window.fetch; window.fetch = () => Promise.reject(new TypeError('Failed to fetch')); generation += 1; render(true); 0")
        self.web.ver("o servidor não respondeu", "#leitura-falhou")
        self.assertRegex(self.web.texto("#leitura-falhou"), r"dados lidos às \d\d:\d\d")
        self.web.ver("30min capturado", ".ficha-indicadores")
        self.ir("Quadro")
        self.assertFalse(self.web.js("!!document.getElementById('leitura-falhou')"))
        self.ir("Ficha de horas")
        self.web.ver("o servidor não respondeu", "#leitura-falhou")
        self.web.js("window.fetch = window.__fetch; render(true); 0")
        self.web.esperar("!document.getElementById('leitura-falhou')", "o aviso sair")

    def test_leitura_comecada_antes_da_mudanca_nao_atende_o_pedido_de_depois(self):
        self.web.js("""(() => { window.soltar = [];
          const pedir = window.fetch;
          window.fetch = (url, options) => url !== '/api/semana?t' ? pedir(url, options)
            : new Promise((resolve) => soltar.push((n) => resolve(new Response(JSON.stringify({ n }))))); })()""")
        self.web.js("window.primeira = api('/api/semana?t'); window.segunda = null; generation += 1; window.segunda = api('/api/semana?t'); 0")
        self.assertEqual(self.web.js("soltar.length"), 2)
        self.web.js("soltar[1](2); soltar[0](1); 0")
        self.web.esperar("screens.get('/api/semana?t').data?.n === 2", "a leitura nova valer")

    def test_leitura_nova_aparece_com_o_foco_num_campo_sem_perder_o_texto(self):
        self.web.js("""(() => { window.feitos = 3; const pedir = window.fetch; setPref("semana.contas", "1");
          window.fetch = async (url, options) => {
            const resposta = await pedir(url, options);
            if (!String(url).startsWith("/api/plano")) return resposta;
            const dados = await resposta.json();
            dados.concluidos = { dias: 7, do_plano: window.feitos, fora_do_plano: 0 };
            return new Response(JSON.stringify(dados));
          }; })()""")
        self.web.js("location.hash = 'semana'; 0")
        self.web.ver("3 do plano", "#conteudo")
        self.web.escrever("[data-focus=conta-nova]", "Trabalho")
        self.web.js("feitos = 8; generation += 1; render(true); 0")
        self.web.ver("8 do plano", "#conteudo")
        self.assertEqual(self.web.js("[document.activeElement.dataset.focus, document.activeElement.value]"), ["conta-nova", "Trabalho"])

    def test_aviso_de_falha_continua_ao_trocar_a_aba_de_materiais_e_sai_sozinho(self):
        self.web.js("location.hash = 'materiais'; 0")
        self.web.esperar("document.getElementById('conteudo').getAttribute('aria-busy') === 'false'", "os materiais")
        self.web.js("window.__fetch = window.fetch; window.fetch = () => Promise.reject(new TypeError('Failed to fetch')); generation += 1; render(true); 0")
        self.web.ver("o servidor não respondeu", "#leitura-falhou")
        self.web.js("document.querySelectorAll('#contexto button')[1].click(); 0")
        time.sleep(0.3)
        self.web.ver("o servidor não respondeu", "#leitura-falhou")
        self.web.js("window.fetch = window.__fetch; 0")  # o servidor volta e ninguém grava
        self.web.esperar("!document.getElementById('leitura-falhou')", "o aviso sair sozinho")

    def test_lembrete_nao_espera_as_entregas_da_tela_agentes(self):
        self.web.js("""(() => { postReminder = async () => ({}); const pedir = api, conversar = chatRequest;
          api = (rota, ...resto) => rota === "/api/lembretes" ? Promise.resolve({ lembretes: structuredClone(window.lista || []) }) : pedir(rota, ...resto);
          chatRequest = (rota, ...resto) => rota === "/api/tela-agentes/entregas" ? new Promise(() => {}) : conversar(rota, ...resto);
          app.equipe = null; location.hash = "agentes"; })()""")
        self.web.esperar("app.view === 'agentes' && app.equipe?.andando", "a tela Agentes ainda lendo")
        self.web.js("window.lista = [{ id: 'a', texto: 'Regar', destino: { tipo: 'maquina', valor: 'qualquer' } }]; refresh(); 0")
        self.web.esperar("document.getElementById('sino-contador').textContent === '1'", "o sino contar")
        self.assertTrue(self.web.js("app.equipe.andando"))

    def test_leitura_feita_durante_a_gravacao_nao_fica_como_atual(self):
        antes, depois = self.web.js("""(async () => {
          let valor = 1, soltar; const pedir = window.fetch;
          window.fetch = (url, options) => url === "/api/semana?t" ? Promise.resolve(new Response(JSON.stringify({ n: valor })))
            : url === "/gravar" ? new Promise((resolve) => { soltar = () => resolve(new Response("{}")); }) : pedir(url, options);
          const gravacao = sendWrite("/gravar", { method: "POST" });
          const antes = (await api("/api/semana?t")).n;
          valor = 2; soltar(); await gravacao;
          return [antes, (await api("/api/semana?t")).n];
        })()""")
        self.assertEqual((antes, depois), (1, 2))

    # Todas
    def test_abrir_tela_nao_repete_pedido_e_a_ja_aberta_aparece_sem_esperar_o_servidor(self):
        self.web.js("window.__pedidos = []; window.__fetch = window.fetch;"
                    "window.fetch = (url, options) => { window.__pedidos.push(String(url)); return window.__fetch(url, options); }")
        pronta = "document.getElementById('conteudo').getAttribute('aria-busy') === 'false'"
        telas = ("metricas", "ficha", "materiais")

        def abrir(tela):
            self.web.js("location.hash = 'quadro'")
            self.web.esperar("document.getElementById('conteudo').dataset.view === 'quadro' && " + pronta, "o quadro")
            self.web.js("location.hash = '%s'" % tela)
            self.web.esperar("document.getElementById('conteudo').dataset.view === '%s'" % tela, "a tela " + tela)
        for tela in telas:
            abrir(tela)
            self.web.esperar(pronta, "o conteúdo de " + tela)
        time.sleep(1)
        pedidos = [url for url in self.web.js("window.__pedidos") if re.match("/api/(metricas|ficha|materiais|estimativa)", url)]
        self.assertEqual(sorted(pedidos), sorted(set(pedidos)), "pedido repetido ao abrir a tela")
        self.web.js("window.__pedidos = []; app.refreshedAt = 0; for (let n = 0; n < 5; n += 1) changedOutside()")
        time.sleep(1)
        self.assertEqual(self.web.js("window.__pedidos.filter((url) => url === '/api/estado').length"), 1,
                         "avisos seguidos de gravação viraram mais de uma releitura")
        self.web.js("window.fetch = () => new Promise(() => {})")  # o servidor não responde mais nada
        for tela in telas:
            abrir(tela)
            self.web.esperar(pronta, "o último conteúdo de " + tela)

    def test_todas_as_telas_abrem_sem_erro_no_computador_e_no_celular(self):
        for largura in (1440, 390):
            self.web.tamanho(largura, 800)
            for tela in self.web.js("Object.keys(VIEWS)"):
                with self.subTest(tela=tela, largura=largura):
                    self.web.js("location.hash = '%s'" % tela)
                    self.web.esperar("app.view === '%s' && document.getElementById('conteudo').getAttribute('aria-busy') === 'false'" % tela, "a tela " + tela)
                    self.assertNotIn("Não foi possível carregar", self.web.texto("#conteudo"))
                    self.assertLessEqual(self.web.js("document.documentElement.scrollWidth"), largura)
        self.web.tamanho(1440)
        self.web.js("location.hash = 'historico'")
        self.web.ver("Tela Conversas aberta", "#conteudo")


if __name__ == "__main__":
    unittest.main()
