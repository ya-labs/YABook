"""Navegador de verdade para os testes de tela: Chrome, Edge ou Chromium sem janela, só com a biblioteca padrão.

Fala o protocolo de depuração do próprio navegador (CDP) por WebSocket. O clique é do mouse, no meio do
elemento visível: se outro elemento o cobre, o teste falha, como falharia para a pessoa.
"""
import base64
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

ESPERA = 8.0
TECLAS = {"Escape": 27, "Enter": 13, "Tab": 9, "ArrowDown": 40, "ArrowUp": 38, "ArrowLeft": 37, "ArrowRight": 39,
          "Home": 36, "End": 35, "Backspace": 8, "F6": 117, "F10": 121}
# Elemento visível que casa com o seletor e, se pedido, com o texto; o texto exato vem antes do parcial.
ACHAR = """(seletor, texto) => {
  const limpo = (valor) => (valor || "").replace(/\\s+/g, " ").trim();
  const visiveis = [...document.querySelectorAll(seletor)].filter((node) => node.checkVisibility({ visibilityProperty: true }));
  if (texto === null) return visiveis[0];
  const nomes = (node) => [limpo(node.innerText), limpo(node.getAttribute("aria-label"))];
  return visiveis.find((node) => nomes(node).includes(texto)) || visiveis.find((node) => nomes(node).some((nome) => nome.includes(texto)));
}"""


