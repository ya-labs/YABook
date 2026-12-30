"""A suíte dividida em partes roda tudo o que a suíte inteira roda, uma vez (#1268)."""
import re
import subprocess
import sys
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
        text = (ROOT / ".github/workflows/suite-dividida.yml").read_text(encoding="utf-8")
        self.partes, self.final = re.sub(r"\s+#.*", "", text).split("\n  final:\n")

    def test_the_parts_together_are_the_discover_without_repetition(self):
        result = subprocess.run([sys.executable, "-c", DISCOVER], cwd=parte_da_suite.TESTS, capture_output=True,
                                encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        found = re.findall(r"^ARQUIVO (\w+)$", result.stdout, re.M)
        self.assertGreater(len(found), 200)
        self.assertEqual(Counter(sum(parte_da_suite.parts(self.total()), [])), Counter(found))

    def total(self):
        numbers = [int(number) for number in re.search(r"parte: \[(.+)\]", self.partes).group(1).split(",")]
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)))
        self.assertIn("parte_da_suite.py ${{ matrix.parte }} %d\n" % len(numbers), self.partes)
        return len(numbers)

    def test_a_new_file_enters_and_the_split_is_repeatable(self):
        times = {"a": 90, "b": 50, "c": 40, "d": 1}
        first = parte_da_suite.split([*times, "novo"], times, 3)
        self.assertEqual(sorted(sum(first, [])), ["a", "b", "c", "d", "novo"])
        self.assertEqual(first, parte_da_suite.split(["novo", *reversed(times)], times, 3))

    def test_the_final_job_only_accepts_success(self):
        self.assertNotRegex(self.partes, r"(?m)^    if:|continue-on-error|paths")
        self.assertNotIn("continue-on-error", self.final)
        for item in ("name: Suíte dividida\n", "needs: partes\n", "    if: always()\n", "needs.partes.result }}",
                     '[ "$RESULTADO" = success ]'):
            self.assertIn(item, self.final)


if __name__ == "__main__":
    unittest.main()
