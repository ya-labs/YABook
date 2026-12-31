"""Tela Equipe no navegador de verdade, com o servidor de verdade, uma equipe inventada e um catálogo inventado.

    python -m unittest discover -s skills/yabook/tests/telas -p test_equipe.py

`YABOOK_TELAS_IMAGENS=<pasta>` guarda as fotos de cada tamanho e estado.
"""
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from exemplo import Exemplo
from navegador import Navegador, encontrar
from tasks_runtime import agents, agents_screen, decisions, fronts, participations, role_sheet, team

PASSOS = "\n".join("Passo %d: escreva o que mudou na peça e onde guardou." % n for n in range(1, 16))
PORQUE = ("# Jardineiro\n\n- **Entra quando:** há planta nova.\n- **Não faz:** poda grande.\n\n### Por que existe\n\nA horta secou duas vezes.\n\n"
          "### Como foi testado\n\n| Canteiro | Resultado |\n|---|---|\n| Norte | brotou |\n\n```markdown\n## Isto é exemplo\n```\n")


def cargo(nome, categoria, frase, texto="", porque=None, estado="ativo", ganho="Menos trabalho repetido."):
    """No formato de `role_sheet.catalogo()` (#1156)."""
    return dict(cargo=nome, icone="", frase=frase, texto=texto, ganho=ganho, categoria=categoria, chat=categoria == "fixo", ajudante=categoria != "fixo",
                disponivel=estado == "ativo", estado=estado, porque=porque)


CATALOGO = [
    cargo("Orquestrador", "fixo", "Conversa com você e passa o trabalho à frente certa.", "Papel deste chat: Orquestrador.\n- Faz: conversa com a pessoa.\n- Não faz: programar."),
    cargo("Coordenador", "fixo", "Planeja a frente e aprova o trabalho dela.", "- Faz: planeja a frente.\n- Não faz: editar código.", "Uma frase só."),
    cargo("Desenvolvedor", "fixo", "Faz a tarefa inteira, com testes.", "- Faz: a tarefa inteira.\n- Ao terminar: avisa o coordenador."),
    cargo("Desenhista de telas", "fixo", "Desenha as telas novas e as refeitas.", "Veja a tela pronta.\n" + PASSOS, PORQUE),
    cargo("Cliente YABook", "fixo", "Usa o YABook num projeto e aponta o que incomoda.", "", "### A ideia\n\nUsar de verdade.", "pausado"),
    cargo("Revisor", "descartável", "Revisa sem saber quem fez.", "Leia a mudança inteira.\nDiga se dá para juntar."),
    cargo("Pesquisador", "descartável", "Acha um fato que se encontra lendo.", "Só leitura."),
    cargo("Analista de gravações", "descartável", "Tira um número das gravações.", "Só números."),
    cargo("Conferente de documentação", "descartável", "Confere na documentação oficial."),
    cargo("Desenhista ajudante", "descartável", "Desenha uma tela, entrega e sai.", estado="previsto", ganho="Pedir uma tela sem desenhista fixo."),
]
FRENTES = [("Memória", "verde", 2), ("Agentes", "rosa", 1), ("Tasks", "azul", 2), ("Plugin", "roxo", 1), ("Produto", "cinza", 1), ("Rotinas", "ciano", 1), ("Docs", "branco", 1),
           ("Fluxo Git", "vermelho", 1), ("Métricas", "marrom", 0), ("Design", "laranja", 0), ("Projetos", "amarelo", 1), ("IA", "preto", 0)]
