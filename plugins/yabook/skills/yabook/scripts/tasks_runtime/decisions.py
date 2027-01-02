"""Caixa de decisões: numa lista só, o que espera pela pessoa em todos os chats, nos cards e na fila.

Lê o fim de cada chat desta máquina, os cards, as pastas da fila e, no Git, o trabalho pronto e não publicado. Nenhum
texto de chat vai para o repositório de tarefas; nesta máquina ficam só o horário em que a decisão surgiu e o que a pessoa
fez com ela. A descartada vale em todas as máquinas: `decisoes/<maquina>.jsonl`, somente acréscimo, guarda a chave e a hora. A decisão de um chat sai quando a pessoa responde, quando o agente responde com outro campo ou quando é marcada
como resolvida; a de um card, quando ele é respondido ou concluído. Recado de outra sessão e aviso automático não a tiram.
"""
import datetime
import hashlib
import json
import os
import re
from pathlib import Path

from notices import sem_situacao

from . import authors, conversations, recorded, rounds, tree, unpublished, work_queue, working
from .events import _append, _machine
from .store import atomic_write

try:
    from . import fronts
except ImportError:  # plugins separados: sem a parte de Agentes
    fronts = None

DAYS = 14
MAYBE_DAYS = 3  # a pessoa escreveu no chat, mas pode não ter respondido esta decisão
TEXT = 1200
SHORT = 170
STATE = Path("local", "decisoes.json")
CLOSED = ("concluido", "arquivado")  # colunas do que já saiu do quadro
KEPT = 2000
EARLY = "_antes_do_aviso"  # o registro nasceu de uma marca, antes da primeira volta do aviso
DISCARDED, DISCARDS = "descartada", "decisoes"  # a marca e a pasta dela no repositório de tarefas
MARKS = ("depois", "resolvida", DISCARDED)
TAIL = 4 * 1024 * 1024
FIELD, DECIDES = (re.compile(r"^\s*(?:[-*]\s+)?\*\*\s*(?:%s)\s*:?\s*\*\*\s*:?\s*" % names, re.M | re.I)
                  for names in ("Você decide|Espera você", "Você decide"))
NEXT_FIELD = re.compile(r"^\s*(?:[-*]\s+)?\*\*[^*\n]{2,40}:\s*\*\*|^\s*(?:[-*]\s+)?\*\*[^*\n]{2,40}\*\*\s*:|^#{1,4} ", re.M)
# Vazio só quando é o campo inteiro: lista fechada, sem prefixo.
NOTHING = re.compile(r"^(?:nada(?: (?:por )?(?:agora|enquanto))?|nenhum|nenhuma(?: decisão)?|sem decisão|ninguém|não|-|—)\s*\.?\s*$", re.I)
ADVICE = re.compile(r"\brecomend|\bsugiro\b|\bminha sugestão\b", re.I)
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
STAGE = re.compile(r"^([^·\n]{2,30}) · (?:aguardando você|em andamento)$", re.I)  # próximo passo que só diz a fase do chamado
YOU = ("você", "voce", "ok da pessoa", "a pessoa")
MERGED = re.compile(r"^- (\d{4}-\d\d-\d\d \d\d:\d\d) (.*Integrado no PR.*)$", re.M)  # linha do histórico do card
BRANCH = re.compile(r"\bbranch\s+`?([\w./-]*[-/][\w./-]*\w)")  # só nomes com `-` ou `/`: "branch main" não conta
DRAFT = {"prototipo", "rascunho"}
STAMP = re.compile(r'"timestamp":"([^"]+)"')
AUTOMATIC = re.compile(r'"entrypoint":"([^"]*)"')
_found = {}  # {arquivo: (marca, decisão ou None, até onde leu, o que falta para seguir dali)}
_speeches = {}  # {arquivo: horas em que a pessoa falou, gravadas junto com `_found`}
_kinds = {}  # {arquivo: de onde foi aberto}; o começo do arquivo não muda


