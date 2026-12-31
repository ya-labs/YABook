"""O que um agente mostrou à pessoa: página deste PC, imagem, desenho, texto, artefato ou arquivo enviado.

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
import subprocess
import time
import unicodedata
from pathlib import Path
from urllib.parse import parse_qsl, unquote, unquote_plus, urlencode, urlsplit

from memory_runtime.file_lock import file_lock

from . import agents
from .store import _patient, atomic_write

NAME = "mostras.jsonl"
BOARD_PORT = 8765
TYPES = {".svg": "desenho", ".html": "tela", ".htm": "tela", ".md": "texto", ".txt": "texto",
         **dict.fromkeys((".png", ".jpg", ".jpeg", ".gif", ".webp"), "imagem")}
ROLES = ("coordenador", "orquestrador")  # estes valem em qualquer turno
LOOPBACK = ("localhost", "127.0.0.1")  # os que a tela embute; `[::1]` pode ser outro serviço na mesma porta
TAILS = (256 * 1024, 2 * 1024 * 1024, 16 * 1024 * 1024)  # quanto se lê do fim da conversa até achar o começo do turno
MAX_BYTES, KEPT, DAYS = 512 * 1024, 500, 90  # passou do tamanho: ficam os itens mais novos
TITLE = 200
GIT_TIME = 3  # segundos, em todas as pastas, somadas
ADDRESS = 4096  # endereço maior que isto não é gravado
CODE = re.compile(r"^(```|~~~).*?(?:^\1|\Z)", re.M | re.S)
# Nenhuma parte atravessa o começo de outro link: numa resposta com milhares de "[" sem par, o custo segue o tamanho dela.
LINK = re.compile(r"\[([^\[\]\n]*)\]\(\s*(<[^<>\n]+>|(?:[^\s()]|\([^\s()]*\))+)(?:\s+[\"'][^\"'\n]*[\"'])?\s*\)")
# Imagem com o caminho só escrito: entre crases ou aspas; a partir da raiz, com ou sem espaço no nome; ou uma palavra só.
PICTURE = r"\.(?:%s)(?![\w-]|\.\w)" % "|".join(kind[1:] for kind, name in TYPES.items() if name in ("imagem", "desenho"))
WRITTEN = [re.compile(text % PICTURE, re.I) for text in (
    r"([`\"'])(?P<path>[^`\"'\n]{1,400}?%s)\1", r"(?<![\w/\\.~:-])(?P<path>(?:file:///|[a-z]:[\\/]|~?/)[^`\"<>|*?\n]{0,400}?%s)",
    r"(?<![^\s`\"'(\[*])(?P<path>[^\s`\"'<>|*?()\[\]]{1,400}%s)")]
WRITTEN_MAX, WRITTEN_TEXT = 100, 100 * 1024  # caminhos que uma resposta confere no disco, e até onde se procura nela
BARE = re.compile(r"https?://[^\s<>()\[\]\"'`*]+", re.I)
# Nomes que costumam levar segredo, sem acento e em minúsculas. SECRET vale em qualquer parte do nome já sem separador.
SECRET = re.compile(r"token|secret(?!ari)|segredo|passw|passphrase|senha|credential|credencia|signature|assinatura|session|sessao|bearer|jwt|cookie|saml"
                    r"|auth(?!or)|authori[sz]")
# Estes só como palavra inteira ("monkey" e "zipcode" não são segredo) ou nos compostos usuais, como `apikey`; número no fim não muda (`key1`).
WORD = re.compile(r"(?:(?:api|app|access|private|public|client|user|master|encryption|signing|ssh|sas)?keys?|(?:access|login|otp|mfa|sms|pin|invite|verification)?codes?"
                  r"|(?:magic|invite|convite)(?:s|link|id)?|pw|psw|pwd|pass|passcode|pat|creds?|sig|sid|otp|pin|sas|mfa|nonce|ticket|chaves?|claves?|codigo)\d*")
# Pastas de documentação, só quando todo o resto do caminho são palavras comuns: `design-tokens/cores.html`.
FOLDER = re.compile(r"(?:design-)?tokens", re.I)
# Nome de arquivo que costuma guardar acesso e não vale para endereço: `/login` é uma página comum. "login" e "acesso", só como nome inteiro.
ACCESS = re.compile(r"\W*(?:login|acesso|env)\W*\Z|.*(?:(?<![^\W_])(?:logins|acessos)(?![^\W_])|palavras?[\W_]?passe|id[_-]?(?:rsa|dsa|ecdsa|ed25519)"
                    r"|\.env(?![^\W_]))", re.I | re.S)
# Expressões comuns com palavra da lista: saem do nome do arquivo, e o resto é julgado como sempre.
USUAL = re.compile(r"(?<![^\W_])(?:code[\W_]review|(?:notas|resumo|ata)[\W_]d[ae][\W_]sessao|session[\W_](?:notes|summary))(?![^\W_])", re.I)
# Pasta que guarda segredo. Menos nomes que os de arquivo: `auth`, `code` e `sessions` são pastas comuns de projeto.
VAULT = re.compile(r".*(?:senha|segredo|secret(?!ari)|passw|credenc|credential)|\W*(?:ssh|gnupg|aws|env|tokens?|keys?|chaves?|acessos|logins)\W*\Z", re.I | re.S)
COMMON = re.compile(r"(?!.*[b-df-hj-np-tv-xz]{5})(?:(?=[a-zà-ü]*[aeiouyà-ü])[a-zà-ü]{1,16}(?:-(?=[a-z])|(?=\.|$)))+(?:\.html?)?")
HIDDEN = re.compile(r"[\x00-\x1f\x7f-\x9f\xad\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]")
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
    """{alvo: item}, na ordem em que foram mostrados, com `visto`, `tirado` e `barrado` (o conteúdo não pode aparecer). Linha estragada não derruba as outras."""
    try:
        lines = _patient(lambda: path().read_text(encoding="utf-8", errors="replace")).split("\n")
    except FileNotFoundError:
        return {}
    items, targets = {}, {}
    for line in lines:
        try:
            entry = json.loads(line)
            if entry.get("acao"):  # a marca é da vez em que foi mostrado: a versão nova tem outro id e não a herda
                item = items[targets[entry["id"]]]
                if item["id"] == entry["id"]:
                    item[{"visto": "visto", "tirar": "tirado", "barrar": "barrado"}[entry["acao"]]] = True
            elif _whole(entry):
                items.pop(entry["alvo"], None)
                items[entry["alvo"]], targets[entry["id"]] = entry, entry["alvo"]
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            continue
    return items


def _whole(entry):
    """Todos os campos que a tela lê têm o tipo certo."""
    text = lambda data, *keys: all(isinstance(data.get(key), (str, type(None))) for key in keys)
    face = entry.get("agente")
    json.dumps(entry, ensure_ascii=False).encode("utf-8")  # metade de um caractere passa na leitura e quebraria a resposta
    return (all(isinstance(entry[key], str) for key in ("id", "alvo", "tipo", "fonte"))
            and text(entry, "versao", "titulo", "envio", "referencia", "chat", "conversa", "card", "pasta")
            and isinstance(entry.get("porta"), (int, type(None))) and all(isinstance(entry.get(key), (bool, type(None))) for key in ("semNome", "quieto"))
            and (face is None or isinstance(face, dict) and text(face, "nome", "cor", "papel"))
            and datetime.datetime.fromisoformat(entry["hora"]).tzinfo is not None)


def append(target, entries):
    """Chamado com a trava. Começa em linha nova: a cortada por uma queda não leva a seguinte."""
    if target.exists() and target.stat().st_size > MAX_BYTES:
        since = (datetime.datetime.now().astimezone() - datetime.timedelta(days=DAYS)).isoformat()
        kept = [item for item in load().values() if item["hora"] >= since]
        left = sorted(kept, key=lambda item: not item.get("quieto"))[:max(0, len(kept) - KEPT)]  # saem primeiro os quietos, do mais antigo
        kept = [item for item in kept if item not in left]
        atomic_write(target, "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in kept))
    with _patient(lambda: target.open("a", encoding="utf-8", newline="\n")) as stream:
        stream.write("\n" + "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries))


# O que foi mostrado -------------------------------------------------------------------------------------------------
def _plain(text):
    """Texto decodificado até parar de mudar, com letra de largura cheia igual à comum; None quando não para."""
    for _ in range(6):
        decoded = unquote_plus(text)
        if decoded == text:
            return HIDDEN.sub("", unicodedata.normalize("NFKC", text))
        text = decoded
    return None


def _unaccented(text):
    return "".join(char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char))


def _secret(name):
    """O nome em palavras, com e sem separar pelas maiúsculas (`accessToken`, `ToKeN`), e também inteiro, sem separador."""
    name = _plain(name)
    if name is None:
        return True
    name = _unaccented(name)
    words = [re.sub(r"[\W_]+", " ", text).lower().split() for text in (re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name), name)]
    whole = "".join(words[1])
    return bool(SECRET.search(whole)) or any(map(WORD.fullmatch, (*words[0], *words[1], whole)))


def _doubtful(text, free=False):
    """Ainda pode haver segredo: um nome desses antes de "=", ":" ou, no endereço, de "/"; ou um código comprido de letras e
    números misturados. `free`: título ou nome de chat, em que a barra não separa nada."""
    text = _plain(text[:ADDRESS + 1])
    if text is None or not free and len(text) > ADDRESS:
        return True
    for version in {text} if free else {text, re.sub(r"\s", "", text)}:
        for part in re.split(r"[=:]", version)[:-1]:
            if any(map(_secret, re.findall(r"\w[\w-]*", part.rstrip()[-80:])[-1:])):
                return True
    parts = [] if free else re.split(r"[\\/]+", text)
    for index, part in enumerate(parts[:-1]):
        rest = [after for after in parts[index + 1:] if after.strip()]
        if rest and _secret(part[-80:]) and not (FOLDER.fullmatch(part) and all(map(COMMON.fullmatch, rest))):
            return True
    for word in re.findall(r"[\w+~-]{16,}", re.sub(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", " ", text, flags=re.I)):
        pieces = [word] if re.search(r"[a-z]", word) and re.search(r"[A-Z]", word) else re.split(r"[-_+~]", word)
        if any(len(piece) >= 16 and re.search(r"\d", piece) and re.search(r"[^\W\d_]", piece) for piece in pieces):
            return True
    return False


def _clean(text):
    """Consulta ou fragmento sem os parâmetros com nome de segredo; o resto fica como veio. `#/rota?x=1` guarda a rota."""
    head, mark, query = text.rpartition("?")
    keep = lambda pairs: "&".join(pair for pair in pairs.split("&") if not _secret(pair.partition("=")[0]))
    query = keep(query) if mark or "=" in query else query
    head = keep(head) if "=" in head else head
    return head + (mark if query else "") + query


def _title(text, source):
    """O texto inteiro do link ou da legenda; None quando falta ou só repete o endereço ou o nome do arquivo."""
    text = " ".join(re.sub(r"[*`]", "", text or "").split())
    names = {source, unquote(source), re.split(r"[\\/]", source.rstrip("\\/"))[-1]}
    return None if not text or text in names or re.match(r"https?://|file:|[A-Za-z]:[\\/]", text) else text


def _page(raw, ports):
    """Página deste PC ou artefato publicado; o resto da internet não é item. `?v=` é a versão, não o alvo."""
    url = urlsplit(raw)
    host = (url.hostname or "").lower()
    if url.username is not None or len(raw) > ADDRESS:
        return None
    query, fragment = (_clean("?" + url.query)[1:] if url.query else ""), _clean(url.fragment)
    art = host in ("claude.ai", "www.claude.ai")
    if _doubtful(query) or _doubtful(fragment) or not art and _doubtful(url.path):  # o fim do artefato é o código público dele
        return None
    if (query, fragment) != (url.query, url.fragment):
        raw = url._replace(query=query, fragment=fragment).geturl()
    if host in ("claude.ai", "www.claude.ai") and ARTIFACT.match(url.path):
        return dict(alvo="artefato|" + url.path.rstrip("/"), tipo="link", fonte=raw, versao=None)
    port = url.port or (443 if url.scheme.lower() == "https" else 80)
    if host not in LOOPBACK or port in ports or url.path.lower().endswith(".md"):
        return None
    query = parse_qsl(query, keep_blank_values=True)
    rest = urlencode([pair for pair in query if pair[0] != "v"])
    return dict(alvo="pagina|%d|%s|%s|%s" % (port, url.path or "/", rest, fragment), tipo="tela", fonte=raw,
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
        fragment = _clean(fragment) if kind == "tela" else ""
        if _doubtful(fragment):
            return None
        return dict(alvo="arquivo|%s|%s" % (os.path.normcase(found), fragment), tipo=kind or "link", fonte=str(found),
                    versao=str(changed))
    return None


def _voided(text):
    """Título ou nome de chat que não se grava: pode ter segredo, pelo nome ou pela conferência do conteúdo."""
    if not text or _doubtful(text, free=True):
        return bool(text)
    try:
        from .shown_screen import secret
    except ImportError:  # plugins separados: fica só a conta de cima
        return False
    return secret(text)


def _named(item, text, known):
    """O item com o título, ou o que o alvo já tinha. O texto que o filtro anula, ou que passa do tamanho, vai inteiro em
    `perdidos` até `record` conferir os termos."""
    title = _title(text, item["fonte"]) or ""
    void = _voided(title)
    lost = [title] if void or len(title) > TITLE else []
    return dict(item, titulo=(not void and title[:TITLE]) or known.get("titulo"), perdidos=known.get("perdidos", []) + lost)


def links(message, cwd, ports=(BOARD_PORT,)):
    """Itens da última resposta: link de Markdown, endereço solto e imagem com o caminho só escrito. Bloco de código não mostra nada."""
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
            found[item["alvo"]] = _named(item, title, found.get(item["alvo"], {}))
    rest = BARE.sub(" ", LINK.sub(" ", text))[:WRITTEN_TEXT]
    paths = dict.fromkeys(match.group("path") for form in WRITTEN for match in form.finditer(rest))
    for raw in list(paths)[:WRITTEN_MAX]:
        if (item := _file(raw, cwd)) and item["alvo"] not in found:
            found[item["alvo"]] = dict(_named(item, "", {}), escrito=True)  # só o caminho, sem link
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
    except (ValueError, RecursionError):
        return {}
    return entry if isinstance(entry, dict) else {}


def _docs(cfg):
    """Pasta do Docs da pessoa, a mesma da tela Documentos, ou None. Sem `plano` na configuração recebida, nem procura."""
    if "plano" not in cfg:
        return None
    from .general_docs import docs_root
    try:
        return docs_root(cfg["plano"] or {}).resolve()
    except (OSError, ValueError):
        return None


def _quiet(items, cfg):
    """Marca o texto, a página e o desenho do Docs que vieram por link: entram na lista mesmo estando no Git, sem aviso nem ponto de novo."""
    linked = [item for item in items.values() if item["alvo"].startswith("arquivo|") and item["tipo"] in ("texto", "tela", "desenho")
              and not (item.get("envio") or item.get("escrito"))]
    root = _docs(cfg) if linked else None
    for item in linked:
        path = Path(item["fonte"])
        if root and path.is_relative_to(root) and not any(part.startswith(".") for part in path.relative_to(root).parts):
            item["quieto"] = True


def _repository(folder):
    """A raiz do repositório em que a pasta está, ou None. Sem chamar o Git, que pode recusar a pasta."""
    return next((place for place in (folder, *folder.parents) if (place / ".git").exists()), None)


def private(item, cwd=None):
    """Texto que veio por link, ou página e desenho do Docs, com nome de segredo, como `credenciais.txt`, ou numa pasta dessas:
    costuma estar fora do Git de propósito. As pastas valem só da raiz do repositório ou da pasta de trabalho para dentro: antes vem o nome da pessoa."""
    source = Path(item["fonte"])
    linked = TYPES.get(source.suffix.lower()) == "texto" or item.get("quieto") is not None  # só o que é do Docs tem `quieto`
    if not item["alvo"].startswith("arquivo|") or not linked or item.get("envio"):
        return False
    name = _unaccented(_plain(source.stem) or "senha")
    if _secret(USUAL.sub(" ", name)) or ACCESS.match(name):
        return True
    vaults = [folder for folder in source.parents if VAULT.match(_unaccented(folder.name))]
    if not vaults:
        return False
    try:
        roots = [_repository(source.parent), Path(cwd or item.get("pasta") or source.parent).resolve()]
        return any(root and root in folder.parents for folder in vaults for root in roots)
    except (OSError, RuntimeError, ValueError):
        return True


def _versioned(items):
    """Alvos que o Git acompanha: citar o arquivo do projeto não é mostrar. O prazo é um só: o que não coube nele entra, menos
    o texto, que quase sempre é citação; o mesmo vale quando o Git não abre ou recusa um repositório. O texto enviado como arquivo e o que `_quiet` marcou entram mesmo estando no Git."""
    from .capture import _git
    found, folders = set(), {}
    for key, item in items.items():
        if key.startswith("arquivo|") and not (item.get("quieto") or item["tipo"] == "texto" and item.get("envio")):
            folder, name = os.path.split(item["fonte"])
            folders.setdefault(folder, {}).setdefault(os.path.normcase(name), []).append((key, name))
    until = time.monotonic() + GIT_TIME
    for folder, names in folders.items():
        left, texts = until - time.monotonic(), {key for same in names.values() for key, _ in same if items[key]["tipo"] == "texto"}
        if left <= 0:
            found |= texts
            continue
        try:
            done = _git(folder, "--literal-pathspecs", "-c", "core.fsmonitor=false", "ls-files", "-z", "--",
                        *(same[0][1] for same in names.values()), timeout=left)
        except (subprocess.TimeoutExpired, OSError):
            found |= texts
            continue
        if done.returncode:  # fora de um repositório, o Git recusa, e o item entra; dentro, está estragado, e não se sabe
            found |= texts if texts and _repository(Path(folder)) else set()
        else:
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
            found[item["alvo"]] = dict(_named(item, caption, found.get(item["alvo"], {})), envio=ident)
    known = load()  # antes da trava: o papel e o Git são a parte lenta, e só conferem o que pode entrar
    fresh = {key: item for key, item in found.items() if _news(known.get(key), item)}
    _quiet(fresh, tasks_cfg)  # antes de `private`, que confere também a página e o desenho do Docs
    fresh = {key: item for key, item in fresh.items() if not private(item, cwd)}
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
    void = [title] if _voided(title) else []
    for key, item in list(fresh.items()):
        item.pop("escrito", None)
        if texts := item.pop("perdidos") + void:  # o termo que só estava ali não chega ao arquivo: confere agora e deixa a marca
            if _cites(store, tasks_cfg, texts):
                del fresh[key]
            item["semNome"] = True
    if not fresh:
        return 0
    when = datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")
    about = dict(hora=when, agente=face, referencia=agents.reference(agent) if agent else None, chat=None if void else title,
                 conversa=conversation, card=card, pasta=str(cwd or ""))
    with lock(wait) as target:
        known = load()
        entries = [dict(id=secrets.token_hex(16), **item, **about) for key, item in fresh.items() if _news(known.get(key), item)]
        for entry in entries:  # o que foi enviado e ainda não foi visto continua chamando atenção na versão nova
            before = known.get(entry["alvo"])
            if entry.get("quieto") and before and not (before.get("quieto") or before.get("visto") or before.get("tirado")):
                entry["quieto"] = False
        if entries:
            append(target, entries)
    return len(entries)


def _cites(store, tasks_cfg, texts):
    try:
        from .shown_screen import cites
    except ImportError:  # plugins separados: sem a parte que compara, na dúvida o item não é gravado
        return True
    return cites(store, tasks_cfg, texts)


def _news(known, item):
    """Alvo novo, versão nova ou novo envio. O mesmo link em outra resposta não volta ao destaque, nem depois de tirado."""
    if not known or item.get("envio") and item["envio"] != known.get("envio"):
        return True
    return item["versao"] is not None and item["versao"] != known.get("versao")
