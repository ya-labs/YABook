"""O que um agente mostrou à pessoa: página deste PC, imagem, desenho, artefato ou arquivo enviado.

O hook do fim de resposta grava uma linha por item em `mostras.jsonl`, ao lado do config do YABook: fora dos dados
sincronizados, só neste PC. A última linha de cada alvo vale. Quem lê para a tela é `shown_screen.py`; nada varre as
conversas. Só do Claude: o Codex não foi estudado.
"""
import contextlib
import datetime
import json
import os
import re
import secrets
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from memory_runtime.file_lock import file_lock

from . import agents
from .store import atomic_write

NAME = "mostras.jsonl"
BOARD_PORT = 8765
TYPES = {".svg": "desenho", ".html": "tela", ".htm": "tela",
         **dict.fromkeys((".png", ".jpg", ".jpeg", ".gif", ".webp"), "imagem")}
ROLES = ("coordenador", "orquestrador")  # estes valem em qualquer turno
LOOPBACK = ("localhost", "127.0.0.1", "::1")
TAILS = (256 * 1024, 2 * 1024 * 1024, 16 * 1024 * 1024)  # quanto se lê do fim da conversa até achar o começo do turno
MAX_BYTES, KEPT, DAYS = 512 * 1024, 500, 90  # passou do tamanho: ficam os itens mais novos
TITLE = 200
CODE = re.compile(r"^(```|~~~).*?(?:^\1|\Z)", re.M | re.S)
LINK = re.compile(r"\[([^\]\n]*)\]\(\s*(<[^>\n]+>|(?:[^\s()]|\([^\s()]*\))+)(?:\s+[\"'][^\"'\n]*[\"'])?\s*\)")
BARE = re.compile(r"https?://[^\s<>()\[\]\"'`*]+", re.I)
ARTIFACT = re.compile(r"^/(?:[\w-]+/)*artifacts?/[\w-]+", re.I)


def path():
    return Path(os.environ.get("YABOOK_CONFIG") or Path.home() / ".config/yabook/config.json").expanduser().parent / NAME


@contextlib.contextmanager
def lock(wait=1):
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.with_suffix(".trava").open("a+b") as stream, file_lock(stream, timeout=wait):
        yield target


def load():
    """{alvo: item}, na ordem em que foram mostrados, com `visto` e `tirado`. Linha estragada não derruba as outras."""
    try:
        lines = path().read_text(encoding="utf-8", errors="replace").split("\n")
    except FileNotFoundError:
        return {}
    items, targets = {}, {}
    for line in lines:
        try:
            entry = json.loads(line)
            if entry.get("acao"):  # a marca é da vez em que foi mostrado: a versão nova tem outro id
                items[targets[entry["id"]]][{"visto": "visto", "tirar": "tirado"}[entry["acao"]]] = True
            elif (all(isinstance(entry[key], str) for key in ("id", "alvo", "tipo", "fonte"))
                  and datetime.datetime.fromisoformat(entry["hora"]).tzinfo):
                items.pop(entry["alvo"], None)
                items[entry["alvo"]], targets[entry["id"]] = entry, entry["alvo"]
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return items