def _clean(text):
    """Texto corrido, sem marcas de Markdown, para caber num cartão."""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s*[-*]\s+", "• ", re.sub(r"\*{2,3}|`{1,3}", "", text), flags=re.M)
    return re.sub(r"\n{2,}", "\n", text).strip()


def _clip(text):
    return text if len(text) <= TEXT else text[:TEXT].rsplit(" ", 1)[0] + "…"


def _short(text):
    """A pergunta em uma frase, para o cartão: a última que pergunta algo ou, sem nenhuma, a primeira."""
    sentences = [part.strip("• ").strip() for part in SENTENCE.split(text) if part.strip("• ").strip()]
    asked = [part for part in sentences if part.endswith("?")]
    found = (asked or sentences or [""])[-1 if asked else 0]
    found = re.sub(r"^(?:\d+[.)]|Próxima etapa:|Proposta:)\s+", "", found)
    found = found[:1].upper() + found[1:]
    return found if len(found) <= SHORT else found[:SHORT].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _split(text, near=""):
    """(pergunta, recomendação). Só vale a frase que está na pergunta ou no parágrafo logo antes dela: uma
    recomendação de outro assunto seria pior que nenhuma. Com mais de uma pergunta, o texto fica inteiro."""
    text = _clean(text or "")
    for source in (text, _clean(near)):
        for sentence in SENTENCE.split(source):
            if not ADVICE.search(sentence) or sentence.rstrip().endswith("?"):
                continue
            if source is not text:
                return text, sentence.strip("• ").strip()
            rest = re.sub(r"\s*\n\s*(?=\n|$)", "", text.replace(sentence, "", 1)).strip()
            if text.count("?") > 1 or not re.search(r"\w{3}", rest):
                return text, ""
            return rest, sentence.strip("• ").strip()
    return text, ""


def _advice(text):
    """A primeira frase que recomenda algo, para quando a pergunta está noutro trecho."""
    found = (part.strip("• ").strip() for part in SENTENCE.split(_clean(text or "")))
    return next((part for part in found if ADVICE.search(part) and not part.endswith("?")), "")


def _text(text):
    return _clip(text[:1].upper() + text[1:])


def filled(message, names=FIELD):
    """O que a resposta escreveu no campo; vazio quando ele falta ou diz "nada"."""
    found = []
    for field in names.finditer(message or ""):  # "Você decide: nada" não apaga o "Espera você" preenchido (#995)
        rest = message[field.end():]
        end = NEXT_FIELD.search(rest)
        asked = rest[:end.start() if end else len(rest)].strip()
        rows = [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in asked.splitlines() if line.strip().startswith("|")]
        if rows:  # cada linha da tabela vira uma frase; cabeçalho e traços ficam de fora
            asked = "\n".join([line for line in asked.splitlines() if not line.strip().startswith("|")]
                              + [": ".join(row[:2]) for row in rows[1:] if not set("".join(row)) <= set("-: ")]).strip()
        if asked and not NOTHING.match(_clean(asked)):
            found.append(asked)
    return "\n".join(dict.fromkeys(found))


def decision(message):
    """{texto, recomendacao} do que a resposta deixou para a pessoa, ou None.

    Vale o campo "Você decide" do cartão e a pergunta que fecha a resposta em parágrafo próprio. Quando os dois vêm
    juntos, o texto é só a pergunta e o campo serve para a recomendação; `antes` guarda o texto dos dois colados, de
    onde sai a chave, para não reabrir o que a pessoa já marcou.
    """
    message = sem_situacao(message or "")
    asked = filled(message)
    parts = re.split(r"\n\s*\n", (message or "").strip())
    last = parts[-1].strip()
    closing = last if last.endswith("?") and not FIELD.search(last) else ""
    if not asked and not closing:
        return None
    text, advice = _split("\n".join(part for part in (asked, closing) if part), parts[-2] if closing and not asked and len(parts) > 1 else "")
    if not (asked and closing) or NEXT_FIELD.search(closing):
        return dict(texto=_text(text), recomendacao=_clip(advice))
    own, tip = _split(closing)
    body = asked.replace(closing, "").strip()  # o campo pode ir até o fim e levar a pergunta junto
    tip = (_advice(body) if body.count("?") <= 1 else "") or tip
    return dict(texto=_text(own), recomendacao=_clip(tip), antes=_text(text))


def _typed(item):
    """A linha é fala da pessoa, marcada pelo Claude. Recado de outra sessão e aviso automático não trazem a marca."""
    origin = (item.get("attachment") or {}).get("origin") if item.get("type") == "attachment" else item.get("origin")
    return isinstance(origin, dict) and origin.get("kind") == "human"


def _opens(item):
    """A linha abre uma rodada. Resultado de ferramenta e retorno de hook não trazem a origem."""
    return item.get("type") == "user" and isinstance(item.get("origin"), dict)


INTERRUPTED = "[Request interrupted by user"  # também a variante "for tool use" (#995)
STOPPED_CHAT = "Você parou o chat; falta dizer o próximo passo"


def _interrupted(message):
    content = message.get("content")
    blocks = content if isinstance(content, list) else [dict(type="text", text=content or "")]
    return any(isinstance(block, dict) and str(block.get("text") or "").startswith(INTERRUPTED) for block in blocks)


def _chat(path):
    """Decisão que o chat deixou e a pessoa ainda não respondeu."""
    try:
        stat = path.stat()
    except OSError:
        return None
    mark = stat.st_mtime_ns, stat.st_size
    known = _found.get(path)
    if known and known[0] == mark:
        return known[1]
    try:
        rows, place, continued = rounds._grown(path, known and known[2], TAIL)
        marked = any('"origin":{' in row for row in rows)  # o histórico antigo não diz quem falou
        if continued and marked and not known[3][-1]:  # a primeira marca muda como se lê o que veio antes dela
            rows, place, continued = rounds._grown(path, None, TAIL)
    except OSError:
        return known and known[1]
    if continued:
        found, asking, stopped, first, turn, speeches, marked = known[3]
        found, speeches = found and dict(found), list(speeches)  # quem recebeu os anteriores ainda pode estar lendo
    else:
        found, asking, stopped, first = None, None, None, None  # first: a pergunta com "?" ainda sem resposta
        speeches = []
        turn = None  # começo da rodada: a fala da pessoa, o recado ou o aviso que a abriu
        if stat.st_size > TAIL:  # o que veio antes do trecho lido pode ter uma fala: o começo dele conta como uma
            speeches += [stamp.group(1) for stamp in map(STAMP.search, rows) if stamp][:1]
    for row in rows:
        if '"type":"user"' not in row and '"type":"assistant"' not in row and '"queued_command"' not in row:
            continue
        try:
            item = json.loads(row)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("isSidechain"):
            continue
        message = item.get("message") if isinstance(item.get("message"), dict) else {}
        blocks = [block for block in message.get("content") or [] if isinstance(block, dict)]
        if item.get("type") in ("user", "assistant") and not item.get("isMeta") and rounds.automatic(item) != "aviso":  # só vale se for a última mensagem; reabrir o chat não conta
            stopped = item.get("timestamp") if item["type"] == "user" and _interrupted(message) else None
        if _opens(item):
            turn = item.get("timestamp")
            if found:
                found.setdefault("ate", turn)
        if item.get("type") == "assistant":
            question = next((block for block in blocks if block.get("type") == "tool_use" and block.get("name") in conversations.ASKING), None)
            if question:
                asking = question.get("id")
                found = dict(texto=_clip(_clean(conversations._question(question))), recomendacao="", ts=item.get("timestamp"))
            elif message.get("stop_reason") in ("end_turn", "stop_sequence"):
                text = "\n\n".join(block["text"].strip() for block in blocks if block.get("type") == "text" and block.get("text") and isinstance(block["text"], str))
                left = decision(text)
                if text:  # o raciocínio da mesma resposta vem em outra linha, sem texto
                    found = dict(left, ts=item.get("timestamp"), de=turn) if left else None if FIELD.search(text) else found
                    if not found:
                        first = None
        elif conversations._person(item) and (not marked or _typed(item)) or any(asking and block.get("tool_use_id") == asking for block in blocks):
            found = asking = first = None
            speeches.append(item.get("timestamp"))
        if found and "?" in found["texto"]:
            first = first or dict(texto=found["texto"], ts=found["ts"])
        elif found and first:  # o agente só lembrou: a tela pode mostrar o que foi perguntado
            found["original"] = first
    state = found, asking, stopped, first, turn, speeches, marked
    if stopped:
        found = dict(texto=STOPPED_CHAT, recomendacao="", ts=stopped, espera="interrompido")
    _speeches[path] = speeches
    _found[path] = mark, found, place, state
    return found


def _spoke(paths, after, before):
    """A pessoa falou no chat entre os dois horários. Recado de outra sessão, aviso automático e retorno de ferramenta não contam;
    a resposta dela a uma pergunta de escolha conta. Na dúvida, sim: a pergunta aparece."""
    after, before = rounds._moment(after), rounds._moment(before)
    for path in paths:
        _chat(path)
        if any(moment and after < moment <= before for moment in map(rounds._moment, _speeches.get(path, ()))):
            return True
    return False


def _entry(path):
    """De onde o chat foi aberto. `sdk…` é execução sem pessoa (`claude -p`): duelo, teste ou trabalho da fila."""
    if path in _kinds:
        return _kinds[path]
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for _, row in zip(range(40), handle):
                entry = AUTOMATIC.search(row)
                if entry:
                    _kinds[path] = entry.group(1)
                    return _kinds[path]
    except OSError:
        pass
    return ""


_app_folders = conversations.agents.app_folders


def app_chats(texts=None):
    """{conversa: registro} dos chats do aplicativo Claude: título, id que abre o chat e se fica de fora.

    Fica de fora o arquivado, o fork, que repete as perguntas do original, e o histórico que o chat já deixou para trás.
    Em `texts`, se vier, ficam os textos lidos, para quem ainda precisa procurar neles.
    """
    found = {}
    for path, raw in conversations.agents.app_records(_app_folders()):
        if texts is not None:
            texts.append(raw)
        data = json.loads(raw)
        if isinstance(data, dict) and data.get("cliSessionId"):
            conversation = str(data["cliSessionId"]).lower()
            known = found.get(conversation) or {}
            ids = (*known.get("ids", ()), path.stem)
            if known and not known.get("fora") and (known.get("ativo") or 0) > (data.get("lastActivityAt") or 0):
                known["ids"] = ids  # o mesmo chat em dois registros: vale o usado por último
                continue
            found[conversation] = dict(ids=ids, id=path.stem, titulo=data.get("title"), ativo=data.get("lastActivityAt") or 0,
                                                            pasta=data.get("originCwd") or data.get("cwd"), branches=data.get("workedBranches") or (),
                                                            fora=bool(data.get("isArchived") or data.get("forkedFromSessionId")),
                                                            fork=bool(data.get("forkedFromSessionId")),
                                                            pai=(data.get("spawnedFrom") or {}).get("sessionId") or data.get("displayParentSessionId"))
            for old in data.get("priorCliSessionIds") or ():
                if isinstance(old, str) and (old.lower() not in found or found[old.lower()].get("fork") and not data.get("forkedFromSessionId")):
                    found[old.lower()] = dict(fora=True, fork=bool(data.get("forkedFromSessionId")), atual=str(data["cliSessionId"]).lower())
    return found


def _key(*parts):
    """Muda quando a pergunta muda: a mesma pessoa pode dar por resolvida uma e receber outra do mesmo chat."""
    return hashlib.sha256("\0".join(str(part) for part in parts).encode()).hexdigest()[:16]


def _link(record):
    return "claude://code/continue?session=" + record["id"] if record.get("id") else None


def _owners(store):
    found = {}
    for agent in conversations.agents.all_agents(store):
        if agent.get("estado") != "mesclado":
            found.update({(chat.get("provedor"), chat.get("conversa")): agent for chat in agent.get("chats", [])})
    return found


def _shown(path, record, since):
    """O chat entra nas Decisões: não é arquivado, fork, histórico trocado, apagado no aplicativo nem `claude -p`."""
    try:
        if record.get("fora") or path.stat().st_mtime < since.timestamp():
            return False
        entry = _entry(path)
    except OSError:
        return False
    return not (entry.startswith("sdk") or entry == "claude-desktop" and not record)  # sem registro: apagado no aplicativo


def _chats(store, index, since, app, owners, files):
    from chat_title import chat_titles
    for conversation, path in files.items():
        record = app.get(conversation) or {}
        if not _shown(path, record, since):
            continue
        left = _chat(path)
        moment = rounds._moment(left["ts"]) if left and left.get("ts") else None
        if not moment or moment < since:
            continue
        task = conversations._task(store, index, conversation, owners) or {}
        titles = chat_titles(path)
        kind = left.get("espera")  # a interrupção tem sempre o mesmo texto: a hora separa uma da outra
        extra = dict(espera=kind) if kind else {}
        if original := left.get("original"):
            extra["original"] = dict(texto=original["texto"], em=rounds._moment(original["ts"]).astimezone().isoformat(timespec="seconds"))
        yield dict(**extra, rodada=(left.get("de"), left.get("ate")), antes=left.get("antes") or left["texto"], espera_desde=left["ts"], chave=_key("chat", conversation, left.get("antes") or left["texto"], *([left["ts"]] if kind else [])), origem="chat", texto=left["texto"], recomendacao=left["recomendacao"],
                   em=moment.astimezone().isoformat(timespec="seconds"), chat=dict(agente="claude", conversa=conversation),
                   nome=titles.get("custom") or record.get("titulo") or titles.get("ai") or "Conversa sem nome",
                   link=_link(record), tarefa=task.get("id"))


def _recorded(store, cfg, index, now, since, app, owners, files, people):
    """({conversa: decisões gravadas sem fala da pessoa depois, com as retiradas}, as que vão para a tela).

    Com fala depois, `mensagem_em` diz a hora: a decisão sai da fila e fica alguns dias entre as talvez resolvidas."""
    from chat_title import chat_titles
    known, shown = {}, []
    try:
        items = recorded.load(store)["itens"] if cfg.get("decisoes_gravadas") else []
    except (OSError, ValueError):  # a tela segue com a leitura do chat
        items = []
    today = conversations.agents.current_conversations([item["conversa"] for item in items])
    latest = {(today.get(item["conversa"], item["conversa"]), item["pergunta"]): item["id"] for item in items}  # a última gravação vale
    for item in items:
        conversation = today.get(item["conversa"], item["conversa"])
        if latest[conversation, item["pergunta"]] != item["id"]:
            continue
        path, record = files.get(conversation.lower()), app.get(conversation.lower()) or {}
        if not path or rounds._moment(item["gravada"]) < since or not _shown(path, record, since):
            continue
        agent = owners.get(("claude", conversation)) or next(  # id novo que ainda não foi ligado ao agente
            filter(None, (owners.get(("claude", old)) for old in conversations.agents._earlier_conversations(conversation))), None)
        face = people.get(conversations.agents.reference(agent)) if agent else None
        if not recorded.listed(cfg, face and face["nome"]):
            continue
        old = files.get(item["conversa"].lower(), path)  # ela pode ter respondido antes de o chat mudar de id
        spoke = recorded.answered(old, item) or recorded.answered(path, item)
        if not spoke:
            known.setdefault(conversation.lower(), []).append(item)
        if item.get("encerrada") or spoke and now - spoke > datetime.timedelta(days=MAYBE_DAYS):
            continue
        titles, when = chat_titles(path), rounds._moment(item["gravada"]).isoformat(timespec="seconds")
        extra = dict(mensagem_em=spoke.astimezone().isoformat(timespec="seconds")) if spoke else {}
        shown.append(dict(**extra, chave=item["id"], origem="chat", campos={key: item.get(key) for key in recorded.FIELDS}, texto=item["pergunta"],
                          recomendacao=item["recomendacao"], em=when, espera_desde=item["gravada"], prazo=item.get("prazo"),
                          chat=dict(agente="claude", conversa=conversation), link=_link(record),
                          nome=titles.get("custom") or record.get("titulo") or titles.get("ai") or "Conversa sem nome",
                          tarefa=item.get("tarefa") or (conversations._task(store, index, conversation, owners) or {}).get("id")))
    return known, shown


def _repeats(item, known):
    """A pergunta do chat é uma decisão gravada: o texto é o mesmo, ou a gravação foi feita na rodada dessa resposta."""
    start, end = map(rounds._moment, item["rodada"])
    asked = rounds._moment(item["espera_desde"])
    for entry in known.get(item["chat"]["conversa"].lower(), ()):
        when = rounds._moment(entry["gravada"])
        if entry.get("encerrada"):  # retirada: só ela sai, e volta se o agente perguntar de novo depois
            asks = [part for part in SENTENCE.split(item["antes"]) if part.endswith("?")]
            if rounds._moment(entry["encerrada"]) >= asked and recorded.same(entry["pergunta"], item["antes"]) and all(recorded.same(entry["pergunta"], part) for part in asks):
                return True
            continue
        if recorded.same(entry["pergunta"], item["antes"]) or not item.get("espera") and start and start <= when and (not end or when < end):
            return True
    return False


def _cards(index, app):
    for task in index.values():
        if task.get("coluna") in CLOSED or task.get("arquivada"):
            continue
        about = index.get(task.get("sobre")) or {}
        if task.get("tipo") == "pergunta":
            if task.get("resposta") or not str(task.get("destinatario") or "Você").lower().startswith(YOU):
                continue
            text, name = task["titulo"], about.get("titulo") or "Pergunta sem tarefa"
        elif str(task.get("aguardando") or "").lower().startswith(YOU):
            text, name = task.get("proximo_passo") or "Aguardando " + task["aguardando"], task["titulo"]
            if stage := STAGE.match(text.strip()):
                text = "Espera por você na fase %s." % stage.group(1)
        else:
            continue
        asked, advice = _split(text)
        who = task.get("perguntado_por") or {}  # sem o registro, o autor fica em branco: não há chute
        chat = dict(agente=who.get("provedor"), conversa=who["conversa"]) if who.get("conversa") else None
        yield dict(chave=_key("card", task["id"], text), origem="card", texto=_clip(asked), recomendacao=_clip(advice), nome=name,
                   em=task.get("enviada_em") or task.get("atualizada") or task.get("criada"), chat=chat,
                   link=_link(app.get(who.get("conversa")) or {}), autor=who.get("agente"), tarefa=task["id"])


def _jobs(cfg):
    """(id, título, card, pergunta, horário) do que a fila deixou."""
    options = working.options(cfg)
    folders = {Path(folder) for folder in options["filas"]} if options["ligado"] else set()
    for folder in sorted(folders | {work_queue.folder(cfg)}):
        if (folder / "situacao.json").is_file():
            for job in work_queue.overview(folder)["trabalhos"]:
                if job.get("situacao") == "espera ok" and job.get("detalhe"):
                    yield job["id"], job.get("titulo"), job.get("card"), job["detalhe"], job.get("fim")
            continue
        try:
            items = json.loads((folder / "itens.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for item in items if isinstance(items, list) else ():
            if not isinstance(item, dict) or not item.get("id"):
                continue
            result = work_queue._read(folder / "resultados" / (str(item["id"]) + ".json")) or {}
            state = work_queue._read(folder / "estado" / (str(item["id"]) + ".json")) or {}
            if isinstance(result.get("pergunta"), str) and result["pergunta"].strip():
                yield item["id"], item.get("titulo"), item.get("card"), result["pergunta"], state.get("fim")


def _queue(cfg, index):
    numbers = {str(task.get("numero")): task for task in index.values() if task.get("numero")}
    for identifier, title, card, question, end in _jobs(cfg):
        task = numbers.get(str(card or "").lstrip("@")) or {}
        if task.get("coluna") in CLOSED or NOTHING.match(question.strip()):
            continue
        asked, advice = _split(question)
        yield dict(chave=_key("fila", identifier, question), origem="fila", texto=_clip(asked), recomendacao=_clip(advice),
                   nome=str(title or identifier), em=end, chat=None, link=None, tarefa=task.get("id"))


def state(store):
    """{decisão: {visto, marca}} desta máquina; None quando ainda não há registro.

    Arquivo que existe e não pôde ser lido levanta o erro: gravar por cima apagaria todas as marcas."""
    try:
        data = json.loads((store.root / STATE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(data, dict):
        raise ValueError("Registro das decisões ilegível: " + str(store.root / STATE))
    return data


def save_state(store, data):
    path = store.root / STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(dict(list(data.items())[-KEPT:]), ensure_ascii=False))


def _latest(store):
    """{decisão: a linha mais nova dela}, de todas as máquinas, também a de quem voltou."""
    rows = [(rounds._moment(item["ts"]), str(item.get("marca") or ""), item) for path in (store.root / DISCARDS).glob("*.jsonl")
            for item in rounds._records(path, None) if isinstance(item.get("chave"), str)]
    return {item["chave"]: item for _, _, item in sorted((row for row in rows if row[0]), key=lambda row: row[:2])}


def discarded(store, latest=None):
    """{decisão: hora em que foi descartada}, de todas as máquinas."""
    return {key: item["em"] if rounds._moment(item.get("em")) else item["ts"]
            for key, item in (_latest(store) if latest is None else latest).items() if item.get("marca") == DISCARDED}


def _discard(store, machine, keys, mark):
    """Cada máquina só acrescenta no próprio arquivo: as duas marcam ao mesmo tempo sem conflito.

    `ts` põe as linhas em ordem e passa sempre da última, mesmo que o relógio de quem a gravou esteja adiantado; nesse caso,
    `em` guarda a hora daqui."""
    now, latest, rows = datetime.datetime.now().astimezone(), _latest(store), []
    for key in keys:
        last = rounds._moment(latest[key]["ts"]) if key in latest else None
        late = last is not None and last >= now
        when = last + datetime.timedelta(microseconds=1) if late else now
        rows.append(dict(ts=when.isoformat(timespec="microseconds"), chave=key, marca=mark, **(dict(em=now.isoformat(timespec="microseconds")) if late else {})))
    _append(store.root / DISCARDS / (_machine(machine) + ".jsonl"), *rows)


def handle(store, body, by="tela", machine=None):
    """Deixa para depois, resolve, descarta ou traz de volta, uma (`chave`) ou várias (`chaves`), com quem marcou e quando.

    "Depois" e "resolvida" valem nesta máquina, em qualquer navegador; "descartada", em todas. Trazer de volta uma descartada
    devolve a marca que ela tinha antes, em `marcas`."""
    body = body if isinstance(body, dict) else {}
    keys, mark = body.get("chaves", [body.get("chave")]), body.get("marca")
    if not isinstance(keys, list) or not keys or not all(isinstance(key, str) and re.fullmatch(r"[0-9a-f]{16}", key) for key in keys) or mark not in (None, *MARKS):
        raise ValueError("Ação de decisão inválida")
    marks, when = {}, datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    with store.lock():
        data, gone = state(store), discarded(store)
        if data is None:
            data = {EARLY: {}}
        for key in dict.fromkeys(keys):
            entry = data.pop(key, None) or dict(visto=when)
            if mark != DISCARDED and not (mark is None and key in gone):
                for field in ("marca", "por", "quando"):
                    entry.pop(field, None)
                if mark:
                    entry.update(marca=mark, por=by, quando=when)
            data[key] = entry
            marks[key] = mark or entry.get("marca")
        save_state(store, data)
        if changed := [key for key in marks if (key in gone) != (mark == DISCARDED)]:
            _discard(store, machine, changed, DISCARDED if mark == DISCARDED else None)
    return dict(chave=keys[0], marca=marks[keys[0]], marcas=marks)


def _marks(store):
    """Para mostrar: sem leitura, a tela segue sem as marcas e nada é gravado."""
    try:
        return state(store) or {}
    except (OSError, ValueError):
        return {}


def _forget(store, key):
    with store.lock():
        try:
            data = state(store) or {}
        except (OSError, ValueError):
            return
        if data.pop(key, None) is not None:
            save_state(store, data)


def _reopen(store, machine, key, dropped):
    """A espera recomeçou depois do descarte: a decisão volta, e o aviso a trata como nova, uma vez só."""
    try:
        with store.lock():
            if discarded(store).get(key) != dropped:  # outra leitura já a trouxe, ou a pessoa descartou de novo
                return
            _discard(store, machine, [key], None)
    except OSError:  # a tela já a mostra; a próxima leitura tenta de novo
        return
    _forget(store, key)


def _newer(asked, marked):
    """A mesma pergunta voltou depois da marca: é uma decisão nova."""
    asked, marked = rounds._moment(asked), rounds._moment(marked)
    return bool(asked and marked and asked > marked)


def _repository(ref):
    """Nome do repositório de `dono/repo#n` ou da URL de uma issue."""
    return re.split(r"#|/issues/", ref)[0].rstrip("/").rsplit("/", 1)[-1].lower()


