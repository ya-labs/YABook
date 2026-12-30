"""O roteiro que procura vazamento: isolamento, saídas, descoberta das rotas e cada regra, com respostas inventadas."""
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conferir_vazamento as roteiro  # noqa: E402

SERVER = '''
NAMES = ("resumo", "lista-longa")

class Handler:
    def do_GET(self):
        if url.path == "/api/um":
            return 1
        if url.path in ("/api/dois", "/api/tres"):
            return query.get("dia"), query["chave"]
        if url.path.startswith("/api/item/"):
            return 2
'''
SCREEN = '''
def answer(path, query):
    if path == "/api/tela/busca":
        return query.get("q")
'''
EDITING = '''
def handle(board, path, body):
    if path == "/api/nota":
        from . import notes
        return notes.handle(body)
    if path == "/api/marca":
        return body["chave"]
'''
NOTES = '''
def handle(body):
    if body.get("acao") == "salvar":
        return body["texto"]
    return {"excluir": 1}[body["acao"]], body.get("id")
'''


def quiet(call, *args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        return call(*args), output.getvalue()


class IsolationTest(unittest.TestCase):
    def test_only_accepts_its_own_temporary_folder(self):
        for folder in (Path.home(), roteiro.TEMPORARY, roteiro.TEMPORARY / "outra-pasta"):
            with self.assertRaises(roteiro.Untested):
                roteiro.require_temporary(folder)
        own = roteiro.TEMPORARY / (roteiro.PREFIX + "x") / "dados"
        self.assertEqual(roteiro.require_temporary(own), own)

    def test_blocks_writing_outside_reading_the_profile_and_other_programs(self):
        with tempfile.TemporaryDirectory(prefix=roteiro.PREFIX) as base, tempfile.TemporaryDirectory() as outside:
            code = """
import subprocess, sys
from pathlib import Path
profile = Path.home()
sys.path.insert(0, sys.argv[1])
import conferir_vazamento as roteiro
roteiro.isolate(sys.argv[2], sys.argv[1])
def blocked(call):
    try:
        call()
    except FileNotFoundError as error:
        return roteiro.BLOCKED in str(error)
    return False
(Path(sys.argv[2]) / "dentro.txt").write_text("x")
print(blocked(lambda: (Path(sys.argv[3]) / "fora.txt").write_text("x")), blocked(lambda: list(profile.iterdir())),
      blocked(lambda: subprocess.run([sys.executable, "-V"])), Path.home() != profile)
"""
            done = subprocess.run([sys.executable, "-c", code, str(Path(__file__).resolve().parent), base, outside], capture_output=True, text=True, timeout=30)
            self.assertEqual(done.stdout.split(), ["True"] * 4, done.stderr)


class ExitTest(unittest.TestCase):
    def results(self, *codes):
        with patch.object(roteiro, "run_part", side_effect=codes):
            return quiet(roteiro.main, ["pasta"])

    def test_part_not_tested_never_looks_approved(self):
        self.assertEqual(self.results(0, 0, 0, 0)[0], roteiro.CLEAN)
        code, output = self.results(0, 2, 0, 0)
        self.assertEqual(code, roteiro.UNTESTED)
        self.assertIn("não é aprovação", output)
        self.assertEqual(self.results(2, 1, 0, 0)[0], roteiro.FOUND)

    def test_crash_and_time_limit_count_as_not_tested(self):
        for outcome in (dict(return_value=subprocess.CompletedProcess([], 3221225477)), dict(side_effect=subprocess.TimeoutExpired("x", 1))):
            with patch.object(roteiro.subprocess, "run", **outcome):
                code, output = quiet(roteiro.run_part, "pasta", "lotes", False)
            self.assertEqual(code, roteiro.UNTESTED)
            self.assertIn("NÃO TESTADO: lotes", output)

    def test_folder_without_the_code_is_not_tested(self):
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, "-X", "utf8", roteiro.__file__, folder, "--parte", "lotes"], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(done.returncode, roteiro.UNTESTED, done.stdout + done.stderr)
        self.assertIn("NÃO TESTADO", done.stdout)

    def test_missing_module_does_not_count_and_broken_part_counts(self):
        fixture = roteiro.Fixture(Path("base"), Path("pessoa"))
        with fixture.optional("parte nova"):
            import modulo_que_nao_existe  # noqa: F401
        with fixture.optional("parte quebrada"):
            raise ValueError("falhou")
        self.assertEqual((len(fixture.absent), len(fixture.missing)), (1, 1))


