import http.client
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import editing, server
from tasks_runtime.store import TaskStore, scaffold


class SavedFiltersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root, terms=["Segredo"])
        self.server = server.make_server(self.store, {}, port=0, poll_seconds=0.1, writer=editing.handle)
        self.port = self.server.server_address[1]
        self.token = self.server.RequestHandlerClass.token
        server.start_background(self.server)
        self.addCleanup(self.stop)

    def stop(self):
        self.server.stopping = True
        self.server.shutdown()
        self.server.server_close()

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        data = json.dumps(body).encode() if body is not None else None
        headers = {"X-YABook-Token": self.token, "Content-Type": "application/json"} if data else {}
        conn.request(method, path, body=data, headers=headers)
        response = conn.getresponse()
        payload = json.loads(response.read())
        conn.close()
        return response.status, payload

    def save(self, nome, **extra):
        return self.request("POST", "/api/filtros", dict(acao="salvar", filtro=dict(nome=nome, **extra)))

    def test_saved_filters_live_in_versioned_files_one_per_name(self):
        before = server.Board(self.store).fingerprint()
        status, result = self.save("  Esperando  ", filtros={"aguardando": "1"}, contexto="trabalho", busca="@291")
        self.assertEqual(status, 200)
        self.assertEqual(result["filtros"], [dict(nome="Esperando", filtros={"aguardando": "1"}, contexto="trabalho", busca="@291")])
        self.assertNotEqual(server.Board(self.store).fingerprint(), before)  # o site é avisado por SSE

        self.save("esperando", filtros={"aguardando": "ocultar"})  # mesmo nome sem caixa: regrava o mesmo arquivo
        self.save("Épicos")
        files = sorted(p.name for p in (self.root / "filtros").glob("*.json"))
        self.assertEqual(files, ["epicos.json", "esperando.json"])
        state = self.request("GET", "/api/estado")[1]["filtros_salvos"]
        self.assertEqual([(i["nome"], i["filtros"]) for i in state], [("Épicos", {}), ("esperando", {"aguardando": "ocultar"})])
        self.assertNotIn("filtros", (self.root / ".gitignore").read_text(encoding="utf-8"))

        status, result = self.request("POST", "/api/filtros", dict(acao="excluir", nome="ESPERANDO"))
        self.assertEqual((status, [i["nome"] for i in result["filtros"]]), (200, ["Épicos"]))

    def test_import_keeps_existing_and_skips_invalid(self):
        self.save("Meu", busca="atual")
        status, result = self.request("POST", "/api/filtros", dict(acao="importar", filtros=[
            dict(nome="meu", busca="antiga"), dict(nome="Outro", filtros={"nivel": "epico"}), dict(nome=""), "lixo"]))
        self.assertEqual(status, 200)
        self.assertEqual([(i["nome"], i["busca"]) for i in result["filtros"]], [("Meu", "atual"), ("Outro", "")])

    def test_rejects_invalid_shape_and_confidential_terms(self):
        self.assertEqual(self.save("")[0], 400)
        self.assertEqual(self.save("X", filtros=["nivel"])[0], 400)
        self.assertEqual(self.request("POST", "/api/filtros", dict(acao="apagar"))[0], 400)
        status, result = self.save("Cliente", busca="projeto segredo")
        self.assertEqual(status, 400)
        self.assertIn("confidencial", result["error"])
        self.assertFalse((self.root / "filtros").exists())

    def test_static_export_carries_saved_filters(self):
        self.save("Esperando")
        output = Path(self.tmp.name) / "export.html"
        server.Board(self.store).export(output)
        self.assertIn('"filtros_salvos": [{"nome": "Esperando"', output.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