def _task_of(branch, index, repositories=()):
    """Card da branch: pela issue ou pelo card do número no começo do nome, depois da `/`, ou pelo nome escrito no próximo passo ou na descrição."""
    tasks = [task for task in index.values() if task.get("coluna") not in CLOSED and not task.get("arquivada")]
    number = re.match(r"(\d+)-", branch.rsplit("/", 1)[-1])
    whole = re.compile(r"(?<![\w/-])%s(?![\w-])" % re.escape(branch))
    issues = lambda task: [str(ref) for ref in (task.get("issue") if isinstance(task.get("issue"), list) else [task.get("issue")]) if ref]
    wanted = {name.lower() for name in repositories}
    # O número só vale no mesmo repositório: a issue 12 de outro projeto não é desta branch.
    here = lambda task: [ref for ref in issues(task) if not wanted or _repository(ref) in wanted]
    checks = [lambda task: number and any(re.search(r"(?:#|/issues/)%s$" % number.group(1), ref) for ref in here(task)),
              lambda task: number and str(task.get("numero")) == number.group(1) and (here(task) or not issues(task))]
    if re.search(r"[-/]", branch):  # nome de uma palavra só apareceria em qualquer texto
        checks += [lambda task: whole.search(str(task.get("proximo_passo") or "")), lambda task: whole.search(str(task.get("descricao") or ""))]
    for check in checks:
        found = [task for task in tasks if check(task)]
        if len(found) == 1:
            return found[0]
    return {}


