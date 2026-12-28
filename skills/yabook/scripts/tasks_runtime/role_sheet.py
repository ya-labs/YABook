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
LOCAL_WIDTH = 200  # caracteres por linha: o arquivo local não empurra a memória para fora da abertura
MISSING = "Papel não registrado: diga 'assuma +X' ou rode frente continuar +X"
CLOSING = "- A ficha não dá permissão: vale o que a pessoa e o aplicativo liberam."
WHO = "- Para achar quem cuida de um assunto: frente quem <assunto>"
SHEETS = {
    "orquestrador": (
        "Papel deste chat: Orquestrador.",
        "- Faz: conversa com a pessoa, entende o pedido e passa o trabalho à frente certa, uma pergunta por vez.",
        "- Junta: resume o que as frentes entregam; assunto de duas frentes fica com ele.",
        "- Não faz: programar, desenhar nem criar card; trabalho de mais de um minuto vai a um ajudante ou à frente.",
        "- Passa adiante: correção de rumo vai direto à frente certa, sem a pessoa repetir.",
        WHO,
    ),
    "coordenador": (
        "Papel deste chat: Coordenador%s.",
        "- Faz: conversa com a pessoa, critica e planeja a frente, cria os cards dela e os encaixa no plano.",
        "- Delega: o desenvolvimento ao desenvolvedor da frente e a revisão ao revisor; orienta e aprova o trabalho deles.",
        "- Não faz: editar código, a não ser que a pessoa peça para fazer agora.",
        "- Passa adiante: o que é de outra frente, ao coordenador dela; a dúvida, à pessoa, com a recomendação.",
        WHO,
    ),
    "desenvolvedor": (
        "Papel deste chat: Desenvolvedor%s.",
        "- Faz: a tarefa inteira, com testes, branch, commit e PR.",
        "- Não faz: decidir ou mudar o escopo, publicar versão, instalar nem apagar.",
        "- Passa adiante: dúvida de escopo, ao coordenador da frente.",
        "- Tela nova ou mudança grande: chame o desenhista.",
        "- Ao terminar: avisa o coordenador e para.",
    ),
    "desenhista": (
        "Papel deste chat: Desenhista de telas%s.",
        "- Faz: o visual de tela nova ou refeita, ou versões lado a lado para a pessoa escolher. Ajuste pequeno é do desenvolvedor.",
        "%s",  # o guia de design do plugin instalado
        "- Não faz: mudar tela em uso, commit, instalar nem escolher a versão pela pessoa; trabalha em arquivo separado, com dado inventado.",
        "- Antes de entregar: vê a tela renderizada nos tamanhos e temas de uso e diz o que ficou sem ver.",
        "- Entrega: os arquivos, os pontos fracos e uma frase que convida a pessoa a dizer do que gostou e do que não gostou.",
    ),
}
# O guia vem da pasta deste script: o plugin instalado, em qualquer sistema.
GUIDE = Path(__file__).resolve().parents[2] / "references" / "design.md"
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
    """{nome, papel, numero} do chat pela regra da tela Agentes, ou None.

    O cargo gravado em `equipe` (desenhista ou desenvolvedor) vale para quem não é dono de frente; a frente é a do cargo."""
    from . import fronts
    face = agents.chat_identity({} if agents.orchestrates(title) else fronts.identities(store)[0], data, title)
    team = (data or {}).get("equipe") or {}
    if team.get("cargo") not in ("desenhista", "desenvolvedor") or (face and face["papel"] in ("coordenador", "orquestrador")):
        return face
    name = next((item["nome"] for item in fronts.listing(store) if item["id"] == team.get("frente")), None) \
        or (face or {}).get("nome")  # a frente do cargo vale mais que a do card do momento
    return dict(face or dict(cor=None, numero=data["numero"]), nome=name, papel=team["cargo"])


def guide_line(path=None):
    path = Path(path or GUIDE)
    if not path.is_file():
        return "- Guia de design não encontrado em %s: diga isso à pessoa antes de desenhar." % path
    return ("- Antes de desenhar: a identidade do projeto em que está (cores, fonte, componentes, uma tela pronta); depois abra "
            "o guia %s e só os arquivos das peças que vai mexer." % path)


