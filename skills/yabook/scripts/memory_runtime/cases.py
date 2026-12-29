"""Casos do avaliador da memória colhidos do uso real.

Candidatos nascem quando a pista do hook falha e a pessoa ou o agente acha o registro certo: frase
acrescentada por `learn-triggers` ou `retrieve` que traz registro fora do que o hook entregou no turno.
Ficam só nesta máquina (`.yabook-local/avaliacao/candidatos.jsonl`) até a pessoa aprovar; aprovados
entram em `avaliacao/casos.json` da base privada, publicada como o resto da memória, e o `eval` usa esse
conjunto quando `--cases` não é informado. O texto da pergunta nunca sai da base privada.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from .core import Vault

CANDIDATES = Path(".yabook-local") / "avaliacao" / "candidatos.jsonl"
CASES = Path("avaliacao") / "casos.json"
MAX_PROMPT = 600
MAX_CANDIDATES = 200


def _fold(text):
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"\w+", text))


def _key(prompt, expected):
    return "C-" + hashlib.sha256((_fold(prompt) + "\0" + expected).encode("utf-8")).hexdigest()[:10]


def _read(root):
    path = Path(root) / CANDIDATES
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError):
        return []


def _write(root, rows):
    path = Path(root) / CANDIDATES
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows[-MAX_CANDIDATES:]), encoding="utf-8")
    tmp.replace(path)


def cases(root):
    """Casos aprovados, com os que ficam só neste PC (#1114)."""
    from .so_neste_pc import SUFFIX
    found, root = [], Path(root).expanduser()
    for folder in (root, root.with_name(root.name + SUFFIX)):
        try:
            data = json.loads((folder / CASES).read_text(encoding="utf-8"))
            found += data if isinstance(data, list) else []
        except (OSError, ValueError):
            pass
    return found


def add_candidate(root, prompt, expected, origin):
    """Guarda um candidato (pergunta → registro esperado); repetido ou já aprovado é ignorado."""
    prompt = " ".join(str(prompt or "").split())[:MAX_PROMPT]
    if not prompt or not expected:
        return None
    from . import so_neste_pc
    other = so_neste_pc.private(Vault(root))
    if other and expected in other.snapshot()["records"]:
        root = other.root  # caso aprovado é enviado: o de registro que fica só neste PC fica com ele (#1114)
    key = _key(prompt, expected)
    rows = _read(root)
    approved = {_key(case.get("prompt", ""), ident) for case in cases(root) for ident in case.get("esperados") or []}
    if key in approved or any(row["id"] == key for row in rows):
        return None
    rows.append(dict(id=key, prompt=prompt, esperados=[expected], origem=origin,
                     em=datetime.now(timezone.utc).isoformat(timespec="seconds")))
    _write(root, rows)
    return key


def listing(root):
    from .so_neste_pc import SUFFIX
    root = Path(root).expanduser()
    kept = [dict(row, so_neste_pc=True) for row in _read(root.with_name(root.name + SUFFIX))]
    return dict(candidatos=_read(root) + kept, casos=len(cases(root)), arquivo=str(CASES).replace("\\", "/"))


def split(vault, ids):
    """[(base, ids)]: candidato guardado só neste PC é aprovado ou descartado lá, sem envio (#1114)."""
    from .so_neste_pc import private
    other = private(vault)
    kept = {row["id"] for row in _read(other.root)} & set(ids) if other else set()
    parts = [(vault, [i for i in ids if i not in kept]), (other, [i for i in ids if i in kept])]
    return [part for part in parts if part[1]] or [(vault, ids)]


def _editable(root):
    """Conjunto aprovado para regravar; ilegível é recusado, porque regravar apagaria os casos antigos."""
    path = Path(root) / CASES
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise ValueError("Casos ilegíveis em " + str(path) + "; corrija ou restaure o arquivo antes de aprovar") from error
    if not isinstance(data, list):
        raise ValueError("Casos em formato inesperado em " + str(path))
    return data


def _take(root, ids):
    rows = _read(root)
    wanted = set(ids)
    unknown = wanted - {row["id"] for row in rows}
    if unknown:
        raise ValueError("Candidato inexistente: " + ", ".join(sorted(unknown)))
    _write(root, [row for row in rows if row["id"] not in wanted])
    return [row for row in rows if row["id"] in wanted]


def approve(vault, ids, publish=None):
    """Move candidatos para o conjunto de casos e publica o arquivo na base privada."""
    with vault.writing():
        return _approve(vault, ids, publish)


def _approve(vault, ids, publish):
    if not ids:
        raise ValueError("Informe os candidatos a aprovar")
    from . import so_neste_pc
    records = vault.snapshot()["records"]
    if so_neste_pc.is_private(vault):
        records = so_neste_pc.records(Vault(so_neste_pc.shared_root(vault.root)))
    rows = _read(vault.root)
    missing = [row["esperados"][0] for row in rows if row["id"] in set(ids) and row["esperados"][0] not in records]
    if missing:
        raise ValueError("Registro esperado não existe mais: " + ", ".join(missing))
    current = _editable(vault.root)
    from .gitstore import clean, publish as publish_git, ready
    versioned = (vault.root / ".git").exists()
    if versioned:  # recusa antes de mexer: depois, o caso ficaria fora do commit e travaria a base
        ready(vault)
        clean(vault)
    taken = _take(vault.root, ids)
    for row in taken:
        current.append(dict(prompt=row["prompt"], esperados=row["esperados"], origem=row["origem"]))
    path = vault.root / CASES
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(current, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)
    if publish is None and not versioned:
        publication = dict(status="local_only")
    else:
        publication = (publish or publish_git)(vault, [CASES.as_posix()], "memória: %d casos do avaliador" % len(taken))
    return dict(aprovados=[row["id"] for row in taken], casos=len(current), publicacao=publication)


def discard(root, ids):
    if not ids:
        raise ValueError("Informe os candidatos a descartar")
    return dict(descartados=[row["id"] for row in _take(root, ids)])


def from_retrieve(root, prompt, result, injected_ids):
    """Registro que o `retrieve` achou e o hook não entregou no turno vira candidato para aquela pergunta."""
    delivered = set(injected_ids or [])
    found = [item["id"] for item in (result or {}).get("knowledge", []) if item.get("id")]
    extra = next((ident for ident in found if ident not in delivered), None)
    return add_candidate(root, prompt, extra, "retrieve") if extra else None
