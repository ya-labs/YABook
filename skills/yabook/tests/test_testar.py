"""`testar.py`: roda os testes do que mudou, repete o que falhou e resume, sem esconder o instável."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import testar

T = "skills/yabook/tests/"
CASE = "import os, pathlib, subprocess, sys, time, unittest\nclass A(unittest.TestCase):\n"
UNSTABLE = """    def test_vai_e_volta(self):
        mark = pathlib.Path("marca")
        if not mark.exists():
            mark.write_text("")
            self.fail("só na primeira")
"""


class TestarTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "repo"
        self.config = Path(folder.name) / "config.json"
        temp = Path(folder.name) / "temp"
        temp.mkdir()
        self.write("test_0_isolamento.py", "")
        for item in (patch.dict(os.environ, YABOOK_CONFIG=str(self.config)),
                     patch.object(testar.tempfile, "gettempdir", return_value=str(temp))):
            item.start()
            self.addCleanup(item.stop)

    def write(self, name, text, folder=T):
        path = self.root / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return folder + name

    def run_it(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = testar.main(list(args), self.root)
        return code, output.getvalue()

    def stats(self):
        return [json.loads(line) for line in
                self.config.with_name("hook-stats.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_failure_shows_the_useful_part_and_the_full_log_stays_in_a_file(self):
        bad = self.write("test_ruim.py", CASE + "    def test_ruim(self):\n        print('ruído')\n"
                         "        self.fail('quebrou aqui, ação')\n    def test_bom(self): pass\n")
        good = self.write("test_bom.py", CASE + "    def test(self): pass\n    @unittest.skip('x')\n    def test_b(self): pass\n")
        code, output = self.run_it(bad, good)
        self.assertEqual(code, testar.FAILED)
        self.assertIn("FALHOU: test_ruim.A.test_ruim\n", output)
        self.assertIn("quebrou aqui, ação", output)
        self.assertIn("4 testes em", output)
        self.assertIn("1 falha(s), 0 instável(is), 1 pulado(s)", output)
        self.assertNotIn("ruído", output)
        folder = Path(output.split("Registro completo: ")[1].splitlines()[0])
        self.assertIn("ruído", (folder / "test_ruim.log").read_text(encoding="utf-8"))
        event, = self.stats()
        self.assertEqual((event["event"], event["result"], event["testes"], event["falhas"]), ("Testes", "falhou", 4, 1))

    def test_failure_is_told_before_the_other_files_finish(self):
        bad = self.write("test_a.py", CASE + "    def test(self): self.fail('x')\n")
        late = self.write("test_b.py", CASE + "    def test(self): pass\n")
        told = []
        real = testar.Runner.run

        def run(runner, name, *rest):
            if name == "test_b":
                told.append(output.getvalue())
            return real(runner, name, *rest)

        with contextlib.redirect_stdout(io.StringIO()) as output, patch.object(testar, "workers", return_value=1), \
                patch.object(testar.Runner, "run", autospec=True, side_effect=run):
            self.assertEqual(testar.main([bad, late], self.root), testar.FAILED)
        line = next(line for line in told[0].splitlines() if line.startswith("Falhou agora: test_a,"))
        self.assertTrue(Path(line.split("Registro: ")[1]).is_file())
        self.assertNotIn("Falhou agora: test_b", output.getvalue())

    def test_a_failure_in_a_file_that_runs_alone_is_told_too(self):
        with patch.object(testar, "ALONE", {"test_a"}):
            _, output = self.run_it(self.write("test_a.py", CASE + "    def test(self): self.fail('x')\n"))
        self.assertEqual(output.count("Falhou agora: test_a,"), 1)

    def test_the_command_follows_the_history(self):
        changed = self.write("solto.py", "", "skills/yabook/scripts/")
        first, likely = (self.write("test_%s.py" % name, "import solto\n") for name in "ab")
        git = lambda *args: subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)
        git("init", "-q"), git("config", "user.name", "Teste"), git("config", "user.email", "teste@yabook.invalid")
        for names in ((first,), (changed, likely)):
            git("add", *names), git("commit", "-qm", "x")
        _, output = self.run_it("--listar", changed)
        self.assertIn("  - test_b\n  - test_a\n", output)

    def test_changes_are_compared_with_dev(self):
        with patch.object(testar.escolha, "changed_files", return_value=[]) as changed:
            self.run_it("--listar")
        changed.assert_called_once_with("origin/dev", self.root)

    def test_unstable_is_named_with_the_first_error_and_never_exits_zero(self):
        code, output = self.run_it(self.write("test_a.py", CASE + UNSTABLE))
        self.assertEqual(code, testar.UNSTABLE)
        self.assertIn("INSTÁVEL (falhou e passou sozinho): test_a.A.test_vai_e_volta", output)
        self.assertIn("só na primeira", output)
        self.assertIn("0 falha(s), 1 instável(is)", output)
        self.assertEqual(self.stats()[0]["instaveis"], ["test_a.A.test_vai_e_volta"])

    def test_one_unstable_does_not_soften_a_real_failure_in_the_same_file(self):
        code, output = self.run_it(self.write("test_a.py", CASE + UNSTABLE + "    def test_z(self): self.fail('sempre')\n"))
        self.assertEqual(code, testar.FAILED)
        self.assertIn("FALHOU: test_a.A.test_z", output)
        self.assertIn("1 falha(s), 1 instável(is)", output)

    def test_broken_import_and_class_setup_fail_with_the_file_name(self):
        code, output = self.run_it(
            self.write("test_a.py", "import nao_existe_mesmo\n"),
            self.write("test_b.py", CASE + "    @classmethod\n    def setUpClass(cls): raise OSError('sem preparo')\n    def test(self): pass\n"))
        self.assertEqual(code, testar.FAILED)
        for text in ("FALHOU: test_a\n", "nao_existe_mesmo", "FALHOU: test_b.A.setUpClass\n", "sem preparo"):
            self.assertIn(text, output)

    def test_every_broken_setup_is_named_and_does_not_hide_the_unstable(self):
        setup = "    @classmethod\n    def setUpClass(cls): raise OSError('preparo de ' + cls.__name__)\n    def test(self): pass\n"
        code, output = self.run_it(self.write(
            "test_a.py", CASE + UNSTABLE + "class B(unittest.TestCase):\n" + setup + "class C(unittest.TestCase):\n" + setup))
        self.assertEqual(code, testar.FAILED)
        for text in ("test_a.B.setUpClass", "preparo de B", "test_a.C.setUpClass", "preparo de C",
                     "INSTÁVEL (falhou e passou sozinho): test_a.A.test_vai_e_volta", "2 falha(s), 1 instável(is)"):
            self.assertIn(text, output)

    def test_unexpected_success_is_not_hidden_by_an_unstable(self):
        body = UNSTABLE + "    @unittest.expectedFailure\n    def test_z(self): pass\n"
        _, text = testar.Runner(self.root, self.config.parent, 60).run(
            "x", testar.python("test_a"), str(Path(self.write("test_a.py", CASE + body)).parent))
        if "UNEXPECTED SUCCESS" not in text:
            self.skipTest("este Python não informa o nome")
        (self.root / T / "marca").unlink()
        code, output = self.run_it(T + "test_a.py")
        self.assertEqual(code, testar.FAILED)
        self.assertIn("FALHOU: test_a.A.test_z", output)

    def test_many_failures_are_repeated_in_one_process(self):
        name = self.write("test_a.py", CASE + "    pass\nfor n in range(30):\n"
                          "    setattr(A, 'test_%d' % n, lambda self: self.fail('x'))\n")
        with patch.object(testar.Runner, "run", autospec=True, side_effect=testar.Runner.run) as run:
            code, output = self.run_it(name)
        self.assertEqual((code, run.call_count), (testar.FAILED, 2))
        self.assertIn("30 falha(s)", output)

    def test_the_guard_of_the_real_config_is_loaded_in_every_run(self):
        self.write("test_0_isolamento.py", "import os\nos.environ['PROTEGIDO'] = 'sim'\n")
        code, output = self.run_it(self.write(
            "test_a.py", CASE + UNSTABLE + "    def test_b(self): self.assertEqual(os.environ.get('PROTEGIDO'), 'sim')\n"))
        self.assertEqual(code, testar.UNSTABLE, output)

    def test_node_failure_keeps_the_name_and_the_error_without_the_stack(self):
        stack = "      at Test.run (node:internal/test_runner/test:1106:25)\n" * 15
        block = "test at a.test.js:%d:1\n✖ %s (46.7ms)\n  AssertionError: valores\n\n  %s\n" + stack + "    diff: 'simple'\n  }\n\n"
        found = testar.failures("ℹ fail 2\n\n✖ failing tests:\n\n" + block % (2, "abre (o) painel", "1 !== 2")
                                + block % (3, "fecha", "3 !== 4"))
        self.assertEqual(list(found), ["abre (o) painel", "fecha"])
        text = testar.excerpt(found["fecha"])
        self.assertIn("3 !== 4", text)
        self.assertNotIn("1 !== 2", text)
        self.assertNotIn("node:internal", text)

    def test_long_error_keeps_the_start_and_the_end(self):
        lines = testar.excerpt("\n".join("linha %d" % n for n in range(100))).splitlines()
        self.assertEqual((lines[0].strip(), lines[-1].strip(), len(lines)), ("linha 0", "linha 99", testar.LINES + 1))

    def test_hung_test_and_its_child_are_stopped(self):
        name = self.write("test_preso.py", CASE + "    def test(self):\n        subprocess.run([sys.executable, '-c', "
                          "'import time, pathlib; time.sleep(4); pathlib.Path(\"sobrou\").write_text(\"\")'])\n")
        started = time.monotonic()
        code, output = self.run_it("--limite", "1.5", name)
        self.assertEqual(code, testar.FAILED)
        self.assertIn("Passou do limite de 1.5 s", output)
        self.assertRegex(output, r"test \(test_preso\.A(?:\.test)?\) \.\.\. ")  # diz qual teste prendeu; o Python 3.10 não repete o nome
        time.sleep(max(0, 7 - (time.monotonic() - started)))
        self.assertFalse((self.root / T / "sobrou").exists())

    def test_unknown_file_keeps_its_own_exit_code(self):
        solto = self.write("solto.py", "", "skills/yabook/scripts/")
        code, output = self.run_it(solto)
        self.assertEqual(code, testar.UNKNOWN)
        self.assertIn("sem teste conhecido para: " + solto, output)

    def test_ci_adds_the_fixed_group_except_for_documents(self):
        fixed = self.write("test_fixo.py", CASE + "    def test(self): self.fail('pegou')\n")
        chosen = self.write("test_a.py", CASE + "    def test(self): pass\n")
        doc = self.write("a.md", "", "manual/")
        self.config.write_text('{"testes": {"ligado": false}}', encoding="utf-8")  # no CI, nada desliga
        with patch.object(testar.escolha, "FIXED", (fixed,)):
            code, output = self.run_it("--ci", chosen, doc)
            self.assertEqual(code, testar.FAILED)
            self.assertIn("  - test_a\n  - test_fixo\n", output)
            code, output = self.run_it("--ci", doc)
            self.assertEqual(code, 0)
            self.assertIn("nenhum teste a rodar", output)
            self.assertNotIn("test_fixo", self.run_it("--listar", chosen)[1])

    def test_ci_warns_about_unstable_and_unknown_without_failing(self):
        solto = self.write("solto.py", "", "skills/yabook/scripts/")
        with patch.object(testar.escolha, "FIXED", ()):
            code, output = self.run_it("--ci", solto, self.write("test_a.py", CASE + UNSTABLE))
        self.assertEqual(code, 0)
        self.assertIn("::warning title=Teste instável::test_a.A.test_vai_e_volta\n", output)
        self.assertIn("::warning title=Arquivo sem teste conhecido::" + solto + "\n", output)

    def test_ci_leaves_the_browser_screens_out_and_says_so(self):
        name = self.write("test_telas.py", CASE + "    def test(self): self.fail('x')\n", T + "telas/")
        with patch.object(testar.escolha, "FIXED", ()):
            code, output = self.run_it("--ci", name)
        self.assertEqual(code, 0)
        self.assertIn("A tela mudou", output)

    def test_screens_run_in_their_folder_when_their_tests_change(self):
        name = self.write("test_telas.py", CASE + "    def test_bom(self): pass\n    def test_tela(self): self.fail('ação sumiu')\n",
                          T + "telas/")
        code, output = self.run_it(name)
        self.assertEqual(code, testar.FAILED)
        for text in ("FALHOU: test_telas.A.test_tela\n", "ação sumiu", "2 testes em", "1 falha(s), 0 instável(is)"):
            self.assertIn(text, output)
        self.assertNotIn("A tela mudou", output)

    def test_changed_site_only_suggests_the_screens(self):
        site = self.write("app.js", "", testar.escolha.SITE)
        for args in ((site,), ("--listar", site)):
            _, output = self.run_it(*args)
            self.assertIn("python -m unittest discover -s " + testar.escolha.SCREEN_TESTS, output)
            self.assertNotIn(testar.escolha.SCREENS, output)

    def test_turned_off_runs_nothing_and_says_so(self):
        self.config.write_text('{"testes": {"ligado": false}}', encoding="utf-8")
        code, output = self.run_it(self.write("test_a.py", CASE + UNSTABLE))
        self.assertEqual(code, testar.UNKNOWN)
        self.assertIn("Nada rodou", output)
        self.assertFalse((self.root / T / "marca").exists())
        self.assertFalse(self.config.with_name("hook-stats.jsonl").exists())

    def test_old_python_address_and_subtests_become_one_test(self):
        line = "=" * 70 + "\nFAIL: test_x (test_a.A)%s\n" + "-" * 70 + "\nTraceback\nAssertionError: %s\n"
        found = testar.failures(line % (" (n=1)", "um") + line % (" (n=2)", "dois"))
        self.assertEqual(list(found), ["test_a.A.test_x"])
        self.assertIn("um", found["test_a.A.test_x"])

    def test_little_memory_means_one_at_a_time(self):
        for free, expected in ((0, 1), (2 ** 40, min(testar.JOBS, os.cpu_count() or 1))):
            with patch.object(testar, "free_memory", return_value=free):
                self.assertEqual(testar.workers(), expected)
        self.assertNotEqual(testar.free_memory(), 0)

    def test_timing_tests_exist_and_run_after_the_others(self):
        for name in testar.ALONE - {testar.escolha.SCREENS}:
            self.assertTrue((ROOT / T / (name + ".py")).exists(), name)
        order = []
        runner = testar.Runner(self.root, self.root, 1)
        with patch.object(runner, "run", side_effect=lambda name, *_: order.append(name) or (0, "")):
            runner.all([(name, [], "") for name in ("test_tasks_batch", "test_a", "test_b")])
        self.assertEqual(order[-1], "test_tasks_batch")

    def test_old_command_still_answers(self):
        for script in ("testar.py", "testes_da_mudanca.py"):
            result = subprocess.run([sys.executable, str(ROOT / ".github/scripts" / script), "--listar", T + "test_testar.py"],
                                    capture_output=True, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("  - test_testar\n", result.stdout)


if __name__ == "__main__":
    unittest.main()
