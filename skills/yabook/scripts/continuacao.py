"""Conversas do mesmo chat do aplicativo do Claude (#1304): o que o YABook prendeu a uma vale na que a continuou.

Limpar ou compactar troca o identificador da conversa; o endereço do chat, não. O aplicativo informa o endereço a cada
hook em `CLAUDE_CODE_HOST_SESSION_ID`. Cada chat tem um arquivo pequeno em `continuacao/`, ao lado do config, com as
conversas que já teve: por ele, cada uma acha as outras nos dois sentidos, inclusive com a limpeza desfeita.

A procura no registro do aplicativo é feita uma vez por conversa, quando ela entra no arquivo. Fora do aplicativo não há
endereço, e nada é lido. O registro é formato interno: ausente, ilegível ou de outra conversa, tudo fica como sem vínculo.
"""
import contextlib
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from memory_runtime.file_lock import file_lock  # noqa: E402

ENDERECO = re.compile(r"local_[\w-]{1,100}")
PRAZO = 30 * 86_400  # chat sem conversa nova há mais tempo sai; se voltar, é procurado de novo


def _pasta():
    config = os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))
    return Path(config).expanduser().parent / "continuacao"


def _arquivo():
    """O arquivo do chat deste processo; None fora do aplicativo."""
    chat = os.environ.get("CLAUDE_CODE_HOST_SESSION_ID") or ""
    return _pasta() / (chat + ".json") if ENDERECO.fullmatch(chat) else None


def _ids(value):
    return [item for item in value if isinstance(item, str) and item] if isinstance(value, list) else []


def _ler(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    data = data if isinstance(data, dict) else {}
    return dict(data, conversas=_ids(data.get("conversas")))


def _gravar(path, data):
    temp = path.with_name("%s.%d.tmp" % (path.name, os.getpid()))
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)


@contextlib.contextmanager
def _trava():
    _pasta().mkdir(parents=True, exist_ok=True)
    with (_pasta() / "trava").open("a+b") as stream, file_lock(stream, timeout=1):
        yield


def registro(chat):
    """O que o aplicativo guarda deste chat, ou None."""
    from tasks_runtime import agents
    for folder in agents.app_folders():
        for path in folder.glob("claude-code-sessions/*/*/%s.json" % chat):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                return data
    return None


def conversas(session):
    """As outras conversas do chat em que `session` está, da mais antiga à mais nova."""
    path = _arquivo()
    if not path or not session:
        return []
    known = _ler(path)["conversas"]
    if session not in known:
        known = _entrar(path, session)
    return [item for item in known if item != session]


def _entrar(path, session):
    data = registro(path.stem)
    # Com outra conversa no registro, ou ele ainda não foi atualizado, e a próxima mensagem confere de novo, ou esta é
    # um `claude -p` aberto de dentro do chat, que herda o endereço sem ser o chat.
    if data is None or data.get("cliSessionId") not in (None, "", session):
        return []
    with _trava():
        for other in _pasta().glob("local_*.json"):
            found = _ler(other)
            if other != path and session in found["conversas"]:  # a conversa mudou de chat
                _gravar(other, dict(found, conversas=[item for item in found["conversas"] if item != session]))
            elif other != path and time.time() - other.stat().st_mtime > PRAZO:
                other.unlink()
        found = _ler(path)
        found["conversas"] = [item for item in found["conversas"] if item != session] + [session]
        _gravar(path, found)  # antes da procura abaixo: interrompida, ela não recomeça a cada mensagem
    if not set(_ids(data.get("priorCliSessionIds"))) - set(found["conversas"]):
        return found["conversas"]
    # Conversas de antes deste arquivo: só a leitura de todos os registros diz se alguma hoje é de outro chat.
    from tasks_runtime import agents
    own = {key: data[key] for key in agents.APP_FIELDS if key in data}
    texts = [*agents._app_texts(), json.dumps(dict(own, cliSessionId=session))]
    earlier = agents._earlier_conversations(session, texts)[::-1]
    with _trava():
        found = _ler(path)
        found["conversas"] = [item for item in earlier if item not in found["conversas"]] + found["conversas"]
        _gravar(path, found)
    return found["conversas"]


def deixada(session):
    """O chat já saiu desta conversa, mesmo que a nova ainda não tenha nascido: o que ela receber se perde."""
    path = _arquivo()
    data = registro(path.stem) if path else None
    return bool(data and data.get("cliSessionId") != session and session in _ids(data.get("priorCliSessionIds")))
