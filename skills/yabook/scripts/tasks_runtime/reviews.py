"""Revisões do YABook (`plan retro`) guardadas no repositório do Tasks, para a tela Análises.

Cada revisão tem o documento `revisoes/AAAA-MM-DD-retro.md`, o mesmo registrado no Handbook, e o
registro `revisoes/AAAA-MM-DD-retro.json`: data, cobertura, máquinas, agente, como foi feita, as
entregas avaliadas com as issues de cada uma e as propostas. As issues viram links para os cards.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .store import atomic_write

NAME = re.compile(r"^\d{4}-\d{2}-\d{2}-retro$")
REF = re.compile(r"^[\w.-]+/[\w.-]+#\d+$")
GRADES = ("funciona", "parcial", "sem efeito", "não funciona", "sem dados")


def _folder(store):
    return Path(store.root) / "revisoes"


def validate(meta):
    """Registro mínimo para a tela; texto livre fica no documento."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(meta.get("data") or "")):
        raise ValueError("Registro da revisão precisa de data AAAA-MM-DD")
    coverage = meta.get("cobertura") or {}
    if not all(isinstance(coverage.get(key), int) for key in ("de_pr", "ate_pr")):
        raise ValueError("Cobertura precisa de de_pr e ate_pr numéricos")
    for item in meta.get("avaliadas") or []:
        if not item.get("entrega") or item.get("avaliacao") not in GRADES:
            raise ValueError("Entrega avaliada precisa de nome e avaliação entre: " + ", ".join(GRADES))
        if any(not REF.match(ref) for ref in item.get("issues") or []):
            raise ValueError("Issue avaliada precisa do formato dono/repo#N")
    for item in meta.get("propostas") or []:
        if not item.get("titulo") or (item.get("issue") and not REF.match(item["issue"])):
            raise ValueError("Proposta precisa de título e, se houver, issue dono/repo#N")
    return meta


def save(store, document, record):
    """Grava documento e registro da revisão; a mesma data substitui a versão anterior (o Git guarda o histórico)."""
    meta = validate(json.loads(Path(record).read_text(encoding="utf-8")))
    text = Path(document).read_text(encoding="utf-8")
    if not text.strip():
        raise ValueError("Documento da revisão vazio")
    name = meta["data"] + "-retro"
    folder = _folder(store)
    folder.mkdir(parents=True, exist_ok=True)
    with store.lock():
        atomic_write(folder / (name + ".md"), text if text.endswith("\n") else text + "\n")
        atomic_write(folder / (name + ".json"), json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    return dict(revisao=name, avaliadas=len(meta.get("avaliadas") or []), propostas=len(meta.get("propostas") or []))


def _cards(store):
    """Issue → card do Tasks (id, número, título e coluna), pelo vínculo da tarefa."""
    cards = {}
    for item in store.list():
        task = item["data"]
        for ref in task.get("issue") or []:
            if task.get("nivel") != "epico":
                cards.setdefault(str(ref).lower(), dict(id=task["id"], numero=task.get("numero"),
                                                        titulo=task.get("titulo"), coluna=task.get("coluna")))
    return cards


def _meta(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def listing(store):
    """Revisões da mais recente para a mais antiga, só com o resumo de cada uma."""
    rows = []
    for path in sorted(_folder(store).glob("*-retro.json"), reverse=True):
        meta = _meta(path)
        if meta and NAME.match(path.stem):
            grades = {}
            for item in meta.get("avaliadas") or []:
                grades[item["avaliacao"]] = grades.get(item["avaliacao"], 0) + 1
            rows.append(dict(nome=path.stem, data=meta.get("data"), cobertura=meta.get("cobertura"),
                             como_foi=meta.get("como_foi"), avaliacoes=grades,
                             propostas=len(meta.get("propostas") or [])))
    return dict(revisoes=rows)


def detail(store, name):
    """Documento e registro de uma revisão, com o card de cada issue citada quando ele existe."""
    if not NAME.match(name or ""):
        raise ValueError("Revisão inválida: " + str(name))
    folder = _folder(store)
    meta = _meta(folder / (name + ".json"))
    if meta is None:
        raise KeyError("Revisão não encontrada: " + name)
    cards = _cards(store)
    card = lambda ref: dict(issue=ref, tarefa=cards.get(ref.lower()))
    avaliadas = [dict(item, issues=[card(ref) for ref in item.get("issues") or []]) for item in meta.get("avaliadas") or []]
    propostas = [dict(item, tarefa=cards.get(item["issue"].lower()) if item.get("issue") else None)
                 for item in meta.get("propostas") or []]
    try:
        document = (folder / (name + ".md")).read_text(encoding="utf-8")
    except OSError:
        document = ""
    return dict(nome=name, registro=dict(meta, avaliadas=avaliadas, propostas=propostas), documento=document)
