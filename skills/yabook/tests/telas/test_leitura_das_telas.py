"""Toda tela do menu avisa quando a leitura falhou ou envelheceu (ERRO-001).

    python -m unittest discover -s skills/yabook/tests/telas -p test_leitura_das_telas.py

As telas vêm do menu da página, e as leituras de cada uma, dos pedidos que ela faz ao abrir: tela nova entra sozinha.
Uma tela que abre sem dado nenhum não prova nada: o teste pede que `Base` ganhe um exemplo para ela.
"""
import base64
import json
import re
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_equipe import CATALOGO, Equipe  # primeiro: põe o código e os testes da skill no caminho
import docs_inventados
from exemplo import dia
from fila_falsa import EXAMPLE, FakeQueue
from navegador import Navegador, encontrar
from tasks_runtime import decisions, duels, notes, role_sheet, server, work_queue
from test_testes import Duelos

ERRO = "ERRO-001"  # lido por programa: o erro que este arquivo impede de voltar
PRIMEIRA = "1. a primeira leitura falhou"
FALHOU = "1. a leitura falhou"
CONTINUOU = "1. a leitura continuou falhando"
VOLTOU = "2. a aba voltou"
PARTE = "3. uma parte falhou"
SERVIDOR = "4. o número passou do prazo (o servidor diz)"
RELOGIO = "4. o número passou do prazo (a tela parada)"
LIGACAO = "4. o número passou do prazo (os avisos do servidor se perderam)"
VALIDADE = "4. nenhuma leitura conferida"
# (tela, ponto): (motivo, a expressão da falha inteira que se espera). O ponto continua sendo conferido: outra falha reprova, e nenhuma também,
# porque aí a exceção deixou de valer.
EXCECOES = {
    ("prazos", CONTINUOU): ("defeito conhecido: o Calendário para na terceira tentativa, como test_calendario pede, e só volta com a aba, um clique ou uma mudança no quadro",
                            "desistiu de tentar: /api/calendario"),
    ("semana", CONTINUOU): ("defeito conhecido: a aba Hoje também para na terceira tentativa, e só volta com a aba do navegador, um clique ou uma mudança no quadro",
                            "desistiu de tentar: /api/calendario"),
    ("semana", SERVIDOR): ("não se aplica: a hora que vem do servidor é a das decisões do Calendário, que a aba Hoje não mostra",
                           r"/api/calendario: não diz a hora da última leitura boa \(.*\); mostra: "),
}