def _integrated(name, moment, bodies):
    """Um card que cita a branch registrou PR integrado depois do último commit dela.

    A linha do PR que não diz a branch só vale no card de uma branch só: com duas, ela pode ser da outra."""
    last = datetime.datetime.fromtimestamp(moment).strftime("%Y-%m-%d %H:%M")
    cited = re.compile(r"(?<![\w/-])%s(?![\w-])" % re.escape(name))
    for body in bodies:
        if not cited.search(body):
            continue
        alone = not set(BRANCH.findall(body)) - {name}
        if any(when >= last and (cited.search(line) or alone and not BRANCH.search(line)) for when, line in MERGED.findall(body)):
            return True
    return False


def _ready(app, since, index, root, pending, wait):
    """Trabalho que um agente terminou e ainda não entrou na branch principal."""
    bodies = []
    for identifier in index:
        try:
            body = (root / "tarefas" / (identifier + ".md")).read_text(encoding="utf-8")
        except OSError:
            continue
        if MERGED.search(body):
            bodies.append(body)
    records = {key: record for key, record in app.items() if record.get("pasta") and record["ativo"] / 1000 >= since.timestamp()}

    def delivery(item):  # o nome que aparece; protótipo e rascunho não são entrega para aprovar
        return min((name for name in item["nomes"] if not DRAFT.intersection(re.split(r"[-/]", name))), key=len, default=None)

    def left_out(item):  # sem nome que sirva, ou já integrada segundo o card
        name = delivery(item)
        return not name or _integrated(name, item["em"], bodies)

    items = unpublished.overview((record["pasta"] for record in records.values()), wait=wait,
                                 memory=root / "local" / "entregues.json", skip=left_out)
    if items is None:
        pending.append(True)  # o Git ainda está conferindo
    for item in items or ():
        if left_out(item):  # o que o card registrou depois da leitura guardada
            continue
        name = delivery(item)
        mine = [(record["ativo"], key) for key, record in records.items() if name in record["branches"] and not record["fora"]]
        # Quem gravou o commit; sem achar, o último chat que o aplicativo ligou à branch.
        chat = authors.chat(app, (item["assunto"], " commit"), item["em"]) or (max(mine)[1] if mine else None)
        record = app.get(chat) or {}
        subject = re.sub(r"^\w+(?:\([^)]*\))?!?:\s*", "", item["assunto"])
        task = _task_of(name, index, item.get("repositorios") or (item["repositorio"],))
        yield dict(chave=_key("entrega", item["repositorio"], name), origem="entrega", repositorio=item["repositorio"], recomendacao="", tarefa=task.get("id"),
                   resumo=_short(subject), texto="%s\nBranch %s." % (_short(subject), name),
                   em=datetime.datetime.fromtimestamp(item["em"]).astimezone().isoformat(timespec="seconds"), nome=record.get("titulo") or item["repositorio"],
                   chat=dict(agente="claude", conversa=chat) if chat else None, link=_link(record))


