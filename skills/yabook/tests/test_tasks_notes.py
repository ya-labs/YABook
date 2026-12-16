"""#778: anotações com nome e versões na base do Tasks."""
import http.client
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import editing, server
from tasks_runtime.store import TaskStore, scaffold


class NotesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root, terms=["Segredo"])
        self.server = server.make_server(self.store, {"machine": "casa"}, port=0, poll_seconds=0.1, writer=editing.handle)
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

    def save(self, nome, texto, note=None):
        body = dict(acao="salvar", nome=nome, texto=texto)
        if note:
            body.update(id=note["id"], revisao=note["revisao"])
        return self.request("POST", "/api/anotacoes", body)

    def listed(self):
        return self.request("GET", "/api/anotacoes")[1]["anotacoes"]

    def test_each_changed_save_becomes_a_version(self):
        before = server.Board(self.store).fingerprint()
        status, first = self.save("  Ideias  da semana ", "um\n")
        self.assertEqual((status, first["nome"], first["texto"]), (200, "Ideias da semana", "um\n"))
        self.assertNotEqual(server.Board(self.store).fingerprint(), before)  # o site é avisado por SSE

        same = self.save("Ideias da semana", "um\n", first)[1]
        self.assertEqual((len(same["versoes"]), same["revisao"]), (1, first["revisao"]))
        second = self.save("Ideias", "dois", first)[1]
        self.assertEqual([(v["nome"], v["texto"], v["maquina"]) for v in second["versoes"]],
                         [("Ideias da semana", "um\n", "casa"), ("Ideias", "dois", "casa")])
        restored = self.save("Ideias", "um\n", second)[1]
        self.assertEqual([v["texto"] for v in restored["versoes"]], ["um\n", "dois", "um\n"])

        self.assertEqual([(n["nome"], n["texto"], n["versoes"]) for n in self.listed()], [("Ideias", "um\n", 3)])
        self.assertEqual(self.request("GET", "/api/anotacao/" + first["id"])[1], restored)
        self.assertEqual(len(list((self.root / "anotacoes").glob("*.json"))), 1)

    def test_stale_write_is_refused(self):
        first = self.save("Nota", "um")[1]
        second = self.save("Nota", "dois", first)[1]
        self.assertEqual(self.save("Nota", "três", first)[0], 409)
        remove = lambda note: self.request("POST", "/api/anotacoes", dict(acao="excluir", id=note["id"], revisao=note["revisao"]))
        self.assertEqual(remove(first)[0], 409)
        self.assertEqual(self.listed()[0]["texto"], "dois")
        self.assertEqual(remove(second)[0], 200)
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.request("GET", "/api/anotacao/" + first["id"])[0], 404)

    def test_rejects_invalid_notes(self):
        self.save("Nota", "um")
        for nome, texto in [("", "x"), ("x", "  "), ("NOTA", "outra"), ("x" * 81, "x"), ("x", None), ("Cliente", "projeto segredo")]:
            with self.subTest(nome=nome, texto=texto):
                self.assertEqual(self.save(nome, texto)[0], 400)
        self.assertEqual(self.save("x", "x", dict(id="../quadro", revisao=""))[0], 400)
        self.assertEqual(self.request("GET", "/api/anotacao/..%2Fquadro")[0], 400)
        self.assertEqual(self.request("POST", "/api/anotacoes", dict(acao="apagar"))[0], 400)
        self.assertEqual(len(self.listed()), 1)

    def test_unreadable_file_does_not_hide_the_others(self):
        self.save("Nota", "um")
        (self.root / "anotacoes" / "quebrada.json").write_text("<<<<<<<", encoding="utf-8")
        self.assertEqual([n["nome"] for n in self.listed()], ["Nota"])


if __name__ == "__main__":
    unittest.main()
