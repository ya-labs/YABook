"""Nota de retenção por tipo de registro, usada só pela faxina (#601).

nota = e^(−λ·idade) + σ·ln(1 + usos)·e^(−μ·dias sem uso), com meia-vida de 35 dias nas duas
partes. Idade conta da data mais recente entre `last_verified` e as datas das evidências.
Só conhecimento e experiências decaem; preferências, procedimentos e perfil nunca decaem.
Só `Pessoa` e os projetos das sessões desta máquina são julgados: o uso é medido por máquina.
Abaixo do limite (`learning.cleanup.retention_floor`, padrão 0,15) o registro é sugerido para
arquivar na faxina; nada é arquivado sem aprovação e o histórico do Git preserva o original."""
import math
from datetime import date

HALF_LIFE = 35
DECAY = math.log(2) / HALF_LIFE
USE_WEIGHT = 0.5
FLOOR = 0.15
DECAYING = {("records", "knowledge"), ("records", None), ("episodes", None)}


def _day(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def reference(entry):
    """Data mais recente em que o registro foi verificado ou ganhou evidência."""
    days = [_day(entry.get("last_verified"))] + [_day(item.get("date")) for item in entry.get("evidence") or []
                                                  if isinstance(item, dict)]
    return max((d for d in days if d), default=None)


def decays(entry):
    kind = entry.get("kind") if entry.get("collection") == "records" else None
    return (entry.get("collection"), kind) in DECAYING


def score(entry, seen=None, today=None):
    """(nota, motivo) ou None quando o registro não decai ou não tem data de referência."""
    if not decays(entry) or entry.get("state") in ("archived", "superseded"):
        return None
    start = reference(entry)
    if start is None:
        return None
    today = today or date.today()
    age = max(0, (today - start).days)
    seen = seen or {}
    uses = seen.get("usos", 0)
    last = _day(seen.get("ultimo_uso")) if seen.get("ultimo_uso") else None
    idle = max(0, (today - last).days) if last else age
    value = math.exp(-DECAY * age) + USE_WEIGHT * math.log(1 + uses) * math.exp(-DECAY * idle)
    reason = f"{age} dias desde a última verificação" + (f"; último uso há {idle} dias" if last else "; sem uso medido")
    return round(value, 4), reason


def _scope(entry):
    return tuple(entry.get("scope") or ())[:2]


def cold(entries, readings=None, today=None, floor=FLOOR, scopes=()):
    """Registros abaixo do limite, dos mais frios aos menos, com a nota e o motivo.
    Só entram `Pessoa` e os escopos de projeto das sessões desta máquina (`scopes`): registro
    de projeto usado em outra máquina pareceria frio aqui sem ter esfriado."""
    scopes = set(scopes)
    rows = []
    for entry in entries:
        if (entry.get("scope") or [None])[0] != "Pessoa" and _scope(entry) not in scopes:
            continue
        found = score(entry, (readings or {}).get(entry.get("id")), today)
        if found and found[0] < floor:
            rows.append(dict(id=entry["id"], nota=found[0], motivo=found[1]))
    return sorted(rows, key=lambda row: (row["nota"], row["id"]))