def _waiting(store, index, app, files, since, owners):
    """Pedidos de permissão abertos (#995), com os mesmos filtros dos chats."""
    from chat_title import chat_titles
    from . import waiting
    for conversation, path, item in waiting.pending(store, files):
        record = app.get(conversation.lower()) or {}
        if not _shown(path, record, since):
            continue
        titles = chat_titles(path)
        yield dict(chave=_key("espera", conversation, item["desde"]), origem="chat", espera="permissao", espera_desde=item["desde"],
                   texto=waiting.text(item["ferramenta"]), recomendacao="", em=item["desde"], link=_link(record),
                   tarefa=(conversations._task(store, index, conversation, owners) or {}).get("id"),
                   nome=titles.get("custom") or record.get("titulo") or titles.get("ai") or "Conversa sem nome",
                   chat=dict(agente="claude", conversa=conversation))


def visible(data, hidden):
    """A leitura sem o que é dos cards em `hidden`: tela, menu, painel e aviso contam a mesma lista."""
    fronts_ = {key: dict(value, cards=[card for card in value["cards"] if card.get("id") not in hidden]) for key, value in data.get("andando", {}).items()}
    return dict(data, andando={key: value for key, value in fronts_.items() if value["cards"]},
                **{name: [item for item in data[name] if item["tarefa"] not in hidden] for name in ("decisoes", "talvez_resolvidas") if name in data})


