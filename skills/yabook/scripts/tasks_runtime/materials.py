"""Anotações, links e arquivos vinculados à revisão de uma tarefa."""
import base64
import binascii
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from urllib.parse import urlsplit

from . import general_docs
from .precommit_hook import find_terms

MAX_FILE = 1_000_000
MAX_NOTES = 100
MAX_ATTACHMENTS = 30
# Manter em sincronia com ATTACHMENT_ACCEPT no site.
EXTENSIONS = frozenset(".pdf .docx .xlsx .pptx .odt .ods .txt .md .csv .json .log .png .jpg .jpeg .gif .webp".split())
TEXT_EXTENSIONS = frozenset((".txt", ".md", ".csv", ".json", ".log"))
ID = re.compile(r"[0-9a-f]{64}")
ATTACHMENT_FIELDS = {"id", "nome", "local", "tamanho"}
try:
    SAO_PAULO = ZoneInfo("America/Sao_Paulo")
except ZoneInfoNotFoundError:
    # Windows sem o pacote tzdata não tem base de fusos; o Brasil não tem horário de verão desde 2019.
    SAO_PAULO = timezone(timedelta(hours=-3), "America/Sao_Paulo")


def _integer(value, lower, upper):
    return type(value) is int and lower <= value <= upper


def _text(value, limit, field):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\0" in value:
        raise ValueError(f"{field} precisa de texto entre 1 e {limit} caracteres")
    return value.strip()


def _name(value):
    name = _text(value, 160, "Nome do anexo")
    if any(ord(ch) < 32 or ch in "/\\" for ch in name) or Path(name).suffix.lower() not in EXTENSIONS:
        raise ValueError("Nome ou formato do anexo inválido")
    return name


def validate_links(links):
    if not isinstance(links, list):
        raise ValueError("Links precisam estar em uma lista")
    seen = set()
    for entry in links:
        if isinstance(entry, dict):
            if set(entry) != {"url", "nome"}:
                raise ValueError("Metadados do link inválidos")
            _text(entry["nome"], 160, "Nome do link")
            link = entry["url"]
        else:
            link = entry
        if not isinstance(link, str) or not link or any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in link):
            raise ValueError("Informe um link HTTP ou HTTPS válido")
        try:
            url = urlsplit(link)
            valid = url.scheme in ("http", "https") and url.hostname and url.username is None and url.port != 0
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("Informe um link HTTP ou HTTPS válido, sem credenciais na URL")
        if link in seen:
            raise ValueError("Link repetido")
        seen.add(link)


def validate(data):
    validate_links(data.get("links", []))
    seq = data.get("anotacoes_seq", 0)
    notes = data.get("anotacoes", [])
    if not _integer(seq, 0, 2**31 - 1) or not isinstance(notes, list) or len(notes) > MAX_NOTES:
        raise ValueError("Numeração ou lista de anotações inválida")
    seen = set()
    for note in notes:
        if not isinstance(note, dict) or set(note) != {"numero", "titulo", "texto"}:
            raise ValueError("Anotação inválida")
        number = note["numero"]
        if not _integer(number, 1, seq) or number in seen:
            raise ValueError("Número de anotação inválido ou repetido")
        _text(note["titulo"], 160, "Título da anotação")
        _text(note["texto"], 20_000, "Anotação")
        seen.add(number)
    attachments = data.get("anexos", [])
    if not isinstance(attachments, list) or len(attachments) > MAX_ATTACHMENTS:
        raise ValueError("Lista de anexos inválida ou acima do limite")
    seen.clear()
    for item in attachments:
        if not isinstance(item, dict) or set(item) - {"alterado_em", "maquina"} != ATTACHMENT_FIELDS:
            raise ValueError("Metadados do anexo inválidos")
        key = item["id"]
        if not isinstance(key, str) or not ID.fullmatch(key) or key in seen:
            raise ValueError("Identificador de anexo inválido ou repetido")
        if type(item["local"]) is not bool or not _integer(item["tamanho"], 1, MAX_FILE):
            raise ValueError("Tamanho ou armazenamento do anexo inválido")
        _name(item["nome"])
        if "alterado_em" in item:
            attachment_stamp(item["alterado_em"])
        if "maquina" in item and (not item["local"] or not isinstance(item["maquina"], str)
                                  or not 1 <= len(item["maquina"]) <= 60):
            raise ValueError("Máquina do anexo inválida")
        seen.add(key)
    general_docs.validate(data.get(general_docs.FIELD, []))


