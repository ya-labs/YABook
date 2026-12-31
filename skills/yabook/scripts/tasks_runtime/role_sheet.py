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

try:
    import fila
except ImportError:  # plugins separados: sem a troca de conversa
    fila = None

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
        "- Tela nova ou refeita: é do desenhista, que a programa inteira; você faz a parte pesada que ele pedir e o ajuste pequeno.",
        "- Ao terminar: avisa o coordenador e para.",
    ),
    "desenhista": (
        "Papel deste chat: Desenhista de telas%s.",
        "- Faz: primeiro o desenho de tela nova ou refeita em arquivo separado, com dado inventado, ou versões lado a lado para a pessoa escolher; depois de aprovado, programa a tela inteira na própria branch, com dados e lógica simples, testes, commit e PR.",
        "%s",  # o guia de design do plugin instalado
        "- Chama o desenvolvedor só para a parte pesada, como mudança no servidor ou no banco; ajuste pequeno continua com o desenvolvedor.",
        "- Não faz: publicar versão, instalar nem escolher a versão pela pessoa.",
        "- Antes de entregar: vê a tela renderizada nos tamanhos e temas de uso e diz o que ficou sem ver.",
        "- Entrega: os arquivos, a foto marcada, os pontos fracos e uma frase que convida a pessoa a dizer do que gostou e do que não gostou.",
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


def role_name(store, data):
    """(sinal, nome) de quem é dono de frente ou assumiu um cargo; vazios para os demais, mesmo com card."""
    from . import fronts, team
    ref = agents.reference(data)
    if owned := next((item for item in fronts.listing(store) if item["agente"] == ref), None):
        return "%", " ".join(filter(None, (owned["emoji"], "%%%d · %s" % (data["numero"], owned["nome"]))))
    cargo = (data.get("equipe") or {}).get("cargo")
    return ("$", "$%d %s" % (data["numero"], team.NAMES[cargo])) if cargo in team.ROLES else ("", "")


def chat_name(store, data, title=""):
    """O nome certo do chat, montado do zero (#1294): nada de `title` é aproveitado, e por isso o sinal nunca sobra.

    Dono de frente: `<emoji> %n · +Frente`. Os demais: `$n Cargo`, ou `$n Agente` sem cargo. O Orquestrador e o chat de
    um chamado ficam com `title`, o nome que já têm."""
    from . import team
    if agents.orchestrates(title):
        return title
    if name := role_name(store, data)[1]:
        return name
    if agents.tickets(store, [data]):
        return title or agents.title(store, data)
    role = (chat_role(store, data, title) or {}).get("papel")
    return "$%d %s" % (data["numero"], team.NAMES.get(role, "Agente"))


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
    if fila and (line := fila.linhas(face)):
        extra = [line, *extra]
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


# Catálogo de cargos (#1156): papéis de chat, ajudantes do plugin, previstos e pausados, num formato que a tela lê.
AGENTS_DIR = Path(__file__).resolve().parents[2] / "agents"
WHY_NAME = "cargos-porque.md"  # explicação local de cada projeto, ao lado do papeis.md
WHY_FILE_SIZE = 256 * 1024  # só é lido quando o catálogo é pedido, não na abertura: a seção vem inteira
CHAT_ROLES = (
    ("orquestrador", "Orquestrador", agents.ORCHESTRATOR_MARK, "Conversa com a pessoa e distribui o trabalho entre as frentes.",
     "Um só lugar para pedir, sem precisar saber quem cuida de cada assunto."),
    ("coordenador", "Coordenador", "\U0001F4CB", "Planeja a frente, cria os cards e orienta quem executa.",
     "Cada frente com plano, prioridade e alguém que responde por ela."),
    ("desenvolvedor", "Desenvolvedor", "\U0001F4BB", "Faz a tarefa inteira, com testes, branch, commit e PR.",
     "Tarefa entregue pronta para revisão, sem a pessoa programar."),
    ("desenhista", "Desenhista de telas", "\U0001F3A8", "Desenha a tela e, depois de aprovada, programa a tela inteira.",
     "Tela aprovada antes do código e programada por quem a desenhou."),
)
HELPERS = {  # arquivo em agents/: (cargo, ícone, ganho)
    "pesquisador": ("Pesquisador", "\U0001F50E", "Resposta com a fonte, sem gastar a conversa principal lendo."),
    "revisor-as-cegas": ("Revisor", "\u2705", "Uma revisão sem viés de quem fez, antes de juntar."),
    "critico": ("Crítico", "\u2696\ufe0f", "Os furos do plano aparecem antes da decisão, não depois."),
    "provador-real": ("Provador real", "\U0001F9EA", "Prova de que funciona na máquina de verdade, não só no teste."),
    "conferente-de-docs": ("Conferente de documentação", "\U0001F4DA", "Recurso novo usado como a documentação oficial manda."),
    "analista-de-gravacoes": ("Analista de gravações", "\U0001F4CA", "Números tirados do histórico em vez de impressão."),
}
HELPER_ICON = "\U0001F916"
CHAT_HELPERS = {"desenhista-de-telas": "Desenhista de telas"}  # arquivo em agents/ que é o mesmo cargo do chat: marca `ajudante`
WHY_ALIASES = {"desenhista de telas": "desenhista"}  # seção antiga do `cargos-porque.md` que ainda vale; a do nome completo ganha
PLANNED = ()  # (arquivo em agents/, cargo, ícone, frase, ganho): vira ativo sozinho quando o arquivo existir
PAUSED = (
    ("Cliente YABook", "\U0001F464", "Usa o YABook como quem chega de fora e conta onde travou.",
     "O ponto de vista de quem usa, antes de a mudança chegar a todos."),
)


def _fold(value):
    import unicodedata
    plain = unicodedata.normalize("NFKD", str(value))
    return " ".join("".join(char for char in plain if not unicodedata.combining(char)).split()).casefold()


def why_path():
    """`cargos-porque.md` na mesma pasta do `papeis.md` local."""
    return local_path().parent / WHY_NAME


def why_sections(path=None):
    """{cargo sem acento e minúsculo: texto inteiro} do arquivo local; ausente, grande ou ilegível dá {}."""
    try:
        path = Path(path or why_path())
        if not path.is_file() or path.stat().st_size > WHY_FILE_SIZE:
            return {}
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        return {}
    found, key = {}, None
    for line in text.splitlines():
        if heading := _HEADING.match(line):
            key = _fold(heading.group(1))
            found.setdefault(key, [])
        elif key is not None:
            found[key].append(line)
    result = {}
    for key, lines in found.items():
        body = "\n".join(lines).strip()
        if body:
            result[key] = body
    return result


def _unquote(value):
    value = value.strip()
    return value[1:-1] if len(value) > 1 and value[0] == value[-1] and value[0] in "'\"" else value


def frontmatter(text):
    """(frontmatter, corpo) de um texto; `---` sozinho na linha abre e fecha, senão é tudo corpo.

    Só `chave: valor`, com aspas tiradas; `>` junta as linhas indentadas seguintes com espaço, `|` com quebra."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text.strip()
    close = next((index for index, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if close is None:
        return {}, text.strip()
    meta, key, block, joined = {}, None, None, []

    def finish():
        if key is not None and block:
            meta[key] = (" " if block == ">" else "\n").join(joined).strip()

    for line in lines[1:close]:
        if line[:1] in (" ", "\t"):  # continuação: nunca vira chave
            if block:
                joined.append(line.strip())
            continue
        finish()
        name, sep, value = line.partition(":")
        key, block, joined = None, None, []
        if not sep or not name.strip():
            continue
        key, value = name.strip(), value.strip()
        if value[:1] in (">", "|") and value[1:].strip("+-") == "":
            block = value[0]
        else:
            meta[key] = _unquote(value)
    finish()
    return meta, "\n".join(lines[close + 1:]).strip()


def helper_file(path):
    """(frontmatter, corpo) de um arquivo de agents/."""
    return frontmatter(Path(path).read_text(encoding="utf-8-sig"))


def _role(cargo, icone, frase, texto, ganho, chat, estado="ativo"):
    return dict(cargo=cargo, icone=icone, frase=frase, texto=texto, ganho=ganho, categoria="fixo" if chat else "descartável",
                chat=chat, ajudante=not chat, disponivel=estado == "ativo", estado=estado, porque=None)


def catalogo(store=None, agents_dir=None, why=None):
    """Lista de cargos do YABook: papéis de chat, ajudantes de `agents/*.md`, previstos e pausados.

    O texto dos papéis de chat é a ficha genérica que o hook entrega, sem frente nem linhas locais. `store` fica para a
    tela, que já tem os dados à mão; a lista não depende deles. `why` troca o `cargos-porque.md` padrão."""
    folder = Path(agents_dir or AGENTS_DIR)
    found = [_role(name, icon, line, render(dict(papel=key))[0], gain, True) for key, name, icon, line, gain in CHAT_ROLES]
    files = sorted(folder.glob("*.md")) if folder.is_dir() else []
    for path in files:
        try:
            meta, body = helper_file(path)
        except (OSError, ValueError):
            continue
        if path.stem in CHAT_HELPERS:  # um cargo só: o chat também pode ser chamado como ajudante
            for item in found:
                if item["cargo"] == CHAT_HELPERS[path.stem]:
                    item["ajudante"] = True
            continue
        planned = next((item for item in PLANNED if item[0] == path.stem), None)
        name, icon, gain = HELPERS.get(path.stem) or (planned and planned[1:3] + planned[4:]) or (
            (meta.get("name") or path.stem).replace("-", " ").capitalize(), HELPER_ICON, "")
        found.append(_role(name, icon, meta.get("description", ""), body, gain, False))
    present = {path.stem for path in files}
    found += [_role(name, icon, line, "", gain, False, "previsto") for stem, name, icon, line, gain in PLANNED if stem not in present]
    found += [_role(name, icon, line, "", gain, True, "pausado") for name, icon, line, gain in PAUSED]
    reasons = why_sections(why)
    for item in found:
        key = _fold(item["cargo"])
        item["porque"] = reasons.get(key) or reasons.get(WHY_ALIASES.get(key, key))
    return found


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
    roles = catalogo(store, why=Path(local).parent / WHY_NAME if local else None)
    lines += out + ["## O que falta", "",
                    "- **Frente sem cuida:** " + (", ".join(missing_cares) or "nenhuma"),
                    "- **Chat sem papel** (agentes sem frente usados em %d dias; o Orquestrador aparece aqui, porque o papel "
                    "dele vem do nome do chat): %s" % (recent_days, ", ".join(loose) or "nenhum"),
                    "- **Cargo sem ficha:** " + (", ".join("%s (%s)" % (item["cargo"], item["estado"])
                                                           for item in roles if not item["texto"]) or "nenhum")]
    return "\n".join(lines) + "\n"
