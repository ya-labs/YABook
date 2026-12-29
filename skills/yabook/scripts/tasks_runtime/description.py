"""Contrato de descrição para tarefas novas e modelos apresentados pelo CLI."""
import re

SUMMARY = "Resumo rápido"
SCOPE = "Escopo"
ACCEPTANCE = "Critérios de aceite"
NOTES = "Observações"
AI_INFO = "Informações para IA"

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
    project = data.get("projeto")  # "YABook" ali viraria nome da empresa e sumiria das telas; o card antigo ainda pode ser editado
    if project != previous.get("projeto") and re.sub(r"[\W_]+", "", str(project or "")).casefold() == "yabook":
        raise ValueError((location + "." if location else "") + "projeto: use só para código de projeto da empresa; o YABook não entra aqui")
    if data.get("demanda") != previous.get("demanda") and re.sub(r"[\W_]+", "", str(data.get("demanda") or "")).casefold() == "yabook":
        raise ValueError((location + "." if location else "") + "demanda: use só para o número da demanda da empresa; o YABook não entra aqui")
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


SECTION_EXAMPLES = {
    SCOPE: "Mudanças incluídas nesta tarefa.",
    ACCEPTANCE: "Condições verificáveis para considerar a entrega concluída.",
    NOTES: "Contexto estável do pacote.",
}


def description_model(*, package=False):
    """Modelo legível no CLI, com os mesmos nomes usados pelo validador."""
    summary = SUMMARY_FIELDS if package else SUMMARY_FIELDS + (LIMIT,)
    sections = [(SUMMARY, summary)]
    if package:
        sections.append((NOTES, "- " + SECTION_EXAMPLES[NOTES]))
    else:
        sections += [(title, "- " + SECTION_EXAMPLES[title]) for title in (SCOPE, ACCEPTANCE)]
    sections.append((AI_INFO, AI_FIELDS))
    return "\n\n".join(
        f"## {title}\n\n" + (body if isinstance(body, str) else
                             "\n".join(f"- **{name}** — {example}" for name, example in body))
        for title, body in sections
    )


def description_help():
    return ("Descrição de tarefas novas em Markdown. Substitua os exemplos por informações da tarefa.\n\n"
            "Modelo de issue:\n\n" + description_model() + "\n\n"
            "Modelo de issue pacote:\n\n" + description_model(package=True))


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


def _required(sections):
    """(seção, campos) obrigatórios, na variante que o texto indica."""
    package = NOTES.casefold() in sections and not ({SCOPE.casefold(), ACCEPTANCE.casefold()} & sections.keys())
    summary_fields = SUMMARY_FIELDS if package else SUMMARY_FIELDS + (LIMIT,)
    required = [(SUMMARY, summary_fields)]
    required.extend((title, ()) for title in ((NOTES,) if package else (SCOPE, ACCEPTANCE)))
    required.append((AI_INFO, AI_FIELDS))
    return required


def description_issues(text):
    """Retorna seções ou campos ausentes, com a variante do pacote já prevista."""
    sections = _sections(text)
    issues = []
    for title, fields in _required(sections):
        body = sections.get(title.casefold(), [])
        if not any(_has_text(line) and not line.lstrip().startswith("#") for line in body):
            names = ", ".join(label for label, _ in fields)  # os campos vêm já na primeira recusa
            issues.append(f"preencha a seção ## {title}" + (": " + names if names else ""))
        elif fields and (missing := _missing_fields(body, fields)):
            issues.append(f"preencha em ## {title}: " + ", ".join(missing))
    return issues


def _blocks(text):
    """(texto antes da primeira seção, {título em minúsculas: (título, corpo)}), sem perder código nem comentário."""
    lead, found, body, fence = [], {}, None, ""
    for line in text.splitlines():
        marker = _FENCE.match(line)
        if marker:
            token, rest = marker.groups()
            if not fence:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence) and not rest.strip():
                fence = ""
        heading = None if fence or marker else _HEADING.match(line)
        if heading and heading[1] == "##":
            title = heading[2].rstrip(" #\t")
            body = found.setdefault(title.casefold(), (title, []))[1]
        else:
            (lead if body is None else body).append(line)
    return "\n".join(lead).strip(), {key: (title, "\n".join(lines).strip()) for key, (title, lines) in found.items()}