CATALOGO_DE_VERDADE = role_sheet.catalogo  # os testes trocam a função pelos cargos inventados
TAMANHOS = ((1920, 1080), (1650, 945), (1440, 900), (1366, 630))
DOC = "document.getElementById('eq-doc-titulo')"
FOCO = "document.activeElement.dataset.origem"
TOPOS = "[...document.querySelectorAll('.eq-cargos h3')].map((no) => no.firstChild.textContent)"
# O que passa da caixa, palavra que parte, rolagem lateral e o pior contraste de texto e de ícone.
MEDIR = """(() => {
  const cv = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  const px = (cores) => { cv.fillStyle = "black"; cv.fillRect(0, 0, 1, 1); for (const cor of cores) { cv.fillStyle = cor; cv.fillRect(0, 0, 1, 1); } return [...cv.getImageData(0, 0, 1, 1).data].slice(0, 3); };
  const lum = (cor) => { const [r, g, b] = cor.map((v) => (v /= 255) <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * g + .0722 * b; };
  const fundo = (no) => { const lista = []; for (; no; no = no.parentElement) lista.unshift(getComputedStyle(no).backgroundColor); return lista; };
  const vazou = [], pior = { texto: [99], icone: [99] };
  for (const no of document.querySelectorAll(".eq *")) {
    if (!no.checkVisibility() || no.closest("svg")) continue;
    if (no.clientWidth && no.scrollWidth > no.clientWidth + 1 && no.tagName !== "SMALL") vazou.push(no.className + ":" + no.textContent.trim().slice(0, 40));
    const texto = [...no.childNodes].some((filho) => filho.nodeType === 3 && filho.data.trim()), icone = no.matches(".eq-ic, .agt-icone");
    if (!texto && !icone) continue;
    const base = fundo(no), a = lum(px(base)), b = lum(px([...base, getComputedStyle(no).color])), razao = (Math.max(a, b) + .05) / (Math.min(a, b) + .05), qual = icone ? "icone" : "texto";
    if (razao < pior[qual][0]) pior[qual] = [Math.round(razao * 100) / 100, no.className + ":" + no.textContent.slice(0, 20)];
  }
  const partidas = [...document.querySelectorAll(".eq-ca b, .eq-pe b, .eq-nome")].filter((no) => no.textContent.split(" ").some((palavra) => {
    const prova = document.createElement("span"); prova.style.cssText = "position:absolute;white-space:nowrap"; prova.textContent = palavra; no.append(prova);
    const largura = prova.offsetWidth; prova.remove(); return largura > no.getBoundingClientRect().width + .5; })).map((no) => no.textContent);
  const main = document.getElementById("conteudo"), cartoes = [...document.querySelectorAll(".eq-co")];
  return { vazou, partidas, pior, lateral: main.scrollWidth > main.clientWidth, inteiros: cartoes.filter((no) => no.getBoundingClientRect().bottom <= innerHeight).length, cartoes: cartoes.length,
    alvo: Math.min(...[...document.querySelectorAll(".eq button")].map((no) => no.getBoundingClientRect().height)) };
})()"""


