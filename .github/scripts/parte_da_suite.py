"""Roda uma parte da suíte da skill, para as partes correrem ao mesmo tempo no CI (#1268, em medição).

A divisão é por arquivo e sempre a mesma: do mais demorado ao mais rápido, cada um vai para a parte mais leve. Arquivo
sem tempo em `tempos_da_suite.json` entra com o tempo médio; tempo velho só desequilibra, não tira teste.

Uso: python .github/scripts/parte_da_suite.py 1 4 [--listar]
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "skills/yabook/tests"
TIMES = Path(__file__).with_name("tempos_da_suite.json")
FIRST = 25  # segundos das outras verificações, que rodam só na parte 1
# A proteção da configuração real é importada em toda parte, antes dos testes; os testes dela rodam só na parte deles.
START = "import unittest, test_0_isolamento\nunittest.main(module=None)"


def split(names, times, total):
    """Uma lista de arquivos por parte."""
    usual = sum(times.values()) / len(times) if times else 1
    seconds = {name: times.get(name, usual) for name in names}
    parts, loads = [[] for _ in range(total)], [FIRST] + [0] * (total - 1)
    for name in sorted(names, key=lambda name: (-seconds[name], name)):
        lightest = loads.index(min(loads))
        parts[lightest].append(name)
        loads[lightest] += seconds[name]
    return [sorted(part) for part in parts]  # a ordem do discover


def parts(total):
    times = json.loads(TIMES.read_text(encoding="utf-8")) if TIMES.exists() else {}
    return split([path.stem for path in TESTS.glob("test*.py")], times, total)


if __name__ == "__main__":
    chosen = parts(int(sys.argv[2]))[int(sys.argv[1]) - 1]
    print("Parte %s de %s, %d arquivos: %s" % (*sys.argv[1:3], len(chosen), " ".join(chosen)), flush=True)
    if "--listar" not in sys.argv:
        sys.exit(subprocess.run([sys.executable, "-c", START, "-v", *chosen], cwd=TESTS).returncode)
