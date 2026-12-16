"""Anotações livres do quadro, com nome e versões: um arquivo por anotação em `anotacoes/`.

Cada salvamento acrescenta uma versão; restaurar é salvar de novo um texto antigo.
Um arquivo por anotação evita conflito de Git entre máquinas, e excluir remove o
arquivo (o histórico fica no Git da base).
"""
import json
import re
import secrets

from .precommit_hook import find_terms
from .store import Conflict, atomic_write, now, revision, slug

DIRECTORY = "anotacoes"
MAX_NAME = 80
MAX_TEXT = 100_000
IDENTIFIER = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def _path(store, identifier):
    if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
        raise ValueError("Anotação inválida")
    return store.root / DIRECTORY / (identifier + ".json")


def _read(path):
    """Dados e revisão do arquivo; None quando ele não existe ou está ilegível."""
    try:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
        valid = isinstance(data["versoes"], list) and data["versoes"] and all(
            isinstance(item["nome"], str) and isinstance(item["texto"], str) and isinstance(item["ts"], str)
            for item in data["versoes"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return (data, revision(text)) if valid else None


def get(store, identifier):
    found = _read(_path(store, identifier))
    if not found:
        raise KeyError("Anotação não encontrada")
    data, current = found
    last = data["versoes"][-1]
    return dict(id=identifier, nome=last["nome"], texto=last["texto"], atualizada=last["ts"], revisao=current,
                versoes=data["versoes"])


def listing(store):
    """Versão atual de cada anotação, da alterada por último para a mais antiga."""
    folder = store.root / DIRECTORY
    items = []
    for path in folder.glob("*.json") if folder.is_dir() else ():
        found = _read(path)
        if found and IDENTIFIER.fullmatch(path.stem):
            last = found[0]["versoes"][-1]
            items.append(dict(id=path.stem, nome=last["nome"], texto=last["texto"], atualizada=last["ts"],
                              revisao=found[1], versoes=len(found[0]["versoes"])))
    return sorted(items, key=lambda item: (item["atualizada"], item["id"]), reverse=True)


def _save(store, machine, body):
    name, text = body.get("nome"), body.get("texto")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Informe o nome da anotação")
    name = " ".join(name.split())
    if len(name) > MAX_NAME:
        raise ValueError("O nome da anotação passa de %d caracteres" % MAX_NAME)
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Escreva o texto da anotação")
    if len(text) > MAX_TEXT:
        raise ValueError("O texto da anotação passa de %d caracteres" % MAX_TEXT)
    if find_terms(name + "\n" + text, store.terms):
        raise ValueError("Anotação com termo confidencial; reescreva")
    identifier = body.get("id")
    if any(item["id"] != identifier and item["nome"].casefold() == name.casefold() for item in listing(store)):
        raise ValueError("Já existe uma anotação com esse nome")
    if identifier:
        current = _checked(store, body)
        if (current["nome"], current["texto"]) == (name, text):
            return current  # sem mudança, sem versão nova
        versions = current["versoes"]
    else:
        identifier, versions = slug(name) + "-" + secrets.token_hex(3), []
    versions = versions + [dict(ts=now(), maquina=machine, nome=name, texto=text)]
    atomic_write(_path(store, identifier), json.dumps(dict(versoes=versions), ensure_ascii=False, indent=2) + "\n")
    return get(store, identifier)


def _checked(store, body):
    current = get(store, body.get("id"))
    if body.get("revisao") != current["revisao"]:
        raise Conflict("A anotação mudou depois da leitura")
    return current


def handle(store, machine, body):
    """Ações do site: `salvar` cria ou acrescenta versão e `excluir` remove a anotação."""
    if not isinstance(body, dict) or body.get("acao") not in ("salvar", "excluir"):
        raise ValueError("Ação de anotação inválida")
    with store.lock():
        if body["acao"] == "salvar":
            return _save(store, machine, body)
        _checked(store, body)
        _path(store, body["id"]).unlink()
        return dict(excluida=body["id"])
