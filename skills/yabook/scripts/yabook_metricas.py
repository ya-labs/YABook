#!/usr/bin/env python3
"""`yabook metricas`: painel das métricas do YABook, lido dos resumos diários versionados no Tasks."""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stdio_utf8 import utf8_stdio  # noqa: E402
from tasks_runtime import flow, init as task_init, metrics, panel, reviews  # noqa: E402
from tasks_runtime.store import TaskStore  # noqa: E402
try:
    from tasks_runtime import fronts
except ImportError:  # plugins separados: sem a parte de Agentes
    fronts = None
try:
    from tasks_runtime import issue_cost
except ImportError:  # plugins separados: sem a parte do Fluxo Git
    issue_cost = None

CONFIG = os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dias", type=int, default=7)
    parser.add_argument("--maquina", help="Só esta máquina; sem ela, todas")
    parser.add_argument("--atualizar", action="store_true", help="Recalcula antes os dias recentes desta máquina")
    parser.add_argument("--json", action="store_true", help="Agregado em JSON, em vez do texto")
    parser.add_argument("--config", default=CONFIG)
    args = parser.parse_args(argv)
    utf8_stdio()
    config = task_init.read_config(args.config)
    tasks = config.get("tasks") or {}
    if not tasks.get("root"):
        print("YABook Tasks não configurado nesta máquina; as métricas ficam no repositório do Tasks (task init).")
        return 1
    if args.atualizar:
        metrics.refresh(tasks["root"], tasks.get("machine"), metrics.stats_path(args.config), force=True,
                        memory_root=config.get("memory_root"))
    data = panel.build(metrics.read(tasks["root"], args.dias, args.maquina))
    try:
        store = TaskStore(tasks["root"])
        if args.atualizar:  # só aqui o GitHub é consultado; o painel lê o retrato gravado
            flow.refresh(store)
        data["issues"] = issue_cost.by_issue(store, args.dias) if issue_cost else None
        data["fluxo"] = flow.summarize(store, args.dias, data["comandos"]["bypass"])
        data["planos"] = fronts.delivered(store, args.dias) if fronts else None
        data["retro"] = reviews.trigger(store, tasks)
    except (OSError, ValueError):  # só os resumos, sem o quadro: o painel segue sem os blocos de issues
        data["issues"] = data["fluxo"] = data["planos"] = data["retro"] = None
    print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else panel.render(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
