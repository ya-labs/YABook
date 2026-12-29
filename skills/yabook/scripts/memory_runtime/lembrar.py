"""`lembrar`: grava uma memória com um comando. Monta o lote de uma mudança e entrega ao `learn`, que decide."""
import os
import re
import unicodedata
from datetime import date
from pathlib import Path

from . import so_neste_pc
from .core import MANAGED, filled, project_scope
from .learning import attach_recent_failure, learn, policy, subject_terms

KINDS = dict(conhecimento="knowledge", procedimento="procedure", preferencia="preference", perfil="profile")
PREFIX = dict(knowledge="kn", procedure="pr", preference="pref", profile="perfil")
TEXTS = ("titulo", "texto", "quando", "origem")
LISTS = ("frase", "palavra", "outro_assunto", "conflito")
SWITCHES = ("projeto", "sempre")
OPTIONS = ("id", "revisao", "tipo", *TEXTS, *LISTS, *SWITCHES, "actor", "workspace")
HINTS = dict(titulo="o assunto numa linha", texto="o fato completo e o motivo", quando="quando usar",
             frase="como a pessoa perguntaria; de 3 a 6, curtas e com palavras diferentes", origem="`pessoa`, se ela disse; senão o arquivo:linha ou o comando que comprova")
# Parcela das palavras do registro menor que também está no outro. O `learn` compara só título e termos de busca; aqui
# entra o texto, para achar o fato que o novo corrige. Nos registros do teste 556, o mesmo assunto ficou de 0,50 para
# cima e assuntos diferentes, com três palavras ou mais em comum, até 0,15.
RELATED_SHARE = 0.4
RELATED_TERMS = 3
SHOWN = 3
NOTHING = "Nada gravado"
PHRASES = (3, 6)
REWRITE = 'parece ter senha, chave ou acesso. Diga só onde fica, sem o valor, como em "o acesso ao banco está no cofre da equipe"'


def add_arguments(parser):
    parser.add_argument("--titulo", help=HINTS["titulo"])
    parser.add_argument("--texto", help=HINTS["texto"])
    parser.add_argument("--quando", help=HINTS["quando"])
    parser.add_argument("--frase", action="append", default=[], help=HINTS["frase"] + "; repita a opção")
    parser.add_argument("--origem", help=HINTS["origem"])
    parser.add_argument("--tipo", choices=list(KINDS), help="padrão: conhecimento")
    parser.add_argument("--palavra", action="append", default=[], help="nome técnico para a busca; pode repetir")
    parser.add_argument("--projeto", action="store_true", help="preferência que só vale neste projeto")
    parser.add_argument("--sempre", action="store_true", help="regra da pessoa para toda conversa")
    parser.add_argument("--id", help="completa ou corrige este registro; --texto troca o texto inteiro")
    parser.add_argument("--revisao", type=int, metavar="N", help="com --id, a revisão lida; o comando a mostra")
    parser.add_argument("--outro-assunto", action="append", default=[], metavar="ID", help="registro parecido, já lido, que trata de outra coisa")
    parser.add_argument("--conflito", action="append", default=[], help="contradição sem solução: vai para revisão")


def _escaped(text, position):
    slashes = len(text[:position]) - len(text[:position].rstrip("\\"))
    return slashes % 2 == 1


def lost_quotes(raw):
    """O PowerShell 5.1 não protege as aspas de dentro do argumento: aspas abrem ou fecham no meio de uma palavra."""
    inside = False
    for position, char in enumerate(raw):
        if char != '"' or _escaped(raw, position):
            continue
        if inside and raw[position + 1:position + 2].strip() or not inside and raw[:position][-1:].strip(" \t\r\n="):
            return True
        inside = not inside
    return inside


def split_line(raw):
    """Argumentos relidos da linha de comando original, separados pelas opções conhecidas."""
    names = "|".join(name.replace("_", "-") for name in OPTIONS)
    marks = list(re.finditer(r"(?<!\S)--(%s)(?=[\s=]|$)" % names, raw))
    result = []
    for index, mark in enumerate(marks):
        value = raw[mark.end():marks[index + 1].start() if index + 1 < len(marks) else len(raw)].lstrip("=").strip()
        if len(value) > 1 and value[0] == value[-1] == '"':
            value = value[1:-1]
        result.append(mark.group())
        if mark.group(1) not in SWITCHES:
            result.append(value.replace('\\"', '"'))
    return result


