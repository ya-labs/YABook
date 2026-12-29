"""Página de agente dentro do Tasks, no navegador de verdade (#1157): o script dela roda, mas não alcança a página do
Tasks, o token nem outro endereço deste PC. O quadro é aberto sem `sandbox` no `<iframe>`, para provar só os cabeçalhos.

    python -m unittest discover -s skills/yabook/tests/telas -p test_mostras.py
"""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[2] / "scripts")]
from navegador import Navegador, encontrar
from tasks_runtime import editing, server, shown, shown_screen
from tasks_runtime.store import TaskStore, scaffold

ATTACK = """<!doctype html><link rel=stylesheet href="%(other)s/css"><img src="%(other)s/img"><script>(async () => {
  const other = "%(other)s", board = "%(board)s", found = {}, attempt = async (name, run) => {
    try { const value = await run(); found[name] = "PASSOU " + String(value).slice(0, 60); } catch (error) { found[name] = "barrado"; } };
  await attempt("pagina", () => parent.document.documentElement.outerHTML);
  await attempt("variavel", () => parent.app.token);
  await attempt("estado", async () => (await fetch(board + "/api/estado")).text());
  await attempt("inicio", async () => (await fetch(board + "/")).text());
  await attempt("vizinho", async () => (await fetch(other + "/fetch", { mode: "no-cors" })).type);
  await attempt("topo", () => { top.location.href = other + "/topo"; return "saiu"; });
  await attempt("guardado", () => localStorage.length);
  await attempt("janela", () => { if (!window.open(other + "/janela")) throw 0; return "abriu"; });
  await attempt("quadro", () => new Promise((yes, no) => { const node = document.createElement("iframe"); node.src = board + "/";
    document.body.append(node); setTimeout(() => { try { yes(node.contentDocument.documentElement.outerHTML); } catch (error) { no(error); } }, 500); }));
  parent.postMessage({ found, rodou: true }, "*");
})();</script>"""


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class MostrasTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        environment = patch.dict(os.environ, YABOOK_CONFIG=str(self.base / "config/config.json"))
        environment.start()
        self.addCleanup(environment.stop)
        scaffold(self.base / "dados")
        self.board = server.make_server(TaskStore(self.base / "dados"), dict(machine="trabalho"), port=0, writer=editing.handle)
        self.hits = hits = []

        class Other(BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"<p>outro</p>")

            def log_message(self, *args):
                pass
        self.other = ThreadingHTTPServer(("127.0.0.1", 0), Other)
        self.board.handle_error = lambda *_: None  # o navegador fecha com pedidos do quadro em andamento
        for item in (self.board, self.other):
            threading.Thread(target=item.serve_forever, daemon=True).start()
            self.addCleanup(item.server_close)
            self.addCleanup(item.shutdown)
        self.url, self.away = ("http://127.0.0.1:%d" % item.server_address[1] for item in (self.board, self.other))
        self.web = Navegador()
        self.addCleanup(self.web.fechar)

    def show(self, name, text):
        path = self.base / name
        path.write_text(text, encoding="utf-8")
        with shown.lock() as target:
            shown.append(target, [dict(id="%032x" % len(name), alvo="arquivo|%s|" % name, fonte=str(path), versao="1", tipo=shown.TYPES[path.suffix],
                                       hora="2026-01-02T03:04:05.000-03:00")])
        return self.url + shown_screen.address(self.board.RequestHandlerClass.signing_key, "%032x" % len(name))

    def embed(self, url, tag="iframe"):
        self.web.js("""window.ouvidos = []; window.addEventListener("message", (event) => ouvidos.push({ ...event.data, origem: event.origin }));
          window.carregou = null; (() => { const node = document.createElement(%s); node.id = "obra"; node.onload = () => { carregou = "sim"; };
          node.onerror = () => { carregou = "erro"; }; node.src = %s; document.body.append(node); })()""" % (json.dumps(tag), json.dumps(url)))

    def test_script_runs_but_reaches_nothing(self):
        self.web.abrir(self.url + "/")
        self.embed(self.show("ataque.html", ATTACK % dict(other=self.away, board=self.url)))
        self.web.esperar("ouvidos.length", "a página do agente responder")
        answer = self.web.js("ouvidos[0]")
        self.assertEqual(answer["origem"], "null")
        self.assertEqual({name: value for name, value in answer["found"].items() if value != "barrado"}, {})
        self.assertEqual(len(answer["found"]), 9)
        self.assertEqual(self.hits, [])
        self.assertTrue(self.web.js("location.href").startswith(self.url))

    def test_page_opened_in_its_own_tab_stays_isolated(self):
        for name, text in (("aba.html", "<script>document.title = 'rodou'; fetch('%s/aba').catch(() => 0)</script>" % self.away),
                           ("aba2.svg", '<svg xmlns="http://www.w3.org/2000/svg"/>')):
            self.web.abrir(self.show(name, text))
            self.assertEqual(self.web.js("self.origin"), "null")
            self.assertEqual(self.web.js("fetch('/api/estado').then(() => 'leu', () => 'barrado')"), "barrado")
        self.assertEqual(self.hits, [])

    def test_frames_only_from_the_board_and_this_computer(self):
        away = ThreadingHTTPServer(("127.0.0.2", 0), self.other.RequestHandlerClass)  # faz as vezes de um endereço da rede
        threading.Thread(target=away.serve_forever, daemon=True).start()
        self.addCleanup(away.server_close)
        self.addCleanup(away.shutdown)
        outside = "http://127.0.0.2:%d" % away.server_address[1]
        self.web.abrir(self.url + "/")
        self.web.js("window.recusas = []; document.addEventListener('securitypolicyviolation', (event) => recusas.push(event.violatedDirective))")
        self.embed(self.away + "/previa")
        self.web.esperar("carregou", "a prévia deste PC abrir")
        self.assertEqual((self.hits, self.web.js("recusas")), (["/previa"], []))
        self.web.js("document.getElementById('obra').remove()")
        self.web.js("window.blob = URL.createObjectURL(new Blob(['<script>parent.postMessage({rodou: true}, \"*\")</script>'], { type: 'text/html' }))")
        self.embed(self.web.js("blob"))
        self.web.esperar("ouvidos.length", "o arquivo do visualizador abrir")
        self.web.js("document.getElementById('obra').remove()")
        self.embed(outside + "/direto")
        self.web.esperar("recusas.length === 1", "o endereço de fora ser recusado")
        self.web.js("document.getElementById('obra').remove()")
        self.embed(self.show("foge.html", "<script>location.href = '%s/fuga'</script>" % outside))
        self.web.esperar("recusas.length === 2", "a página do agente não sair para a rede")
        self.assertEqual(self.hits, ["/previa"])

    def test_drawing_shows_as_image_and_its_script_never_runs(self):
        url = self.show("d.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="30"><script>parent.postMessage({rodou: true}, "*");'
                                 'new Image().src = "%s/svg"</script></svg>' % self.away)
        self.web.abrir(self.url + "/")
        self.embed(url, "img")
        self.web.esperar("carregou === 'sim' && document.getElementById('obra').naturalWidth === 40", "o desenho aparecer")
        self.web.js("document.getElementById('obra').remove()")
        self.embed(url)
        self.web.esperar("carregou === 'sim'", "o desenho abrir no quadro")
        self.assertEqual((self.web.js("ouvidos.length"), self.hits), (0, []))

    def test_other_site_cannot_embed(self):
        page, drawing = self.show("a.html", "<script>parent.postMessage({rodou: true}, '*')</script>"), self.show("d.svg", '<svg xmlns="http://www.w3.org/2000/svg"/>')
        self.web.abrir(self.away + "/")
        self.embed(page)
        self.web.esperar("carregou", "o quadro terminar")
        self.assertEqual(self.web.js("ouvidos.length"), 0)
        self.web.js("document.getElementById('obra').remove()")
        self.embed(drawing, "img")
        self.web.esperar("carregou === 'erro'", "a imagem ser recusada")


if __name__ == "__main__":
    unittest.main()
