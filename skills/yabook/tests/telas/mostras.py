"""Servidor de teste do painel Mapa: responde `/api/mostras` com entregas inventadas, pelo mesmo endereço do Tasks."""
import datetime
import json
import threading
from urllib.parse import parse_qs, urlparse

AGENTES = dict(memoria=("+Memória", "verde"), design=("+Design", "laranja"), fluxo=("+Fluxo Git", "vermelho"), metricas=("+Métricas", "marrom"), tasks=("+Tasks", "azul"), docs=("+Docs", "roxo"))


def esquema(largura, altura, letra, caixas=12):
    """Um SVG com caixas espalhadas até o canto de baixo, à direita."""
    partes = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" font-family="sans-serif">' % (largura, altura, largura, altura),
              '<rect width="100%" height="100%" fill="#161827"/>']
    for n in range(caixas):
        x, y = 30 + n % 3 * (largura - 40) / 3, 40 + n // 3 * (altura - 60) / (caixas // 3)
        partes.append('<rect x="%d" y="%d" width="%d" height="%d" rx="10" fill="#222538" stroke="#43c07a"/><text x="%d" y="%d" font-size="%d" fill="#eceef8">Passo %d</text>'
                      % (x, y, largura / 3 - 40, altura / (caixas // 3) * .6, x + 16, y + 34, letra, n + 1))
    return "".join(partes) + "</svg>"


# A página tenta sair do quadro: chegar à página do Tasks, ler a sessão e pegar o foco.
TELA = """<!doctype html><meta charset="utf-8"><body style="margin:0;font:20px sans-serif;background:#12131f;color:#eee"><h1>Quadro de exemplo</h1><input autofocus>
<p id="saida">nada</p><script>let achou = [];
try { achou.push(parent.document.title); parent.document.title = "INVADIDA"; } catch (e) { achou.push("sem pai"); }
try { localStorage.setItem("x", "1"); achou.push("guardou"); } catch (e) { achou.push("sem guarda"); }
document.getElementById("saida").textContent = achou.join(", "); document.querySelector("input").focus();</script>"""


class Mostras:
    """Entra no lugar da rota enquanto o `with` durar. `entregas` é o que a próxima leitura devolve; `pedidos`, o que a página gravou."""

    def __init__(self, exemplo):
        self.rota = exemplo.servidor.RequestHandlerClass
        self.entregas, self.arquivos, self.pedidos, self.fora, self.recusa = [], {}, [], False, False
        self.leituras, self.sinal, self.vencido, self.abertos = 0, 1, 0, []  # `vencido = 1`: a próxima lista sai com o endereço já vencido
        self.sempre_vencido = False
        self.parcial = False  # a conferência do servidor ainda não terminou
        self.ocupado = {}  # {"lista" ou id do arquivo: quantos pedidos ainda respondem 503, como com o registro preso}
        self.presa, self.livre = "", threading.Event()
        self.cortados, self.sumidos = set(), set()  # textos de que só vai o começo; arquivos que somem depois da lista

    def por(self, id, agente, minutos=1, tipo="desenho", titulo="Como uma regra chega ao agente", conteudo=None, **campos):
        hora = (datetime.datetime.now().astimezone() - datetime.timedelta(minutes=minutos)).isoformat()
        nome, cor = AGENTES[agente] if agente else (None, None)
        entrega = dict(id=id, agente=dict(nome=nome, cor=cor, papel="coordenador") if nome else None, chat="Chat de exemplo", conversa="conversa-1", hora=hora, tipo=tipo, titulo=titulo, fonte="C:/exemplo/%s.svg" % id, largura=840, altura=680, menorLetra=18, miniatura=None, falha=None, visto=False, arquivo=None)
        entrega.update(campos)
        if tipo in ("desenho", "imagem"):
            self.arquivos[id] = ("image/svg+xml", conteudo or esquema(entrega["largura"] or 840, entrega["altura"] or 680, entrega["menorLetra"] or 18))
        elif tipo == "tela" and not entrega["fonte"].startswith("http"):
            self.arquivos[id] = ("text/html; charset=utf-8", conteudo or TELA)
        elif tipo == "texto" and not entrega["falha"]:
            entrega["fonte"] = campos.get("fonte", "C:/exemplo/%s.md" % id)
            self.arquivos[id] = ("text/plain; charset=utf-8", "# Um texto\n\nCom um parágrafo." if conteudo is None else conteudo)
        self.entregas.append(entrega)
        return entrega

    def segurar(self, id="lista"):
        """A lista, ou o arquivo `id`, só responde depois de `soltar`. Com "uma", só a próxima leitura da lista espera."""
        self.presa = id
        self.livre.clear()

    def soltar(self):
        self.presa = ""
        self.livre.set()

    def comum(self):
        self.por("regra", "memoria", 1)
        self.por("card", "design", 6, "tela", "Card novo do Quadro, com um dono só", largura=960, altura=620, menorLetra=14, fonte="C:/exemplo/card.html")
        self.por("pr", "fluxo", 14, "link", "Apagar as branches depois do merge", fonte="https://github.com/exemplo/loja/pull/912", largura=None, altura=None, menorLetra=None)
        self.por("duelos", "metricas", 120, "imagem", "Resultado dos duelos de hoje", largura=800, altura=520, menorLetra=16, visto=True)
        self.por("previa", "tasks", 180, "link", "Prévia da tela Agentes", fonte="http://localhost:4173/agentes", visto=True)
        self.por("empe", "docs", 1500, "desenho", "Quem pede o quê a quem", largura=480, altura=640, menorLetra=16, visto=True)
        self.por("antiga", "memoria", 1600, "desenho", "Onde a regra se perde hoje", visto=True)

    def preso(self, rota, nome):
        if not self.ocupado.get(nome):
            return False
        self.ocupado[nome] -= 1
        rota._error(503, "O registro do Mapa está em uso; tente de novo")
        return True

    def __enter__(self):
        mostras, get, post = self, self.rota.do_GET, self.rota.do_POST
        self.antes = get, post

        def do_get(rota):
            url = urlparse(rota.path)
            if url.path == "/api/mostras":
                mostras.leituras += 1
                if mostras.preso(rota, "lista"):
                    return None
                fora, parcial, resposta = mostras.fora, mostras.parcial, json.loads(json.dumps(mostras.entregas))  # como estava quando a página pediu
                if mostras.presa in ("lista", "uma"):
                    mostras.presa = "lista" if mostras.presa == "lista" else ""
                    mostras.livre.wait(20)
                if fora:
                    return rota._send(200, dict(entregas=None))  # leitura que não serve, sem sujar o registro do navegador
                for entrega in resposta:  # endereço assinado: sem o sinal de agora, 403
                    if isinstance(entrega, dict) and isinstance(entrega.get("id"), str) and entrega["id"] in mostras.arquivos and not entrega.get("falha") and "arquivo" in entrega:
                        entrega["arquivo"] = entrega["arquivo"] or "/api/mostras/arquivo?id=%s&sinal=%d" % (entrega["id"], mostras.sinal - mostras.vencido)
                mostras.vencido = mostras.vencido if mostras.sempre_vencido else 0
                return rota._send(200, dict(entregas=resposta, parcial=parcial))
            if url.path == "/api/mostras/arquivo":
                pedido = parse_qs(url.query)
                id = pedido["id"][0]
                mostras.abertos.append(id)
                if rota.headers.get("Sec-Fetch-Site") == "cross-site" and rota.headers.get("Sec-Fetch-Dest") == "iframe":
                    return rota._strange_frame()
                if pedido.get("sinal") != [str(mostras.sinal)]:
                    return rota._error(403, "Endereço vencido")
                if mostras.preso(rota, id):
                    return None
                if mostras.presa == id:
                    mostras.livre.wait(20)
                if id in mostras.sumidos:
                    return rota._error(404, "O arquivo não está mais aqui")
                tipo, conteudo = mostras.arquivos[id]
                return rota._send(200, conteudo, tipo, {"X-YABook-Cortado": "1"} if id in mostras.cortados else None)
            return get(rota)

        def do_post(rota):
            if urlparse(rota.path).path != "/api/mostras":
                return post(rota)
            pedido = json.loads(rota.rfile.read(int(rota.headers["Content-Length"])))
            assert rota.headers["X-YABook-Token"] == rota.token
            mostras.pedidos.append((pedido["acao"], pedido["id"]))
            for entrega in list(mostras.entregas):
                if isinstance(entrega, dict) and entrega.get("id") == pedido["id"] and not mostras.recusa:
                    if pedido["acao"] == "tirar":
                        mostras.entregas.remove(entrega)
                    entrega["visto"] = True
            return rota._send(200, dict(ok=True))

        self.rota.do_GET, self.rota.do_POST = do_get, do_post
        return self

    def __exit__(self, *erro):
        self.soltar()
        self.rota.do_GET, self.rota.do_POST = self.antes
