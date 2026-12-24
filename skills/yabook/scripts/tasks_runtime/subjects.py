"""Assuntos do YABook Tasks, um arquivo por assunto em `assuntos/`: a lista que os cards usam (#892) e o
documento principal de cada um (#897). A pessoa edita a lista; documento e palavras são opcionais.

O agente chega ao documento pelo nome do assunto, sem código de card. Quando a mensagem da pessoa cita o
assunto, o hook indica o documento uma vez por conversa; é aviso, nunca trava.

O documento é um anexo compartilhado. O vínculo guarda card e nome do anexo, porque a chave dele muda a
cada edição.
"""
import json
import re
import unicodedata
from pathlib import Path

from .precommit_hook import find_terms
from .store import Conflict, atomic_write, now, slug

DIRECTORY = "assuntos"
MAX_NAME = 60
MAX_WORDS = 40
MAX_WORD = 60
READ_LIMIT = 600  # começo da mensagem da pessoa; texto longo costuma ser colagem
TEXT = (".md", ".txt")
BLOCK = re.compile(r"<([a-z][\w-]*)\b[^>]*>.*?</\1>", re.S)  # o que o editor põe na mensagem


def _plain(text):
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", text).strip()


def _path(store, identifier):
    return store.root / DIRECTORY / (identifier + ".json")


def _words(values, field):
    result = []
    for value in values or ():
        value = re.sub(r"\s+", " ", value or "").strip()
        if not _plain(value) or len(value) > MAX_WORD:
            raise ValueError("%s precisa ter entre 1 e %d caracteres" % (field, MAX_WORD))
        if _plain(value) not in map(_plain, result):
            result.append(value)
    if len(result) > MAX_WORDS:
        raise ValueError("%s: até %d por assunto" % (field, MAX_WORDS))
    return result


def listing(store):
    folder = store.root / DIRECTORY
    items = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            document = data.get("documento")
            item = dict(id=path.stem, nome=str(data["nome"]), termos=[str(v) for v in data.get("termos") or []],
                        excecoes=[str(v) for v in data.get("excecoes") or []],
                        documento=dict(tarefa=str(document["tarefa"]), nome=str(document["nome"])) if document else None)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue  # arquivo inválido não derruba os outros
        items.append(item)
    return items


def find(store, name):
    """Assunto pelo nome, por uma palavra dele ou por parte do nome; ambíguo ou ausente, o erro lista os cadastrados."""
    items, wanted = listing(store), _plain(name)
    for match in (lambda item: wanted in (item["id"], _plain(item["nome"])),
                  lambda item: wanted in map(_plain, item["termos"]),
                  lambda item: bool(wanted) and wanted in _plain(item["nome"])):
        found = [item for item in items if match(item)]
        if len(found) == 1:
            return found[0]
        if found:
            break
    raise KeyError("Assunto %s: %s. Cadastrados: %s" % (
        "ambíguo" if found else "inexistente", name, ", ".join(item["nome"] for item in items) or "nenhum"))


def resolve(store, name):
    """Id do assunto que vai para o card, pelo nome, id ou palavra dele."""
    try:
        return find(store, str(name))["id"]
    except KeyError as error:
        raise ValueError(error.args[0]) from None



def resolve_many(store, names):
    """Ids dos assuntos secundários do card, sem repetição."""
    if not isinstance(names, (list, tuple)):
        raise ValueError("Informe os assuntos secundários como lista")
    return list(dict.fromkeys(resolve(store, name) for name in names))


def _attachment(store, subject):
    """(tarefa, anexo) do documento atual do assunto."""
    document = subject["documento"]
    if not document:
        raise KeyError("O assunto %s ainda não tem documento. Indique um com task assunto definir --documento" % subject["nome"])
    reason = "a tarefa %s não existe" % document["tarefa"]
    if store.exists(document["tarefa"]):
        task = store.get(document["tarefa"])
        found = [item for item in task["data"].get("anexos", []) if item["nome"] == document["nome"]]
        if len(found) == 1:
            return task, found[0]
        reason = "%s %s em %s" % (document["nome"], "está repetido" if found else "não existe mais", _reference(task["data"]))
    raise KeyError("O assunto %s está sem documento: %s. Indique outro com task assunto definir --documento"
                   % (subject["nome"], reason))


def _reference(task):
    return "@%s" % task["numero"] if task.get("numero") else task["id"]


def _document(store, value):
    """`@n:arquivo.md`, ou só `@n` quando o card tem um único anexo de texto compartilhado."""
    reference, _, name = (value or "").partition(":")
    data = store.get(reference.strip())["data"]
    items = [item for item in data.get("anexos", []) if Path(item["nome"]).suffix.lower() in TEXT
             and (not name.strip() or item["nome"] == name.strip())]
    if len(items) != 1:
        raise ValueError("Informe o documento como %s:<anexo>; anexos de texto do card: %s" % (
            _reference(data), ", ".join(item["nome"] for item in data.get("anexos", [])
                                        if Path(item["nome"]).suffix.lower() in TEXT) or "nenhum"))
    if items[0]["local"]:
        raise ValueError("O documento do assunto precisa ser um anexo compartilhado, para abrir em todas as máquinas")
    return dict(tarefa=data["id"], nome=items[0]["nome"])


def _write(store, item):
    content = {key: item[key] for key in ("nome", "termos", "excecoes", "documento") if item[key] is not None}
    atomic_write(_path(store, item["id"]), json.dumps(dict(content, atualizado=now()), ensure_ascii=False, indent=2) + "\n")


def _name(value):
    value = re.sub(r"\s+", " ", value or "").strip()
    if not _plain(value) or len(value) > MAX_NAME:
        raise ValueError("O nome do assunto precisa ter entre 1 e %d caracteres" % MAX_NAME)
    return value


