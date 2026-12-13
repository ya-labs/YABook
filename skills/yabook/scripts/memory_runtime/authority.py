"""Multiplicador de autoridade do ranking da memória (#599).

Aplicado depois da fusão por posição: estado, tipo e uso medido do registro viram um fator
limitado a [LOW, HIGH]. Com peso 0 (padrão) o fator é exatamente 1 e o ranking não muda.
Só contas sobre dados existentes: nenhum modelo, índice ou serviço novo."""
import json
from pathlib import Path

LOW, HIGH = 0.55, 1.5
STATE = {"confirmed": 1.0, "hypothesis": 0.8}
KIND = {"preference": 1.1, "procedure": 1.05}
USE_STEP, USE_DAYS = 0.06, 5  # cada dia distinto de uso medido soma 6%, até 5 dias

_cache = {}


def usage_days(stats_path):
    """Dias distintos em que cada registro foi usado, lidos do log local do hook (MemoriaUso)."""
    path = Path(stats_path)
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return {}
    if _cache.get(path) and _cache[path][0] == stamp:
        return _cache[path][1]
    days = {}
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if '"MemoriaUso"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                for identifier in entry.get("usados") or []:
                    days.setdefault(identifier, set()).add(str(entry.get("ts", ""))[:10])
    except OSError:
        return {}
    result = {identifier: len(values) for identifier, values in days.items()}
    _cache[path] = (stamp, result)
    return result


def parts(entry, usage=None):
    used = min((usage or {}).get(entry.get("id"), 0), USE_DAYS)
    return dict(estado=STATE.get(entry.get("state"), 1.0), tipo=KIND.get(entry.get("kind"), 1.0),
                uso=round(1 + USE_STEP * used, 4))


def factor(entry, weight=0.0, usage=None):
    """1 + peso × (estado × tipo × uso − 1), limitado a [LOW, HIGH]; peso 0 devolve 1."""
    if not weight:
        return 1.0
    values = parts(entry, usage)
    raw = values["estado"] * values["tipo"] * values["uso"]
    return round(min(HIGH, max(LOW, 1 + weight * (raw - 1))), 4)
