"""Tarefa vinculada de propósito a um registro da memória, com os documentos dela, para a pista do hook (#877).

O hook consulta a cada mensagem com pista: o índice em `local/` guarda só os cards com vínculo de propósito
e relê apenas o card que mudou."""
import json
import os
import re
import time
from urllib.parse import unquote

from background import read_many
from . import fmt
from .store import FRESH_NS, atomic_write

INDEX = "memorias-na-pista.json"
VERSION = 2
DOCUMENTS = 3  # nomes por tarefa; o resto vira contagem
NAME_CHARS = 160
TITLE_CHARS = 80
MARK = b"\nmemorias_proposito:"
# Página do Docs citada no card, pelo endereço no GitHub ou pelo caminho: `YABook-docs-x/assunto/plano.md#secao`.
PAGE = re.compile(r"(YABook-docs-[\w.-]+)[/\\](?:blob/[^/\s]+/)?([^\s()\[\]<>\"'`|#?*,;]+\.md)(?![A-Za-z0-9])"
                  r"(?:\?[^\s#()]*)?(#[^\s()\[\]<>\"'`|*,;]+)?")


UNCHECKED = " (não conferido)"


def pages(data, body):
    """(repositório, página com a seção) de cada página do Docs citada no texto do card."""
    links = [item["url"] if isinstance(item, dict) else item for item in data.get("links", [])]
    notes = [note["texto"] for note in data.get("anotacoes", [])]
    text = "\n".join([*links, data.get("descricao", ""), data.get("proximo_passo", ""), *notes, body])
    return list(dict.fromkeys((repo, unquote(path.replace("\\", "/") + (section or "").rstrip(".:")))
                              for repo, path, section in PAGE.findall(text)))


def _docs(cfg):
    """Pasta do Docs desta máquina, ou None quando ela não é conhecida."""
    try:
        from .front_plan import docs_root  # só o card com página paga este import
        root = docs_root((cfg or {}).get("plano") or {})
    except (ImportError, OSError, ValueError):
        return None
    return next((path for path in (root, *root.parents) if (path / ".git").exists()), root)


def _documents(card, cfg):
    """O card com os nomes que vão para a pista: página que sumiu sai, e a que não dá para conferir vai marcada."""
    root = _docs(cfg) if card["ligadas"] or card["citadas"] else None
    home, path = root.name if root else "", lambda page: page.partition("#")[0]
    cited = {path(page) for repo, page in card["citadas"] if repo == (home or repo)}
    found, unchecked = [], []
    for repo, page in [*((home, page) for page in card["ligadas"] if path(page) not in cited), *card["citadas"]]:
        name = "/".join(filter(None, (repo, page)))
        if not root or repo != home:
            unchecked.append(name)
        elif not (root / path(page)).is_file():
            continue
        found.append(name)
    found = list(dict.fromkeys([*found, *card["anexos"]]))
    return dict(card, documentos=found[:DOCUMENTS], outros=max(0, len(found) - DOCUMENTS), nao_conferidos=unchecked)


def _card(raw):
    if MARK not in raw:
        return None
    data, body = fmt.split_frontmatter(raw.decode("utf-8").replace("\r\n", "\n"))
    linked = sorted(set(data.get("memorias_proposito", [])) & set(data.get("memorias", [])))
    if not linked:
        return None
    return dict(id=data["id"], numero=data.get("numero"), titulo=data["titulo"], coluna=data.get("coluna"),
                atualizada=data.get("atualizada") or "", memorias=linked, citadas=pages(data, body),
                ligadas=["#".join(filter(None, (item["pagina"], item.get("secao")))) for item in data.get("documentos", [])],
                anexos=[item["nome"] for item in data.get("anexos", [])])


def cards(store):
    """Cards com vínculo de propósito. Só relê o arquivo que mudou desde a última consulta."""
    path = store.root / "local" / INDEX
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        known = saved["cards"] if saved["versao"] == VERSION else {}
    except (OSError, ValueError, KeyError, TypeError):
        known = {}
    current, found = {}, []

    def read(item):
        name, stamp = item
        try:
            return [*stamp, _card((store.root / "tarefas" / name).read_bytes())]
        except (OSError, ValueError, KeyError, TypeError):  # um card ilegível não esconde os outros
            return None
    with os.scandir(store.root / "tarefas") as files:
        stamps = {file.name: [file.stat().st_mtime_ns, file.stat().st_size] for file in files if file.name.endswith(".md")}
    changed = [item for item in stamps.items() if (known.get(item[0]) or [])[:2] != item[1]]
    fresh = dict(zip((name for name, _ in changed), read_many(changed, read)))
    for name, stamp in stamps.items():
        entry = fresh[name] if name in fresh else known[name]
        if not entry:
            continue
        if time.time_ns() - stamp[0] > FRESH_NS:  # recém-gravado pode mudar sem mudar a data
            current[name] = entry
        if entry[2]:
            found.append(entry[2])
    if current != known:
        try:
            atomic_write(path, json.dumps(dict(versao=VERSION, cards=current), ensure_ascii=False))
        except OSError:  # sem o índice, a próxima consulta relê
            pass
    return found


def linked(store, memories):
    """Por memória, a tarefa vinculada de propósito e atualizada por último; arquivada fica de fora."""
    archived = set(store.column_ids("arquivado"))
    wanted, result = set(memories), {}
    for card in sorted(cards(store), key=lambda item: item["atualizada"]):
        if card["coluna"] not in archived:
            result.update({identifier: card for identifier in wanted.intersection(card["memorias"])})
    return result


def _clip(text, limit):
    return text if len(text) <= limit else text[:limit - 1] + "…"


def line(card):
    text = "%s %s" % ("@%s" % card["numero"] if card["numero"] else card["id"], _clip(card["titulo"], TITLE_CHARS))
    if card["documentos"]:
        text += " · documentos: " + ", ".join(
            _clip(name, NAME_CHARS) + (UNCHECKED if name in card["nao_conferidos"] else "") for name in card["documentos"])
        if card["outros"]:
            text += " e mais %d" % card["outros"]
    return text


def attach(result, store, delivered, budget, cfg=None):
    """Põe `tarefa` nos registros da pista, sem passar do orçamento nem repetir tarefa já entregue na conversa.

    Devolve os cards que entraram."""
    own = [item for item in result.get("knowledge", []) if item.get("id") and item.get("source", "own") == "own"]
    found = linked(store, [item["id"] for item in own]) if own else {}
    added, seen = [], set(delivered)
    for item in own:
        card = found.get(item["id"])
        if not card or card["id"] in seen:
            continue
        card = _documents(card, cfg)
        item["tarefa"] = line(card)
        if len(json.dumps(result, ensure_ascii=False)) > budget:
            del item["tarefa"]
            continue
        seen.add(card["id"])
        added.append(card)
    return added


def opened(card, text):
    """O comando ou o caminho lido abre esta tarefa ou um dos documentos dela?"""
    text = text.replace("\\", "/")
    names = [re.escape(card["id"])] + (["@%d" % card["numero"]] if card["numero"] else [])
    if "yabook_tasks.py" in text and re.search(r"(?<![\w-])(?:%s)(?![\w-])" % "|".join(names), text):
        return True
    return any(name.partition("#")[0] in text for name in card["documentos"])
