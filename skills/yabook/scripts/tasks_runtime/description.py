"""Contrato de descrição para tarefas novas e modelos apresentados pelo CLI."""
import re

SUMMARY = "Resumo rápido"
SCOPE = "Escopo"
ACCEPTANCE = "Critérios de aceite"
NOTES = "Observações"
AI_INFO = "Informações para IA"
MEASURE = "Como medir"
MEASURE_RULE = ("Inclua ## Como medir quando um indicador automático orientar uma decisão. Registre o indicador, a decisão "
                "que ele orienta e a fonte dos dados. Se os critérios de aceite bastarem para validar a entrega, omita a seção.")

SUMMARY_FIELDS = (
    ("Tarefa", "O que precisa ser feito."),
    ("Entrega esperada", "Resultado para quem vai usar ou receber a entrega."),
)
LIMIT = ("Limite", "Até onde vai a tarefa.")
AI_FIELDS = (
    ("Contexto confirmado e objetivo", "Situação atual e o resultado pretendido."),
    ("Decisões, limites e premissas", "Condições que orientam a execução."),
    ("Abordagem e pontos relevantes para continuidade", "O que outra sessão precisa saber para retomar."),
    ("Validações executadas ou esperadas", "Como verificar a entrega e o que já foi verificado."),
    ("Riscos, dependências e pendências", "O que pode afetar a entrega ou ainda depende de definição."),
)

MODEL_COMMANDS = "Veja o modelo em add --help ou capture --help."
TITLE_RULE = "Descreva o trabalho no título. Informe o código do chamado somente em demanda."
SESSION_RULE = (f"{TITLE_RULE} Ao criar tarefa com add ou capture, preencha a descrição no contrato Markdown. "
                + MODEL_COMMANDS
                + " Para estimar Size, consulte task calibrar sugerir por escopo e registre os fatores antes de trabalhar. "
                "Feedback explícito de Size pode virar regra pelo fluxo de calibração; veja references/task.md.")


def validate_title(data, previous=None, *, location=""):
    previous = previous or {}
    title = data.get("titulo")
    demand = str(data.get("demanda") or "")
    if title == previous.get("titulo") and data.get("demanda") == previous.get("demanda"):
        return
    if isinstance(title, str) and demand.isdecimal() and re.search(r"(?<!\w)" + re.escape(demand) + r"(?!\w)", title):
        prefix = location + "." if location else ""
        raise ValueError(prefix + "titulo: " + TITLE_RULE)


_HEADING = re.compile(r"^ {0,3}(#{1,2})[ \t]+(.+)$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_FIELD = re.compile(r"^ {0,3}(?:[-*+]|\d+[.)])[ \t]+(?:\*\*([^*]+)\*\*|([^:—–]+?)\s*[:—–])[ \t]*(.*)$")


def description_model(*, package=False):
    """Modelo legível no CLI, com os mesmos nomes usados pelo validador."""
    summary = SUMMARY_FIELDS if package else SUMMARY_FIELDS + (LIMIT,)
    sections = [(SUMMARY, summary)]
    if package:
        sections.append((NOTES, "- Contexto estável do pacote."))
    else:
        sections += [(SCOPE, "- Mudanças incluídas nesta tarefa."),
                     (ACCEPTANCE, "- Condições verificáveis para considerar a entrega concluída.")]
    if not package:
        sections.append((MEASURE, "Inclua quando um indicador automático orientar uma decisão. "
                                  "Ao omitir, registre o motivo em `Informações para IA`."))
    sections.append((AI_INFO, AI_FIELDS))
    return "\n\n".join(
        f"## {title}\n\n" + (body if isinstance(body, str) else
                             "\n".join(f"- **{name}** — {example}" for name, example in body))
        for title, body in sections
    )


def description_help():
    return ("Descrição de tarefas novas em Markdown. Substitua os exemplos por informações da tarefa.\n\n"
            "Modelo de issue:\n\n" + description_model() + "\n\n"
            "Modelo de issue pacote:\n\n" + description_model(package=True) + "\n\n" + MEASURE_RULE)