def command_arguments(arguments, raw=None):
    """`arguments` como chegaram, ou relidos da linha original do Windows quando as aspas do texto se perderam."""
    if raw is None:
        if os.name != "nt":
            return arguments
        import ctypes
        ctypes.windll.kernel32.GetCommandLineW.restype = ctypes.c_wchar_p
        raw = ctypes.windll.kernel32.GetCommandLineW()
    found = re.search(r"(?<!\S)lembrar(?!\S)", raw)
    if not found or "lembrar" not in arguments or not lost_quotes(raw[found.end():]):
        return arguments
    return arguments[:arguments.index("lembrar") + 1] + split_line(raw[found.end():])


def actor_name():
    if os.environ.get("CLAUDECODE"):
        return "claude"
    return "codex" if os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_HOME") else "agente"


def _evidence(origin, actor, workspace):
    today = date.today().isoformat()
    if origin == "pessoa":
        session = os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("CODEX_THREAD_ID") or ""
        return dict(type="conversation", level="statement", ref=" ".join(filter(None, ("conversa", actor, session))), date=today)
    if (Path(workspace) / re.sub(r":\d+(?:-\d+)?$", "", origin)).is_file():
        return dict(type="code", level="static", ref=origin, date=today)
    return dict(type="system", level="reported", ref=origin, date=today)


def _identifier(kind, title, records):
    plain = "".join(c for c in unicodedata.normalize("NFKD", title.casefold()) if not unicodedata.combining(c))
    words = re.sub(r"[^a-z0-9]+", "-", plain.replace("º", "").replace("ª", "")).strip("-")
    base = "%s-%s" % (PREFIX[kind], words[:60].strip("-") or "registro")
    number, identifier = 1, base
    while identifier in records:
        number += 1
        identifier = "%s-%d" % (base, number)
    return identifier


def _words(entry):
    return subject_terms(entry) | subject_terms(dict(title=entry.get("content")))


def related(records, value, known=()):
    """Registros vigentes do mesmo escopo que tratam do assunto; `known` são os que o agente já leu e descartou."""
    words, found = _words(value), []
    for identifier, entry in records.items():
        short = min(len(entry["scope"]), len(value["scope"]))
        if identifier in known or entry.get("state") in ("archived", "superseded") or entry["scope"][:short] != value["scope"][:short]:
            continue
        other = _words(entry)
        common = len(words & other)
        if common >= RELATED_TERMS and common / min(len(words), len(other)) >= RELATED_SHARE:
            found.append((common / min(len(words), len(other)), identifier))
    return [identifier for _, identifier in sorted(found, reverse=True)[:SHOWN]]


def _entry(records, identifier):
    entry = records[identifier]
    return "- %s (revisão %s): %s\n  %s" % (identifier, entry["revision"], entry.get("title", ""), entry.get("content", ""))


def _way_to_update(records, identifier, command, origin):
    return ["Para completar ou corrigir, com o texto inteiro já atualizado (e --titulo, se ele mudou):",
            "%s --id %s --revisao %s --texto '...' --origem '%s'" % (command, identifier, records[identifier]["revision"], origin)]


def _show_related(records, identifiers, command, origin):
    lines = [NOTHING + ": a base já fala disso.", *(_entry(records, i) for i in identifiers), "Se já diz tudo, não grave.",
             *_way_to_update(records, identifiers[0], command, origin),
             "Se é outro assunto, repita o comando com " + " ".join("--outro-assunto " + i for i in identifiers)]
    return "\n".join(lines)


def split_secret(fields, keys):
    """(campo que fala de senha, campo que é só um valor) quando a senha veio repartida. Só o caso claro: o outro campo inteiro é
    uma palavra com letra e número ou símbolo. Valor só de letras não se distingue de "bloqueou", e recusava registro comum."""
    from .secrets_filter import ANY_KEY, _strong
    for name, text in fields:
        if re.search(ANY_KEY, text, re.I):
            for other, value in fields + keys:
                if value != text and len(value.split()) == 1 and _strong(value.strip(), digits=False):
                    return name, other
    return None


def _secret_fields(args):
    """Opções com cara de senha, uma a uma."""
    from .secrets_filter import HIDDEN, KNOWN, Filter
    # Em `origem`, código longo é commit ou nome de arquivo, menos o que tem formato de chave; no resto pode ser chave.
    in_origin = lambda text: Filter().clean(text) == HIDDEN or any(known.search(text) for known in KNOWN)
    for name in (*TEXTS, "frase", "palavra", "conflito", "actor"):
        value = getattr(args, name)
        for text in value if isinstance(value, list) else [value or ""]:
            if in_origin(text) if name == "origem" else Filter().has_secret(text):
                yield "--" + name
                break


