#!/usr/bin/env python3
"""O que está trabalhando agora neste computador, a memória livre, o uso das janelas e quantos agentes ainda cabem.

Só leitura. Opções em `tasks.estado` do config, descritas em `tasks_runtime/working.py`; `"ligado": false` desliga.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stdio_utf8 import utf8_stdio  # noqa: E402
from tasks_runtime import init as task_init, working  # noqa: E402
from tasks_runtime.store import TaskStore  # noqa: E402

CONFIG = os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))


def measure(config, started, output, **details):
    """Uso, tempo e falha no log do hook; a pergunta e a decisão estão em `references/task/metricas.md`."""
    try:
        from yabook_hook import record_stats
    except ImportError:  # plugins separados: sem o hook de hoje
        return
    record_stats("Estado", len(output), config_file=config, ms=round((time.monotonic() - started) * 1000, 1), **details)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="Retrato completo em JSON, em vez do texto")
    parser.add_argument("--config", default=CONFIG)
    args = parser.parse_args(argv)
    utf8_stdio()
    started = time.monotonic()
    try:
        cfg = task_init.read_config(args.config).get("tasks") or {}
        store = TaskStore(cfg["root"]) if cfg.get("root") else None
        data = working.collect(store, cfg)
    except (OSError, ValueError) as error:
        print("Não consegui ler o estado: %s" % error, file=sys.stderr)
        measure(args.config, started, "", result="erro", reason=type(error).__name__)
        return 1
    output = json.dumps(data, ensure_ascii=False, indent=2) if args.json else working.render(data)
    print(output)
    if data["ligado"]:
        measure(args.config, started, output, result="ok", agentes=len(data["agentes"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
