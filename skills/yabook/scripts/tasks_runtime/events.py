"""Histórico de ações em `eventos/AAAA-MM-<maquina>.jsonl`, somente acréscimo.

Ações do agente nascem analisadas. Ações do quadro ficam pendentes até uma
linha `analise` citá-las, em qualquer máquina, o que se apura após o pull.
"""
import datetime
import json
import os
import re
from pathlib import Path

_SAFE = re.compile(r"[^a-z0-9-]+")


def _machine(value):
    return _SAFE.sub("-", (value or "local").lower()).strip("-") or "local"


def _path(root, machine, when):
    return Path(root) / "eventos" / ("%s-%s.jsonl" % (when.strftime("%Y-%m"), _machine(machine)))


def _append(path, *entries):
    """Todas as linhas numa escrita só; se ela falhar, nenhuma fica."""
    data = "".join(json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n" for entry in entries).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b", buffering=0) as stream:
        size = stream.seek(0, os.SEEK_END)
        if size:
            stream.seek(size - 1)
            if stream.read(1) != b"\n":  # a linha cortada no fim não engole a nova
                data = b"\n" + data
        try:
            if stream.write(data) != len(data):
                raise OSError("Não coube no disco: " + str(path))
            os.fsync(stream.fileno())
        except OSError:
            stream.truncate(size)
            raise


def _new_id(prefix, path, when, machine):
    count = 1
    if path.exists():
        with path.open(encoding="utf-8") as stream:
            count = sum(1 for _ in stream) + 1
    return "%s-%s-%s-%d" % (prefix, when.strftime("%Y%m%d-%H%M%S"), _machine(machine), count)


def record(root, machine, origem, acao, analisado=None, **fields):
    from .store import append_lock
    with append_lock(root):  # o id conta as linhas do arquivo, e a sincronização reescreve a pasta
        when = datetime.datetime.now().astimezone()
        path = _path(root, machine, when)
        entry = dict(id=_new_id("ev", path, when, machine), ts=when.isoformat(timespec="seconds"), origem=origem, acao=acao)
        entry.update({k: v for k, v in fields.items() if v is not None})
        if analisado if analisado is not None else origem == "agente":
            entry["analisado"] = True
        _append(path, entry)
    return entry


def analyze(root, machine, ids, resultado, actor="agente"):
    if not ids:
        raise ValueError("Informe os eventos analisados")
    known = {e["id"] for e in read_all(root)}
    missing = [i for i in ids if i not in known]
    if missing:
        raise ValueError("Eventos inexistentes: " + ", ".join(missing))
    from .store import append_lock
    with append_lock(root):
        when = datetime.datetime.now().astimezone()
        path = _path(root, machine, when)
        entry = dict(id=_new_id("an", path, when, machine), ts=when.isoformat(timespec="seconds"), origem=actor,
                     acao="analise", eventos=list(dict.fromkeys(ids)), resultado=resultado)
        _append(path, entry)
    return entry


def read_all(root, months=None, skip=None):
    """Eventos de todas as máquinas; `months` limita aos arquivos mais recentes e `skip` pula linhas que terminam assim."""
    files = sorted(Path(root, "eventos").glob("*.jsonl"))
    if months:
        keep = sorted({f.name[:7] for f in files})[-months:]
        files = [f for f in files if f.name[:7] in keep]
    entries = []
    for path in files:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                line = line.strip()
                if not line or skip and line.endswith(skip):
                    continue
                try:
                    entries.append(json.loads(line))
                except ValueError:
                    continue  # linha parcial de outra máquina não derruba a leitura
    entries.sort(key=lambda e: (str(e.get("ts") or ""), str(e.get("id") or "")))  # horário inválido não para a leitura
    return entries


def pending(root, months=None):
    # Quase todo evento nasce analisado, e `record` grava essa marca por último: pular sem interpretar o JSON.
    entries = read_all(root, months, skip=',"analisado":true}')
    analyzed = {i for e in entries if e.get("acao") == "analise" for i in e.get("eventos", [])}
    return [e for e in entries if e.get("acao") != "analise" and not e.get("analisado") and e["id"] not in analyzed]
