"""Importância de cada registro da memória a partir do retorno de uso (#600).

Leitura distinta: o par (dia, host) em que o registro foi entregue ou usado, para que uma
sessão longa não infle a conta. Importância = (usos + 1) / (entregas + 2), entre 0 e 1;
sem dados vale 0,5. A marca `errado` ou `desatualizado` leva ao mínimo (0); `util` vale
um uso a mais. Só contagens do log local do hook e marcas locais: nenhum texto de prompt
ou resposta é gravado."""
import json
import time
from pathlib import Path

from .core import write_json

NEUTRAL = 0.5
MARKS = ("util", "errado", "desatualizado")
LOW_MARKS = ("errado", "desatualizado")
FILE = "retorno.json"

_cache = {}


def _lines(path):
    try:
        with Path(path).open(encoding="utf-8") as stream:
            for line in stream:
                if '"UserPromptSubmit"' in line or '"MemoriaUso"' in line:
                    yield line
    except OSError:
        return


def readings(stats_path):
    """{id: {"entregas": n, "usos": m, "ultimo_uso": dia}} por leitura distinta, no log atual e no rotacionado."""
    path = Path(stats_path)
    files = [path.with_suffix(".jsonl.1"), path]
    try:
        stamp = tuple(f.stat().st_mtime_ns if f.exists() else 0 for f in files)
    except OSError:
        return {}
    if _cache.get(path) and _cache[path][0] == stamp:
        return _cache[path][1]
    delivered, used = {}, {}
    for file in files:
        for line in _lines(file):
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            reading = (str(entry.get("ts", ""))[:10], entry.get("host") or "?")
            if entry.get("event") == "UserPromptSubmit":
                for identifier in entry.get("ids") or []:
                    delivered.setdefault(identifier, set()).add(reading)
            elif entry.get("event") == "MemoriaUso":
                for identifier in entry.get("usados") or []:
                    used.setdefault(identifier, set()).add(reading)
    result = {identifier: dict(entregas=len(delivered.get(identifier, ())), usos=len(used.get(identifier, ())),
                               ultimo_uso=max((day for day, _ in used.get(identifier, ())), default=None))
              for identifier in set(delivered) | set(used)}
    _cache[path] = (stamp, result)
    return result


def project_scopes(stats_path):
    """Escopos de projeto das sessões nesta máquina (campo `escopo` do UserPromptSubmit, #601)."""
    path = Path(stats_path)
    found = set()
    for file in (path.with_suffix(".jsonl.1"), path):
        for line in _lines(file):
            if '"escopo"' not in line:
                continue
            try:
                value = json.loads(line).get("escopo")
            except ValueError:
                continue
            if value:
                found.add(tuple(str(value).split("/"))[:2])
    return found


def marks(vault):
    path = Path(vault.local) / FILE
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def mark(vault, identifier, kind):
    """Marca o retorno da pessoa ou do agente sobre um registro; `limpar` remove a marca."""
    if kind not in MARKS + ("limpar",):
        raise ValueError("Marca inválida: use " + ", ".join(MARKS + ("limpar",)))
    path = Path(vault.local) / FILE
    current = marks(vault)
    if not current and path.exists():
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except ValueError as error:  # regravar apagaria as outras marcas
            raise ValueError("Marcas ilegíveis em " + str(path) + "; corrija ou apague o arquivo") from error
    if kind == "limpar":
        current.pop(identifier, None)
    else:
        current[identifier] = dict(marca=kind, ts=time.strftime("%Y-%m-%dT%H:%M:%S"))
    write_json(path, current)
    return dict(id=identifier, marca=None if kind == "limpar" else kind)


def value(identifier, counts=None, marked=None):
    label = ((marked or {}).get(identifier) or {}).get("marca")
    if label in LOW_MARKS:
        return 0.0
    seen = (counts or {}).get(identifier) or {}
    uses = seen.get("usos", 0) + (1 if label == "util" else 0)
    deliveries = max(seen.get("entregas", 0), uses)  # uso sem entrega registrada (log rotacionado) conta como entrega
    return round((uses + 1) / (deliveries + 2), 4)


def values(vault, stats_path):
    """Importância de todo registro com retorno; os ausentes valem NEUTRAL."""
    counts, marked = readings(stats_path), marks(vault)
    return {identifier: value(identifier, counts, marked) for identifier in set(counts) | set(marked)}


def table(vault, stats_path, ids=(), limit=20):
    """Registros com retorno, dos menos aos mais importantes, para a revisão e a faxina."""
    counts, marked = readings(stats_path), marks(vault)
    rows = [dict(id=identifier, importancia=value(identifier, counts, marked),
                 marca=(marked.get(identifier) or {}).get("marca"),
                 **(counts.get(identifier) or dict(entregas=0, usos=0, ultimo_uso=None)))
            for identifier in (ids or set(counts) | set(marked))]
    rows.sort(key=lambda row: (row["importancia"], -row["entregas"], row["id"]))
    return rows if ids else rows[:limit]