class Equipe(Exemplo):
    """O quadro de exemplo com doze coordenadores, a equipe deles e um Orquestrador."""
    cheia = True
    duas = False  # parte da equipe com chats em outra máquina

    def cards(self):
        super().cards()
        agents_screen._lists.clear()
        if not self.cheia:
            return
        fronts.define(self.base, "Loja", color="azul-quadrado")  # a frente do quadro de exemplo, sem coordenador
        novo = lambda: agents.create(self.base, "claude", "casa", "conversa-%d" % len(agents.all_agents(self.base)), None)
        for nome, cor, desenvolvedores in FRENTES:
            fronts.define(self.base, "+" + nome, agent=agents.reference(novo()), color=cor)
            for _ in range(desenvolvedores):
                team.give(self.base, novo(), "desenvolvedor", "coordenador", title="Conversa", front_name="+" + nome)
        for nome in ("+Tasks", "+Design"):
            team.give(self.base, novo(), "desenhista", "coordenador", title="Conversa", front_name=nome)
        team.give(self.base, novo(), "desenvolvedor", "coordenador", title="Conversa")  # sem coordenador
        novo()  # agente antigo, sem cargo e sem trabalhar: não é da equipe
        for n, nome in enumerate(["Revisor"] * 12 + ["Pesquisador"]):
            participations._put(self.base.root, "casa", [dict(tool_use_id="uso-%d" % n, cargo=nome, comeco="2026-01-05T10:00:00-03:00", fim="2026-01-05T10:10:00-03:00")])

        if self.duas:
            self.outra_maquina()

    def outra_maquina(self):
        """Memória tem um desenvolvedor lá; Métricas e Design ficam lá; o coordenador do Tasks tem chat nas duas; o solto não tem máquina."""
        numero = {frente["nome"]: int(frente["agente"][1:].split("@")[0]) for frente in fronts.listing(self.base) if frente["agente"]}
        la = {numero["+Memória"] + 1, numero["+Métricas"], numero["+Design"]}
        for data in agents.all_agents(self.base):
            papel = data.get("equipe") or {}
            if data["numero"] in la:
                data["chats"][0]["maquina"] = "trabalho"
            elif data["numero"] == numero["+Tasks"]:
                data["chats"].append(dict(data["chats"][0], maquina="trabalho", conversa="conversa-do-outro-lado"))
            elif papel.get("cargo") and not papel.get("frente"):
                data["chats"][0]["maquina"] = data["maquina"] = ""
            else:
                continue
            agents.save(self.base, data)
        for n in range(3):
            participations._put(self.base.root, "trabalho", [dict(tool_use_id="la-%d" % n, cargo="Revisor", comeco="2026-01-05T10:00:00-03:00", fim="2026-01-05T10:10:00-03:00")])

    def conversas(self):
        super().conversas()
        conversa = "99999999-1111-4111-8111-111111111111"
        pasta = self.casa / "app/claude-code-sessions/a/b"
        pasta.mkdir(parents=True)
        if self.cheia:
            (pasta / "local_1.json").write_text(json.dumps(dict(cliSessionId=conversa, title="\U0001F9ED $90 · Orquestrador", originCwd=str(self.casa / "YABook"))), encoding="utf-8")
            (self.casa / ".claude/projects/exemplo" / (conversa + ".jsonl")).write_text("{}\n", encoding="utf-8")


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class TelaEquipeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = Navegador(1650, 945)
        cls.addClassCleanup(cls.web.fechar)
        cls.fotos = os.environ.get("YABOOK_TELAS_IMAGENS")

    def setUp(self):
        self.catalogo = [dict(item) for item in CATALOGO]
        self.trocar(role_sheet, "catalogo", lambda: self.catalogo, create=True)
        self.base = None

    def tearDown(self):
        if not self._outcome.success:
            destino = Path(self.fotos or tempfile.mkdtemp(prefix="yabook-telas-falha-")) / ("falha-%s.png" % self._testMethodName)
            self.web.imagem(destino)
            print("\nImagem da falha: %s" % destino)

    def trocar(self, *args, **kwargs):
        item = patch.object(*args, **kwargs)
        item.start()
        self.addCleanup(item.stop)

    def abrir(self, tamanho=(1650, 945), tema="dark", esperar=".eq-co", cheia=True, paleta="indigo", erros=False, duas=False):
        if not self.base:
            base = Equipe()
            base.cheia, base.duas = cheia, duas
            self.trocar(decisions, "_app_folders", lambda *_: [base.casa / "app"])
            self.base = base.__enter__()
            self.addCleanup(base.__exit__, None, None, None)
            self.addCleanup(self.web.abrir, "about:blank")
        self.web.tamanho(*tamanho)
        self.web.erros.clear()
        self.web.abrir(self.base.url)
        self.web.js("localStorage.clear(); localStorage['yabook.tema'] = %s; localStorage['yabook.paleta'] = %s" % (json.dumps(tema), json.dumps(paleta)))
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url + "#equipe")
        self.web.esperar("document.querySelector(%s)" % json.dumps(esperar), esperar + " aparecer")
        if not erros:
            self.addCleanup(lambda: self.assertEqual(self.web.erros, [], "o navegador registrou erros"))

    def quieta(self):
        self.web.esperar("document.getAnimations().every((item) => item.playState !== 'running' || item.effect.getTiming().iterations === Infinity)", "o movimento terminar")

    def foto(self, nome):
        if self.fotos:
            self.quieta()
            self.web.imagem(Path(self.fotos) / (nome + ".png"))

    def passar(self, seletor):
        self.web._mouse("mouseMoved", *self.web._ponto(seletor, None))
        self.quieta()

    def conferir(self, onde):
        self.quieta()
        medida = self.web.js(MEDIR)
        self.assertEqual((medida["vazou"], medida["partidas"], medida["lateral"]), ([], [], False), onde)
        self.assertGreaterEqual(medida["pior"]["texto"][0], 4.5, "%s: %s" % (onde, medida["pior"]))
        self.assertGreaterEqual(medida["pior"]["icone"][0], 3, "%s: %s" % (onde, medida["pior"]))
        self.assertGreaterEqual(medida["alvo"], 34, onde)
        return medida

    # Tamanhos, temas e paletas
    def tamanhos(self, tema):
        for largura, altura in TAMANHOS:
            nome = "%d-%s" % (largura, "escuro" if tema == "dark" else "claro")
            with self.subTest(nome):
                self.abrir((largura, altura), tema)
                medida = self.conferir(nome)
                self.assertEqual(medida["cartoes"], 13)
                if altura > 630:
                    self.assertGreaterEqual(medida["inteiros"], 12)
                self.foto(nome + "-equipe")
                self.web.clicar(".eq-ca", "Desenhista de telas")
                self.web.esperar(DOC, "o documento abrir")
                self.conferir(nome + " documento")
                self.foto(nome + "-documento")

    def test_quatro_tamanhos_no_escuro(self):
        self.tamanhos("dark")

    def test_quatro_tamanhos_no_claro(self):
        self.tamanhos("light")

    def test_paletas(self):
        self.abrir()
        for paleta in self.web.js("PALETTES.map(([id]) => id)"):
            for tema in ("dark", "light"):
                with self.subTest(paleta=paleta, tema=tema):
                    self.web.js("(() => { document.documentElement.dataset.palette = %s; document.documentElement.dataset.theme = %s; })()" % (json.dumps(paleta), json.dumps(tema)))
                    self.conferir("%s %s" % (paleta, tema))

    # Conteúdo
    def test_numeros_equipe_e_cargos(self):
        self.abrir()
        self.assertEqual(self.web.texto(".eq-conta"), "12 coordenadores 13 na equipe deles 1 cargo falta")
        cartoes = self.web.js("Object.fromEntries([...document.querySelectorAll('.eq-co')].map((no) => [no.querySelector('.eq-nome').textContent, [...no.querySelectorAll('li')].map((li) => li.querySelector('b')?.textContent || li.textContent)]))")
        self.assertEqual(cartoes["Tasks"], ["Desenvolvedor", "Desenvolvedor", "Desenhista de telas"])
        self.assertEqual((cartoes["Métricas"], cartoes["Design"], cartoes["Sem coordenador"]), (["Trabalha sozinho"], ["Desenhista de telas"], ["Desenvolvedor"]))
        self.assertIn("Orquestrador", self.web.texto(".eq-orq"))
        self.assertEqual(self.web.js(TOPOS), ["Faltam na sua equipe", "Fixos", "Descartáveis"])
        notas = self.web.js("Object.fromEntries([...document.querySelectorAll('.eq-ca')].map((no) => [no.dataset.cargo, no.querySelector('.eq-num')?.textContent]))")
        self.assertEqual(notas, {"Desenhista ajudante": "ainda não existe", "Orquestrador": "1 na equipe", "Coordenador": "12 na equipe", "Desenvolvedor": "12 na equipe", "Desenhista de telas": "2 na equipe",
                                 "Cliente YABook": "pausado", "Revisor": "12 usos", "Pesquisador": "1 uso", "Analista de gravações": "sem uso gravado", "Conferente de documentação": "sem uso gravado"})
        inteiro = self.web.texto("body").lower()
        for proibido in ("esperando você", "espera você", "entregas,"):
            self.assertNotIn(proibido, self.web.texto(".eq").lower())
        self.assertNotIn("parado", self.web.texto(".eq").lower())
        self.assertIn("equipe", inteiro)

    # Filtro por máquina
    MAQUINAS = "[...document.querySelectorAll('.eq .contexto-opcao')].map((no) => [no.textContent, no.getAttribute('aria-pressed')])"
    CARTOES = "[...document.querySelectorAll('.eq-nome')].map((no) => no.textContent)"
    NOTAS = "Object.fromEntries([...document.querySelectorAll('.eq-ca')].map((no) => [no.dataset.cargo, no.querySelector('.eq-num')?.textContent]))"

    def test_com_uma_maquina_so_nao_ha_seletor(self):
        self.abrir()
        self.assertEqual(self.web.js(self.MAQUINAS), [])

    def test_filtro_por_maquina_vale_para_a_tela_inteira(self):
        self.abrir(duas=True)
        self.assertEqual(self.web.js(self.MAQUINAS), [["Todos", "true"], ["Casa", "false"], ["Trabalho", "false"]])
        self.assertEqual(self.web.texto(".eq-conta"), "12 coordenadores 13 na equipe deles 1 cargo falta")
        self.assertEqual((self.web.js(self.NOTAS)["Revisor"], self.web.js("document.querySelectorAll('.eq-fora').length")), ("15 usos", 0))
        self.web.clicar(".eq .contexto-opcao", "Trabalho")
        self.assertEqual(self.web.js(self.MAQUINAS), [["Todos", "false"], ["Casa", "false"], ["Trabalho", "true"]])
        self.assertEqual(self.web.js(self.CARTOES), ["Memória", "Tasks", "Métricas", "Design"])
        self.assertEqual(self.web.js("[...document.querySelectorAll('.eq-co')].map((no) => [/· Casa/.test(no.querySelector('.eq-num').textContent), no.querySelector('.eq-equipe').children.length, no.querySelector('.eq-so')?.textContent || ''])"),
                         [[True, 1, ""], [False, 1, "Sem equipe nesta máquina"], [False, 1, "Trabalha sozinho"], [False, 1, "Sem equipe nesta máquina"]])
        self.assertEqual(self.web.texto(".eq-conta"), "3 coordenadores 1 na equipe deles 3 cargos faltam")  # Memória é de Casa e só dá nome ao grupo
        self.assertEqual(self.web.texto(".eq-fora"), "1 agente sem máquina registrada ficou de fora.")
        self.assertEqual(self.web.js(TOPOS)[0], "Faltam na máquina Trabalho")
        notas = self.web.js(self.NOTAS)
        self.assertEqual((notas["Orquestrador"], notas["Coordenador"], notas["Desenvolvedor"], notas["Desenhista de telas"], notas["Revisor"], notas["Pesquisador"]),
                         ("ninguém ocupa", "3 na equipe", "1 na equipe", "ninguém ocupa", "3 usos", "sem uso gravado"))
        self.web.clicar(".eq-ca", "Coordenador")
        self.assertIn("Tasks, Métricas, Design", self.web.texto(".eq-fatos"))
        self.web.clicar(".eq .contexto-opcao", "Casa")  # também com um cargo aberto
        self.assertNotIn("Métricas", self.web.texto(".eq-fatos"))
        self.web.clicar(".eq-volta")
        self.assertEqual(self.web.texto(".eq-conta"), "10 coordenadores 12 na equipe deles 1 cargo falta")
        self.assertEqual((self.web.js(self.NOTAS)["Revisor"], self.web.js(self.NOTAS)["Orquestrador"]), ("12 usos", "1 na equipe"))
        self.assertIn("Tasks", self.web.js(self.CARTOES))  # com chats nas duas, aparece nas duas

    def test_filtro_pelo_teclado_fica_lembrado(self):
        self.abrir(duas=True)
        self.assertEqual(self.web.js("[document.querySelector('.eq .contexto').getAttribute('role'), document.querySelector('.eq .contexto').getAttribute('aria-label')]"), ["group", "Máquina"])
        self.web.js("document.getElementById('conteudo').focus()")
        for _ in range(3):
            self.web.tecla("Tab")
        self.web.tecla("Enter")
        self.assertEqual(self.web.js("[document.activeElement.textContent, document.activeElement.getAttribute('aria-pressed')]"), ["Trabalho", "true"])
        self.web.abrir("about:blank")
        self.web.abrir(self.base.url + "#equipe")
        self.web.esperar("document.querySelector('.eq-co')", "a tela voltar")
        self.assertEqual(self.web.js(self.CARTOES), ["Memória", "Tasks", "Métricas", "Design"])
        self.web.js("localStorage['yabook.equipe.maquina'] = 'outra-que-saiu'; Equipe.render(); 0")  # escolha que a equipe não tem mais
        self.assertEqual(self.web.js(self.MAQUINAS)[0], ["Todos", "true"])

    def filtro_cabe(self, tema):
        for largura, altura in ((1920, 1080), (1366, 630), (900, 800)):
            nome = "%d-%s" % (largura, "escuro" if tema == "dark" else "claro")
            with self.subTest(nome):
                self.abrir((largura, altura), tema, duas=True)
                for opcao in ("Todos", "Casa", "Trabalho"):
                    self.web.clicar(".eq .contexto-opcao", opcao)
                    self.conferir(nome + " " + opcao)
                    self.foto(nome + "-filtro-" + opcao.lower())

    def test_filtro_cabe_no_escuro(self):
        self.filtro_cabe("dark")

    def test_filtro_cabe_no_claro(self):
        self.filtro_cabe("light")

    def test_menu_fica_em_mais_telas(self):
        self.abrir()
        self.web.js("location.hash = 'quadro'")
        self.web.ver("Trocar a vitrine")
        self.assertFalse(self.web.js("app.menu.buttons.equipe.checkVisibility()"))
        self.web.clicar(".nav-mais")
        self.web.clicar(".nav-grupo[aria-label='Mais telas'] .nav-item", "Equipe")
        self.web.esperar("document.querySelector('.eq-co')", "a tela abrir pelo menu")
        self.assertTrue(self.web.js("document.querySelector('.filtro').hidden"))

    # Mouse, teclado, Esc e volta do foco
    def test_apontar_para_um_cargo_acende_quem_o_ocupa(self):
        self.abrir()
        estado = "[document.querySelectorAll('.eq-pe.aceso').length, document.querySelectorAll('.eq-co.fora').length]"
        self.passar(".eq-ca[data-cargo='Desenhista de telas']")
        self.assertEqual(self.web.js(estado), [2, 11])
        self.assertEqual(self.web.js("getComputedStyle(document.querySelector('.eq-co.fora')).opacity"), "0.3")
        self.foto("1650-escuro-apontar")
        for nome in ("Coordenador", "Revisor", "Cliente YABook"):
            self.passar(".eq-ca[data-cargo='%s']" % nome)
            self.assertEqual(self.web.js("[...%s, Boolean(document.querySelector('.filtra'))]" % estado), [0, 0, False], nome)
        self.web._mouse("mouseMoved", 5, 5)
        self.assertEqual(self.web.js("document.querySelectorAll('.aceso').length"), 0)

    def test_clique_abre_troca_e_volta_com_a_rolagem_e_o_foco(self):
        self.abrir((1366, 630))
        self.web.js("document.getElementById('conteudo').scrollTop = 240")
        antes = self.web.js("document.getElementById('conteudo').scrollTop")
        self.assertGreater(antes, 100)
        self.web.clicar(".eq-ca", "Revisor")
        self.assertEqual(self.web.js("[%s.textContent, document.activeElement.id, document.getElementById('conteudo').scrollTop, document.querySelector('.eq-ca[aria-pressed=true]').dataset.cargo]" % DOC), ["Revisor", "eq-doc-titulo", 0, "Revisor"])
        self.passar(".eq-ca[data-cargo='Desenvolvedor']")
        self.assertFalse(self.web.js("Boolean(document.querySelector('.filtra, .fora'))"))
        self.web.clicar(".eq-ca", "Pesquisador")
        self.assertEqual(self.web.js(DOC + ".textContent"), "Pesquisador")
        self.web.clicar(".eq-volta")
        self.assertEqual(self.web.js("[%s, document.getElementById('conteudo').scrollTop, Boolean(document.querySelector('.filtra'))]" % FOCO), ["cPesquisador", antes, False])
        self.web.clicar(".eq-ca", "Pesquisador")
        self.web.clicar(".eq-ca", "Pesquisador")  # de novo no mesmo cargo
        self.assertEqual(self.web.js("[Boolean(%s), %s]" % (DOC, FOCO)), [False, "cPesquisador"])

    def test_teclado(self):
        self.abrir()
        self.web.js("document.getElementById('conteudo').focus()")
        self.web.tecla("Tab")
        self.assertTrue(self.web.js(FOCO).startswith("oorq"))
        self.web.tecla("Tab")
        self.assertEqual(self.web.js("[document.activeElement.dataset.cargo, document.querySelectorAll('.eq-pe.aceso').length]"), ["Desenvolvedor", 12])
        origem = self.web.js(FOCO)
        self.web.tecla("Enter")
        self.assertEqual(self.web.js("[%s.textContent, document.activeElement.id]" % DOC), ["Desenvolvedor", "eq-doc-titulo"])
        self.web.tecla("Escape")
        self.assertEqual(self.web.js("[Boolean(%s), %s]" % (DOC, FOCO)), [False, origem])
        self.web.tecla("Escape")  # sem documento aberto, Esc não faz nada
        self.assertEqual(self.web.js("location.hash"), "#equipe")

    def test_esc_fecha_primeiro_o_que_esta_por_cima(self):
        self.abrir()
        self.web.clicar(".eq-ca", "Revisor")
        self.web.clicar("#ajuda")
        self.web.esperar("!document.getElementById('painel').hidden", "a ajuda abrir")
        self.web.tecla("Escape")
        self.web.esperar("document.getElementById('painel').hidden", "a ajuda fechar")
        self.assertTrue(self.web.js("Boolean(%s)" % DOC))
        self.web.tecla("Escape")
        self.assertFalse(self.web.js("Boolean(%s)" % DOC))

    # Documento
    def test_documento_completo(self):
        self.abrir()
        self.web.clicar(".eq-ca", "Desenhista de telas")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.eq-texto > h2, .eq-texto > .eq-tras h2')].map((no) => no.textContent)"), ["O que ele lê", "Por trás do cargo"])
        lido = self.web.texto(".eq-texto")
        for linha in ("Veja a tela pronta.", *PASSOS.split("\n")):
            self.assertIn(linha, lido)
        self.assertIn("Quem ocupa", self.web.texto(".eq-fatos"))
        self.assertNotIn("Como está indo", self.web.texto(".eq-doc"))
        partes = "[...document.querySelectorAll('.eq-texto details')].map((no) => [no.querySelector('b').textContent, no.open])"
        self.assertEqual(self.web.js(partes), [["Ficha do cargo", False], ["Por que existe", False], ["Como foi testado", False]])
        self.web.clicar(".eq-texto summary", "Por que existe")
        self.web.ver("A horta secou duas vezes.", ".eq-texto details[open]")
        self.web.clicar(".eq-tudo")
        self.assertEqual(self.web.js(partes), [["Ficha do cargo", True], ["Por que existe", True], ["Como foi testado", True]])
        self.assertIn("## Isto é exemplo", self.web.texto(".eq-texto pre"))
        self.conferir("tudo aberto")
        self.foto("1650-escuro-documento-aberto")
        self.web.js("document.getElementById('conteudo').scrollTop = 900")
        self.assertTrue(self.web.js("['.eq-volta', '.eq-cargos'].every((alvo) => { const caixa = document.querySelector(alvo).getBoundingClientRect(); return caixa.top >= 0 && caixa.bottom <= innerHeight; })"))
        self.web.clicar(".eq-texto summary", "Por que existe")
        self.web.esperar("document.querySelector('.eq-tudo').textContent === 'Abrir tudo'", "o botão acompanhar")
        self.web.js("Equipe.render()")  # uma leitura nova não reabre nem fecha o que a pessoa escolheu
        self.assertEqual(self.web.js(partes), [["Ficha do cargo", True], ["Por que existe", False], ["Como foi testado", True]])
        self.web.clicar(".eq-tudo")
        self.assertEqual(self.web.js("[document.querySelectorAll('.eq-texto details[open]').length, document.querySelector('.eq-tudo').textContent]"), [3, "Fechar tudo"])

    def test_o_que_o_chat_le_ja_sao_os_rotulos(self):
        self.abrir()
        self.web.clicar(".eq-ca", "Coordenador")
        self.assertNotIn("O que ele lê", self.web.texto(".eq-doc"))
        self.assertIn("Memória, Agentes, Tasks", self.web.texto(".eq-fatos"))
        self.web.clicar(".eq-ca", "Orquestrador")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.eq-texto dt')].map((no) => no.textContent)"), ["Faz", "Não faz"])
        self.assertNotIn("Por trás do cargo", self.web.texto(".eq-doc"))  # sem o arquivo local

    def test_cargo_que_falta_pausado_e_sem_documento(self):
        self.abrir()
        self.web.clicar(".eq-ca", "Desenhista ajudante")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.eq-texto dt')].map((no) => no.textContent)"), ["O que faz", "O que você ganha"])
        self.assertIn("O YABook ainda não tem", self.web.texto(".eq-fatos"))
        self.foto("1650-escuro-falta")
        self.web.clicar(".eq-ca", "Cliente YABook")
        self.assertIn("Pausado", self.web.texto(".eq-fatos"))
        self.assertEqual(self.web.texto(".eq-tras h2"), "Documento")
        self.web.clicar(".eq-ca", "Conferente de documentação")
        self.assertEqual(self.web.texto(".eq-texto"), "Este cargo ainda não tem documento.")
        self.foto("1650-escuro-sem-documento")

    def test_html_do_texto_nao_vira_pagina(self):
        self.catalogo[5]["texto"] = "Leia <img src=x onerror=\"window.furou = 1\"> e siga."
        self.abrir()
        self.web.clicar(".eq-ca", "Revisor")
        self.assertIn("<img src=x", self.web.texto(".eq-texto"))
        self.assertIsNone(self.web.js("window.furou"))

    # Leitura de novo
    DEPRESSA = """(() => { const [espera, pedir] = [window.setTimeout, window.fetch]; window.pedidos = 0;
      window.setTimeout = (faz, ms, ...resto) => espera(faz, ms / 20, ...resto);
      window.fetch = (...pedido) => { if (String(pedido[0]).includes("/api/equipe")) window.pedidos += 1; return pedir(...pedido); }; })()"""

    def test_cargo_dado_com_a_tela_aberta_aparece(self):
        self.abrir()
        self.web.js(self.DEPRESSA)
        antigo = max(agents.all_agents(self.base.base), key=lambda item: item["numero"])  # o último, sem cargo
        team.give(self.base.base, antigo, "desenhista", "coordenador", title="Conversa", front_name="+Memória")
        self.web.esperar("[...document.querySelectorAll('.eq-co')].find((no) => no.querySelector('.eq-nome').textContent === 'Memória').querySelectorAll('.eq-pe').length === 3", "o cargo novo chegar", 30)

    def test_aviso_logo_depois_da_leitura_nao_se_perde_e_o_relogio_para_fora_da_tela(self):
        self.abrir()
        self.web.esperar("document.querySelectorAll('.eq-ca').length === 10", "a leitura terminar")
        self.web.js(self.DEPRESSA)
        self.web.js("Equipe.render()")
        self.assertEqual(self.web.js("window.pedidos"), 0)  # leitura recente: espera a vez
        self.web.esperar("window.pedidos >= 2", "o aviso e depois o relógio relerem", 30)
        self.web.js("location.hash = 'quadro'")
        self.web.ver("Trocar a vitrine")
        self.web.js("new Promise((pronto) => setTimeout(pronto, 10000))")
        antes = self.web.js("window.pedidos")
        self.web.js("new Promise((pronto) => setTimeout(pronto, 60000))")  # três segundos, mais que uma volta do relógio
        self.assertEqual(self.web.js("window.pedidos"), antes)

    # Estados
    def test_carregando(self):
        espera = threading.Event()
        self.addCleanup(espera.set)
        original = agents_screen.cards

        def lenta(*args, **kwargs):
            espera.wait(20)
            return original(*args, **kwargs)
        self.trocar(agents_screen, "cards", lenta)
        self.abrir(esperar=".eq-lendo")
        self.assertEqual((self.web.texto(".eq-principal"), self.web.js("document.querySelectorAll('.eq-osso').length")), ("Lendo a equipe…", 8))
        self.foto("1650-escuro-carregando")
        espera.set()
        self.web.esperar("document.querySelectorAll('.eq-co').length === 13", "a equipe chegar")

    def test_equipe_vazia(self):
        self.abrir(esperar=".eq-aviso", cheia=False)
        self.web.ver("Sua equipe ainda está vazia")
        self.web.ver("YABook assume coordenador do +Nome")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.eq-cargos section')][0].querySelectorAll('.eq-ca').length"), 5)
        self.conferir("vazia")
        self.foto("1650-escuro-vazia")

    def test_falha_de_leitura_e_tentar_de_novo(self):
        falhas = [True, True]
        original = agents_screen.cards

        def quebrada(*args, **kwargs):
            if falhas:
                falhas.pop()
                raise ValueError("leitura de exemplo falhou")
            return original(*args, **kwargs)
        self.trocar(agents_screen, "cards", quebrada)
        self.abrir(esperar=".eq-acao", erros=True)
        self.web.ver("Não consegui ler a equipe")
        self.assertEqual(self.web.js("[...document.querySelectorAll('.eq-ca')].filter((no) => /na equipe|ninguém/.test(no.textContent)).length"), 0)
        self.assertEqual(self.web.js(TOPOS)[0], "Faltam na sua equipe")
        self.conferir("falha")
        self.foto("1650-escuro-falha")
        self.web.clicar(".eq-ca", "Revisor")
        self.assertEqual(self.web.js(DOC + ".textContent"), "Revisor")
        self.web.clicar(".eq-volta")
        self.web.clicar(".eq-acao")
        self.web.esperar("document.activeElement.matches('.eq-acao')", "falhar de novo e devolver o foco ao botão")
        self.web.clicar(".eq-acao")
        self.web.esperar("document.querySelectorAll('.eq-co').length === 13", "a equipe chegar")

    def test_nada_falta(self):
        self.catalogo = [item for item in self.catalogo if item["estado"] != "previsto"]
        self.abrir()
        self.assertEqual(self.web.js(TOPOS), ["Fixos", "Descartáveis"])
        self.assertIn("0 cargos faltam", self.web.texto(".eq-conta"))
        self.foto("1650-escuro-nada-falta")

    def test_sem_catalogo_nesta_versao(self):
        del role_sheet.catalogo
        self.addCleanup(setattr, role_sheet, "catalogo", None)
        self.abrir()
        self.web.ver("O catálogo de cargos ainda não está nesta versão do YABook.", ".eq-cargos")
        self.assertEqual(self.web.js("[document.querySelectorAll('.eq-co').length, document.querySelectorAll('.eq-ca').length, document.querySelectorAll('.eq button').length]"), [13, 0, 0])
        self.assertEqual(self.web.texto(".eq-conta"), "12 coordenadores 13 na equipe deles")
        self.assertIn("Desenhista de telas", self.web.texto(".eq-grade"))
        self.foto("1650-escuro-sem-catalogo")
        self.assertTrue(self.web.js("app.menu.buttons.equipe.checkVisibility()"))  # aberta pelo endereço, continua no menu
        self.web.js("location.hash = 'quadro'")
        self.web.ver("Trocar a vitrine")
        self.assertFalse(self.web.js("app.menu.buttons.equipe.checkVisibility()"))
        self.assertNotIn("equipe", self.web.js("menuOrder()"))

    def test_catalogo_de_verdade_cabe_na_tela(self):
        """Os cargos que o YABook entrega, com um "Por trás do cargo" inventado no lugar do arquivo deste computador."""
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        local = Path(pasta.name) / "cargos-porque.md"
        local.write_text("## Crítico\n\nA horta secou duas vezes.\n", encoding="utf-8")
        self.trocar(role_sheet, "why_path", lambda: local)
        self.catalogo = CATALOGO_DE_VERDADE()
        for tamanho in ((1650, 945), (1366, 630)):
            self.abrir(tamanho)
            self.assertEqual(self.web.js("document.querySelectorAll('.eq-ca').length"), len(self.catalogo))
            self.conferir("catálogo de verdade %d" % tamanho[0])
            self.foto("%d-escuro-catalogo-de-verdade" % tamanho[0])
            for item in self.catalogo:
                self.web.clicar(".eq-ca[data-cargo=%s]" % json.dumps(item["cargo"], ensure_ascii=False))
                self.web.esperar("%s?.textContent === %s" % (DOC, json.dumps(item["cargo"])), "o documento de " + item["cargo"])
                self.conferir("%s %d" % (item["cargo"], tamanho[0]))
                self.assertEqual("A horta secou duas vezes." in self.web.texto(".eq-doc"), item["cargo"] == "Crítico")

    def test_catalogo_que_falha_nao_esconde_a_equipe(self):
        self.trocar(role_sheet, "catalogo", lambda: 1 / 0)
        self.abrir()
        self.web.ver("Não consegui ler os cargos.", ".eq-cargos")
        self.assertEqual(self.web.js("document.querySelectorAll('.eq-co').length"), 13)
        self.trocar(role_sheet, "catalogo", lambda: self.catalogo)
        self.web.clicar(".eq-cargos .eq-link")
        self.web.esperar("document.querySelectorAll('.eq-ca').length === 10", "os cargos chegarem")


if __name__ == "__main__":
    unittest.main()