# Relógio que se adianta, timers curtos, aba que se esconde e pedidos que caem, atrasam ou voltam marcados.
PAGINA = r"""(() => {
  const Data = Date, pedir = window.fetch.bind(window), depois = window.setTimeout.bind(window), sempre = window.setInterval.bind(window);
  const E = window.ERRO = Object.assign({ adianta: 0, pressa: 1, cai: [], presa: [], velha: [], marca: 0, pedidos: [], no_ar: 0, rotas: [], vence: [] },
    JSON.parse(sessionStorage.getItem("erro") || "{}"));
  window.Date = class extends Data {
    constructor(...partes) { if (partes.length) super(...partes); else super(Data.now() + E.adianta); }
    static now() { return Data.now() + E.adianta; }
  };
  const curto = (ms) => (ms >= 300 ? ms / E.pressa : ms);
  window.setTimeout = (faz, ms = 0, ...resto) => depois(faz, curto(ms), ...resto);
  window.setInterval = (faz, ms = 0, ...resto) => sempre(() => { if (!E.pausa) faz(...resto); }, curto(ms));
  // Os avisos do servidor só chegam quando o teste manda.
  window.EventSource = class extends EventTarget { constructor() { super(); E.fonte = this; depois(() => this.dispatchEvent(new MessageEvent("pronto")), 0); } close() {} };
  let escondida = false;
  Object.defineProperty(document, "hidden", { configurable: true, get: () => escondida });
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (escondida ? "hidden" : "visible") });
  E.esconder = (sim) => { escondida = sim; document.dispatchEvent(new Event("visibilitychange")); };
  E.avisar = () => { for (const nome of ["mudou", "conversas", "fila", "decisoes", "testes"]) E.fonte.dispatchEvent(new MessageEvent(nome, { data: "" })); };
  E.hora = (ms) => new Data(ms).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit", timeZone: "America/Sao_Paulo" });
  const TEXTOS = ["titulo", "nome", "texto", "assunto", "pergunta"], PASSOU = 3 * 3600000;
  function mexer(valor, rota, chave) {
    if (Array.isArray(valor)) return valor.map((item) => mexer(item, rota, chave));
    if (valor && typeof valor === "object") return Object.fromEntries(Object.entries(valor).map(([nome, item]) => [nome, mexer(item, rota, nome)]));
    if (E.velha.includes(rota)) {
      if (["lido_em", "lido"].includes(chave) && typeof valor === "string") return new Data(Data.now() + E.adianta - PASSOU).toISOString();
      if (chave === "falhou") return true;
    }
    return E.marca && TEXTOS.includes(chave) && typeof valor === "string" && valor ? `${valor} «${E.rotas.indexOf(rota)}.${E.marca}»` : valor;
  }
  window.fetch = async (alvo, opcoes = {}) => {
    const rota = new URL(alvo, location.href).pathname;
    if ((opcoes.method || "GET") !== "GET" || !rota.startsWith("/api/")) return pedir(alvo, opcoes);
    const pedido = { rota, alvo: String(alvo), ok: false };
    if (!E.rotas.includes(rota)) E.rotas.push(rota);
    E.pedidos.push(pedido);
    if (E.presa.includes(rota)) return new Promise(() => {});
    E.no_ar += 1;
    try {
      if (E.cai.includes(rota)) throw new TypeError("Failed to fetch");
      const resposta = await pedir(alvo, opcoes);
      if (!resposta.ok) return resposta;
      const texto = await resposta.text();
      if (/"lido(_em)?":\s*"/.test(texto) && !E.vence.includes(rota)) E.vence.push(rota);
      pedido.ok = true;
      return new Response(JSON.stringify(mexer(JSON.parse(texto), rota)), { headers: { "Content-Type": "application/json" } });
    } finally { E.no_ar -= 1; }
  };
  E.linhas = () => [document.getElementById("leitura-falhou"), document.getElementById("conteudo")].map((no) => (no ? no.innerText : "")).join("\n")
    .split("\n").map((linha) => linha.replace(/\s+/g, " ").trim()).filter(Boolean);
  // `normais`: o que a tela já dizia com tudo lido, como um trabalho da fila que falhou.
  const igual = (linha) => linha.replace(/«.*?»/g, "").replace(/\d+/g, "#").trim();
  E.normais = (linhas = [...E.linhas(), ...dicas()]) => { E.boas = new Set(linhas.map(igual)); };
  // O sino das decisões não tem texto: o que ele diz está na dica.
  const dicas = () => [...document.querySelectorAll("#opcoes [title], #edicao [title], #conteudo button[title]")].filter((no) => no.checkVisibility()).map((no) => no.title);
  E.falhas = () => [...E.linhas(), ...dicas()].filter((linha) => !E.boas?.has(igual(linha)) && /não (foi possível|foram|consegui|deu|respondeu)|sem leitura|falh|indispon/i.test(linha));
  E.ficaram = (antes) => { const agora = new Set(E.linhas().map(igual)); return antes.filter((linha) => agora.has(igual(linha))).length; };
  // Uma tela pode pedir a mesma rota para mais de um período: insistir é repetir o mesmo pedido.
  E.insistiu = (rotas, desde) => rotas.map((rota) => Math.max(0, ...Object.values(Object.groupBy(E.pedidos.slice(desde).filter((pedido) => pedido.rota === rota), (pedido) => pedido.alvo)).map((iguais) => iguais.length)));
  E.quantos = (rotas, desde, ok) => rotas.map((rota) => E.pedidos.slice(desde).filter((pedido) => pedido.rota === rota && (!ok || pedido.ok)).length);
})()"""
QUIETA = ("window.ERRO && typeof app === 'object' && document.getElementById('conteudo').getAttribute('aria-busy') === 'false' && document.getElementById('conteudo').dataset.view === %s"
          " && !ERRO.no_ar && (ERRO.desde = ERRO.antes === ERRO.pedidos.length ? ERRO.desde : performance.now(), ERRO.antes = ERRO.pedidos.length, performance.now() - ERRO.desde > 100)")


