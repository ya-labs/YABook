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

    def test_the_required_job_is_never_skipped(self):
        self.assertIn("    needs: [novo, minimo, atual]\n    if: always()\n", self.final)
        self.assertEqual(len(re.findall(r"(?m)^\s*(?:- )?if:", self.final)), 1)
        self.assertIn("PARTES: ${{ matrix.python == '3.10' && needs.minimo.result || needs.atual.result }}\n", self.final)

    @unittest.skipUnless(shutil.which("bash"), "precisa de bash")
    def test_only_success_or_an_unchanged_dev_is_green(self):
        script = "\n".join(line[10:] for line in self.final.split("run: |\n")[1].splitlines())
        for testar, partes, green in (("", "success", True), ("", "failure", False), ("", "cancelled", False),
                                      ("", "skipped", False), ("", "", False), ("false", "skipped", True)):
            with self.subTest(testar=testar, partes=partes), tempfile.TemporaryDirectory() as folder:
                env = dict(os.environ, TESTAR=testar, PARTES=partes, GITHUB_STEP_SUMMARY=str(Path(folder, "resumo.md")))
                result = subprocess.run(["bash", "-e", "-s"], input=script.encode(), capture_output=True, env=env)
                self.assertEqual(result.returncode == 0, green, result.stderr)


if __name__ == "__main__":
    unittest.main()