def encontrar():
    """Executável do navegador, ou None. `YABOOK_NAVEGADOR` escolhe outro."""
    escolhido = os.environ.get("YABOOK_NAVEGADOR")
    if escolhido:
        return escolhido if Path(escolhido).is_file() else None
    pastas = [os.environ.get(nome) for nome in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    candidatos = [Path(pasta) / resto for resto in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe")
                  for pasta in pastas if pasta]
    candidatos += [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                   Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
    achado = next((str(path) for path in candidatos if path.is_file()), None)
    return achado or next(filter(None, map(shutil.which, ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"))), None)


class Canal:
    """WebSocket mínimo: mensagens de texto, sem extensões."""

    def __init__(self, endereco):
        host, caminho = endereco.removeprefix("ws://").split("/", 1)
        nome, porta = host.split(":")
        self.socket = socket.create_connection((nome, int(porta)), timeout=30)
        chave = base64.b64encode(os.urandom(16)).decode()
        self.socket.sendall(("GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                             "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (caminho, host, chave)).encode())
        self.leitor = self.socket.makefile("rb")
        if b" 101 " not in self.leitor.readline():
            raise ConnectionError("O navegador recusou a conexão de depuração")
        while self.leitor.readline().strip():
            pass

    def enviar(self, texto):
        dados, mascara = texto.encode(), os.urandom(4)
        tamanho = len(dados)
        cabeca = bytes([0x81, 0x80 | tamanho]) if tamanho < 126 else (
            bytes([0x81, 0xFE]) + tamanho.to_bytes(2, "big") if tamanho < 65536 else bytes([0x81, 0xFF]) + tamanho.to_bytes(8, "big"))
        repetida = (mascara * (tamanho // 4 + 1))[:tamanho]
        cifrado = (int.from_bytes(dados, "big") ^ int.from_bytes(repetida, "big")).to_bytes(tamanho, "big")
        self.socket.sendall(cabeca + mascara + cifrado)

    def receber(self):
        partes = b""
        while True:
            inicio = self.leitor.read(2)
            if len(inicio) < 2 or inicio[0] & 0x0F == 8:
                raise ConnectionError("O navegador fechou a conexão")
            tamanho = inicio[1] & 0x7F
            if tamanho > 125:
                tamanho = int.from_bytes(self.leitor.read(2 if tamanho == 126 else 8), "big")
            dados = self.leitor.read(tamanho)
            if inicio[0] & 0x0F > 8:  # ping e pong
                continue
            partes += dados
            if inicio[0] & 0x80:
                return partes.decode()

    def fechar(self):
        self.leitor.close()
        self.socket.close()


class Navegador:
    def __init__(self, largura=1440, altura=900):
        self.pasta = Path(tempfile.mkdtemp(prefix="yabook-navegador-"))
        self.erros, self.dialogos, self.aceitar, self.numero, self.canal = [], [], True, 0, None
        self.processo = subprocess.Popen(
            [encontrar(), "--headless=new", "--remote-debugging-port=0", "--user-data-dir=%s" % self.pasta, "--no-first-run",
             "--no-default-browser-check", "--disable-extensions", "--disable-background-networking", "--disable-sync",
             "--disable-component-update", "--disable-gpu", "--mute-audio", "--lang=pt-BR",
             "--window-size=%d,%d" % (largura, altura), "about:blank"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.canal = Canal(self._endereco())
            for dominio in ("Page", "Runtime", "Log"):
                self.chamar(dominio + ".enable")
            self.tamanho(largura, altura)
        except BaseException:
            self.fechar()
            raise

    def _endereco(self):
        limite = time.monotonic() + 30
        while time.monotonic() < limite:
            try:
                porta = (self.pasta / "DevToolsActivePort").read_text().splitlines()[0]
                with urllib.request.urlopen("http://127.0.0.1:%s/json/list" % porta, timeout=5) as resposta:
                    paginas = [item for item in json.load(resposta) if item["type"] == "page"]
                if paginas:
                    return paginas[0]["webSocketDebuggerUrl"]
            except (OSError, IndexError):
                pass
            if self.processo.poll() is not None:
                break
            time.sleep(0.1)
        raise RuntimeError("O navegador não abriu")

    def fechar(self):
        if self.canal:
            try:
                self.canal.enviar(json.dumps(dict(id=0, method="Browser.close")))
                self.processo.wait(10)
            except (OSError, subprocess.TimeoutExpired):
                pass
            self.canal.fechar()
        if self.processo.poll() is None:
            self.processo.kill()
            self.processo.wait(10)
        for _ in range(20):  # no Windows, o navegador solta os arquivos um pouco depois de sair
            shutil.rmtree(self.pasta, ignore_errors=True)
            if not self.pasta.exists():
                break
            time.sleep(0.1)

    def janela(self):
        """A janela própria que a página abriu (Document Picture-in-Picture), dirigida como outra página; `tamanho` não vale nela."""
        porta = (self.pasta / "DevToolsActivePort").read_text().splitlines()[0]
        fim = time.monotonic() + ESPERA
        while True:
            for alvo in self.chamar("Target.getTargets")["targetInfos"]:
                if alvo["type"] == "page" and alvo.get("openerId"):
                    outra = object.__new__(Janela)
                    outra.pasta, outra.erros, outra.dialogos, outra.aceitar, outra.numero = self.pasta, self.erros, self.dialogos, True, 0
                    outra.canal = Canal("ws://127.0.0.1:%s/devtools/page/%s" % (porta, alvo["targetId"]))
                    for dominio in ("Page", "Runtime", "Log"):
                        outra.chamar(dominio + ".enable")
                    return outra
            if time.monotonic() > fim:
                raise AssertionError("Esperei %d s pela janela própria" % ESPERA)
            time.sleep(0.05)

    # Protocolo ----------------------------------------------------------------
    def chamar(self, metodo, **parametros):
        self.numero += 1
        numero = self.numero
        self.canal.enviar(json.dumps(dict(id=numero, method=metodo, params=parametros)))
        while True:
            mensagem = json.loads(self.canal.receber())
            if mensagem.get("id") == numero:
                if "error" in mensagem:
                    raise RuntimeError("%s: %s" % (metodo, mensagem["error"]["message"]))
                return mensagem["result"]
            self._evento(mensagem.get("method"), mensagem.get("params") or {})

    def _evento(self, metodo, dados):
        if metodo == "Runtime.exceptionThrown":
            detalhe = dados["exceptionDetails"]
            self.erros.append((detalhe.get("exception") or {}).get("description") or detalhe["text"])
        elif metodo == "Runtime.consoleAPICalled" and dados["type"] == "error":
            self.erros.append(" ".join(str(item.get("value") or item.get("description")) for item in dados["args"]))
        elif metodo == "Log.entryAdded" and dados["entry"]["level"] == "error":
            self.erros.append("%s %s" % (dados["entry"]["text"], dados["entry"].get("url", "")))
        elif metodo == "Page.javascriptDialogOpening":
            self.dialogos.append(dados["message"])
            self.numero += 1  # a resposta chega depois e é ignorada: o número não é esperado por ninguém
            self.canal.enviar(json.dumps(dict(id=self.numero, method="Page.handleJavaScriptDialog", params=dict(accept=self.aceitar))))

    def js(self, expressao):
        """Valor de uma expressão na página; promessas são aguardadas."""
        resposta = self.chamar("Runtime.evaluate", expression=expressao, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in resposta:
            detalhe = resposta["exceptionDetails"]
            raise AssertionError((detalhe.get("exception") or {}).get("description") or detalhe["text"])
        return resposta["result"].get("value")

    # Pessoa -------------------------------------------------------------------
    def tamanho(self, largura, altura=900):
        self.chamar("Emulation.setDeviceMetricsOverride", width=largura, height=altura, deviceScaleFactor=1, mobile=False)

    def abrir(self, url):
        self.chamar("Page.navigate", url=url)
        self.esperar("document.readyState === 'complete' && location.href.startsWith(%s)" % json.dumps(url.split("#")[0]), "a página abrir")

    def esperar(self, expressao, descricao, limite=ESPERA):
        fim = time.monotonic() + limite
        while True:
            if self.js("!!(%s)" % expressao):  # um elemento da página não volta como valor: só interessa se existe
                return
            if time.monotonic() > fim:
                raise AssertionError("Esperei %d s por %s" % (limite, descricao))
            time.sleep(0.05)

    def seguir_tentativas(self, chave, aviso):
        """Apressa só as novas tentativas de `chave` (app.js, `retryLater`) e guarda em `TENTA` a espera de cada uma, sem a pressa (0: a conta zerou),
        quantas venceram, os pedidos ao Calendário e se `aviso` saiu da tela com `TENTA.olhar` ligado."""
        self.js("""(() => {
          const T = window.TENTA = { pressa: 100, esperas: [], venceram: 0, pedidos: 0, olhar: false, sumiu: false }, marcar = window.retryLater, pedir = window.fetch;
          window.retryLater = (chave, falta, outra) => {
            if (chave !== %s) return marcar(chave, falta, outra);
            const relogio = window.setTimeout;
            window.setTimeout = (faz, ms) => relogio(faz, ms / T.pressa);
            try { marcar(chave, falta, () => { T.venceram += 1; outra(); }); } finally { window.setTimeout = relogio; }
            T.esperas.push(falta ? retries[chave].wait : 0);
          };
          window.fetch = (alvo, ...resto) => { if (String(alvo).includes("/api/calendario")) T.pedidos += 1; return pedir(alvo, ...resto); };
          new MutationObserver(() => { if (T.olhar && !document.querySelector(%s)) T.sumiu = true; }).observe(document.getElementById("conteudo"), { childList: true, subtree: true });
        })()""" % (json.dumps(chave), json.dumps(aviso)))

    def _ponto(self, seletor, texto):
        """Meio do elemento, parado e sem nada por cima."""
        alvo = "%s%s" % (seletor, " com “%s”" % texto if texto else "")
        ponto = """((achar) => {
          const node = achar(%s, %s);
          if (!node) return null;
          node.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
          const box = node.getClientRects()[0], x = box.left + box.width / 2, y = box.top + box.height / 2;
          const cima = document.elementFromPoint(x, y);
          const livre = cima && (node.contains(cima) || cima.contains(node) && cima.closest("label") === node.closest("label") && cima.matches("label, label *"));
          return { x, y, coberto: livre ? "" : cima ? cima.outerHTML.slice(0, 160) : "fora da tela" };
        })(%s)""" % (json.dumps(seletor), json.dumps(texto), ACHAR)
        fim, antes = time.monotonic() + ESPERA, None
        while True:
            atual = self.js(ponto)
            if atual and not atual["coberto"] and atual == antes:
                return atual["x"], atual["y"]
            if time.monotonic() > fim:
                raise AssertionError("Não dá para clicar em %s: %s" % (alvo, "não aparece na tela" if not atual else
                                                                      "coberto por " + atual["coberto"] if atual["coberto"] else "não para de se mexer"))
            antes = atual
            time.sleep(0.05)

    def _mouse(self, tipo, x, y, **extra):
        self.chamar("Input.dispatchMouseEvent", type=tipo, x=x, y=y, **extra)

    def clicar(self, seletor, texto=None, botao="left"):
        x, y = self._ponto(seletor, texto)
        self._mouse("mouseMoved", x, y)
        for tipo in ("mousePressed", "mouseReleased"):
            self._mouse(tipo, x, y, button=botao, clickCount=1)

    def clicar_em(self, x, y):
        for tipo in ("mousePressed", "mouseReleased"):
            self._mouse(tipo, x, y, button="left", clickCount=1)

    def arrastar(self, seletor, texto, destino, fracao=0.5):
        """Arrasta com o mouse até o meio do elemento `destino`, na fração da altura dele."""
        x, y = self._ponto(seletor, texto)
        self._mouse("mouseMoved", x, y)
        self._mouse("mousePressed", x, y, button="left", clickCount=1)
        fim = self.js("(() => { const box = document.querySelector(%s).getBoundingClientRect();"
                      " return [box.left + box.width / 2, box.top + box.height * %s]; })()" % (json.dumps(destino), fracao))
        for passo in range(1, 9):
            self._mouse("mouseMoved", x + (fim[0] - x) * passo / 8, y + (fim[1] - y) * passo / 8, button="left", buttons=1)
            time.sleep(0.02)
        for _ in range(2):  # parada curta antes de soltar: o navegador só entrega onde a página já aceitou
            time.sleep(0.1)
            self._mouse("mouseMoved", fim[0], fim[1], button="left", buttons=1)
        self._mouse("mouseReleased", fim[0], fim[1], button="left", clickCount=1)

    def escrever(self, seletor, valor):
        """Clica no campo, apaga o que havia e digita."""
        self.clicar(seletor)
        self.js("document.activeElement.select?.()")
        if valor:
            self.chamar("Input.insertText", text=valor)
        else:
            self.tecla("Backspace")

    def tecla(self, nome, alt=False, shift=False):
        codigo = TECLAS.get(nome) or ord(nome.upper())
        texto = {"Enter": "\r"}.get(nome, nome if len(nome) == 1 and not alt else "")
        comum = dict(key=nome, windowsVirtualKeyCode=codigo, modifiers=(1 if alt else 0) | (8 if shift else 0))
        self.chamar("Input.dispatchKeyEvent", type="keyDown", **comum, **({"text": texto} if texto else {}))
        self.chamar("Input.dispatchKeyEvent", type="keyUp", **comum)

    def escolher(self, seletor, opcao):
        """Escolhe pelo texto numa lista. A lista aberta é do sistema, fora da página: aqui vai o mesmo evento."""
        self._ponto(seletor, None)
        achou = self.js("""((select, texto) => {
          const option = [...select.options].find((item) => item.text.trim() === texto);
          if (!option) return false;
          select.focus(); select.value = option.value;
          select.dispatchEvent(new Event("input", { bubbles: true }));
          select.dispatchEvent(new Event("change", { bubbles: true }));
          return true;
        })(%s(%s, null), %s)""" % ("(" + ACHAR + ")", json.dumps(seletor), json.dumps(opcao)))
        if not achou:
            raise AssertionError("A lista %s não tem a opção “%s”" % (seletor, opcao))

    # Leitura ------------------------------------------------------------------
    def texto(self, seletor="body"):
        return self.js("(document.querySelector(%s)?.innerText || '').replace(/\\s+/g, ' ').trim()" % json.dumps(seletor))

    def ver(self, texto, seletor="body"):
        """Espera o texto aparecer, como a pessoa o lê."""
        try:
            self.esperar("(document.querySelector(%s)?.innerText || '').replace(/\\s+/g, ' ').toLowerCase().includes(%s)"
                         % (json.dumps(seletor), json.dumps(texto.lower())), "“%s” em %s" % (texto, seletor))
        except AssertionError as erro:
            raise AssertionError("%s; a tela mostra: %s" % (erro, self.texto(seletor)[:600])) from None

    def imagem(self, destino):
        Path(destino).parent.mkdir(parents=True, exist_ok=True)
        Path(destino).write_bytes(base64.b64decode(self.chamar("Page.captureScreenshot", format="png")["data"]))


class Janela(Navegador):
    def fechar(self):
        """Larga a conexão; a janela continua aberta."""
        self.canal.fechar()