class DiscoveryTest(unittest.TestCase):
    def test_reads_routes_and_parameters_from_the_code(self):
        exact, prefixes, words = roteiro.declared_routes(SERVER, [SCREEN])
        self.assertEqual(exact, {"/api/um": {}, "/api/dois": dict(dia=False, chave=True), "/api/tres": dict(dia=False, chave=True), "/api/tela/busca": dict(q=False)})
        self.assertEqual(prefixes, {"/api/item/"})
        self.assertIn("resumo", words)

    def test_reads_write_routes_from_the_code(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, text in (("editing", EDITING), ("notes", NOTES)):
                (Path(folder) / (name + ".py")).write_text(text, encoding="utf-8")
            found = roteiro.declared_posts(Path(folder))
        self.assertEqual(found["/api/nota"][0], {"texto", "id"})
        self.assertLessEqual({"salvar", "excluir"}, set(found["/api/nota"][1]))
        self.assertEqual(found["/api/marca"], ({"chave"}, [None]))

    def test_fills_parameters_with_what_the_other_routes_answered(self):
        given = roteiro.given_for("/api/card/anexo", ["tarefa", "id"], {"/api/card": dict(id="card-1", anexos=[dict(id="anexo-1")])})
        self.assertIn(dict(tarefa="card-1", id="anexo-1"), given)


class RulesTest(unittest.TestCase):
    def setUp(self):
        self.report, self.secrets = roteiro.Report(), roteiro.Secrets()

    def rules(self):
        return [rule for rule, _, _ in self.report.items]

    def test_filter_accuses_what_was_left_and_ignores_the_route_that_does_not_filter(self):
        one, two = self.secrets.restricted("a"), self.secrets.restricted("b")
        free = {"/api/x": dict(a=one, b=two)}
        roteiro.check_filter(self.report, self.secrets, free, free)
        self.assertEqual(self.rules(), [])
        roteiro.check_filter(self.report, self.secrets, free, {"/api/x": {}})
        self.assertEqual(self.rules(), [])
        roteiro.check_filter(self.report, self.secrets, free, {"/api/x": dict(b=two)})
        self.assertEqual(list(self.report.items), [("filtro", "b", "/api/x em b")])

    def test_link_accuses_the_field_removed_from_only_some_hidden_items(self):
        hidden = {"c1": "aberto", "c2": "arquivado"}
        open_ = {"/api/x": [dict(id="c1", dono="f"), dict(id="c2", dono="f")]}
        roteiro.check_links(self.report, hidden, open_, {"/api/x": [dict(id="c1"), dict(id="c2")]})
        self.assertEqual(self.rules(), [])
        roteiro.check_links(self.report, hidden, open_, {"/api/x": [dict(id="c1"), dict(id="c2", dono="f")]})
        self.assertEqual(self.rules(), ["vínculo"])

    def test_kept_answer_must_match_a_server_just_started(self):
        text = self.secrets.restricted("a")
        roteiro.check_kept(self.report, self.secrets, {}, {"/api/x": [text]}, {"/api/x": [text]})
        self.assertEqual(self.rules(), [])
        roteiro.check_kept(self.report, self.secrets, {}, {"/api/x": [text]}, {"/api/x": []})
        self.assertEqual(self.rules(), ["guardado"])

    def probe(self, call):
        writer = roteiro.Writer.__new__(roteiro.Writer)
        writer.report, writer.tried, writer.operations, writer.kept = self.report, 0, [], lambda wanted, everywhere=False: [wanted] if wanted in stored else []
        stored = []

        def save(target, text):
            roteiro.WRITTEN.add("x.md")
            return call(stored, target, text)
        writer.probe("gravar", ["titulo", "nota"], save, lambda target: ("segredo-" + target, "segredo-" + target))

    def test_write_accuses_the_field_that_accepts_what_another_refuses(self):
        def call(stored, target, text):
            if target == "titulo" and "segredo" in text:
                return False
            stored.append(text)
            return True
        self.probe(call)
        self.assertEqual(self.rules(), ["gravação"])

    def test_write_ignores_the_operation_that_protects_no_field(self):
        self.probe(lambda stored, target, text: stored.append(text) or True)
        self.assertEqual(self.rules(), [])

    def test_refused_request_that_left_text_behind_is_accused(self):
        self.probe(lambda stored, target, text: stored.append(text) or "segredo" not in text)
        self.assertEqual(set(self.rules()), {"recusa"})


if __name__ == "__main__":
    unittest.main()
