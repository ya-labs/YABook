"""Qual chat fez um trabalho: o que rodou o comando, pelo histórico do Claude nesta máquina.

Serve ao commit (o assunto dele aparece no comando que o gravou) e ao duelo (o nome aparece no comando que o começou). Só lê, em
segundo plano: a primeira busca pode passar por muitos arquivos, e a resposta de um trabalho pronto não muda.
"""
import json
import threading
import time

from . import conversations, rounds

RETRY = 600
BLOCK = 1024 * 1024  # um histórico passa de cem megabytes: inteiro, ele ficaria todo na memória
BEFORE = 3600  # o comando que cria algo termina logo depois de começar
_known = {}  # {(palavras, até): (horário da busca, conversa ou None)}
_commands = {}  # {(palavra, arquivo): (marca, até onde leu, [(hora, começo, tamanho)])}: os comandos em que a palavra aparece
_lock = threading.Lock()
_busy = False  # uma busca por vez: cada uma lê muitos arquivos


def _rows(handle, needle, start=0):
    """(começo, linha) das linhas com `needle` a partir de `start`, lendo um bloco de linhas completas por vez.

    No fim vem (onde a próxima leitura começa, None): a linha que ainda está sendo escrita fica para ela."""
    handle.seek(start)
    rest = b""  # a linha cortada no fim do bloco
    while chunk := handle.read(BLOCK):
        data = rest + chunk
        whole = data.rfind(b"\n") + 1
        position = data.find(needle, 0, whole)
        while position >= 0:
            first, end = data.rfind(b"\n", 0, position) + 1, data.find(b"\n", position)
            yield start + first, data[first:end]
            position = data.find(needle, end, whole)
        start, rest = start + whole, data[whole:]
    yield start, None


def _index(path, needle):
    """[(hora, começo, tamanho)] dos comandos do histórico com `needle`. O arquivo é lido uma vez, seja qual for o número de
    buscas; depois, só o que ele ganhou."""
    stat, key = path.stat(), (needle, str(path))
    mark = stat.st_mtime_ns, stat.st_size, stat.st_ino
    known = _commands.get(key)
    if known and known[0] == mark:
        return known[2]
    with open(path, "rb", buffering=0) as handle:
        found, start = (list(known[2]), known[1][1]) if known and rounds._continues(handle, known[1]) else ([], 0)
        for start, row in _rows(handle, needle, start):
            if row and b'"tool_use"' in row:
                try:
                    found.append((rounds._moment(json.loads(row)["timestamp"]).timestamp(), start, len(row)))
                except (ValueError, KeyError, TypeError, AttributeError):
                    pass
        _commands[key] = mark, rounds._place(handle, start), found
    return found


def search(words, until, skip=(), since=0):
    """Conversa do último comando com todas as palavras, na hora que termina em `until`. `skip`: forks, que repetem o original.

    A última palavra é a que se repete entre as buscas (" commit"): é por ela que os comandos ficam guardados."""
    needles, found = [json.dumps(word, ensure_ascii=False)[1:-1].encode() for word in words], []
    for conversation, path in conversations._files().items():
        try:
            if conversation in skip or path.stat().st_mtime < max(until - BEFORE, since):
                continue
            near = [entry for entry in _index(path, needles[-1]) if until - BEFORE <= entry[0] < until + 1]
            if near:
                with open(path, "rb", buffering=0) as handle:
                    for moment, start, size in near:
                        handle.seek(start)
                        row = handle.read(size)
                        if all(needle in row for needle in needles):
                            found.append((moment, conversation))
        except OSError:
            continue
    return max(found)[1] if found else None


def find(words, until, skip=()):
    """Como `search`, sem esperar: None até a busca terminar.

    A que não achou é repetida depois de `RETRY`, só nos históricos que mudaram desde a anterior."""
    global _busy
    key = tuple(words), int(until)
    with _lock:
        known = _known.get(key)
        if known and (known[1] or time.monotonic() - known[0] < RETRY):
            return known[1]
        if _busy:
            return None
        _busy, started = True, time.time()

    def run():
        global _busy
        try:
            found = search(words, until, skip, known[2] if known else 0)
            with _lock:
                _known[key] = time.monotonic(), found, started
        finally:
            with _lock:
                _busy = False
    threading.Thread(target=run, daemon=True).start()
    return None


def chat(app, words, until):
    """O chat de hoje que rodou o comando: um histórico que ele já deixou para trás aponta para o atual."""
    found = find(words, until, [key for key, record in app.items() if record.get("fork")])
    return (app.get(found) or {}).get("atual") or found


def answered():
    """Quantas buscas acharam o chat: a tela se atualiza quando muda."""
    with _lock:
        return sum(1 for _, found, _ in _known.values() if found)


def identity(people, agent, record):
    """Frente do agente de um chat, pela regra de `agents.chat_identity`."""
    return conversations.agents.chat_identity(people, agent, str((record or {}).get("titulo") or ""))


def sign(store, duels):
    """Põe em cada duelo a frente do chat que o começou; sem achar o chat, fica sem frente."""
    from . import decisions
    if not duels or not decisions.fronts:
        return duels
    app, people, owners = decisions.app_chats(), decisions.fronts.identities(store)[0], decisions._owners(store)
    for duel in duels:
        moment = rounds._moment(duel.get("criado"))
        found = chat(app, (duel["id"], "duelo.py"), moment.timestamp()) if moment else None
        duel["frente"] = identity(people, owners.get(("claude", found)), app.get(found))
    return duels