def _problems(args, current):
    """Tudo o que falta ou não pode, de uma vez."""
    replaces = args.titulo or args.texto or args.quando
    needed = TEXTS if current is None else ["origem"] if replaces else []
    missing = [name for name in needed if not filled(getattr(args, name))]
    # Conhecimento e procedimento são achados pelas frases; perfil e preferência de toda conversa entram sem busca.
    unasked = args.tipo == "perfil" or args.sempre and args.tipo == "preferencia"
    if current is None and not unasked and len(_clean(args.frase)) < PHRASES[0]:
        missing.append("frase")
    if missing:
        yield "Falta " + ", ".join("--%s (%s)" % (name, HINTS[name]) for name in missing)
    if current is not None and (args.tipo or args.projeto or args.sempre):
        yield "Com --id, tipo e alcance não mudam por aqui: use learn"
    if current is not None and not (replaces or args.frase or args.palavra):
        yield "Com --id, informe o que muda: --texto, --titulo, --quando, --frase ou --palavra"
    if found := list(_secret_fields(args)):
        yield "%s %s" % (", ".join(found), REWRITE)
    from .dados_pessoais import problems
    # Antes do lote: o id sai do título e repetiria o dado na resposta.
    joined = lambda value: [joined(item) for item in value] if isinstance(value, list) else " ".join((value or "").split())
    told = {"--" + name: joined(getattr(args, name)) for name in (*TEXTS, "frase", "palavra", "conflito", "actor")}
    yield from (text.rstrip(".") for text in problems(told, [current] if current else []))


def _clean(items):
    """Sem vazio nem repetido, mesmo que só mude maiúscula ou pontuação no fim."""
    return list({text.casefold().rstrip(".?!"): text for item in reversed(items) if (text := " ".join(item.split()))}.values())[::-1]


def _value(args, current, scope, evidence):
    if current is None:
        kind = KINDS[args.tipo or "conhecimento"]
        value = dict(kind=kind, state="confirmed", scope=scope)
        if kind == "preference" or args.sempre:
            value["authority"] = "explicit" if args.origem == "pessoa" else "inferred"
            value["activation"] = "always" if args.sempre else "conditional"
    else:
        value = {k: v for k, v in current.items() if k not in MANAGED}
    for field, text in (("title", " ".join((args.titulo or "").split())), ("content", (args.texto or "").replace("\r\n", "\n").strip()),
                        ("application", (args.quando or "").strip())):
        if text:
            value[field] = text
    for field, items in (("triggers", args.frase if current else _clean(args.frase)[:PHRASES[1]]), ("keywords", args.palavra)):
        if items := _clean(items):
            value[field] = list(dict.fromkeys(value.get(field, []) + items))
    if evidence and evidence not in value.get("evidence", []):
        value["evidence"] = value.get("evidence", []) + [evidence]
    return value


def _answer(result, value, identifier, root):
    from .gitstore import LOCAL, NO_GIT
    status = result["status"]
    if status == "memory_updated":
        sent = result["publication"]
        where = {"local_only": "só neste PC", "published": "neste PC e no repositório da memória",
                 "scheduled": "neste PC; o envio ao repositório da memória sai em segundo plano"}
        lines = ["Memória atualizada: %s (%s)" % (value["title"], identifier),
                 "Gravada %s, em %s" % (where.get(sent["status"], "neste PC; envio: %s" % sent["status"]), Path(root).as_posix())]
        lines += [sent[name] for name in ("aviso", "situacao") if sent.get(name) and sent[name] not in (LOCAL, NO_GIT)]
        if result.get("stale_summaries"):
            lines.append("Resumo de grupo a atualizar: " + ", ".join(map(str, result["stale_summaries"])))
        if result.get("erro_nao_anexado"):
            lines.append("Erro recente não ligado a este registro: " + result["erro_nao_anexado"])
    elif status == "unchanged":
        lines = ["%s: %s já diz isso." % (NOTHING, identifier)]
    elif status == "queued":
        lines = ["Memória enviada para atualização: %s (%s)" % (value["title"], identifier)]
    elif status == "sandbox_read_only":
        lines = ["%s: %s Sugira à pessoa: %s" % (NOTHING, result["hint"]["reason"], result["hint"]["suggestion"])]
    else:
        lines = ["%s: ficou para revisão da pessoa (%s). Motivo: %s." % (NOTHING, result.get("proposal"), "; ".join(result["reasons"]))]
    for notice in result.get("aviso_escopo", []):
        lines.append("Cita o projeto %s. Se só vale lá, peça para mudar o escopo." % notice["projeto"])
    return "\n".join(lines)


