"""A leitura das tarefas que falhou volta sozinha, sem a pessoa clicar.

    python -m unittest discover -s skills/yabook/tests/telas -p test_releitura.py
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from exemplo import Exemplo
from navegador import Navegador, encontrar


@unittest.skipUnless(encontrar(), "Chrome, Edge ou Chromium não encontrado; aponte YABOOK_NAVEGADOR")
class ReleituraTest(unittest.TestCase):
    def test_a_leitura_que_falhou_volta_sozinha(self):
        with Exemplo() as base:
            web = Navegador()
            self.addCleanup(web.fechar)
            web.abrir(base.url)
            web.ver("Trocar a vitrine")
            web.js("""window.pedir = window.fetch; window.cai = true; window.pedidos = 0;
                window.fetch = (rota, ...resto) => { const nossa = /^\\/api\\/(estado|lembretes)$/.test(rota); if (nossa) window.pedidos += 1;
                  return window.cai && nossa ? Promise.resolve(new Response('{"error": "no meio da junção"}', { status: 400 })) : window.pedir(rota, ...resto); };
                refresh(); loadReminders(); 0""")
            web.ver("Falha ao ler as tarefas: no meio da junção")
            web.esperar("window.pedidos >= 4", "a nova tentativa das duas leituras", 15)
            web.ver("Falha ao ler as tarefas")
            web.js("window.cai = false")
            web.esperar("document.getElementById('conteudo').innerText.includes('Trocar a vitrine')", "o quadro voltar sozinho", 20)
            web.esperar("!retries['leitura:estado'] && !retries.lembretes", "as tentativas acabarem", 20)


if __name__ == "__main__":
    unittest.main()
