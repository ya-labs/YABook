#!/usr/bin/env python3
"""Contexto injetado pelos hooks do YABook, por componente e por sessão, lido de hook-stats.jsonl.

Só medição: tokens estimados (4 caracteres por token) a partir do log local; nada do texto é gravado.
"""
import argparse
import json
import os
import time
from pathlib import Path


def default_stats():
    config = Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json")))
    return config.parent / "hook-stats.jsonl"


def report(stats_path, days=7, top=5):
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * 86400))
    totals, sessions, injections = {}, {}, 0
    try:
        lines = Path(stats_path).read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        parts = entry.get("componentes")
        if entry.get("ts", "") < since or not isinstance(parts, dict):
            continue
        injections += 1
        session = sessions.setdefault(entry.get("sessao") or "sem-sessao", dict(injecoes=0, tokens=0, componentes={}))
        session["injecoes"] += 1
        for name, tokens in parts.items():
            totals[name] = totals.get(name, 0) + tokens
            session["tokens"] += tokens
            session["componentes"][name] = session["componentes"].get(name, 0) + tokens
    heaviest = sorted(sessions.items(), key=lambda item: -item[1]["tokens"])[:top]
    return dict(dias=days, injecoes=injections, tokens_estimados=sum(totals.values()),
                por_componente=dict(sorted(totals.items(), key=lambda item: -item[1])),
                sessoes=len(sessions), maiores_sessoes=[dict(sessao=name, **data) for name, data in heaviest])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dias", type=int, default=7)
    parser.add_argument("--sessoes", type=int, default=5, help="Quantas sessões mais pesadas listar")
    parser.add_argument("--stats", help="Caminho do hook-stats.jsonl")
    args = parser.parse_args(argv)
    print(json.dumps(report(args.stats or default_stats(), args.dias, args.sessoes), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
