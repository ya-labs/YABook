"""A suíte em partes roda tudo o que a suíte inteira roda, uma vez (#1268)."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import parte_da_suite

# O discover de verdade, que anota cada arquivo carregado. Noutro processo: ele importa todos os testes.
DISCOVER = """import unittest
class Loader(unittest.TestLoader):
    def loadTestsFromModule(self, module, *args, **options):
        print("ARQUIVO", module.__name__)
        return super().loadTestsFromModule(module, *args, **options)
loader = Loader()
loader.discover(".")
assert not loader.errors, loader.errors
"""


class SplitSuiteTest(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / ".github/workflows/suite.yml").read_text(encoding="utf-8")
        self.final = self.text.split("\n  suite:\n")[1]

    def total(self):
        numbers = [int(number) for number in re.search(r"parte: &partes \[(.+)\]", self.text).group(1).split(",")]
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)))
        self.assertIn("parte_da_suite.py ${{ matrix.parte }} %d\n" % len(numbers), self.text)
        self.assertIn('esperado="%s"\n' % " ".join("%d=success" % number for number in numbers), self.final)
        return len(numbers)

    def test_the_parts_together_are_the_discover_without_repetition(self):
        result = subprocess.run([sys.executable, "-c", DISCOVER], cwd=parte_da_suite.TESTS, capture_output=True,
                                encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        found = re.findall(r"^ARQUIVO (\w+)$", result.stdout, re.M)
        self.assertGreater(len(found), 200)
        self.assertEqual(Counter(sum(parte_da_suite.parts(self.total()), [])), Counter(found))

    def test_a_new_file_enters_and_the_split_is_repeatable(self):
        times = {"a": 90, "b": 50, "c": 40, "d": 1}
        first = parte_da_suite.split([*times, "novo"], times, 3)
        self.assertEqual(sorted(sum(first, [])), ["a", "b", "c", "d", "novo"])
        self.assertEqual(first, parte_da_suite.split(["novo", *reversed(times)], times, 3))

    def test_both_versions_run_the_same_parts_and_steps(self):
        self.assertEqual((self.text.count("parte: *partes\n"), self.text.count("steps: *passos\n")), (1, 1))
        for version in ('python: ["3.10"]\n', 'python: ["3.x"]\n'):
            self.assertEqual(self.text.count(version), 1)

    def skipped(self, event, testar=""):
        """Os jobs que a condição deles pularia, com o job `novo` tendo respondido `testar`."""
        found = []
        for name, block in re.findall(r"(?ms)^  (\w+):\n(.*?)(?=^  \w+:\n|\Z)", self.text.split("\njobs:\n")[1]):
            for condition in re.findall(r"(?m)^    if: (.+)$", block):
                for old, new in (("${{", ""), ("}}", ""), ("!cancelled()", "True"), ("always()", "True"), ("&&", "and"),
                                 ("github.event_name", repr(event)), ("needs.novo.outputs.testar", repr(testar))):
                    condition = condition.replace(old, new)
                if not eval(condition.strip(), {"__builtins__": {}}):  # condição de outro tipo dá erro, e o teste cai
                    found.append(name)
        return found

    def test_no_job_is_skipped_outside_the_schedule(self):
        # Um job pulado poderia pular a publicação, que depende da suíte, sem ninguém ser avisado.
        for event in ("pull_request", "push", "workflow_dispatch"):
            self.assertEqual(self.skipped(event), [], event)
        self.assertEqual(self.skipped("schedule"), ["atual"])
        self.assertEqual(self.skipped("schedule", "false"), ["minimo", "atual"])

    def test_the_required_job_is_never_skipped(self):
        self.assertIn("    needs: [novo, minimo, atual]\n    if: always()\n", self.final)
        self.assertEqual(len(re.findall(r"(?m)^\s*(?:- )?if:", self.final)), 1)
        self.assertIn("CONJUNTO: ${{ matrix.python == '3.10' && needs.minimo.result || needs.atual.result }}\n", self.final)

    def verdict(self, jobs, together="success", testar="", python="3.10"):
        """Código e resumo do job final. `jobs`: a resposta da API em cada consulta; None é falha dela."""
        script = "\n".join(line[10:] for line in self.final.split("run: |\n")[1].splitlines())
        fake = ('sleep() { :; }\ngh() { n=$(cat n); echo $((n + 1)) > n; echo "$2" >> pedidos; [ $n -lt %d ] || n=ultima; '
                '[ -f "r$n" ] && cat "r$n"; }\n') % len(jobs)
        with tempfile.TemporaryDirectory() as folder:
            for number, answer in enumerate(jobs):
                if answer is not None:
                    text = "".join("%s %s\n" % (result, name) for name, result in answer)
                    for name in ("r%d" % number, *(["rultima"] if number == len(jobs) - 1 else [])):
                        Path(folder, name).write_bytes(text.encode())
            Path(folder, "n").write_text("0")
            env = dict(os.environ, TESTAR=testar, CONJUNTO=together, PYTHON=python, GITHUB_STEP_SUMMARY="resumo.md",
                       GITHUB_REPOSITORY="o/r", GITHUB_RUN_ID="7", GITHUB_RUN_ATTEMPT="2")
            result = subprocess.run(["bash", "-e", "-s"], input=(fake + script).encode(), capture_output=True, env=env,
                                    cwd=folder)
            asked = Path(folder, "pedidos")
            self.asked = asked.read_text().split() if asked.exists() else []
            return result.returncode, Path(folder, "resumo.md").read_text(encoding="utf-8")

    @staticmethod
    def jobs(prefix="", python="3.10", **changed):
        """Seis partes verdes, com as mudanças pedidas (`p3="cancelled"`; None tira a parte)."""
        found = [("%sParte %d · Python %s" % (prefix, number, python), changed.get("p%d" % number, "success"))
                 for number in range(1, 7)]
        return [job for job in found if job[1]]

    @unittest.skipUnless(shutil.which("bash"), "precisa de bash")
    def test_six_green_parts_pass_whoever_calls_the_suite(self):
        for prefix in ("", "Suíte do PR / ", "suite / "):
            for python, other in (("3.10", "3.x"), ("3.x", "3.10")):
                with self.subTest(prefix=prefix, python=python):
                    jobs = self.jobs(prefix, python) + self.jobs(prefix, other, p2="failure")  # a outra versão não conta
                    code, text = self.verdict([jobs + [(prefix + "Suíte · Python " + python, "null")]], python=python)
                    self.assertEqual(code, 0, text)
                    self.assertEqual(self.asked, ["repos/o/r/actions/runs/7/attempts/2/jobs?per_page=100"])

    @unittest.skipUnless(shutil.which("bash"), "precisa de bash")
    def test_each_part_counts_even_when_the_group_says_success(self):
        twice = self.jobs(p6=None) + [("Parte 1 · Python 3.10", "success")]
        for name, jobs, shown in (("sem máquina", self.jobs(p3="cancelled"), "3=cancelled"),
                                  ("vermelha", self.jobs(p3="failure"), "3=failure"),
                                  ("pulada", self.jobs(p3="skipped"), "3=skipped"),
                                  ("sem fim", self.jobs(p3="null"), "3=null"),
                                  ("ausente", self.jobs(p6=None), "5=success."),
                                  ("repetida no lugar de outra", twice, "1=success 1=success"),
                                  ("a mais", self.jobs() + twice[-1:], "1=success 1=success"),
                                  ("nenhuma", [], "nenhuma encontrada")):
            with self.subTest(name):
                code, text = self.verdict([jobs])
                self.assertEqual((code, len(self.asked)), (1, 4), text)
                self.assertIn(shown, text)

    @unittest.skipUnless(shutil.which("bash"), "precisa de bash")
    def test_a_slow_api_is_asked_again_and_a_broken_one_fails(self):
        self.assertEqual(self.verdict([None, self.jobs(p6="null"), self.jobs()])[0], 0)
        self.assertEqual(len(self.asked), 3)
        code, text = self.verdict([None])
        self.assertEqual((code, len(self.asked)), (1, 4))
        self.assertIn("a API do GitHub não respondeu", text)

    @unittest.skipUnless(shutil.which("bash"), "precisa de bash")
    def test_the_group_must_pass_too_and_only_an_unchanged_dev_skips_the_tests(self):
        for together in ("failure", "cancelled", "skipped", ""):
            self.assertEqual(self.verdict([self.jobs()], together)[0], 1, together)
        code, text = self.verdict([None], "skipped", testar="false")
        self.assertEqual((code, self.asked), (0, []))
        self.assertIn("nada a testar", text)


if __name__ == "__main__":
    unittest.main()