def available(store, cfg, identifier, item):
    """O arquivo do anexo existe nesta máquina?"""
    try:
        return blob_path(store, cfg, identifier, item).is_file()
    except (ValueError, KeyError):
        return False


def listing(store, cfg):
    """Anexos, links e anotações de todos os cards, para a tela Materiais. Só metadados: não lê os arquivos."""
    result = dict(anexos=[], links=[], anotacoes=[])
    for task in store.list():
        data = task["data"]
        documents = {item["anexo"]: item for item in general_docs.listing(store, cfg, task)}
        for item in data.get("anexos", []):
            entry = dict(item, tarefa=data["id"], disponivel=available(store, cfg, data["id"], item))
            if item["id"] in documents:
                entry["documento"] = documents[item["id"]]
            result["anexos"].append(entry)
        for link in data.get("links", []):
            result["links"].append(dict(link if isinstance(link, dict) else dict(url=link), tarefa=data["id"]))
        result["anotacoes"] += [dict(note, tarefa=data["id"]) for note in data.get("anotacoes", [])]
    return result


def attachment_stamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.utcoffset() is not None:
            return stamp.astimezone(SAO_PAULO).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError):
        pass
    raise ValueError("Data de alteração do anexo inválida: informe data, hora e fuso ISO")


def blob_path(store, cfg, identifier, item):
    store.path(identifier)  # valida o identificador antes de compor qualquer caminho
    if item["local"]:
        base = cfg.get("confidential")
        if not base or not Path(base).expanduser().is_dir():
            raise ValueError("Base confidencial indisponível nesta máquina")
        root = Path(base).expanduser().resolve()
        if root == store.root or store.root in root.parents:
            raise ValueError("A base confidencial precisa ficar fora do repositório de tarefas")
    else:
        root = store.root
    path = root / "anexos-tasks" / identifier / item["id"]
    if path.resolve() != path:
        raise ValueError("Caminho de anexo incompatível com a base configurada")
    return path


def read_attachment(store, cfg, identifier, key):
    task = store.get(identifier)
    validate(task["data"])
    item = next((item for item in task["data"].get("anexos", []) if item["id"] == key), None)
    if not item:
        raise KeyError("Anexo inexistente nesta tarefa")
    return item, _stored(store, cfg, task["data"]["id"], item)


def _stored(store, cfg, identifier, item):
    """Conteúdo registrado do anexo. O Git pode ter trocado a quebra de linha no caminho entre as máquinas:
    vale a variante que confere com o id; qualquer outra diferença é recusada."""
    try:
        with blob_path(store, cfg, identifier, item).open("rb") as file:
            data = file.read(2 * MAX_FILE + 1)  # cada LF pode ter virado CRLF
    except FileNotFoundError as error:
        raise KeyError("Arquivo do anexo indisponível nesta máquina") from error
    unix = data.replace(b"\r\n", b"\n")
    for content in (data, unix, unix.replace(b"\n", b"\r\n")):
        if len(content) == item["tamanho"] and _attachment_id(item["nome"], item["local"], content) == item["id"]:
            return content
    raise ValueError("Arquivo do anexo não corresponde ao registro da tarefa")


def rename(store, cfg, data, old, new):
    """Troca o nome de um anexo em `data` sem mudar conteúdo nem data; devolve os arquivos a gravar e remover.

    O id inclui o nome, então o arquivo também muda. Anexo ilegível nesta máquina mantém o nome antigo.
    """
    blobs, keys = {}, {}
    items = list(data.get("anexos", []))
    for position, item in enumerate(items):
        if item["nome"].casefold() != old.casefold():
            continue
        try:
            raw = _stored(store, cfg, data["id"], item)
        except (KeyError, ValueError):
            continue
        fresh = dict(item, nome=new, id=_attachment_id(new, item["local"], raw))
        if any(other["id"] == fresh["id"] for other in items):
            continue
        blobs[blob_path(store, cfg, data["id"], fresh)] = raw
        blobs[blob_path(store, cfg, data["id"], item)] = None
        keys[item["id"]] = fresh["id"]
        items[position] = fresh
    if keys:
        data["anexos"] = items
        if data.get(general_docs.FIELD):
            data[general_docs.FIELD] = [dict(entry, anexo=keys.get(entry["anexo"], entry["anexo"]))
                                        for entry in data[general_docs.FIELD]]
    return blobs


