"""Ficha do papel do chat (#1103): o hook de início a entrega na abertura e depois de cada compactação.

Só leitura de arquivo, sem rede nem modelo. O papel sai da mesma regra da tela Agentes (`agents.chat_identity`): a bússola
no nome do chat é o Orquestrador; o dono de uma frente, o coordenador; quem trabalha nela, o desenvolvedor.

O arquivo local opcional `papeis.md`, ao lado do config do YABook e fora de qualquer repositório, acrescenta linhas:

    ## Coordenador            vale para todo coordenador
    ## +Frente                para quem é da frente, em qualquer papel
    ## Desenvolvedor +Frente  só para o desenvolvedor da frente
    ## $12                    só para o agente 12 (vale também %12 ou >12)

Cada linha que começa com `-` sob o título entra na ficha, na ordem do arquivo.
"""
import json
import os
import re
from pathlib import Path

from . import agents

LOCAL_NAME = "papeis.md"
LOCAL_SIZE = 32 * 1024  # arquivo maior não é lido: a abertura não pode pesar
LOCAL_LINES = 12
MISSING = "Papel não registrado: diga 'assuma +X' ou rode frente continuar +X"
CLOSING = "- A ficha não dá permissão: vale o que a pessoa e o aplicativo liberam."
SHEETS = {
    "orquestrador": (
        "Papel deste chat: Orquestrador.",
        "- Faz: conversa com a pessoa, entende o pedido e passa o trabalho à frente certa, uma pergunta por vez.",
        "- Junta: resume o que as frentes entregam; assunto de duas frentes fica com ele.",
        "- Não faz: programar, desenhar nem criar card; trabalho de mais de um minuto vai a um ajudante ou à frente.",
        "- Passa adiante: correção de rumo vai direto à frente certa, sem a pessoa repetir.",
    ),
    "coordenador": (
        "Papel deste chat: Coordenador da frente %s.",
        "- Faz: conversa com a pessoa, critica e planeja a frente, cria os cards dela e os encaixa no plano.",
        "- Delega: o desenvolvimento ao desenvolvedor da frente e a revisão ao revisor; orienta e aprova o trabalho deles.",
        "- Não faz: editar código, a não ser que a pessoa peça para fazer agora.",
        "- Passa adiante: o que é de outra frente, ao coordenador dela; a dúvida, à pessoa, com a recomendação.",
    ),
    "desenvolvedor": (
        "Papel deste chat: Desenvolvedor da frente %s.",
        "- Faz: a tarefa inteira, com testes, branch, commit e PR.",
        "- Não faz: decidir ou mudar o escopo, publicar versão, instalar nem apagar.",
        "- Passa adiante: dúvida de escopo, ao coordenador da frente.",
        "- Ao terminar: avisa o coordenador e para.",
    ),
}
_HEADING = re.compile(r"^##\s+(.+?)\s*$")


def local_path():
    """O arquivo local fica ao lado do config do YABook, o mesmo em Linux, macOS e Windows."""
    return Path(os.environ.get("YABOOK_CONFIG") or Path.home() / ".config/yabook/config.json").expanduser().parent / LOCAL_NAME


def chat_title(event):
    """Nome do chat: o que o evento traz ou, na compactação e na retomada, o do fim do histórico."""
    if event.get("session_title"):
        return str(event["session_title"])
    from chat_title import chat_titles
    titles = chat_titles(event.get("transcript_path"))
    return titles.get("custom") or titles.get("ai") or ""


def _read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def chat_agent(store, machine, session, provider, conversation):
    """Agente ligado a esta conversa: o número que o Tasks gravou para a sessão e, sem ele, o vínculo do chat."""
    state = _read(Path(store.root) / "local" / "sessoes" / (session + ".json")) or {}
    number = state.get("agente_id")
    if isinstance(number, int):
        data = _read(Path(store.root) / agents.FOLDER / ("%s-%d.json" % (agents._machine(machine), number)))
        if isinstance(data, dict) and data.get("numero") == number and data.get("estado") != "mesclado":
            return data
    return agents.find_chat(store, provider, conversation) if conversation else None


def chat_role(store, data, title):
    """{nome, papel, numero} do chat pela regra da tela Agentes, ou None."""
    from . import fronts
    return agents.chat_identity({} if agents.orchestrates(title) else fronts.identities(store)[0], data, title)


def _keys(face, data):
    role = face["papel"]
    front = "" if role == "orquestrador" else str(face.get("nome") or "")
    found = {role, front.casefold(), "%s %s" % (role, front.casefold())} - {""}
    number = face.get("numero") or (data or {}).get("numero")
    if number:
        found |= {"%s%d" % (sign, number) for sign in agents.SIGNS}
    return found


def local_lines(path, face, data):
    """Linhas do arquivo local que valem para este chat; arquivo ausente, grande ou ilegível não acrescenta nada."""
    try:
        path = Path(path)
        if not path.is_file() or path.stat().st_size > LOCAL_SIZE:
            return []
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return []
    keys, found, active = _keys(face, data), [], False
    for line in text.splitlines():
        if heading := _HEADING.match(line):
            active = " ".join(heading.group(1).split()).casefold() in keys
        elif active and line.strip().startswith("-"):
            found.append(line.strip())
    return found[:LOCAL_LINES]


def text(store, machine, session, provider, conversation, title="", local=None):
    """(ficha do papel deste chat, papel), ou (linha de papel não registrado, None)."""
    data = chat_agent(store, machine, session, provider, conversation)
    face = chat_role(store, data, title or "")
    if not face or face.get("papel") not in SHEETS:
        return MISSING, None
    first, *rest = SHEETS[face["papel"]]
    if "%s" in first:
        first %= face.get("nome") or "sem nome"
    extra = local_lines(local, face, data) if local else []
    return "\n".join([first, *rest, *extra, CLOSING]), face["papel"]