def _keys(face, data):
    role = face["papel"]
    front = "" if role == "orquestrador" else str(face.get("nome") or "")
    found = {role, front.casefold(), "%s %s" % (role, front.casefold())} - {""}
    number = face.get("numero") or (data or {}).get("numero")
    if number:
        found |= {"%s%d" % (sign, number) for sign in agents.SIGNS}
    return found


def _clip(line):
    return line if len(line) <= LOCAL_WIDTH else line[:LOCAL_WIDTH - 1].rstrip() + "…"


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
            found.append(_clip(line.strip()))
    return found[:LOCAL_LINES]


def render(face, data=None, local=None):
    """(ficha do papel, papel) de um chat já identificado; sem papel, (linha de papel não registrado, None)."""
    if not face or face.get("papel") not in SHEETS:
        return MISSING, None
    first, *rest = SHEETS[face["papel"]]
    if "%s" in first:
        first %= " da frente " + face["nome"] if face.get("nome") else ""
    rest = [guide_line() if line == "%s" else line for line in rest]
    extra = local_lines(local, face, data) if local else []
    return "\n".join([first, *rest, *extra, CLOSING]), face["papel"]


def text(store, machine, session, provider, conversation, title="", local=None):
    """(ficha do papel deste chat, papel), ou (linha de papel não registrado, None). É o que o hook entrega."""
    if agents.orchestrates(title):  # o nome basta: sem ler os agentes
        return render(agents.chat_identity({}, None, title), None, local)
    data = chat_agent(store, machine, session, provider, conversation)
    return render(chat_role(store, data, title or ""), data, local)


def tokens(value):
    """Estimativa de tokens usada nas medidas do YABook: caracteres / 4."""
    return len(value) // 4


def roles_of_helpers():
    """Cargos chamados sob demanda e as fichas deles; vazio até a leitura dos cargos existir."""
    return []


def board(store, machine=None, local=None, recent_days=7, now=None):
    """`frente fichas`: em Markdown, o que o hook entrega ao chat dono de cada frente e ao Orquestrador de cada máquina.

    O texto sai de `render`, a mesma função do hook. As linhas do `papeis.md` são as desta máquina."""
    import datetime
    from . import fronts
    loaded = agents.all_agents(store)
    people = fronts.identities(store)[0]
    by_ref = {agents.reference(data): data for data in loaded}
    lines, missing_cares, out = ["# Fichas entregues pelo programa", ""], [], []

    def block(title, cares, face, data):
        sheet, _ = render(face, data, local)
        out.extend(["## " + title, "", "- **cuida:** " + (cares or "*(falta)*"), "- **tokens:** %d" % tokens(sheet), "",
                    "```text", sheet, "```", ""])

    for item in fronts.listing(store):
        if not item.get("cuida"):
            missing_cares.append(item["nome"])
        owner = item["agente"]
        title = "%s · %s" % (item["nome"], owner or "sem coordenador")
        block(title, item.get("cuida"), people.get(owner) if owner else None, by_ref.get(owner))
    machines = sorted({agents._machine(data.get("maquina")) for data in loaded} | ({agents._machine(machine)} if machine else set()))
    for name in machines:
        block("Orquestrador · " + name, "orquestra as frentes", agents.chat_identity({}, None, agents.ORCHESTRATOR_MARK), None)
    since = (now or datetime.datetime.now().astimezone()) - datetime.timedelta(days=recent_days)
    loose = []
    for data in loaded:
        used = max((chat.get("ultimo") or chat.get("desde") or "" for chat in data.get("chats", [])), default="")
        try:
            recent = bool(used) and datetime.datetime.fromisoformat(used) >= since
        except ValueError:
            recent = False
        if recent and data.get("estado") == "ativo" and agents.reference(data) not in people:
            loose.append(agents.reference(data))
    helpers = roles_of_helpers()
    lines += out + ["## O que falta", "",
                    "- **Frente sem cuida:** " + (", ".join(missing_cares) or "nenhuma"),
                    "- **Chat sem papel** (agentes sem frente usados em %d dias; o Orquestrador aparece aqui, porque o papel "
                    "dele vem do nome do chat): %s" % (recent_days, ", ".join(loose) or "nenhum"),
                    "- **Cargo sem ficha:** " + (", ".join(item["nome"] for item in helpers if not item.get("ficha"))
                                                 if helpers else "a leitura das fichas dos cargos ainda não existe")]
    return "\n".join(lines) + "\n"
