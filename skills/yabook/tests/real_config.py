"""Configuração de teste no formato que `init` da memória e `task init` gravam (#748).

A memória fica na raiz (`memory_root`) e o Tasks em `tasks`. O teste grava o arquivo e o código o lê pelo
próprio leitor, em vez de receber um dicionário montado à mão: foi assim que o #678 passou nos testes e
leu `memory_root` da seção errada.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import init as task_init


def write(path, *, memory_root=None, tasks_root=None, machine="casa", **extra):
    value = dict(extra)
    if memory_root is not None:
        value["memory_root"] = str(Path(memory_root).expanduser().resolve())
    if tasks_root is not None:
        value["tasks"] = dict(root=str(tasks_root), machine=machine, policy="automatic")
    Path(path).expanduser().parent.mkdir(parents=True, exist_ok=True)
    task_init.write_config(path, value)
    return task_init.read_config(path)
