"""`testar.py`: roda os testes do que mudou, repete o que falhou e resume, sem esconder o instável."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import testar
import vagas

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
                     patch.object(testar.tempfile, "gettempdir", return_value=str(temp)),
                     patch.object(vagas, "FOLDER", Path(folder.name) / "vagas"),
                     patch.object(vagas, "free_memory", return_value=2 ** 40),
                     patch.object(vagas.os, "cpu_count", return_value=12)):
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

        with contextlib.redirect_stdout(io.StringIO()) as output, patch.object(testar, "JOBS", 1), \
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

    def test_the_total_follows_the_cores_and_the_free_memory(self):
        self.assertEqual(vagas.room(), (0, vagas.TOTAL))
        for free in (0, None):  # sem memória livre, ou sem saber dela: um por vez
            with patch.object(vagas, "free_memory", return_value=free):
                self.assertEqual(vagas.room(), (0, 1))
        with patch.object(vagas.os, "cpu_count", return_value=4):
            self.assertEqual(vagas.room(), (0, 2))

    def test_a_process_that_just_started_already_counts_its_memory(self):
        with patch.object(vagas, "free_memory", return_value=2 * vagas.MEMORY_PER_JOB):
            slots = [vagas.enter(self.fail, 0) for _ in range(2)]
            self.assertEqual(vagas.room(), (2, 2))
            with patch.object(vagas, "FRESH", 0):
                self.assertEqual(vagas.room(), (2, 4))
        for slot in slots:
            slot.release()

    def test_a_full_pc_queues_shows_the_position_and_starts_after_the_ceiling(self):
        slots = [vagas.enter(self.fail) for _ in range(vagas.TOTAL)]
        self.assertIsNone(vagas.extra())
        told, started = [], time.monotonic()
        late = vagas.enter(told.append, 1.2)
        self.assertTrue(1.2 <= time.monotonic() - started < 6)
        self.assertEqual(len(told), 1)
        self.assertIn("posição 1; 6 processo(s) em uso, limite de 6", told[0])
        self.assertEqual((vagas.room()[0], vagas.alive("fila")), (vagas.TOTAL + 1, []))
        for slot in (*slots, late):
            slot.release()
        self.assertEqual(vagas.alive("vaga"), [])

    def test_the_queue_is_in_order_and_who_waits_comes_before_an_extra(self):
        slots, order = [vagas.enter(self.fail) for _ in range(vagas.TOTAL)], []

        def wait(name):
            slot = vagas.enter(lambda text: None, 20)
            order.append(name)
            slots.append(slot)

        threads = []
        for number, name in enumerate("ab"):
            threads.append(threading.Thread(target=wait, args=(name,)))
            threads[-1].start()
            while len(vagas.alive("fila")) <= number:
                time.sleep(0.02)
        for number, thread in enumerate(threads):
            slots.pop(0).release()
            self.assertIsNone(vagas.extra())
            thread.join(20)
            self.assertEqual(order, ["a", "b"][:number + 1])
        for slot in slots:
            slot.release()

    def test_extras_leave_a_third_for_who_arrives(self):
        slots = [vagas.enter(self.fail)]
        while slot := vagas.extra():
            slots.append(slot)
        self.assertEqual(len(slots), 4)
        for slot in slots:
            slot.release()

    def test_no_slot_opens_beside_a_timing_test(self):
        name = self.write("test_a.py", CASE + "    def test(self): pass\n")
        seen = []
        real = testar.Runner.first

        def first(runner, *job):
            seen.append((len(vagas.alive("sozinho")), vagas.extra()))
            return real(runner, *job)

        with patch.object(testar, "ALONE", {"test_a"}), patch.object(testar.Runner, "first", first):
            self.assertEqual(self.run_it(name)[0], 0)
        self.assertEqual(seen, [(1, None)])
        self.assertEqual(vagas.alive("sozinho") + vagas.alive("vaga"), [])

    def test_killing_a_run_frees_its_slot_and_stops_its_tests(self):
        code = ("import subprocess, sys, time; sys.path.insert(0, sys.argv[1]); import vagas; from pathlib import Path\n"
                "vagas.FOLDER = Path(sys.argv[2]); slot = vagas.enter(print)\n"
                "vagas.tie(subprocess.Popen([sys.executable, '-c', 'import sys, time, pathlib; time.sleep(4); "
                "pathlib.Path(sys.argv[1]).write_text(str())', sys.argv[3]]))\n"
                "print('pronto', flush=True); time.sleep(60)")
        left = self.root / "sobrou"
        run = subprocess.Popen([sys.executable, "-c", code, str(ROOT / ".github/scripts"), str(vagas.FOLDER), str(left)],
                               stdout=subprocess.PIPE, text=True)
        self.addCleanup(run.stdout.close)
        self.assertEqual(run.stdout.readline(), "pronto\n")
        self.assertEqual(len(vagas.alive("vaga")), 1)
        run.kill()
        run.wait()
        self.assertEqual(vagas.alive("vaga"), [])
        self.assertEqual(list(vagas.FOLDER.glob("vaga-*")), [])
        if os.name == "nt":
            time.sleep(5)
            self.assertFalse(left.exists())

    def test_without_the_lock_it_runs_one_at_a_time(self):
        names = [self.write("test_%s.py" % name, CASE + "    def test(self): pass\n") for name in "ab"]
        vagas.FOLDER.write_text("não é pasta", encoding="utf-8")
        with patch.object(testar.Runner, "work", autospec=True, side_effect=testar.Runner.work) as work:
            code, output = self.run_it(*names)
        self.assertEqual((code, work.call_count), (0, 1), output)
        self.assertIn("um processo por vez", output)

    def lots(self, body, *args):
        name = self.write("test_a.py", CASE + body)
        with patch.object(testar, "SPLIT", {"test_a"}), patch.object(testar, "BY_LOT", 2):
            return self.run_it(*(args or [name]))

    def test_a_measured_file_runs_in_lots_with_the_same_tests(self):
        body = "".join("    def test_%d(self): pass\n" % n for n in range(8)) + "    @unittest.skip('x')\n    def test_z(self): pass\n"
        code, output = self.lots(body)
        self.assertEqual(code, 0, output)
        self.assertIn("9 testes em", output)
        self.assertIn("1 pulado(s)", output)
        folder = Path(output.split("Registro completo: ")[1].splitlines()[0])
        found = [json.loads(line) for path in folder.glob("*.jsonl") for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(list(folder.glob("*.jsonl"))), 4)
        self.assertEqual(sorted(found), [["test_a.A.test_%d" % n, "ok"] for n in range(8)] + [["test_a.A.test_z", "pulado"]])

    def test_a_full_pc_keeps_the_measured_file_whole(self):
        slots = [vagas.enter(self.fail) for _ in range(3)]
        code, output = self.lots("".join("    def test_%d(self): pass\n" % n for n in range(8)))
        folder = Path(output.split("Registro completo: ")[1].splitlines()[0])
        self.assertEqual((code, [path.name for path in folder.iterdir()]), (0, ["test_a.log"]))
        for slot in slots:
            slot.release()

    def test_a_dead_lot_fails_and_names_what_is_missing_even_if_it_would_pass_later(self):
        code, output = self.lots("    def test_0(self):\n        if not os.path.exists('marca'):\n"
                                 "            open('marca', 'w').close()\n            os._exit(0)\n"
                                 + "".join("    def test_%d(self): pass\n" % n for n in range(1, 4)))
        self.assertEqual(code, testar.FAILED, output)
        for name in ("test_0", "test_2"):
            self.assertIn("FALHOU: test_a.A.%s\n" % name, output)
        self.assertNotIn("test_a.A.test_1", output)

    def test_a_lot_that_dies_after_a_failed_subtest_is_not_taken_as_good(self):
        code, output = self.lots("    def test_0(self):\n        with self.subTest(): self.fail('x')\n        os._exit(0)\n"
                                 + "".join("    def test_%d(self): pass\n" % n for n in (1, 3)) + "    def test_9(self): pass\n")
        self.assertEqual(code, testar.FAILED, output)
        self.assertNotIn("0 falha(s)", output)

    def test_a_skip_or_an_error_of_the_class_covers_its_tests(self):
        results = self.config.with_name("r.jsonl")
        results.write_text('["setUpClass (test_a.A)", "pulado"]\n["test_a.B.test", "ok"]\n', encoding="utf-8")
        self.assertEqual(testar.absent(["test_a.A.test", "test_a.AB.test", "test_a.B.test"], results), ["test_a.AB.test"])

    def test_split_files_have_no_class_setup(self):
        for name in testar.SPLIT:
            self.assertNotRegex((ROOT / T / (name + ".py")).read_text(encoding="utf-8"), r"setUp(Class|Module)|load_tests")

    def like_unittest(self, folder, *args):
        here = os.getcwd()
        os.chdir(self.root / folder)
        try:
            with contextlib.redirect_stderr(io.StringIO()) as output, patch.object(testar, "direct", return_value=77):
                code = testar.main(["unittest", *args], self.root)
        finally:
            os.chdir(here)
        return code, output.getvalue()

    def test_unittest_mode_takes_every_address_from_the_three_folders(self):
        self.write("test_a.py", CASE + "    def test_1(self): pass\n    def test_2(self): pass\n")
        self.write("test_b.py", CASE + "    def test_1(self): pass\n")
        self.assertIn("Ran 3 tests", self.like_unittest(T)[1])
        for folder, prefix, start in (("", "skills.yabook.tests.", T), ("skills/yabook", "tests.", "tests"), (T, "", ".")):
            for args, ran in (((prefix + "test_a",), 2), ((prefix + "test_a.A",), 2), ((prefix + "test_a.A.test_1", "-v"), 1),
                              ((prefix.replace(".", "/") + "test_a.py",), 2), ((prefix + "test_a", prefix + "test_b"), 3),
                              (("discover", "-s", start, "-p", "test_a*.py"), 2), (("discover", "-s", start), 3)):
                with self.subTest(folder=folder, args=args):
                    code, output = self.like_unittest(folder, *args)
                    self.assertEqual(code, 0, output)
                    self.assertRegex(output, r"Ran %d tests? in [\d.]+s\n\nOK\n$" % ran)

    def test_unittest_mode_shows_the_whole_error_and_never_forgives(self):
        long = "'\\n'.join('linha %d' % n for n in range(50))"
        self.write("test_a.py", CASE + UNSTABLE + "    def test_z(self): raise OSError(%s)\n" % long
                   + "    @unittest.skip('x')\n    def test_s(self): pass\n")
        code, output = self.like_unittest(T, "test_a")
        self.assertEqual(code, 1)
        self.assertIn("só na primeira", output)
        self.assertIn("\n".join("linha %d" % n for n in range(50)), output)
        self.assertRegex(output, r"Ran 3 tests in [\d.]+s\n\nFAILED \(failures=1, errors=1, skipped=1\)\n$")

    def test_unittest_mode_fails_when_a_lot_dies(self):
        self.write("test_a.py", CASE + "    def test_0(self): os._exit(0)\n    def test_1(self): pass\n"
                   + "    def test_2(self): pass\n    def test_3(self): pass\n")
        with patch.object(testar, "SPLIT", {"test_a"}), patch.object(testar, "BY_LOT", 2):
            code, output = self.like_unittest(T, "test_a")
        self.assertEqual(code, 1)
        self.assertRegex(output, r"FAILED \(errors=2\)\n$")

    def test_what_unittest_mode_does_not_know_goes_straight_to_unittest(self):
        self.write("test_a.py", CASE + "    def test(self): pass\n")
        for args in (("-k", "x", "test_a"), ("test_a", "-f"), ("nao_existe",), ("discover", "-s", ".."), ("discover", "-t", ".")):
            self.assertEqual(self.like_unittest(T, *args)[0], 77, args)
        with patch.object(testar, "log_folder", side_effect=OSError("disco cheio")):
            code, output = self.like_unittest(T, "test_a")
        self.assertEqual(code, 77)
        self.assertIn("disco cheio", output)

    def test_direct_unittest_keeps_the_output_and_the_code(self):
        folder = self.root / T
        self.write("test_a.py", CASE + "    def test_x(self): self.fail('ação')\n    def test_y(self): pass\n")
        env = dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root), PYTHONIOENCODING="utf-8")
        for pattern, code, end in (("test_x", 1, "FAILED (failures=1)"), ("test_y", 0, "OK")):
            result = subprocess.run([sys.executable, str(ROOT / ".github/scripts/testar.py"), "unittest", "-k", pattern, "test_a"],
                                    cwd=folder, env=env, capture_output=True, encoding="utf-8")
            self.assertEqual((result.returncode, result.stdout), (code, ""), result.stderr)
            self.assertTrue(result.stderr.rstrip().endswith(end), result.stderr)

    def test_only_old_logs_are_removed(self):
        folders = [testar.log_folder() for _ in range(25)]
        old = time.time() - testar.KEEP - 60
        os.utime(folders[0], (old, old))
        testar.log_folder()
        self.assertEqual([folder.exists() for folder in folders], [False] + [True] * 24)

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
