#!/usr/bin/env python3
"""Entrada única dos comandos: yabook.py <comando> ..., com o código da base e das partes instaladas."""
import runpy
import sys

import partes

COMMANDS = dict(cards="yabook_tasks", memoria="yabook_memory", docs="yabook_docs", worktree="yabook_worktree",
                diff="yabook_diff", estado="yabook_estado", metricas="yabook_metricas", observador="yabook_observador", retro="yabook_plan_retro")


def main():
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print("Uso: yabook.py <%s> ..." % "|".join(COMMANDS), file=sys.stderr)
        return 2
    module = COMMANDS[sys.argv[1]]
    sys.argv[:] = [module + ".py", *sys.argv[2:]]
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    except ImportError as error:
        part = partes.missing_part(error)
        if not part:
            raise
        print("Este comando precisa da parte %s, que não está instalada: claude plugin install yabook-%s"
              % (part, part), file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