def define(store, name, terms=None, exceptions=None, document=None, rename=None):
    """Cria o assunto ou altera só o que foi informado; a lista nova substitui a anterior.

    Renomear preserva o id, que é o que os cards guardam."""
    name, rename = _name(name), None if rename is None else _name(rename)
    with store.lock():
        items = listing(store)
        same = lambda value: next((item for item in items if _plain(item["nome"]) == _plain(value)), None)
        named = same(name)
        current = named or next((item for item in items if item["id"] == name), None)
        if rename is not None:
            if current is None:
                raise ValueError("Assunto inexistente: " + name)
            if (other := same(rename)) and other["id"] != current["id"]:
                raise ValueError("Já existe o assunto " + other["nome"])
        if current is None:
            base = identifier = slug(name, limit=56)
            counter = 2
            while _path(store, identifier).exists():  # id de um assunto que foi renomeado
                identifier, counter = "%s-%d" % (base, counter), counter + 1
            current = dict(id=identifier, termos=[], excecoes=[], documento=None, criado=True)
        created = current.pop("criado", False)
        item = dict(current, nome=rename or (name if named or created else current["nome"]))
        if terms is not None:
            item["termos"] = _words(terms, "Palavra")
            if not item["termos"]:
                raise ValueError("O assunto precisa de ao menos uma palavra")
        if exceptions is not None:
            item["excecoes"] = _words([value for value in exceptions if value], "Exceção")
        if document is not None:
            item["documento"] = _document(store, document)
        if find_terms("\n".join([item["nome"], *item["termos"], *item["excecoes"]]), store.terms):
            raise ValueError("Assunto com termo confidencial; use palavras genéricas")
        _write(store, item)
        return dict(item, criado=created)


def delete(store, name):
    """Remove só o cadastro; o documento continua no card, e os cards do assunto voltam a seguir o pai."""
    with store.lock():
        item = find(store, name)
        _path(store, item["id"]).unlink()
        used = sum(item["id"] in (task["data"].get("assunto"), *task["data"].get("assuntos_secundarios", []))
                   for task in store.list())
        return dict(excluido=item["id"], documento=item["documento"], cards_afetados=used)


def read(store, cfg, name):
    from .materials import read_attachment
    subject = find(store, name)
    task, item = _attachment(store, subject)
    raw = read_attachment(store, cfg, task["data"]["id"], item["id"])[1]
    return dict(assunto=subject["nome"], tarefa=_reference(task["data"]), documento=item["nome"],
                alterado_em=item.get("alterado_em"), versao=item["id"][:16], texto=raw.decode("utf-8-sig", "replace"))


def save(tasks, name, raw, version):
    """Substitui o conteúdo do documento; recusa se ele mudou depois da leitura."""
    import base64
    store = tasks.store
    with store.lock():
        subject = find(store, name)
        task, item = _attachment(store, subject)
        if not version or len(version) < 8 or not item["id"].startswith(version):
            raise Conflict("O documento de %s mudou depois da leitura, ou a versão não foi informada; "
                           "leia de novo com task assunto ler" % subject["nome"])
        tasks.update_materials(task["data"]["id"], expected_revision=task["revision"],
                               uploads=[dict(acao="editar", id=item["id"], base64=base64.b64encode(raw).decode("ascii"))])
        item = _attachment(store, subject)[1]
        return dict(assunto=subject["nome"], tarefa=_reference(task["data"]), documento=item["nome"], versao=item["id"][:16])


def renames(task, uploads):
    """`{antigo: novo}` dos anexos renomeados nas operações de `materials.prepare`."""
    names = {item["id"]: item["nome"] for item in task.get("anexos", [])}
    return {names[op["id"]]: op["nome"].strip() for op in uploads
            if op.get("acao") == "editar" and op.get("nome") and op.get("id") in names and names[op["id"]] != op["nome"].strip()}


def follow(store, identifier, renamed):
    """Anexo renomeado continua sendo o documento do assunto."""
    for item in listing(store) if renamed else ():
        document = item["documento"]
        if document and document["tarefa"] == identifier and document["nome"] in renamed:
            _write(store, dict(item, documento=dict(document, nome=renamed[document["nome"]])))


def mentioned(subjects, text):
    """Assuntos citados no começo do que a pessoa escreveu. A exceção sai do texto antes da busca."""
    text = _plain(BLOCK.sub(" ", text or ""))[:READ_LIMIT]
    found = []
    for subject in subjects:
        rest = text
        for phrase in sorted(map(_plain, subject["excecoes"]), key=len, reverse=True):
            rest = re.sub(_whole(phrase), " ; ", rest)
        if any(re.search(_whole(_plain(term)), rest) for term in subject["termos"]):
            found.append(subject)
    return found


def _whole(phrase):
    return r"(?<![\w-])%ss?(?![\w-])" % re.escape(phrase)  # palavra inteira, com plural simples


def notice(store, text, shown):
    """Linha do hook e os ids citados agora que esta conversa ainda não viu. Sem documento, não há o que indicar."""
    fresh = [item for item in mentioned(listing(store), text) if item["documento"] and item["id"] not in shown]
    if not fresh:
        return "", []
    lines = ["YABook Tasks: a mensagem cita %s. Se o pedido for sobre isso, leia o documento do assunto antes de agir "
             "e registre nele o que for novo: %s." % (
                 ", ".join("o assunto " + item["nome"] for item in fresh[:3]),
                 ", ".join("task assunto ler " + item["id"] for item in fresh[:3]))]
    for item in fresh[:3]:
        try:
            _attachment(store, item)
        except (KeyError, ValueError) as error:
            lines.append(str(error).strip("'\"") + ".")
    return " ".join(lines), [item["id"] for item in fresh[:3]]