def overview(store, cfg, now=None, wait=True, entregas=True):
    from chat_title import plain_title
    from . import waiting
    from .company import blocked_cards
    now = now or datetime.datetime.now().astimezone()
    index = tree.index_of(store.view())
    found, seen, kept, texts = [], {}, {}, []  # texts: os registros do aplicativo, como app_chats leu
    since, app, owners = now - datetime.timedelta(days=DAYS), app_chats(texts), _owners(store)
    people, cards = fronts.identities(store) if fronts else ({}, {})
    files = conversations._files()
    written, shown = _recorded(store, cfg, index, now, since, app, owners, files, people)
    chats = [item for item in _chats(store, index, since, app, owners, files) if not _repeats(item, written)]
    # O agente perguntou de novo no chat, sem regravar: vale a da fila.
    shown = [item for item in shown if "mensagem_em" not in item or not any(
        chat["chat"]["conversa"].lower() == item["chat"]["conversa"].lower() and recorded.same(item["texto"], chat["antes"]) for chat in chats)]
    latest = _latest(store)

    def earlier(conversation):  # os ids que o mesmo chat já usou
        return conversations.agents._earlier_conversations(conversation, texts)  # os registros que app_chats já leu

    for item in chats:
        if latest and item["chave"] not in latest and not item.get("espera"):  # descartada antes de o aplicativo trocar o id: segue com a chave de lá
            keys = (_key("chat", old.lower(), item["antes"]) for old in earlier(item["chat"]["conversa"]))
            item["chave"] = next((key for key in keys if key in latest), item["chave"])
        del item["rodada"], item["antes"]  # só serviam para comparar
    coordinator = waiting.coordinators(store, owners, cards)
    pending = []
    ready = list(_ready(app, since, index, store.root, pending, wait)) if entregas else []  # sem elas, o Git não é lido
    known, gone = _marks(store), discarded(store, latest)
    for item in [*shown, *chats, *_waiting(store, index, app, files, since, owners), *_cards(index, app), *ready, *_queue(cfg, index)]:
        same = item["tarefa"], item.get("repositorio"), re.sub(r"\W+", " ", item["texto"]).lower()
        conversation = (item["chat"] or {}).get("conversa")
        task = index.get(item["tarefa"]) or {}
        agent = owners.get((item["chat"]["agente"], item["chat"]["conversa"])) if item["chat"] else None
        if item["chat"] and not agent and item["chat"]["agente"] == "claude":  # id novo que ainda não foi ligado ao agente
            agent = next(filter(None, (owners.get(("claude", old)) for old in earlier(conversation))), None)
        # Sem agente, o título do chat ainda diz se é o Orquestrador; chat com agente não herda a frente do card.
        # `nome` ainda é o título inteiro, do aplicativo ou do histórico (terminal e VS Code não têm registro no aplicativo).
        who = authors.identity(people, agent, dict(titulo=item["nome"])) if item["chat"] else None
        # Da equipe: o chat de um agente ligado a uma frente, ou o Orquestrador; e o que veio de card de uma frente (a
        # pergunta vale a frente do card de que trata), seja quem for que perguntou. O chat avulso não entra por causa do
        # card em que trabalha.
        card_front = cards.get(item["tarefa"]) or cards.get(task.get("sobre"))
        of_card = item["origem"] == "card" or not item["chat"]
        team = bool(who) or of_card and bool(card_front)
        # Perguntas iguais de chats diferentes são duas; só repete quem é do mesmo chat ou não diz de qual é. Espera não some.
        if item["tarefa"] and same in seen and not item.get("espera") and (not conversation or {conversation, None} & seen[same]):
            if team:  # a repetida que sai era da equipe: a que fica também é
                kept[same].update(equipe=True, frente=kept[same]["frente"] or who or card_front)
            continue
        seen.setdefault(same, set()).add(conversation)
        front = who or (card_front if of_card or not agent else None)  # com autor sem frente, não empresta a do card
        if item["origem"] == "chat" and not item.get("coordenador") and item["chat"] and "campos" not in item:  # quem responde a pergunta do chat; a gravada é da pessoa
            item["coordenador"] = coordinator(conversation, item["tarefa"])
        item["nome"] = plain_title(item["nome"])
        entry = known.get(item["chave"]) or {}
        # Card: a espera recomeçou depois da marca. Os outros: resposta, commit ou trabalho mais novo que ela.
        asked_at = task.get("aguardando_em") if item["origem"] == "card" else item["em"]
        if entry.get("marca") and _newer(asked_at, entry.get("quando")):
            _forget(store, item["chave"])  # sem o registro, o aviso também a trata como nova
            entry = {}
        dropped = gone.get(item["chave"])
        # O card que voltou a esperar e a branch com commit novo reaparecem. A pergunta do chat, só se a pessoa falou lá depois
        # do descarte e antes de ela vir: o chat que apenas repetiu a pergunta não a traz de volta.
        asked = item["espera_desde"] if item["origem"] == "chat" else asked_at
        if dropped and _newer(asked, dropped) and (item["origem"] != "chat" or _spoke(
                [files[old.lower()] for old in (conversation, *earlier(conversation)) if old.lower() in files], dropped, asked)):
            _reopen(store, cfg.get("machine"), item["chave"], dropped)
            dropped, entry = None, {}
        # O horário do card muda a cada edição: vale a primeira vez em que a decisão foi vista.
        item["em"] = min(filter(None, (item["em"], entry.get("visto"))), key=lambda ts: rounds._moment(ts) or now, default=None)
        kept[same] = dict(item, prazo=item.get("prazo") or task.get("prazo"), marca=DISCARDED if dropped else entry.get("marca"), frente=front, equipe=team, resumo=item.get("resumo") or _short(item["texto"]), numero=task.get("numero"), tarefa_titulo=task.get("titulo"))
        found.append(kept[same])
    found.sort(key=lambda item: str(item["em"] or ""), reverse=True)
    data = dict(decisoes=[item for item in found if "mensagem_em" not in item],
                talvez_resolvidas=[item for item in found if "mensagem_em" in item and item["marca"] not in ("resolvida", DISCARDED)],
                andando=fronts.working(store, now) if fronts else {}, conferindo=bool(pending))
    return visible(data, blocked_cards(store, cfg))


