"""Filtros salvos do quadro, versionados na base: um arquivo por filtro em `filtros/`.

Um arquivo por nome evita conflito de Git quando duas máquinas salvam filtros
diferentes; o mesmo nome (sem diferença de caixa ou acento) é o mesmo filtro.
A sincronização da base faz o commit, e excluir remove o arquivo (o histórico
fica no Git).
"""
import json
import unicodedata

from .precommit_hook import find_terms
from .store import atomic_write, now, slug

DIRECTORY = "filtros"
MAX_NAME = 40
MAX_TEXT = 2000
MAX_FILTERS = 40


def _path(store, name):
    return store.root / DIRECTORY / (slug(name, limit=60) + ".json")


def _text(value, field, limit):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("Campo `%s` do filtro salvo inválido" % field)
    return value


def clean(item, terms=None):
    """Normaliza um filtro recebido do site; recusa forma inválida ou termo confidencial."""
    if not isinstance(item, dict):
        raise ValueError("Filtro salvo inválido")
    name = _text(item.get("nome"), "nome", 200).strip()[:MAX_NAME]
    if not name:
        raise ValueError("Informe o nome do filtro")
    filters = item.get("filtros") or {}
    if not isinstance(filters, dict) or len(filters) > MAX_FILTERS:
        raise ValueError("Campo `filtros` do filtro salvo inválido")
    filters = {_text(key, "filtros", 40): _text(value, "filtros", MAX_TEXT) for key, value in filters.items()}
    context = _text(item.get("contexto") or "", "contexto", 20)
    search = _text(item.get("busca") or "", "busca", 200).strip()
    if find_terms(name + "\n" + search, terms):
        raise ValueError("Nome ou busca do filtro com termo confidencial; reescreva")
    return dict(nome=name, filtros=filters, contexto=context, busca=search)


def listing(store):
    folder = store.root / DIRECTORY
    items = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("nome"), str) and data["nome"].strip():
            items.append(dict(nome=data["nome"], filtros=data.get("filtros") or {},
                              contexto=data.get("contexto") or "", busca=data.get("busca") or ""))
    plain = lambda text: unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()
    return sorted(items, key=lambda item: (plain(item["nome"]), item["nome"]))


def _write(store, item):
    atomic_write(_path(store, item["nome"]), json.dumps(dict(item, atualizado=now()), ensure_ascii=False, indent=2) + "\n")


def handle(store, body):
    """Ações do site: `salvar` regrava pelo nome, `excluir` remove e `importar` traz os do navegador sem sobrescrever."""
    if not isinstance(body, dict):
        raise ValueError("Ação de filtro salvo inválida")
    action = body.get("acao")
    with store.lock():
        if action == "salvar":
            _write(store, clean(body.get("filtro"), store.terms))  # mesmo nome: regrava com a grafia nova
        elif action == "excluir":
            path = _path(store, _text(body.get("nome"), "nome", 200).strip())
            if path.is_file():
                path.unlink()
        elif action == "importar":
            received = body.get("filtros")
            if not isinstance(received, list) or len(received) > 200:
                raise ValueError("Lista de filtros salvos inválida")
            for raw in received:
                try:
                    item = clean(raw, store.terms)
                except ValueError:
                    continue  # um filtro antigo inválido não impede os outros
                if not _path(store, item["nome"]).is_file():
                    _write(store, item)
        else:
            raise ValueError("Ação de filtro salvo inválida")
    return dict(filtros=listing(store))