class Base(Equipe):
    """Algum dado inventado para cada tela do menu."""

    def cards(self):
        super().cards()
        for nome, texto in (("Compras da semana", "Papel e fita."), ("Medidas da porta", "Dois metros.")):
            notes.handle(self.base, "casa", dict(acao="salvar", nome=nome, texto=texto))
        (self.casa / "reservado").mkdir()
        self.cfg["confidential"] = str(self.casa / "reservado")
        self.tarefas().update_materials(self.id["vitrine"], uploads=[dict(nome="medidas.md", base64=base64.b64encode(b"# Medidas").decode(), local=True)])
        resumos = self.base.root / "metricas" / ("%s-casa.jsonl" % dia(0)[:7])
        resumos.parent.mkdir(exist_ok=True)
        resumos.write_text(json.dumps(dict(versao=1, dia=dia(0), maquina="casa", hook=dict(eventos=dict(PreToolUse=10), comandos=dict(plan=2)), memoria=dict(injetados=8, usados=2),
                                           tarefas=dict(eventos=dict(editar=5), minutos=90, rodadas=3))) + "\n", encoding="utf-8")
        docs_inventados.criar(self.casa / "docs", self.card("vitrine")["numero"], 12)
        self.cfg["plano"] = dict(docs=str(self.casa / "docs"))
        FakeQueue(work_queue.folder(self.cfg), EXAMPLE, 2, dict(five_hour=dict(pct=68.0, renova=time.time() + 7200), seven_day=dict(pct=20.0, renova=time.time() + 300000))).publish()
        Duelos(self.casa).comum()


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class LeituraDasTelasTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = Base()
        for troca in (patch.object(role_sheet, "catalogo", lambda: CATALOGO, create=True), patch.object(decisions, "_app_folders", lambda *_: [base.casa / "app"]),
                      patch.object(duels, "_running", lambda raiz, pastas: None), patch.object(server, "duel_texts", lambda cfg: {})):
            troca.start()
            cls.addClassCleanup(troca.stop)
        duels._full.clear()
        cls.base = base.__enter__()
        cls.addClassCleanup(base.__exit__, None, None, None)
        cls.web = Navegador()
        cls.addClassCleanup(cls.web.fechar)
        cls.web.chamar("Page.addScriptToEvaluateOnNewDocument", source=PAGINA)
        cls.web.abrir(cls.base.url)
        cls.web.esperar(QUIETA % "'quadro'", "o quadro abrir", 20)

    # Passos ---------------------------------------------------------------------
    def abrir(self, tela, **estado):
        """A tela como numa aba nova, sem nada lido antes."""
        self.web.js("localStorage.clear(); sessionStorage.setItem('erro', %s); history.replaceState(null, '', '#%s'); 0" % (json.dumps(json.dumps(estado)), tela))
        for limite in (8, 15):  # com o PC cheio, o navegador às vezes não recebe os arquivos da página: aí ela é aberta de novo
            self.web.js("window.ERRO ? ERRO.velho = true : 0; location.reload(); 0")
            try:
                return self.web.esperar("window.ERRO && !ERRO.velho && ERRO.pedidos.length", "a página recarregar", limite)
            except AssertionError:
                if limite == 15:
                    raise

    def quieta(self, tela):
        self.web.esperar(QUIETA % json.dumps(tela), "a tela %s parar de ler" % tela, 15)

    def leituras(self, telas):
        """Por tela, o que ela pede ao abrir, mais o estado do quadro, que toda tela usa. O que ela adianta para outra aba dela não conta."""
        achadas = {}
        # A que dispensa o estado do quadro abre com ele preso: aí, só ela pede. As outras abrem uma depois da outra, com o resto já lido.
        sozinhas = self.web.js("%s.filter((tela) => VIEWS[tela].semEstado)" % json.dumps(telas))
        self.abrir(sozinhas[0])
        self.quieta(sozinhas[0])
        for tela in [tela for tela in telas if tela not in sozinhas] + sozinhas:
            if tela in sozinhas:
                self.abrir(tela, presa=["/api/estado"])
            else:
                self.web.js("ERRO.pedidos = []; location.hash = %s; 0" % json.dumps(tela))
            self.quieta(tela)
            achadas[tela] = self.web.js("""[...new Set(["/api/estado", ...[...screenReads].map((lida) => lida.split("?")[0]),
              ...ERRO.pedidos.map((pedido) => pedido.rota).filter((rota) => !KEPT.test(rota))])]""")
        return achadas

    def voltar(self, minutos=1):
        """A pessoa sai da aba, o servidor avisa que tudo mudou e ela volta. Devolve quantos pedidos havia antes."""
        antes = self.web.js("ERRO.esconder(true), ERRO.adianta += %d, ERRO.pedidos.length" % (round(minutos * 60000)))
        self.web.js("ERRO.avisar(); 0")
        self.web.js("ERRO.esconder(false); 0")
        return antes

    def pedidas(self, rotas, desde, vezes, ok, falta, limite=5, conta="quantos"):
        conta = "ERRO.%s(%s, %d, %s)" % (conta, json.dumps(rotas), desde, json.dumps(ok))
        try:
            self.web.esperar(conta + ".every((n) => n >= %d)" % vezes, falta, limite)
        except AssertionError:
            faltam = [rota for rota, n in zip(rotas, self.web.js(conta)) if n < vezes]
            self.fail("%s: %s" % (falta, ", ".join(faltam))) if faltam else None

    def conteudo_ficou(self, antes):
        self.assertGreaterEqual(self.web.js("ERRO.ficaram(%s)" % json.dumps(antes)), len(antes) * .6, "o que estava na tela sumiu; ela mostra: " + " | ".join(self.web.js("ERRO.linhas()"))[:300])

    def avisou(self, horas=None, limite=4):
        """O aviso de falha à vista; com `horas`, ele diz a da última leitura boa."""
        certo = "ERRO.falhas().length" if horas is None else "ERRO.linhas().some((linha) => %s.some((hora) => linha.includes(hora)) && /lid[oa]|leitura/i.test(linha))" % json.dumps(horas)
        try:
            self.web.esperar(certo, "o aviso", limite)
        except AssertionError:
            vistas = self.web.js("ERRO.falhas()")
            self.fail("não avisou que a leitura falhou" if not vistas and horas is None else "não diz a hora da última leitura boa (%s); mostra: %s" % (" ou ".join(horas), " | ".join(vistas)[:300]))

    def sem_aviso(self):
        try:
            self.web.esperar("!ERRO.falhas().length", "o aviso sair", 5)
        except AssertionError:
            self.fail("a leitura voltou e o aviso continuou: " + " | ".join(self.web.js("ERRO.falhas()"))[:300])

    def inteira(self, tela):
        """A tela recém-aberta, com tudo lido. Devolve as linhas dela."""
        self.abrir(tela, pressa=40)
        self.quieta(tela)
        self.web.esperar("app.estado && !document.querySelector('#leitura-falhou, #conteudo .aviso.erro')", "a tela %s abrir inteira" % tela, 15)
        antes = self.web.js("ERRO.normais(), ERRO.linhas()")
        self.assertGreater(len(antes), 1, "a tela %s abriu vazia: dê a ela um exemplo em Base" % tela)
        return antes

    # Pontos da regra ------------------------------------------------------------
    def primeira(self, tela, rotas, antes):
        cai = [rota for rota in rotas if rota != "/api/estado"] or rotas
        self.abrir(tela, cai=cai, pressa=40, pausa=True)
        self.web.js("ERRO.normais(%s); 0" % json.dumps(antes))
        self.avisou()
        self.pedidas(self.web.js("%s.filter((rota) => ERRO.quantos([rota], 0)[0])" % json.dumps(cai)), 0, 3, False, "não tentou de novo sozinha")
        desde = self.web.js("ERRO.cai = [], ERRO.pedidos.length")
        self.pedidas(cai, desde, 1, True, "não se recuperou sozinha")
        self.sem_aviso()
        self.quieta(tela)
        self.conteudo_ficou(antes)

    def falhou(self, tela, rotas, antes):
        horas = self.web.js("[-2, -1, 0, 1].map((n) => ERRO.hora(Date.now() + n * 60000))")
        self.web.js("ERRO.cai = %s; ERRO.pausa = true; 0" % json.dumps(rotas))
        desde = self.voltar(20)
        self.pedidas(rotas, desde, 1, False, "não releu")
        self.avisou()
        self.avisou(horas)
        self.conteudo_ficou(antes)
        self.pedidas(rotas, desde, 3, False, "não tentou de novo sozinha")
        desde = self.web.js("ERRO.cai = [], ERRO.pedidos.length")
        self.pedidas(rotas, desde, 1, True, "não se recuperou sozinha")
        self.sem_aviso()
        self.web.js("ERRO.pausa = false; 0")

    def continuou(self, tela, rotas, antes):
        """O servidor demora a voltar: a tela não desiste. O quadro responde: as tentativas dele fariam outras leituras recomeçar."""
        rotas = [rota for rota in rotas if rota != "/api/estado"] or rotas
        if self.web.js("ERRO.hora(Date.now()) >= '23:57'"):  # a virada do dia zera a conta de tentativas do Calendário: passa antes
            self.voltar(5)
            self.quieta(tela)
        self.web.js("ERRO.cai = %s; ERRO.pausa = true; ERRO.pressa = 200; 0" % json.dumps(rotas))
        self.pedidas(rotas, self.voltar(), 12, False, "desistiu de tentar", conta="insistiu")  # mais que as três tentativas do Calendário, feitas na volta e de novo com o quadro lido
        self.web.js("ERRO.cai = []; ERRO.pausa = false; 0")
        self.sem_aviso()
        self.web.js("ERRO.pressa = 40; 0")

    def voltou(self, tela, rotas, antes):
        self.pedidas(rotas, self.voltar(), 1, True, "não releu o que mudou com a aba escondida")
        self.web.js("ERRO.cai = %s; 0" % json.dumps(rotas))
        self.pedidas(rotas, self.voltar(), 1, False, "não releu")
        self.avisou()
        self.web.js("ERRO.pausa = true; ERRO.esconder(true); 0")  # a tentativa marcada vence com a aba escondida, e a releitura de tempos em tempos não ajuda
        time.sleep(.3)
        desde = self.web.js("ERRO.cai = [], ERRO.pedidos.length")
        self.web.js("ERRO.esconder(false); 0")
        self.pedidas(rotas, desde, 1, True, "a leitura que falhou não voltou com a aba", 1)
        self.sem_aviso()
        self.web.js("ERRO.pausa = false; 0")

    def vistas(self, tela, rotas):
        """Os minutos que bastam para a tela reler tudo, e as leituras cujo texto aparece nela."""
        self.web.js("ERRO.marca += 1; 0")
        minutos = 1 / 3  # antes do prazo do que o app guarda: quem relê é o aviso do servidor, e não a idade do dado
        try:
            self.pedidas(rotas, self.voltar(minutos), 1, True, "não releu", 2)
        except AssertionError:  # a tela que nenhum aviso alcança
            minutos = 1
            self.pedidas(rotas, self.voltar(minutos), 1, True, "não releu")
        self.quieta(tela)
        return minutos, [rota for rota in rotas if self.web.js("ERRO.linhas().some((linha) => linha.includes(`«${ERRO.rotas.indexOf(%s)}.${ERRO.marca}»`))" % json.dumps(rota))]

    def parte(self, tela, rotas, antes):
        minutos, vistas = self.vistas(tela, rotas)
        self.com_texto.update([tela] if vistas else [])
        for caiu in rotas:
            resto = [rota for rota in rotas if rota != caiu]
            self.web.js("ERRO.marca += 1; ERRO.cai = [%s]; 0" % json.dumps(caiu))
            desde = self.voltar(minutos)
            self.pedidas([caiu], desde, 1, False, "não releu")
            self.pedidas(resto, desde, 1, True, "com %s fora, parou de ler" % caiu)
            for rota in vistas:
                if rota != caiu:
                    try:
                        self.web.esperar("ERRO.linhas().some((linha) => linha.includes(`«${ERRO.rotas.indexOf(%s)}.${ERRO.marca}»`))" % json.dumps(rota), "o texto novo", 4)
                    except AssertionError:
                        self.fail("com %s fora, o que veio de %s não foi atualizado; a tela mostra: %s" % (caiu, rota, " | ".join(self.web.js("ERRO.linhas()"))[:300]))
            try:
                self.avisou()
            except AssertionError as erro:
                self.fail("%s: %s" % (caiu, erro))
        self.web.js("ERRO.cai = []; 0")

    def servidor(self, tela, rotas, antes):
        for rota in [rota for rota in rotas if rota in self.web.js("ERRO.vence")]:
            self.com_hora.add(rota)
            self.validade.add(tela)
            self.quieta(tela)
            self.web.js("ERRO.velha = [%s]; 0" % json.dumps(rota))
            self.pedidas([rota], self.voltar(), 1, True, "não releu")
            try:
                self.avisou(self.web.js("[-1, 0].map((n) => ERRO.hora(Date.now() + n * 60000 - 3 * 3600000))") + ["há 3 h"])
            except AssertionError as erro:
                self.fail("%s: %s" % (rota, erro))

    def relogio(self, tela, rotas, antes):
        """Sem aviso nenhum do servidor. Vale para o que o app guarda com prazo, porque nem toda origem avisa que mudou."""
        self.quieta(tela)
        guardadas = self.web.js("%s.filter((rota) => KEPT.test(rota))" % json.dumps(rotas))
        horas = self.web.js("[-1, 0].map((n) => ERRO.hora(Date.now() + n * 60000))")
        desde = self.web.js("ERRO.adianta += 3600000, ERRO.pedidos.length")
        try:
            self.pedidas(guardadas, desde, 1, True, "passou uma hora e ela não releu nem disse de quando é", 4)
        except AssertionError:
            if not self.web.js("ERRO.linhas().some((linha) => %s.some((hora) => linha.includes(hora)) && /lid[oa]/i.test(linha))" % json.dumps(horas)):
                raise
        self.validade.update([tela] if guardadas else [])

    def ligacao(self, tela, rotas, antes):
        """O que só muda na tela quando o servidor avisa: a ligação caiu, um aviso se perdeu, e ela voltou."""
        self.quieta(tela)
        avisadas = self.web.js("%s.filter((rota) => !KEPT.test(rota))" % json.dumps(rotas))
        desde = self.web.js("ERRO.fonte.onerror(new Event('error')), ERRO.adianta += 3600000, ERRO.pedidos.length")
        self.web.js("ERRO.fonte.dispatchEvent(new MessageEvent('pronto', { data: '' })); 0")
        self.pedidas(avisadas, desde, 1, True, "a ligação com o servidor voltou e ela não releu o que pode ter mudado", 4)
        self.validade.update([tela] if avisadas else [])

    # Conferência ----------------------------------------------------------------
    def conferir(self, tela, ponto, faz, *dados):
        """Devolve se a página ficou boa para o ponto seguinte."""
        (motivo, falha), passou = EXCECOES.get((tela, ponto), ("", "")), False
        with self.subTest(ERRO, tela=tela, ponto=ponto):
            if motivo:
                with self.assertRaisesRegex(AssertionError, "^%s$" % falha, msg="a exceção deixou de valer, tire do teste: " + motivo):
                    faz(tela, *dados)
            else:
                faz(tela, *dados)
                passou = True
        return passou

    def test_toda_tela_do_menu(self):
        self.inteira("quadro")  # parte do menu só aparece com o quadro lido
        telas = self.web.js("menuOrder()")
        self.assertIn("equipe", telas, "o menu está sem a tela que depende do catálogo")
        self.assertEqual([chave for chave in EXCECOES if chave[0] not in telas], [], "exceção de tela que não está no menu")
        self.com_texto, self.com_hora, self.validade, leituras = set(), set(), set(), self.leituras(telas)
        for tela in telas:
            rotas, boa = leituras[tela], False
            for ponto, faz in ((FALHOU, self.falhou), (CONTINUOU, self.continuou), (VOLTOU, self.voltou), (PARTE, self.parte), (SERVIDOR, self.servidor), (RELOGIO, self.relogio), (LIGACAO, self.ligacao), (PRIMEIRA, self.primeira)):
                if not boa and ponto != PRIMEIRA:
                    antes = None
                    with self.subTest(ERRO, tela=tela, ponto="abrir com tudo lido"):
                        antes = self.inteira(tela)
                    if not antes:
                        break
                boa = self.conferir(tela, ponto, faz, rotas, antes)
            self.conferir(tela, VALIDADE, lambda tela: self.assertIn(tela, self.validade, "o ponto 4 não conferiu leitura nenhuma desta tela"))
        # Sem isto, um formato novo das respostas deixaria os pontos 3 e 4 passarem sem conferir nada.
        self.assertGreater(len(self.com_texto), len(telas) / 2, "em quase nenhuma tela o texto novo aparece")
        self.assertGreater(len(self.com_hora), 3, "quase nenhuma leitura traz a hora dela")

    # Casos de uma tela só -------------------------------------------------------
    def sem_hora_sem_dado(self):
        """A coluna aberta com a leitura falhando diz que falhou e não promete dado que não mostra."""
        coluna = "document.querySelector('.chat-mensagens')?.innerText || ''"
        self.web.esperar("/não (foi possível|respondeu)/.test(%s)" % coluna, "a coluna dizer que a leitura falhou, em vez de ficar em Carregando", 4)
        self.assertEqual(self.web.js("ERRO.linhas().filter((linha) => linha.includes('Você está vendo os dados lidos'))"), [])
        self.web.js("ERRO.cai = []; 0")
        self.web.esperar("!/não (foi possível|respondeu)|Carregando/.test(%s)" % coluna, "a leitura da coluna voltar sozinha")

    def test_conversa_reaberta_com_a_leitura_falhando(self):
        self.inteira("conversas")
        self.web.esperar("document.querySelector('.chat-mensagens .chat-pessoa')", "as mensagens")
        self.web.js("document.querySelector('.chat-coluna [aria-label=\"Fechar a coluna\"]').click(); 0")
        self.web.esperar("!document.querySelector('.chat-coluna')", "a coluna fechar")
        self.web.js("ERRO.cai = ['/api/conversas/mensagens']; document.querySelector('.chat-aba').click(); 0")
        self.sem_hora_sem_dado()

    def ver_conversa(self):
        self.web.js("[...document.querySelectorAll('.fila-botoes button')].find((botao) => botao.textContent === 'Ver conversa').click(); 0")
        self.web.esperar("document.querySelector('#painel .chat-mensagens')", "o painel da conversa")

    def fechar_painel(self):
        self.web.js("closePanel(); 0")
        self.web.esperar("document.getElementById('painel').hidden", "o painel fechar")

    def test_conversa_da_fila_reaberta_com_a_leitura_falhando(self):
        self.inteira("fila")
        self.ver_conversa()
        self.pedidas(["/api/conversas/mensagens"], 0, 1, True, "não leu")
        self.fechar_painel()
        self.web.js("ERRO.cai = ['/api/conversas/mensagens']; 0")
        self.ver_conversa()
        self.sem_hora_sem_dado()
        self.fechar_painel()

    def test_falha_da_conversa_da_fila_nao_aparece_em_outra_tela(self):
        self.inteira("fila")
        self.ver_conversa()
        self.pedidas(["/api/conversas/mensagens"], 0, 1, True, "não leu")
        self.quieta("fila")
        desde = self.web.js("ERRO.cai = ['/api/conversas/mensagens'], ERRO.avisar(), ERRO.pedidos.length")
        self.pedidas(["/api/conversas/mensagens"], desde, 2, False, "não releu")
        self.avisou()
        self.fechar_painel()
        self.sem_aviso()
        self.web.js("location.hash = 'quadro'; 0")
        self.quieta("quadro")
        desde = self.web.js("ERRO.pedidos.length")
        time.sleep(1)  # 40 s da página: passa da maior espera entre tentativas
        self.assertEqual(self.web.js("[document.getElementById('leitura-falhou')?.textContent || '', ERRO.quantos(['/api/conversas/mensagens'], %d)[0]]" % desde), ["", 0])

    def test_nova_tentativa_do_quadro_espera_a_edicao(self):
        self.inteira("quadro")
        desde = self.web.js("ERRO.cai = ['/api/estado'], ERRO.pausa = true, ERRO.pedidos.length")
        self.voltar()
        self.pedidas(["/api/estado"], desde, 2, False, "não releu")
        self.web.js("startEditing(); 0")
        self.web.esperar("document.querySelector('#conteudo .card[draggable]')", "o modo Editar")
        self.quieta("quadro")
        desde = self.web.js("window.cartao = document.querySelector('#conteudo .card'), ERRO.cai = [], ERRO.pedidos.length")
        time.sleep(1)
        self.web.js("ERRO.esconder(true), ERRO.esconder(false); 0")
        time.sleep(.3)
        self.assertEqual(self.web.js("[cartao.isConnected, app.editando]"), [True, True], "o Quadro foi trocado durante a edição")
        self.web.js("discardDraft(); 0")
        self.pedidas(["/api/estado"], desde, 1, True, "saiu da edição e não releu")
        self.sem_aviso()

    def test_quadro_nunca_lido_tenta_de_novo_mesmo_com_rascunho(self):
        self.abrir("quadro", cai=["/api/estado"], pressa=40)
        self.avisou()
        self.web.js("app.editando = true; ERRO.cai = []; 0")
        self.web.esperar("document.querySelector('#conteudo .card')", "o quadro abrir")

    def test_agentes_nao_tenta_com_a_aba_escondida_e_rele_na_volta(self):
        rotas = ["/api/tela-agentes", "/api/tela-agentes/esperas", "/api/uso"]
        for presa in ([], ["/api/tela-agentes/conversas"]):  # com uma leitura que não termina, a volta não recomeça a fila de pedidos
            with self.subTest(presa=presa):
                self.inteira("agentes")
                self.web.js("ERRO.cai = %s; ERRO.presa = %s; ERRO.pausa = true; 0" % (json.dumps(rotas), json.dumps(presa)))
                self.pedidas(rotas, self.voltar(), 2, False, "não tentou de novo")
                desde = self.web.js("ERRO.esconder(true), ERRO.pedidos.length")
                time.sleep(1)
                self.assertEqual(self.web.js("ERRO.quantos(%s, %d)" % (json.dumps(rotas), desde)), [0, 0, 0], "pediu com a aba escondida")
                desde = self.web.js("ERRO.cai = [], ERRO.pedidos.length")
                self.web.js("ERRO.esconder(false); 0")
                self.pedidas(rotas, desde, 1, True, "não releu na volta", 1)


if __name__ == "__main__":
    unittest.main()