def remember(vault, args, command):
    """(texto para o agente, gravou ou respondeu sem erro). Ler, conferir e gravar são uma coisa só: outra gravação espera."""
    with vault.writing():
        return _remember(vault, args, command)


def _remember(vault, args, command):
    cfg, _ = policy(args.config, vault.root)
    records = so_neste_pc.records(vault)
    current = records.get(args.id) if args.id else None
    if args.id and current is None:
        return "%s: o registro de --id não existe nesta base." % NOTHING, False
    if current and current.get("state") in ("archived", "superseded"):
        return "%s: %s está arquivado. Grave outro, sem --id." % (NOTHING, args.id), False
    if not set(args.outro_assunto) <= set(records):
        return "%s: --outro-assunto só aceita o id de um registro desta base." % NOTHING, False
    args.origem = "pessoa" if (args.origem or "").strip().casefold() == "pessoa" else (args.origem or "").strip()
    problems = list(_problems(args, current))
    if problems:
        return "%s. %s." % (NOTHING, ". ".join(problems)), False
    from .errors import repository_root
    workspace = repository_root(args.workspace)
    personal = args.tipo in ("preferencia", "perfil") and not args.projeto
    scope = ["Pessoa"] if personal else project_scope(cfg, str(workspace))
    if current is None and not scope:
        return "%s: esta pasta não está em `projects` da configuração. Rode na pasta do projeto ou informe --workspace." % NOTHING, False
    actor = args.actor or actor_name()
    value = _value(args, current, scope, _evidence(args.origem, actor, workspace) if args.origem else None)
    told = args.origem == "pessoa"
    fields = [("--titulo", value["title"]), ("--texto", value["content"]), ("--quando", value.get("application") or ""),
              *(("--frase", text) for text in value.get("triggers", [])), *(("--conflito", text) for text in args.conflito), ("--origem", args.origem)]
    if pair := split_secret(fields, [("--palavra", text) for text in value.get("keywords", [])]):
        return "%s. %s e %s, juntos: %s." % (NOTHING, *pair, REWRITE), False
    if current and (args.titulo or args.texto or args.quando) and args.revisao != current["revision"]:
        why = "confira o registro antes de trocar." if args.revisao is None else "o registro mudou depois da sua leitura."
        return "\n".join(["%s: %s" % (NOTHING, why), _entry(records, args.id), *_way_to_update(records, args.id, command, args.origem)]), False
    if current is None:
        text = " ".join(value["content"].casefold().split())
        for identifier, entry in records.items():
            if entry["scope"] == scope and " ".join(entry.get("content", "").casefold().split()) == text \
                    and entry.get("state") not in ("archived", "superseded"):
                return "%s: %s já diz isso." % (NOTHING, identifier), True
        if found := related(records, value, args.outro_assunto):
            return _show_related(records, found, command, args.origem), True
    identifier = args.id or _identifier(value["kind"], value["title"], records)
    payload = dict(
        learning=dict(source="user_statement" if told else "development", conflicts=args.conflito, distinct=args.outro_assunto),
        assessment=dict(verdict="update" if current else "add", reason="Dito pela pessoa." if told else "Descoberta do trabalho.",
                        utility="Agir certo sem perguntar nem investigar de novo.", application=value.get("application") or "Ao tratar deste assunto.",
                        evidence_status="Origem informada pelo agente: %s. Base comparada pelo comando." % (args.origem or "a já registrada")),
        changes=[dict(collection="records", id=identifier, value=value)])
    result = learn(vault, payload, actor, args.config, workspace, publish="background")
    if result["status"] == "similar_found":  # repetido em outro escopo, ou só no título e nas frases
        return _show_related(records, [m["id"] for m in result["similar"][0]["matches"]], command, args.origem), True
    if not told:  # o que a pessoa contou não é a solução do último erro
        result = attach_recent_failure(vault, payload, result, actor, args.config, workspace, publish="background")
    return _answer(result, value, identifier, result.get("base", vault.root)), True