def append(target, entries):
    """Chamado com a trava. Começa em linha nova: a cortada por uma queda não leva a seguinte."""
    if target.exists() and target.stat().st_size > MAX_BYTES:
        since = (datetime.datetime.now().astimezone() - datetime.timedelta(days=DAYS)).isoformat()
        kept = [item for item in load().values() if item["hora"] >= since][-KEPT:]
        atomic_write(target, "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in kept))
    with target.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write("\n" + "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries))


# O que foi mostrado -------------------------------------------------------------------------------------------------
def _title(text, source):
    """O texto do link ou da legenda; None quando falta ou só repete o endereço ou o nome do arquivo."""
    text = " ".join(re.sub(r"[*`]", "", text or "").split())
    names = {source, unquote(source), re.split(r"[\\/]", source.rstrip("\\/"))[-1]}
    return None if not text or text in names or re.match(r"https?://|file:|[A-Za-z]:[\\/]", text) else text[:TITLE]


def _page(raw, ports):
    """Página deste PC ou artefato publicado; o resto da internet não é item. `?v=` é a versão, não o alvo."""
    url = urlsplit(raw)
    host = (url.hostname or "").lower()
    if url.username is not None:
        return None
    if host in ("claude.ai", "www.claude.ai") and ARTIFACT.match(url.path):
        return dict(alvo="artefato|" + url.path.rstrip("/"), tipo="link", fonte=raw, versao=None)
    port = url.port or (443 if url.scheme.lower() == "https" else 80)
    if host not in LOOPBACK or port in ports or url.path.lower().endswith(".md"):
        return None
    query = parse_qsl(url.query, keep_blank_values=True)
    rest = urlencode([pair for pair in query if pair[0] != "v"])
    return dict(alvo="pagina|%d|%s|%s|%s" % (port, url.path or "/", rest, url.fragment), tipo="tela", fonte=raw,
                versao=next((value for key, value in query if key == "v"), None), porta=port)


def _file(raw, cwd, sent=False):
    """Arquivo que existe, já com o caminho resolvido. Pasta de rede fica de fora: só abrir já levaria a senha a ela."""
    if re.match(r"file:", raw, re.I):
        raw = re.sub(r"^file:(?://(?:localhost)?(?=/))?", "", raw, flags=re.I)
        raw = raw[1:] if re.match(r"/[A-Za-z]:", raw) else raw
    elif re.match(r"[A-Za-z][\w+.-]+:", raw):
        return None
    name, _, fragment = (raw, "", "") if sent else raw.partition("#")
    name = name if sent else name.partition("?")[0]
    if not name:
        return None
    names = dict.fromkeys((name, unquote(name)))
    if any(re.match(r"[\\/]{2}", text) or "\0" in text for text in names):
        return None
    for text in names:
        try:
            found = Path(cwd or ".", Path(text).expanduser()).resolve(strict=True)
            if str(found).startswith(("\\\\", "//")) or not found.is_file():
                continue
            changed = found.stat().st_mtime_ns
        except (OSError, RuntimeError, ValueError):
            continue
        kind = TYPES.get(found.suffix.lower())
        if not kind and not sent:
            return None
        fragment = fragment if kind == "tela" else ""
        return dict(alvo="arquivo|%s|%s" % (os.path.normcase(found), fragment), tipo=kind or "link", fonte=str(found),
                    versao=str(changed))
    return None


def links(message, cwd, ports=(BOARD_PORT,)):
    """Itens da última resposta: link de Markdown e endereço solto. Trecho de código não mostra nada."""
    text = CODE.sub("", message or "")
    raws = [(match.group(2).strip("<>"), match.group(1)) for match in LINK.finditer(text)]
    raws += [(match.group(0).rstrip(".,;:!?"), "") for match in BARE.finditer(LINK.sub(" ", text))]
    found = {}
    for raw, title in raws:
        try:
            item = _page(raw, ports) if re.match(r"https?://", raw, re.I) else _file(raw, cwd)
        except ValueError:  # endereço com porta ou colchete inválido
            continue
        if item:
            item["titulo"] = _title(title, item["fonte"]) or found.get(item["alvo"], {}).get("titulo")
            found[item["alvo"]] = item
    return found


def turn(transcript):
    """{pessoa, automatico, envios} da rodada que terminou, lida do fim da conversa.

    `pessoa` é None quando o começo não foi achado: na dúvida, o turno não conta como dela."""
    data, opened = b"", None
    try:
        with open(transcript, "rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            for tail in TAILS:
                stream.seek(max(0, size - tail))
                data = stream.read(tail)
                opened, data = _opening(data)
                if opened or tail >= size:
                    break
    except (OSError, TypeError):
        return dict(pessoa=None, automatico=False, envios=[])
    sends, failed = [], set()
    for row in data.split(b"\n") if b'"SendUserFile"' in data else ():
        if b'"SendUserFile"' not in row and b'"is_error":true' not in row:
            continue
        entry = _row(row)
        content = (entry.get("message") or {}).get("content") if isinstance(entry.get("message"), dict) else None
        for block in content if isinstance(content, list) and not entry.get("isSidechain") else ():
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_result" and block.get("is_error"):
                failed.add(block.get("tool_use_id"))
            sent = block.get("input")
            if block.get("type") == "tool_use" and block.get("name") == "SendUserFile" and isinstance(sent, dict):
                files = sent.get("files") if isinstance(sent.get("files"), list) else []
                sends += [(block.get("id"), name, str(sent.get("caption") or "")) for name in files if isinstance(name, str)]
    entry = opened or {}
    return dict(pessoa=entry["origin"].get("kind") == "human" if opened else None,
                automatico=str(entry.get("entrypoint") or "").startswith("sdk"), envios=[send for send in sends if send[0] not in failed])


def _opening(data):
    """(linha que abriu a última rodada ou None, os dados dela em diante). Busca nos bytes: a rodada pode ter muitos megabytes."""
    position = len(data)
    while (position := data.rfind(b'"origin":{', 0, position)) >= 0:
        start, end = data.rfind(b"\n", 0, position) + 1, data.find(b"\n", position)
        entry = _row(data[start:end if end >= 0 else len(data)])
        if entry.get("type") == "user" and isinstance(entry.get("origin"), dict) and not entry.get("isSidechain"):
            return entry, data[start:]
    return None, data


def _row(row):
    try:
        entry = json.loads(row)
    except ValueError:
        return {}
    return entry if isinstance(entry, dict) else {}


def _versioned(items):
    """Alvos que o Git acompanha: citar o arquivo do projeto não é mostrar."""
    from .capture import _git
    found, folders = set(), {}
    for key, item in items.items():
        if key.startswith("arquivo|"):
            folder, name = os.path.split(item["fonte"])
            folders.setdefault(folder, {}).setdefault(os.path.normcase(name), []).append((key, name))
    for folder, names in folders.items():
        done = _git(folder, "--literal-pathspecs", "-c", "core.fsmonitor=false", "ls-files", "-z", "--",
                    *(same[0][1] for same in names.values()), timeout=3)
        if not done.returncode:  # fora de um repositório, o Git recusa
            found.update(key for name in done.stdout.split("\0") for key, _ in names.get(os.path.normcase(name), ()))
    return found


# Quem mostrou --------------------------------------------------------------------------------------------------------
def _who(store, tasks_cfg, session, provider, conversation, title):
    """(papel e frente do chat, agente, card de agora). Plugins separados: sem a parte de Agentes, não há papel."""
    from .capture import _read, _session_file
    state = _read(_session_file(store, session), {})
    try:
        from . import role_sheet
        agent = role_sheet.chat_agent(store, tasks_cfg.get("machine"), session, provider, conversation)
        face = role_sheet.chat_role(store, agent, title)
    except ImportError:
        agent, face = agents.find_chat(store, provider, conversation), None
    worked = (agent or {}).get("tarefas") or [(agent or {}).get("frente")]
    card = None if state.get("sem_tarefa") else state.get("ativa") or state.get("terminou") or state.get("epico") or worked[-1]
    return face, agent, card


def record(store, tasks_cfg, session, provider, conversation, transcript, message, cwd, title="", wait=1):
    """Grava o que a resposta mostrou; devolve quantos itens entraram."""
    if not str(provider).startswith("claude"):
        return 0
    current = turn(transcript)
    if current["automatico"]:  # `claude -p`: não há pessoa vendo
        return 0
    found = links(message, cwd, (BOARD_PORT, tasks_cfg.get("port") or BOARD_PORT))
    for ident, name, caption in current["envios"]:
        if item := _file(name, cwd, sent=True):
            known = found.get(item["alvo"], {}).get("titulo")
            found[item["alvo"]] = dict(item, titulo=_title(caption, item["fonte"]) or known, envio=ident)
    known = load()  # antes da trava: o papel e o Git são a parte lenta, e só conferem o que pode entrar
    fresh = {key: item for key, item in found.items() if _news(known.get(key), item)}
    if not fresh:
        return 0
    if not title:
        from chat_title import chat_titles
        titles = chat_titles(transcript)
        title = titles.get("custom") or titles.get("ai") or ""
    face, agent, card = _who(store, tasks_cfg, session, provider, conversation, title)
    if (face or {}).get("papel") not in ROLES and not current["pessoa"]:
        return 0
    for key in _versioned(fresh):
        del fresh[key]
    if not fresh:
        return 0
    when = datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")
    about = dict(hora=when, agente=face, referencia=agents.reference(agent) if agent else None, chat=title,
                 conversa=conversation, card=card, pasta=str(cwd or ""))
    with lock(wait) as target:
        known = load()
        entries = [dict(id=secrets.token_hex(16), **item, **about) for key, item in fresh.items() if _news(known.get(key), item)]
        if entries:
            append(target, entries)
    return len(entries)


def _news(known, item):
    """Alvo novo, versão nova ou novo envio. O mesmo link em outra resposta não volta ao destaque, nem depois de tirado."""
    if not known or item.get("envio") and item["envio"] != known.get("envio"):
        return True
    return item["versao"] is not None and item["versao"] != known.get("versao")
