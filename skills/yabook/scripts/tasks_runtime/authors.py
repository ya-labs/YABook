"""Qual chat fez um trabalho: o que rodou o comando, pelo histórico do Claude nesta máquina.

Serve ao commit (o assunto dele aparece no comando que o gravou) e ao duelo (o nome aparece no comando que o começou). Só lê, em
segundo plano: a primeira busca pode passar por muitos arquivos, e a resposta de um trabalho pronto não muda.
"""
import json
import re
import threading
import time

from . import conversations, rounds

RETRY = 600
BLOCK = 1024 * 1024  # um histórico passa de cem megabytes: inteiro, ele ficaria todo na memória
BEFORE = 3600  # o comando que cria algo termina logo depois de começar
_known = {}  # {(palavras, até): (horário da busca, conversa ou None)}
_lock = threading.Lock()
_busy = False  # uma busca por vez: cada uma lê muitos arquivos


def _rows(path, needle):
    """As linhas do arquivo com `needle`, lendo um bloco de linhas completas por vez."""
    with open(path, "rb") as handle:
        while data := handle.read(BLOCK):
            data += handle.readline()  # completa a linha cortada no fim do bloco
            position = data.find(needle)
            while position >= 0:
                end = data.find(b"\n", position)
                end = len(data) if end < 0 else end
                yield data[data.rfind(b"\n", 0, position) + 1:end]
                position = data.find(needle, end)


def search(words, until, skip=(), since=0):
    """Conversa do último comando com todas as palavras, na hora que termina em `until`. `skip`: forks, que repetem o original."""
    needles, found = [json.dumps(word, ensure_ascii=False)[1:-1].encode() for word in words], []
    for conversation, path in conversations._files().items():
        try:
            if conversation in skip or path.stat().st_mtime < max(until - BEFORE, since):
                continue
            for row in _rows(path, needles[0]):
                if b'"tool_use"' in row and all(needle in row for needle in needles):
                    try:
                        moment = rounds._moment(json.loads(row)["timestamp"]).timestamp()
                        if until - BEFORE <= moment < until + 1:
                            found.append((moment, conversation))
                    except (ValueError, KeyError, TypeError, AttributeError):
                        pass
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
    """Frente do agente de um chat. O Orquestrador não tem frente nem cor: o chat dele leva a bússola no nome."""
    title = str((record or {}).get("titulo") or "")
    if title.startswith("\U0001F9ED"):
        number = re.search(r"[$%](\d+)", title)
        return dict(nome="Orquestrador", cor=None, numero=agent["numero"] if agent else int(number.group(1)) if number else None, papel="orquestrador")
    return people.get(conversations.agents.reference(agent)) if agent else None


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