SHORT_TEXT = 1500  # letras; acima disso a recusa devolve só o que falta, e não o texto de volta


def description_template(text):
    """O modelo com o que a pessoa escreveu no lugar; o que falta vem em comentário, que não conta como preenchido."""
    if len(text) > SHORT_TEXT:
        return _missing_only(text)
    lead, written = _blocks(text)
    required = _required(_sections(text))
    rest = NOTES if (NOTES, ()) in required else SCOPE  # onde cai o texto solto
    result = []
    for title, fields in required:
        body = written.pop(title.casefold(), (title, ""))[1]
        if title == rest and lead:
            body = "\n\n".join(filter(None, (lead, body)))
        if fields:
            missing = _missing_fields(body.splitlines(), fields)
            kept = [line for line in body.splitlines()
                    if not ((item := _FIELD.match(line)) and not _has_text(item[3])
                            and (item[1] or item[2]).strip(" :\t").casefold() in {name.casefold() for name in missing})]
            added = [f"- **{name}** — <!-- {example} -->" for name, example in fields if name in missing]
            body = "\n".join(kept + added).strip()
        elif not any(_has_text(line) for line in _sections("## x\n" + body).get("x", [])):
            body = "\n\n".join(filter(None, (body, f"- <!-- {SECTION_EXAMPLES[title]} -->")))  # o código já escrito fica
        result.append(f"## {title}\n\n{body}")
    result += [f"## {title}\n\n{body}" for title, body in written.values()]
    return "\n\n".join(result)


def _missing_only(text):
    sections, result = _sections(text), []
    for title, fields in _required(sections):
        body = sections.get(title.casefold(), [])
        empty = not any(_has_text(line) and not line.lstrip().startswith("#") for line in body)
        if fields:
            missing = [name for name, _ in fields] if empty else _missing_fields(body, fields)
            lines = [f"- **{name}** — <!-- {example} -->" for name, example in fields if name in missing]
        else:
            lines = [f"- <!-- {SECTION_EXAMPLES[title]} -->"] if empty else []
        if lines:
            result.append(f"## {title}\n\n" + "\n".join(lines))
    return "\n\n".join(result)


_NOT_PROSE = re.compile(r"^\s*(?:#|>|\||<|[-*+]\s|\d+[.)]\s|(?:-{3,}|\*{3,})\s*$)")
# Título ou vínculo entre issues, que pode vir colado no parágrafo.
_LEAD = re.compile(r"^\s*(?:#|YABook-Tasks-(?:Pai|Origem):"
                   r"|(?:(?:closes|fixes|resolves):?\s+\S*(?:#|/issues/)\d+[\s.,]*)+$)", re.I)
_HIDDEN = re.compile(r"<!--.*?-->|<details\b.*?</details>", re.S | re.I)


def open_ai_block(text):
    """O bloco recolhido `Informações para IA` vira seção; outros blocos recolhidos ficam como estão."""
    return re.sub(r"<details>\s*<summary>Informações para IA</summary>(.*?)(?:</details>|\Z)",
                  lambda block: "## Informações para IA\n\n" + block[1].strip(), text, flags=re.S)


def _first_paragraph(text):
    """(primeiro parágrafo corrido, se ele abre o texto); título, lista, citação, código, vínculo, comentário
    e bloco recolhido não contam."""
    fence = ""
    for block in re.split(r"\n[ \t]*\n", _HIDDEN.sub("", text)):
        markers = [match[1][:3] for line in block.splitlines() if (match := _FENCE.match(line))]
        inside = bool(fence)
        for marker in markers:
            fence = "" if fence == marker else fence or marker
        lines = block.strip().splitlines()
        while lines and _LEAD.match(lines[0]):
            lines = lines[1:]
        if not inside and not markers and lines and not _NOT_PROSE.match(lines[0]) and _has_text(lines[0]):
            paragraph = "\n".join(lines)
            return paragraph, text.startswith(paragraph)
    return "", False


def with_summary(text, title):
    """Texto com `## Resumo rápido`: o que já tem a seção não muda; no livre, ela traz o primeiro parágrafo."""
    if any(_has_text(line) for line in _sections(text).get(SUMMARY.casefold(), [])):
        return text
    paragraph, opening = _first_paragraph(text)
    lead = "" if opening else (paragraph or title) + "\n\n"
    return (f"## {SUMMARY}\n\n" + lead + text).strip()