def _sections(text):
    sections, body, fence = {}, None, ""
    for line in re.sub(r"<!--.*?(?:-->|$)", "", text, flags=re.S).splitlines():
        marker = _FENCE.match(line)
        if marker:
            token, rest = marker.groups()
            if not fence:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence) and not rest.strip():
                fence = ""
            continue
        if fence:
            continue
        heading = _HEADING.match(line)
        if heading:
            level, title = heading.groups()
            body = sections.setdefault(title.rstrip(" #\t").casefold(), []) if level == "##" else None
        elif body is not None:
            body.append(line)
    return sections


def _has_text(value):
    return any(char.isalnum() for char in value)


def _missing_fields(body, required):
    present = set()
    for index, line in enumerate(body):
        item = _FIELD.match(line)
        if item:
            bold, plain, value = item.groups()
            next_line = body[index + 1] if index + 1 < len(body) else ""
            written_on_next_line = (next_line.startswith(("  ", "\t"))
                                    and not _FIELD.match(next_line) and _has_text(next_line))
            if _has_text(value) or written_on_next_line:
                present.add((bold or plain).strip(" :\t").casefold())
    return [label for label, _ in required if label.casefold() not in present]


def description_issues(text):
    """Retorna seções ou campos ausentes, com a variante do pacote já prevista."""
    sections = _sections(text)
    package = NOTES.casefold() in sections and not ({SCOPE.casefold(), ACCEPTANCE.casefold()} & sections.keys())
    summary_fields = SUMMARY_FIELDS if package else SUMMARY_FIELDS + (LIMIT,)
    required = [(SUMMARY, summary_fields)]
    required.extend((title, ()) for title in ((NOTES,) if package else (SCOPE, ACCEPTANCE)))
    required.append((AI_INFO, AI_FIELDS))
    issues = []
    for title, fields in required:
        body = sections.get(title.casefold(), [])
        if not any(_has_text(line) and not line.lstrip().startswith("#") for line in body):
            issues.append(f"preencha a seção ## {title}")
        elif fields and (missing := _missing_fields(body, fields)):
            issues.append(f"preencha em ## {title}: " + ", ".join(missing))
    return issues


def measure_missing(text):
    """Verdadeiro quando o corpo não tem a seção ## Como medir preenchida."""
    body = _sections(text or "").get(MEASURE.casefold(), [])
    return not any(_has_text(line) for line in body)


_NOT_PROSE = re.compile(r"^\s*(?:#|>|\||<|[-*+]\s|\d+[.)]\s|(?:-{3,}|\*{3,})\s*$"
                        r"|YABook-Tasks-(?:Pai|Origem):|(?:closes|fixes|resolves):?\s+\S*#\d+[\s.]*$)", re.I)


def open_ai_block(text):
    """O bloco recolhido `Informações para IA` vira seção; outros blocos recolhidos ficam como estão."""
    return re.sub(r"<details>\s*<summary>Informações para IA</summary>(.*?)(?:</details>|\Z)",
                  lambda block: "## Informações para IA\n\n" + block[1].strip(), text, flags=re.S)


def _first_paragraph(text):
    """(primeiro parágrafo corrido, se ele abre o texto); título, lista, citação, código e vínculo não contam."""
    fence, opening = "", True
    for block in re.split(r"\n[ \t]*\n", text):
        markers = [match[1][:3] for line in block.splitlines() if (match := _FENCE.match(line))]
        inside = bool(fence)
        for marker in markers:
            fence = "" if fence == marker else fence or marker
        lines = block.strip().splitlines()
        while lines and lines[0].lstrip().startswith("#"):  # título colado no parágrafo
            lines, opening = lines[1:], False
        if not inside and not markers and lines and not _NOT_PROSE.match(lines[0]) and _has_text(lines[0]):
            return "\n".join(lines), opening
        opening = False
    return "", False


def with_summary(text, title):
    """Texto com `## Resumo rápido`: o que já tem a seção não muda; no livre, ela traz o primeiro parágrafo."""
    if any(_has_text(line) for line in _sections(text).get(SUMMARY.casefold(), [])):
        return text
    paragraph, opening = _first_paragraph(text)
    lead = "" if opening else (paragraph or title) + "\n\n"
    return (f"## {SUMMARY}\n\n" + lead + text).strip()
