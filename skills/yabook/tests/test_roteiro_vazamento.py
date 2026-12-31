"""O roteiro que procura vazamento: isolamento, saídas, descoberta das rotas e cada regra, com respostas inventadas."""
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parent / "roteiros"
sys.path.insert(0, str(SCRIPTS))
import vazamento as roteiro  # noqa: E402

SERVER = '''
NAMES = ("resumo", "lista-longa")

class Handler:
    def do_GET(self):
        if url.path == "/api/um":
            return 1
        if url.path in ("/api/dois", "/api/tres"):
            return query.get("dia"), query["chave"]
        if url.path.startswith("/api/item/"):
            if part.startswith("dentro/"):
                return 3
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
import vazamento as roteiro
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
outside, inside = sys.argv[3], sys.argv[2]
git = lambda *words, **options: lambda: subprocess.run(["git", *words], capture_output=True, **options)
print(blocked(lambda: os.system("exit 0")), blocked(lambda: os.utime(outside, (1, 1))), blocked(lambda: os.chmod(outside, 0o700)),
      blocked(git("init", "-q", outside)), blocked(git("-C", outside, "status")), blocked(git("status", cwd=outside)),
      blocked(git("--git-dir=" + outside, "status")), blocked(git("clone", "x", "y")), blocked(git("init", "../fora")))
print(blocked(git("init", "-q", cwd=inside)), blocked(git("-C", inside, "status")), blocked(git("-C", sys.argv[1], "rev-parse", "HEAD")),
      blocked(lambda: os.utime(inside, (1, 1))))
"""
            done = subprocess.run([sys.executable, "-c", code.replace("import subprocess", "import os, subprocess", 1), str(SCRIPTS), base, outside], capture_output=True, text=True, timeout=30)
            lines = done.stdout.splitlines()
            self.assertEqual([set(line.split()) for line in lines], [{"True"}, {"True"}, {"False"}], done.stdout + done.stderr)

    def test_cleans_a_git_repository_and_warns_when_the_folder_stays(self):
        base = Path(tempfile.mkdtemp(prefix=roteiro.PREFIX))
        (base / "a.txt").write_text("texto", encoding="utf-8")
        for words in (("init", "-q"), ("add", "."), ("-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "-q", "-m", "x")):
            subprocess.run(["git", *words], cwd=base, check=True, capture_output=True)
        _, output = quiet(roteiro.clean, base)
        self.assertEqual((base.exists(), output), (False, ""))
        with tempfile.TemporaryDirectory(prefix=roteiro.PREFIX) as stuck, patch.object(roteiro.shutil, "rmtree"), patch.object(roteiro.time, "sleep"):
            self.assertIn("AVISO", quiet(roteiro.clean, stuck)[1])


class ExitTest(unittest.TestCase):
    def results(self, *codes):
        with patch.object(roteiro, "run_part", side_effect=codes):
            return quiet(roteiro.main, ["--pasta", "pasta"])

    def test_part_not_tested_never_looks_approved(self):
        self.assertEqual(self.results(*[0] * len(roteiro.PARTS))[0], roteiro.CLEAN)
        code, output = self.results(0, 2, *[0] * (len(roteiro.PARTS) - 2))
        self.assertEqual(code, roteiro.UNTESTED)
        self.assertIn("não é aprovação", output)
        self.assertEqual(self.results(2, 1, *[0] * (len(roteiro.PARTS) - 2))[0], roteiro.FOUND)

    def test_crash_and_time_limit_count_as_not_tested(self):
        for wait in (dict(return_value=3221225477), dict(side_effect=[subprocess.TimeoutExpired("x", 1), None])):
            with patch.object(roteiro.subprocess, "Popen") as started:
                started.return_value.wait = Mock(**wait)
                started.return_value.poll.return_value = None
                code, output = quiet(roteiro.run_part, "pasta", "lotes", False, set())
            self.assertEqual(code, roteiro.UNTESTED)
            self.assertIn("NAO TESTADO: parte %s" % roteiro.named("lotes"), output)

    def run_script(self, *args, **env):
        return subprocess.run([sys.executable, "-X", "utf8", roteiro.__file__, *args], capture_output=True, text=True, encoding="utf-8", timeout=30, env=dict(os.environ, **env))

    def test_folder_without_the_code_is_not_tested_and_leaves_nothing_behind(self):
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as own:  # temporária só desta rodada: outra pode estar em curso
            done = self.run_script("--pasta", folder, "--parte", roteiro.named("lotes"), TEMP=own, TMP=own, TMPDIR=own)
            self.assertEqual(list(Path(own).iterdir()), [])
        self.assertEqual(done.returncode, roteiro.UNTESTED, done.stdout + done.stderr)
        self.assertIn("NAO TESTADO: parte", done.stdout)

    def test_own_error_never_looks_like_an_accusation(self):
        with patch.object(roteiro, "main", side_effect=RuntimeError("quebrou")):
            code, output = quiet(roteiro.safe_main)
        self.assertEqual(code, roteiro.UNTESTED)
        self.assertIn("NAO TESTADO", output)
        self.assertEqual(self.run_script("--pasta", ".", "--parte", "9/9").returncode, roteiro.UNTESTED)

    def test_counts_the_parts(self):
        self.assertEqual(self.run_script("--partes").stdout.strip(), str(len(roteiro.PARTS)))

    def test_worker_leaves_and_cleans_when_the_outer_process_dies(self):
        base = tempfile.mkdtemp(prefix=roteiro.PREFIX)
        inner = "import os, sys, threading, time; sys.path.insert(0, sys.argv[1]); import vazamento as r; " \
                "threading.Thread(target=r.leave_with, args=(os.getppid(), sys.argv[2], False), daemon=True).start(); print('ok', flush=True); time.sleep(20)"
        outer = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', *sys.argv[1:]]); time.sleep(20)"
        process = subprocess.Popen([getattr(sys, "_base_executable", None) or sys.executable, "-c", outer, inner, str(SCRIPTS), base], stdout=subprocess.PIPE)
        process.stdout.readline()
        process.kill()
        process.wait()
        process.stdout.read()  # termina quando o de dentro também sai
        process.stdout.close()
        self.assertFalse(Path(base).exists())

    def test_programs_opened_by_the_worker_do_not_hang(self):
        code = "import os, subprocess, sys, threading; sys.path.insert(0, sys.argv[1]); import vazamento as r; " \
               "threading.Thread(target=r.leave_with, args=(os.getppid(), 'x', True), daemon=True).start(); subprocess.run(['git', '--version'], timeout=15)"
        self.assertEqual(subprocess.run([sys.executable, "-c", code, str(SCRIPTS)], capture_output=True, timeout=30).returncode, 0)

    def test_never_prints_the_secret(self):
        secrets = roteiro.Secrets()
        text = secrets.restricted("campo")
        _, output = quiet(roteiro.say, "ACUSOU: recusa: tarefas/%s.md pessoa7@lojainventada.com.br" % text)
        self.assertNotIn(roteiro.TERM, output)
        self.assertIsNone(roteiro.CODE.search(output))
        self.assertNotIn("lojainventada", output)

    def test_accusation_line(self):
        report = roteiro.Report()
        report.add("filtro", "card.nota", "/api/x em nota", "motivo")
        self.assertTrue(quiet(report.show, "pasta", "1/5")[1].startswith("ACUSOU: filtro: /api/x em nota\n"))

    def test_missing_module_does_not_count_and_broken_part_counts(self):
        fixture = roteiro.Fixture(Path("base"), Path("pessoa"))
        with fixture.optional("parte nova"):
            import modulo_que_nao_existe  # noqa: F401
        with fixture.optional("parte quebrada"):
            raise ValueError("falhou")
        with tempfile.TemporaryDirectory() as folder, patch.object(sys, "path", [folder, *sys.path]):
            package = Path(folder) / "pacote_inventado"
            package.mkdir()
            (package / "__init__.py").write_text("", encoding="utf-8")
            (package / "existe.py").write_text("", encoding="utf-8")
            with fixture.optional("módulo de outra versão"):
                from pacote_inventado import ausente  # noqa: F401
            with fixture.optional("função que mudou de nome"):
                from pacote_inventado.existe import funcao  # noqa: F401
        self.assertEqual((fixture.absent, [what for what, _ in fixture.missing]),
                         (["parte nova", "módulo de outra versão"], ["parte quebrada", "função que mudou de nome"]))


class DiscoveryTest(unittest.TestCase):
    def test_reads_routes_and_parameters_from_the_code(self):
        exact, prefixes, words = roteiro.declared_routes(SERVER, [SCREEN])
        self.assertEqual(exact, {"/api/um": {}, "/api/dois": dict(dia=False, chave=True), "/api/tres": dict(dia=False, chave=True), "/api/tela/busca": dict(q=False)})
        self.assertEqual(prefixes, {"/api/item/", "/api/item/dentro/"})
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


    def test_reads_the_keys_a_function_takes_from_a_request(self):
        source = "def a(body):\n    return body['x'], body.get('y'), (body or {}).get('z')\ndef b(body):\n    return body['w']\n"
        self.assertEqual(roteiro.keys_read(source, ("body",), ("a",)), {"body": {"x", "y", "z"}})
        self.assertEqual(roteiro.keys_read(source, ("body",)), {"body": {"x", "y", "z", "w"}})


class UntestedTest(unittest.TestCase):
    """O que não foi exercitado aparece, e só o que está em `LIMITS` não muda a saída."""

    def test_only_the_listed_limit_does_not_change_the_result(self):
        listed = next(iter(next(iter(roteiro.LIMITS.values()))))
        fixed = sorted(roteiro.FIXED[1])[0]
        untested, known = roteiro.sort_missing([(listed, "motivo"), ("task novo: --campo-novo", roteiro.REFUSED), (fixed, roteiro.REFUSED), (fixed, "nada foi gravado")])
        self.assertEqual([what for what, _ in untested], ["task novo: --campo-novo", fixed])
        self.assertEqual(sum(map(len, known.values())), 2)

    def test_known_field_name_in_a_new_command_is_not_tested(self):
        writer = roteiro.Writer.__new__(roteiro.Writer)
        writer.fixture = roteiro.Fixture(Path("base"), Path("pessoa"))
        writer.report, writer.tried, writer.operations, writer.kept = roteiro.Report(), 0, [], lambda *_: []

        def call(target, _):
            roteiro.WRITTEN.add("x.md")
            return target == "titulo"
        names = ["--origem", "--tipo", "--card", "id"]
        writer.probe("task novo", ["titulo", *names], call, lambda target: ("a", "a"))
        self.assertEqual([what for what, _ in roteiro.sort_missing(writer.fixture.missing)[0]], ["task novo: " + name for name in names])

    def details(self, refused):
        """O que fica sem teste quando os itens `refused` passam a responder 404 com o termo. Só o 1 e o 4 têm o que esconder."""
        fixture, reader = roteiro.Fixture(Path("base"), Path("pessoa")), roteiro.Reader.__new__(roteiro.Reader)
        text, plain = fixture.secrets.restricted("decisão"), fixture.secrets.plain("decisão")
        fixture.hidden["card-1"] = "da empresa"
        label = "/api/decisoes/"
        reader.always, reader.details, reader.refused, reader.unused, reader.untested = set(), [(label, label + str(number)) for number in range(1, 5)], {}, [], lambda *_: []
        simple = {"/api/decisoes": [dict(chave="1", resumo=text), dict(chave="2", resumo=plain), dict(chave="3", resumo=plain), dict(chave="4", card="card-1")]}
        rounds = [contextlib.nullcontext(Mock(ask=lambda path, gone=gone: (404, None) if path[-1] in gone else (200, dict(texto=plain)))) for gone in ("", refused)]
        with patch.object(roteiro, "Running", side_effect=rounds), patch.object(roteiro, "answered", return_value=simple), patch.object(fixture, "write_terms"):
            roteiro.routes_with_id(roteiro.Report(), fixture, reader, lambda _: None, True)
        return [what for what, _ in roteiro.sort_missing(fixture.missing)[0]]

    def test_not_found_only_counts_as_hidden_when_the_item_had_something_to_hide(self):
        self.assertEqual(self.details("14"), [])
        self.assertEqual(self.details("124"), ["/api/decisoes/ com o termo: 404 em item sem nada a esconder"])

    def test_result_tells_how_many_have_no_protection(self):
        def part(_version, _part, _keep, unprotected):
            unprotected.update(("/api/x", "task novo"))
            return roteiro.CLEAN
        with patch.object(roteiro, "run_part", part):
            self.assertEqual(quiet(roteiro.main, ["--pasta", "."]), (0, "Resultado: nada acusado; 2 rotas ou gravações sem proteção\n"))

    def test_route_that_stops_answering_with_the_term_is_not_tested(self):
        missing, report, secrets = [], roteiro.Report(), roteiro.Secrets()
        free = {"/api/x": secrets.restricted("a"), "/api/y": "nada"}
        both = roteiro.answered_both(missing, free, {"/api/y": "nada"}, "com o termo")
        roteiro.check_filter(report, secrets, both, {"/api/y": "nada"})
        self.assertEqual(([what for what, _ in missing], report.items), (["/api/x com o termo"], {}))

    def test_item_that_stops_answering_does_not_count_as_hidden(self):
        secrets = roteiro.Secrets()
        one, two = secrets.restricted("a"), secrets.restricted("b")
        reader = roteiro.Reader.__new__(roteiro.Reader)
        reader.details, reader.refused, reader.unused = [("/api/x/", "/api/x/1"), ("/api/x/", "/api/x/2")], {}, []
        answers = {"/api/x/1": (200, one), "/api/x/2": (200, two)}
        running = Mock(ask=lambda path: answers[path])
        found = reader.deep(running, {}, True)
        self.assertEqual(reader.refused, {})
        answers["/api/x/1"] = (500, None)
        free, bound = roteiro.paired(found, reader.deep(running, {}, True))
        self.assertEqual((free, bound), ({"/api/x/": [two]}, {"/api/x/": [two]}))
        fixture = roteiro.Fixture(Path("base"), Path("pessoa"))
        roteiro.not_answered(fixture, reader, bound, "com o termo", found, {})
        self.assertEqual([what for what, _ in roteiro.sort_missing(fixture.missing)[0]], ["/api/x/ com o termo: 500"])

    def test_field_the_command_refused_or_ignored_is_named(self):
        writer = roteiro.Writer.__new__(roteiro.Writer)
        writer.fixture = roteiro.Fixture(Path("base"), Path("pessoa"))
        writer.report, writer.tried, writer.operations, writer.said, writer.kept = roteiro.Report(), 0, [], "", lambda *_: []

        def call(target, text):
            writer.said = "nota não vale em gravar" if target == "nota" else ""
            if target == "titulo":
                roteiro.WRITTEN.add("x.md")
            return target in ("titulo", "previa")
        writer.probe("gravar", ["titulo", "novo", "previa", "nota"], call, lambda target: ("a", "a"))
        self.assertEqual([what for what, _ in writer.fixture.missing], ["gravar: novo", "gravar: previa"])
        writer.fixture.missing.clear()
        writer.probe("ver", ["previa"], call, lambda target: ("a", "a"))
        writer.probe("abrir", ["novo"], call, lambda target: ("a", "a"))
        self.assertEqual([re.sub(",.*", "", why) for _, why in writer.fixture.missing], ["só leu", "não consegui fazer gravar"])

    def test_batch_puts_the_text_in_hours_and_questions(self):
        writer = roteiro.Writer.__new__(roteiro.Writer)
        writer.tried, writer.cards, writer.model = 0, ["card-1"], ""
        self.assertEqual(writer.request("horas", "obs", None, "texto")["horas"][0]["obs"], "texto")
        self.assertEqual(writer.request("perguntas", "texto", None, "texto")["perguntas"][0], dict(texto="texto", sobre="card-1"))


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

    def test_hidden_document_must_not_show_up_anywhere(self):
        code = self.secrets.plain("documento")
        buried = set(roteiro.codes(code, "n"))
        roteiro.check_buried(self.report, self.secrets, buried, {"/api/x": ["outro"]})
        self.assertEqual(self.rules(), [])
        roteiro.check_buried(self.report, self.secrets, buried, {"/api/x": [dict(trecho=code)]})
        self.assertEqual(self.rules(), ["oculto"])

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
        writer.fixture, writer.said = roteiro.Fixture(Path("base"), Path("pessoa")), ""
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