def _attachment_id(name, local, data):
    prefix = json.dumps([name, local], ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(prefix + b"\0" + data).hexdigest()


def prepare(store, cfg, task, operations, uploads):
    """Valida todas as mudanças e calcula metadados, sem gravar arquivos."""
    if not isinstance(operations, list) or not isinstance(uploads, list):
        raise ValueError("Anotações e anexos precisam ser listas")
    if len(operations) > 2 * MAX_NOTES or len(uploads) > MAX_ATTACHMENTS:
        raise ValueError("Excesso de operações em anotações ou anexos")
    current = task["data"]
    validate(current)
    seq = current.get("anotacoes_seq", 0)
    notes = {note["numero"]: note for note in current.get("anotacoes", [])}
    items = {item["id"]: item for item in current.get("anexos", [])}
    documents = {item["anexo"]: item for item in current.get(general_docs.FIELD, [])}
    fields, blobs = {}, {}
    for op in operations:
        if not isinstance(op, dict):
            raise ValueError("Operação de anotação inválida")
        action = op.get("acao")
        number = op.get("numero")
        if action == "criar" and number is None:
            seq += 1
            number = seq
        elif action not in ("editar", "excluir") or not _integer(number, 1, seq) or number not in notes:
            raise ValueError("Operação refere-se a uma anotação inexistente")
        if action == "excluir":
            del notes[number]
            continue
        title = _text(op.get("titulo"), 160, "Título da anotação")
        text = _text(op.get("texto"), 20_000, "Anotação")
        if find_terms(title + "\n" + text, store.terms):
            raise ValueError("Anotação contém termo confidencial. Use o complemento local.")
        notes[number] = dict(numero=number, titulo=title, texto=text)

    # Anexo novo (sem `acao`), `editar` (nome e/ou conteúdo, mesma extensão) ou `excluir`, por id.
    # O id é o hash de nome, armazenamento e conteúdo: editar gera id e arquivo novos e o antigo
    # entra em `blobs` com valor None, para ser removido só depois de gravar a tarefa.
    # `documento` cria ou altera o documento geral do anexo local (None retira), e não exige o original;
    # `excluir-documento` retira pelo id do documento, inclusive o que ficou sem anexo.
    order = list(items)
    for upload in uploads:
        if not isinstance(upload, dict):
            raise ValueError("Operação de anexo inválida")
        action = upload.get("acao")
        if action is None:
            if type(upload.get("local")) is not bool:
                raise ValueError("Informe se o anexo é confidencial")
            local, name = upload["local"], _name(upload.get("nome"))
            raw = _content(store, name, local, upload.get("base64"))
            old = None
        elif action == "excluir-documento":
            key = next((key for key, item in documents.items() if item["id"] == upload.get("documento")), None)
            if key is None:
                raise ValueError("Operação refere-se a um documento geral inexistente")
            del documents[key]
            continue
        elif action in ("editar", "excluir"):
            old = items.get(upload.get("id")) if isinstance(upload.get("id"), str) else None
            if old is None:
                raise ValueError("Operação refere-se a um anexo inexistente")
            if action == "editar" and "documento" in upload and upload.get("nome") is None and upload.get("base64") is None:
                _document(store, cfg, documents, upload["documento"], old)
                continue
            blobs[blob_path(store, cfg, current["id"], old)] = None
            del items[old["id"]]
            document = documents.pop(old["id"], None)
            if action == "excluir":
                continue
            local = old["local"]
            name = _name(upload["nome"]) if upload.get("nome") is not None else old["nome"]
            if Path(name).suffix.lower() != Path(old["nome"]).suffix.lower():
                raise ValueError("Renomeie o anexo mantendo a extensão " + Path(old["nome"]).suffix.lower())
            if upload.get("base64") is not None:
                raw = _content(store, name, local, upload["base64"])
            elif name == old["nome"]:
                raise ValueError("Informe um nome novo ou um conteúdo novo para o anexo")
            else:
                try:
                    raw = read_attachment(store, cfg, current["id"], old["id"])[1]
                except KeyError as error:
                    raise ValueError("Arquivo do anexo indisponível nesta máquina; não é possível renomear") from error
                _check(store, name, local, raw)
        else:
            raise ValueError("Ação de anexo inválida: %s" % action)
        key = _attachment_id(name, local, raw)
        if key in items:
            raise ValueError("Já existe um anexo igual nesta tarefa: " + name)
        if old is not None and key == old["id"]:
            items[key] = old
            blobs.pop(blob_path(store, cfg, current["id"], old))
            if document:
                documents[key] = document
            if "documento" in upload:
                _document(store, cfg, documents, upload["documento"], old)
            continue
        item = dict(id=key, nome=name, local=local, tamanho=len(raw),
                    alterado_em=datetime.now(SAO_PAULO).isoformat(timespec="seconds"))
        if local and cfg.get("machine"):
            item["maquina"] = str(cfg["machine"])[:60]  # o arquivo fica só na base confidencial desta máquina
        path = blob_path(store, cfg, current["id"], item)
        items[key] = item
        if old is not None:
            order[order.index(old["id"])] = key  # mantém a posição do anexo editado
        elif key not in order:  # excluído e recolocado no mesmo salvamento já tem posição
            order.append(key)
        blobs[path] = raw
        if old is not None and document:
            documents[key] = dict(document, anexo=key)
        if "documento" in upload:
            _document(store, cfg, documents, upload["documento"], item)

    if operations:
        fields.update(anotacoes=list(notes.values()), anotacoes_seq=seq)
    if uploads:
        fields["anexos"] = [items[key] for key in order if key in items]
        if documents or current.get(general_docs.FIELD):
            fields[general_docs.FIELD] = list(documents.values())
    validate(dict(current, **fields))
    return fields, blobs


def _document(store, cfg, documents, payload, item):
    """Aplica em `documents` o documento geral de um anexo."""
    if payload is None:
        documents.pop(item["id"], None)
        return
    previous = documents.get(item["id"])
    wanted = payload.get("id") if isinstance(payload, dict) else None
    if wanted and (previous is None or wanted != previous["id"]):
        orphan = next((key for key, entry in documents.items() if entry["id"] == wanted), None)
        if previous is not None or orphan is None:
            raise ValueError("Documento geral inexistente ou anexo já vinculado a outro documento")
        previous = documents[orphan]
    document = general_docs.build(store, cfg, payload, item, previous)
    if previous:
        del documents[previous["anexo"]]
    documents[item["id"]] = document


def _content(store, name, local, encoded):
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_FILE + 2) // 3):
        raise ValueError("Cada anexo pode ter até 1 MB")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError("Conteúdo do anexo inválido") from error
    _check(store, name, local, raw)
    return raw


def _check(store, name, local, raw):
    if not 1 <= len(raw) <= MAX_FILE:
        raise ValueError("O anexo deve ter entre 1 byte e 1 MB")
    if find_terms(name, store.terms):
        raise ValueError("Use um nome genérico no card para o anexo confidencial")
    if not local and Path(name).suffix.lower() in TEXT_EXTENSIONS:
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError("Anexo compartilhado de texto precisa estar em UTF-8") from error
        if find_terms(content, store.terms):
            raise ValueError("Anexo contém termo confidencial. Use armazenamento local.")


def write_blobs(blobs):
    """Grava os arquivos novos; os marcados com None são removidos depois, por drop_blobs."""
    from .store import atomic_write

    for path, raw in blobs.items():
        if raw is not None:
            atomic_write(path, raw)


def drop_blobs(blobs):
    """Remove arquivos substituídos ou excluídos, depois que a tarefa já aponta para os novos."""
    for path, raw in blobs.items():
        if raw is None:
            Path(path).unlink(missing_ok=True)
            try:
                Path(path).parent.rmdir()  # pasta da tarefa vazia
            except OSError:
                pass