def answer(store, cfg, items, key):
    """A resposta inteira do agente na rodada da decisão, lida da conversa só neste pedido."""
    from .company import Company
    item = next((item for item in items if item["chave"] == key), None)
    path = conversations._files().get((((item or {}).get("chat") or {}).get("conversa") or "").lower())
    if not path or not item.get("espera_desde"):
        raise KeyError("Esta decisão não tem conversa neste computador")
    when, texts = rounds._moment(item["espera_desde"]), []
    for row in rounds._lines(path, None):
        if '"type":"user"' not in row and '"type":"assistant"' not in row:
            continue
        try:
            line = json.loads(row)
        except ValueError:
            continue
        if not isinstance(line, dict) or line.get("isSidechain"):
            continue
        if _opens(line):
            if (rounds._moment(line.get("timestamp")) or when) > when:
                break
            texts = []
        message = line.get("message") if isinstance(line.get("message"), dict) else {}
        if line.get("type") == "assistant" and message.get("stop_reason") in ("end_turn", "stop_sequence"):
            texts += [block["text"].strip() for block in message.get("content") or []
                      if isinstance(block, dict) and block.get("type") == "text" and block.get("text")]
    if not texts:
        raise KeyError("O agente ainda não terminou esta resposta")
    text, company = "\n\n".join(texts), Company(tree.index_of(store.view()), store.terms, cfg.get("machine"))
    if company.card(item["tarefa"]) or company.text(text, item["texto"], item.get("nome"), item.get("tarefa_titulo"), *(item.get("campos") or {}).values()):
        raise KeyError("Conteúdo da empresa: abra no computador do trabalho")
    return dict(chave=key, texto=text, espera_desde=item["espera_desde"])  # a mesma chave volta em pergunta repetida: a tela compara a hora
