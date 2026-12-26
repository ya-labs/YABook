import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import fmt, precommit_hook
from tasks_runtime.commands import Tasks
from tasks_runtime.store import Conflict, TaskStore, atomic_write, scaffold

GIT_ENV = dict(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.com", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")


class FormatTest(unittest.TestCase):
    def test_roundtrip_frontmatter(self):
        data = dict(id="demanda-1001", tipo="demanda", titulo="Ajustar: limite, desconto", coluna="backlog",
                    demanda="1001", issue=["org/repo#10"], refs=["confidencial:pagina"], prazo="2026-11-14")
        text = fmt.join_frontmatter(data, "## Registro\n- nota", ("id",))
        parsed, body = fmt.split_frontmatter(text)
        self.assertEqual(parsed, data)
        self.assertEqual(body.strip(), "## Registro\n- nota")

    def test_rejects_unsupported_yaml(self):
        for text in ("a: &x 1", "a: [1, 2", "a: 1\na: 2", "a:\n\t- 1"):
            with self.assertRaises(fmt.FormatError, msg=text):
                fmt.loads(text)

    def test_default_quadro_parses(self):
        from tasks_runtime.store import DEFAULT_QUADRO, DEFAULT_CONFIG, validate_quadro
        columns = validate_quadro(fmt.loads(DEFAULT_QUADRO))
        self.assertEqual([c["papel"] for c in columns],
                         ["entrada", "pronto", "ativo", "validacao", "concluido", "arquivado"])
        self.assertEqual(fmt.loads(DEFAULT_CONFIG)["ficha"], dict(horas_dia=8, arredondamento=1))


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def task(self, **extra):
        return dict(dict(id="demanda-1001", tipo="demanda", titulo="Ajustar limite", coluna="backlog"), **extra)

    def aged(self, name, text=None, seconds=60):
        """Grava como outro processo faria e envelhece o arquivo, para ele poder ser reaproveitado."""
        path = self.root / "tarefas" / (name + ".md")
        if text is not None:
            path.write_text(text, encoding="utf-8", newline="\n")
        stamp = time.time() - seconds
        os.utime(path, (stamp, stamp))
        return path

    def task_text(self, name, title):
        return fmt.join_frontmatter(dict(id=name, tipo="tarefa", titulo=title, coluna="backlog"), "", ("id",))

    def titles(self):
        return [task["data"]["titulo"] for task in self.store.list()]

    @unittest.skipUnless(os.name == "nt", "a espera limitada é do msvcrt")
    def test_lock_keeps_waiting_when_windows_gives_up(self):
        import msvcrt
        real, refusals = msvcrt.locking, [OSError(36, "Resource deadlock avoided"), OSError(13, "Permission denied")]

        def locking(*args):
            if refusals:
                raise refusals.pop()
            return real(*args)

        with patch("msvcrt.locking", side_effect=locking):
            with self.store.lock():
                self.assertEqual(refusals, [])

    def test_list_reads_again_only_what_changed(self):
        self.aged("a", self.task_text("a", "Um"))
        self.aged("b", self.task_text("b", "Dois"))
        self.assertEqual(self.titles(), ["Um", "Dois"])
        with patch.object(fmt, "split_frontmatter", wraps=fmt.split_frontmatter) as parse:
            self.assertEqual(self.titles(), ["Um", "Dois"])
            self.assertEqual(parse.call_count, 0)
            self.aged("b", self.task_text("b", "Três"), seconds=30)
            self.assertEqual(self.titles(), ["Um", "Três"])
            self.assertEqual(parse.call_count, 1)
        self.aged("c", self.task_text("c", "Novo"))
        (self.root / "tarefas" / "a.md").unlink()
        self.assertEqual(self.titles(), ["Três", "Novo"])

    def test_list_does_not_trust_a_recent_file(self):
        path = self.aged("a", self.task_text("a", "Um"), seconds=0)
        stat = path.stat()
        self.assertEqual(self.titles(), ["Um"])
        path.write_text(self.task_text("a", "Ja"), encoding="utf-8", newline="\n")
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # mesma data e mesmo tamanho
        self.assertEqual(path.stat().st_size, stat.st_size)
        self.assertEqual(self.titles(), ["Ja"])

    def test_list_returns_independent_copies(self):
        self.aged("a", self.task_text("a", "Um"))
        self.store.list()
        self.store.list()[0]["data"]["titulo"] = "Alterado fora"
        self.assertEqual(self.titles(), ["Um"])

    def test_summary_skips_duplicates_and_review_keeps_them(self):
        tasks = Tasks(self.store, {})
        with patch.object(Tasks, "suspected_duplicates", return_value=["par"]) as search:
            tasks.summary()
            search.assert_not_called()
            self.assertEqual(tasks.review()["possiveis_duplicatas"], ["par"])

    def test_save_get_and_normalize(self):
        rev = self.store.save(self.task(demanda=1001, issue="org/repo#1"), "corpo")
        got = self.store.get("demanda-1001")
        self.assertEqual(got["revision"], rev)
        self.assertEqual(got["data"]["demanda"], "1001")
        self.assertEqual(got["data"]["issue"], ["org/repo#1"])
        self.assertIn("criada", got["data"])
        self.assertEqual(got["body"].strip(), "corpo")

    def test_stale_revision_is_refused_without_losing_data(self):
        first = self.store.save(self.task())
        second = self.store.save(dict(self.task(), titulo="Novo título"), "", first)
        with self.assertRaises(Conflict):
            self.store.save(dict(self.task(), titulo="Edição antiga"), "", first)
        self.assertEqual(self.store.get("demanda-1001")["data"]["titulo"], "Novo título")
        self.assertEqual(self.store.get("demanda-1001")["revision"], second)
        with self.assertRaises(Conflict):
            self.store.save(self.task())

    def test_creation_time_is_preserved(self):
        rev = self.store.save(self.task(criada="2026-01-01T00:00:00-03:00"))
        self.store.save(dict(self.task(), criada="outra"), "", rev)
        self.assertEqual(self.store.get("demanda-1001")["data"]["criada"], "2026-01-01T00:00:00-03:00")

    def test_validation(self):
        for extra in (dict(coluna="inexistente"), dict(prazo="14/11/2026"), dict(prazo="2026-02-30"),
                      dict(issue=["sem-numero"]), dict(refs=["outro:x"]), dict(tipo="bug"), dict(titulo=" "),
                      dict(id="Maiúsculo")):
            with self.assertRaises(ValueError, msg=extra):
                self.store.save(self.task(**extra))
        self.assertEqual(self.store.list(), [])

    def test_terms_block_writing(self):
        store = TaskStore(self.root, terms=["Cliente Exemplo"])
        with self.assertRaises(ValueError) as error:
            store.save(self.task(titulo="Ajuste do cliente exemplo"))
        self.assertIn("Cliente Exemplo", str(error.exception))
        self.assertFalse(store.exists("demanda-1001"))
        store.save(self.task(titulo="Ajuste de exemplos"))

    def test_write_waits_for_a_reader_to_release_the_file(self):
        """No Windows, trocar o arquivo falha enquanto outro processo o lê."""
        real, calls = os.replace, []

        def replace(source, target):
            calls.append(target)
            if len(calls) == 1:
                raise PermissionError(13, "Acesso negado")
            real(source, target)

        path = self.root / "nota.md"
        with patch("tasks_runtime.store.os.replace", replace):
            atomic_write(path, "novo\n")
        self.assertEqual(path.read_text(encoding="utf-8"), "novo\n")

    def test_read_waits_for_a_writer_to_release_the_file(self):
        """A tela lê o quadro enquanto um agente grava; a recusa momentânea não pode derrubar a leitura."""
        self.store.save(self.task())
        real, calls = Path.read_text, []

        def read_text(path, *args, **kwargs):
            calls.append(path)
            if len(calls) == 1:
                raise PermissionError(13, "Acesso negado")
            return real(path, *args, **kwargs)

        for read in (self.store.list, lambda: [self.store.get("demanda-1001")]):
            calls.clear()
            self.store._parsed = {}
            with patch.object(Path, "read_text", read_text):
                self.assertEqual([task["data"]["id"] for task in read()], ["demanda-1001"])
            self.assertEqual(len(calls), 2)

    def test_returned_revision_matches_the_file_with_windows_line_endings(self):
        tasks = Tasks(self.store)
        identifier = tasks.add("tarefa", "Alvo")["id"]
        revision = tasks.edit(identifier, append="linha 1\r\nlinha 2")["revision"]
        self.assertEqual(revision, self.store.get(identifier)["revision"])

    def test_new_id(self):
        self.assertEqual(self.store.new_id("demanda", 1001), "demanda-1001")
        self.store.save(self.task())
        self.assertEqual(self.store.new_id("demanda", "1001"), "demanda-1001-2")
        self.assertEqual(self.store.new_id("tarefa", title="Revisar fluxo de horas"), "tarefa-revisar-fluxo-de-horas")


class PrecommitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "dados"
        self.env = patch.dict(os.environ, GIT_ENV)
        self.env.start()
        scaffold(self.root)
        self.git("init", "-q", "-b", "main")
        self.git("config", "core.hooksPath", ".githooks")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def git(self, *args, check=True):
        return subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True, check=check, encoding="utf-8")

    def commit(self, name, text):
        (self.root / "tarefas" / name).write_text(text, encoding="utf-8")
        self.git("add", "-A")
        return self.git("commit", "-q", "-m", "teste", check=False)

    def test_blocks_term_from_local_list(self):
        terms = Path(self.tmp.name) / "termos.txt"
        terms.write_text("# comentário\nCliente Exemplo\n", encoding="utf-8")
        self.git("config", "yabook.terms", str(terms))
        result = self.commit("a.md", "titulo: ajuste do CLIENTE EXEMPLO\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Cliente Exemplo", result.stderr)
        self.git("reset", "-q")
        (self.root / "tarefas" / "a.md").unlink()
        self.assertEqual(self.commit("b.md", "titulo: exemplos de clientes\n").returncode, 0)

    def test_list_with_bom_keeps_the_first_term(self):
        terms = Path(self.tmp.name) / "termos.txt"
        terms.write_text("Cliente Exemplo\nOutro\n", encoding="utf-8-sig")
        self.assertEqual(precommit_hook.load_terms(terms), ["Cliente Exemplo", "Outro"])

    def test_term_after_unicode_line_separator_is_found(self):
        diff = "+++ b/tarefas/a.md\n@@ -0,0 +1 @@\n+um\u2028Cliente Exemplo\n"
        self.assertEqual(precommit_hook.staged_hits(["Cliente Exemplo"], lambda *args: diff),
                         [("tarefas/a.md", "Cliente Exemplo")])

    def test_accents_are_read_as_utf8_whatever_the_system_encoding(self):
        """Python anterior ao 3.15 no Windows lê a saída do Git em cp1252."""
        real = subprocess.run

        def legacy(args, **options):
            raw = real(args, capture_output=True)
            return subprocess.CompletedProcess(args, raw.returncode,
                                               raw.stdout.decode(options.get("encoding") or "cp1252", "replace"), "")

        (self.root / "a.md").write_text("obra do Município\n", encoding="utf-8")
        self.git("add", "a.md")
        with patch.object(precommit_hook.subprocess, "run", legacy):
            hits = precommit_hook.staged_hits(["Município"], lambda *args: precommit_hook._git("-C", str(self.root), *args))
        self.assertEqual(hits, [("a.md", "Município")])

    def test_warns_without_list(self):
        result = self.commit("a.md", "titulo: qualquer\n")
        self.assertEqual(result.returncode, 0)
        self.assertIn("lista de termos proibidos ausente", result.stderr)


if __name__ == "__main__":
    unittest.main()
