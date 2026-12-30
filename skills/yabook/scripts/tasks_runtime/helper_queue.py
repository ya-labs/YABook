"""Fila dos ajudantes (card @1369): o card acompanha o ajudante sem depender de quem o abriu.

O card vem de uma linha própria do pedido, `Card: @123` ou `Cards: @123, @124` (`helper_card.declared`); nada é adivinhado
do texto. Cada ajudante tem um registro em `local/ajudantes/<tool_use_id>.json`, só deste PC e sem o texto do pedido:

- PreToolUse do Agent grava o pedido e avisa quem pediu desenvolvimento sem card;
- SubagentStart (também na retomada) e a resposta do Agent marcam `trabalhando`, e o card vai para o papel ativo;
- SubagentStop, TaskStop e a conferência periódica marcam `parou`: PR do ajudante segue as fases de `issueflow`, e o card que
  continua no papel ativo fica com `interrompido`, na mesma etapa.

Só ajudante de desenvolvimento mexe no card. Cada mudança é aplicada uma vez (`aplicado`): repetir o evento não desfaz o que a
pessoa mudou depois. A que falha fica em `falha`, aparece na tela Agentes e é tentada de novo na conferência.
"""
import contextlib
import datetime
import json
import re
import time
from pathlib import Path

from memory_runtime.file_lock import file_lock
from . import helper_card
from .store import atomic_write

FOLDER = Path("local", "ajudantes")
KEPT_DAYS = 7
PENDING_MINUTES = 10  # tempo em que um pedido ainda pode ser o do ajudante que acabou de começar
LOCK_WAIT = 8  # segundos pela trava dos cards: quem chama roda fora do turno
STARTED = "Desenvolvimento iniciado por um ajudante."
STOPPED = "Ajudante parou sem entregar; a etapa não mudou."
CLOSED = ("concluido", "arquivado")
GENERIC = ("general-purpose", "claude", "fork")
DEVELOPERS = ("yabook:desenvolvedor", "yabook:desenhista")
# `tipo_tarefa:` do pedido (`modelo_sombra.TOKEN`) vence o papel.
KINDS = {"codigo-delimitado": True, "codigo-aberto": True, "edicao": True, "mecanico": True,
         "leitura": False, "revisao": False, "decisao": False}
FIELD = "uma linha só com `Card: @123` (ou `Cards: @123, @124`)"
NO_CARD = ("YABook: ajudante de desenvolvimento %s; a fila não acompanha este trabalho. Mande a ele " + FIELD + " e use essa linha "
           "nos próximos pedidos. Se não é desenvolvimento, ponha no pedido `tipo_tarefa: leitura`, `revisao` ou `decisao`.")


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")


def _at(value):
    return datetime.datetime.fromisoformat(value)


def develops(kind, token=None):
    """O pedido é de desenvolvimento? Papel desconhecido só com o `tipo_tarefa:` escrito."""
    return KINDS[token] if token in KINDS else kind in GENERIC + DEVELOPERS


# Registros -----------------------------------------------------------
def _path(store, key):
    return store.root / FOLDER / (key + ".json") if re.fullmatch(r"[\w-]+", str(key or "")) else None


def load(store, key):
    try:
        found = json.loads(_path(store, key).read_text(encoding="utf-8"))
    except (OSError, ValueError, AttributeError):
        return None
    return found if isinstance(found, dict) and found.get("chamada") == key else None


def records(store):
    return list(filter(None, (load(store, path.stem) for path in sorted((store.root / FOLDER).glob("*.json")))))


@contextlib.contextmanager
def _locked(store):
    folder = store.root / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "trava", "a+b") as stream, file_lock(stream, timeout=3):
        yield


def _save(store, record):
    atomic_write(_path(store, record["chamada"]), json.dumps(record, ensure_ascii=False))
    return record


def _meta(event, agent):
    """`tool_use_id` da ficha que o Claude grava ao lado da gravação do ajudante, ou None."""
    with contextlib.suppress(OSError, ValueError, AttributeError):
        return json.loads(transcript(event, agent).with_suffix(".meta.json").read_text(encoding="utf-8")).get("toolUseId")
    return None


def transcript(event, agent):
    return Path(str(event.get("transcript_path") or "")).expanduser().with_suffix("") / "subagents" / ("agent-%s.jsonl" % agent)


def of_event(store, event, starting=False):
    """Registro do ajudante que disparou o evento. No começo, sem a ficha ainda, vale o único pedido em aberto da conversa
    com esse papel; com dois, ninguém: a resposta do Agent traz a ligação certa."""
    agent = str(event.get("agent_id") or "")
    if not agent:
        return None
    if found := load(store, _meta(event, agent)):
        return found
    known = records(store)
    if found := next((record for record in known if record.get("agente") == agent), None):
        return found
    limit = datetime.datetime.now().astimezone() - datetime.timedelta(minutes=PENDING_MINUTES)
    waiting = [record for record in known if record["estado"] == "pedido" and record["sessao"] == event.get("session_id")
               and record["papel"] == event.get("agent_type") and _at(record["pedido"]) > limit] if starting else []
    return waiting[0] if len(waiting) == 1 else None


# Eventos -------------------------------------------------------------
def _numbers(store, wanted):
    """{número: id} dos cards pedidos; número repetido ou desconhecido fica de fora."""
    known = helper_card.links(store)[1] if wanted else {}
    return {number: next(iter(known[number])) for number in wanted if len(known.get(number, ())) == 1}


def _declare(store, text):
    """({cards}, o que há de errado com o campo ou None)."""
    wanted, wrong = helper_card.declared(text)
    if not wanted:
        return [], "com a linha do card fora do formato" if wrong else "sem card"
    found = _numbers(store, wanted)
    lost = [number for number in wanted if number not in found]
    if lost:  # com um número errado, nenhum vale: o certo volta na linha corrigida
        return [], "com card que não existe (%s)" % ", ".join("@%d" % number for number in lost)
    return list(found.values()), None


def asked(store, event, token=None):
    """PreToolUse do Agent: guarda o pedido e devolve o aviso a quem pediu, ou ''."""
    args = event.get("tool_input") or {}
    kind = args.get("subagent_type") or "general-purpose"
    cards, wrong = _declare(store, args.get("prompt"))
    dev = develops(kind, token)
    _save(store, dict(chamada=event["tool_use_id"], sessao=event.get("session_id"), papel=kind, dev=dev, cards=cards, agente=None,
                      estado="pedido", pedido=now(), inicio=None, fim=None, prs=[], novos=[], issues=[], gravacao=None, aplicado=True, falha=None))
    return NO_CARD % wrong if dev and wrong else ""


def _pending(record):
    """Há card a acertar depois da mudança?"""
    return not (record["dev"] and record["cards"])


def working(store, cfg, key, agent, moment, recording=None):
    """O ajudante começou ou voltou. Repetido, ou atrasado em relação à parada, não muda nada."""
    with _locked(store):
        record = load(store, key)
        if not record:
            return False
        late = record["fim"] and _at(moment) < _at(record["fim"])
        record.update(agente=agent, gravacao=str(recording or record["gravacao"] or ""))
        if record["estado"] != "trabalhando" and not late:
            record.update(estado="trabalhando", inicio=moment, aplicado=_pending(record), falha=None)
        _save(store, record)
    return apply(store, cfg, key)


def stopped(store, cfg, key, moment, prs=(), new=()):
    """O ajudante parou. `prs`: os que ele criou; `new`: os deste turno. Se ele já recomeçou depois disso, não vale."""
    with _locked(store):
        record = load(store, key)
        if not record or record["estado"] == "parou" or record["inicio"] and _at(moment) < _at(record["inicio"]):
            return False
        _save(store, dict(record, estado="parou", fim=moment, prs=list(prs), novos=list(new), aplicado=_pending(record), falha=None))
    return apply(store, cfg, key)


def redeclared(store, cfg, agent, text):
    """Recado ao ajudante com a linha do card: vale no lugar do que o pedido trazia."""
    cards, wrong = _declare(store, text)
    if not cards or wrong:
        return False
    with _locked(store):
        record = next((record for record in records(store) if record.get("agente") == agent), None)
        if not record or record["cards"] == cards:
            return False
        record["cards"] = cards
        _save(store, dict(record, aplicado=record["estado"] != "trabalhando" or _pending(record)))
    return apply(store, cfg, record["chamada"])


def measured(path):
    """(PRs criados pelo ajudante, os do último turno), pela gravação dele."""
    import modelo_sombra
    turns = modelo_sombra.medir(path, modelo_sombra.ficha(path), parou=True)["turnos"]
    return list(dict.fromkeys(url for turn in turns for url in turn["prs"])), list(turns[-1]["prs"]) if turns else []


def changed(store, cfg, event, moment):
    """SubagentStart e a resposta de Agent, TaskStop e SendMessage. True quando algum card mudou."""
    tool, args = event.get("tool_name"), event.get("tool_input") or {}
    if event.get("hook_event_name") == "SubagentStart":
        record = of_event(store, event, starting=True)
        return bool(record) and working(store, cfg, record["chamada"], event["agent_id"], moment, transcript(event, event["agent_id"]))
    if tool in ("Agent", "Task"):
        answer = event.get("tool_response")
        if not isinstance(answer, dict) or answer.get("status") != "async_launched" or not answer.get("agentId"):
            return False  # em primeiro plano, a resposta só chega depois do fim
        record = load(store, event.get("tool_use_id"))
        if record and record["estado"] == "parou":  # terminou antes desta resposta
            return False
        return bool(record) and working(store, cfg, record["chamada"], answer["agentId"], moment, transcript(event, answer["agentId"]))
    if tool == "TaskStop":
        record = next((record for record in records(store) if args.get("task_id") and record.get("agente") == args["task_id"]), None)
        return bool(record) and stopped(store, cfg, record["chamada"], moment, *measured(transcript(event, record["agente"])))
    if tool == "SendMessage" and isinstance(args.get("message"), str):
        return redeclared(store, cfg, str(args.get("to") or ""), args["message"])
    return False


# Cards ---------------------------------------------------------------
def apply(store, cfg, key):
    """Leva o card ao que o registro diz, uma vez. A falha fica no registro."""
    record = load(store, key)
    if not record or record["aplicado"]:
        return False
    moved, failure = False, None
    try:
        moved = (_begin if record["estado"] == "trabalhando" else _finish)(store, cfg, record)
    except Exception as error:  # noqa: BLE001 - o ajudante não para por causa do registro
        failure = type(error).__name__
    with _locked(store):
        current = load(store, key)
        if current and all(current[field] == record[field] for field in ("estado", "inicio", "fim", "cards")):
            _save(store, dict(current, aplicado=not failure, falha=failure))
    return moved


def _task(store, identifier):
    """(card, papel) do que ainda pode mudar; (None, None) do fechado, do épico e do apagado."""
    try:
        task = store.get(identifier)
    except KeyError:
        return None, None
    role = {column["id"]: column["papel"] for column in store.columns()}.get(task["data"]["coluna"])
    return (None, None) if role in CLOSED or task["data"].get("nivel") == "epico" else (task, role)


def _begin(store, cfg, record):
    from . import issueflow
    moved = False
    for card in record["cards"]:
        with store.lock(LOCK_WAIT):
            task, role = _task(store, card)
            if task and (role in ("entrada", "pronto") or task["data"].get("interrompido")):
                issueflow._advance_task(store, cfg, task, "inicio", STARTED, automatic=True, activate=False, wait=LOCK_WAIT)
                moved = True
    return moved


def _finish(store, cfg, record):
    from . import issueflow
    from .commands import Tasks
    cards, silent, moved = record["cards"], False, False
    alone = cards if len(cards) == 1 else ()
    for url in record["prs"]:
        info = issueflow.pull(url)
        silent = silent or info is None
        state = (info or {}).get("state")
        if state in ("OPEN", "MERGED"):
            moved = bool(issueflow.opened_pr(store, cfg, url, info=info, cards=alone)) or moved
        if state == "MERGED":
            moved = bool(issueflow.conclude_pr(store, cfg, url, info["number"]).get("movida")) or moved
    others = {card for other in records(store) if other["estado"] == "trabalhando" and other["dev"] for card in other["cards"]}
    for card in cards:
        with store.lock(LOCK_WAIT):
            task, role = _task(store, card)
            if not task or role != "ativo" or card in others or task["data"].get("interrompido"):
                continue
            if silent and alone and record["novos"]:  # sem rede, o PR deste turno ainda prova a entrega
                issueflow._advance_task(store, cfg, task, "revisao", pr=record["novos"][-1], automatic=True, wait=LOCK_WAIT)
            elif silent:
                raise ConnectionError("GitHub sem resposta")
            else:
                Tasks(store, cfg).edit(card, dict(interrompido=now()[:19]), append=STOPPED)
            moved = True
    return moved


def sweep(store, cfg):
    """Conferência periódica: repete o que falhou, acha quem parou sem o evento do fim e apaga registro antigo."""
    from . import rounds
    moved = False
    for record in records(store):
        if not record["aplicado"]:
            moved = apply(store, cfg, record["chamada"]) or moved
        path = Path(record.get("gravacao") or "")
        if record["estado"] == "trabalhando" and record.get("gravacao"):
            last, idle = path.stat().st_mtime if path.is_file() else 0, rounds.SUBAGENT_IDLE * 60
            fresh = max(last, _at(record["inicio"]).timestamp())
            finished = last >= _at(record["inicio"]).timestamp() and rounds._subagent_finished(path)
            if finished or time.time() - fresh > idle:
                moved = stopped(store, cfg, record["chamada"], now(), *(measured(path) if last else ())) or moved
        elif record["aplicado"] and time.time() - _path(store, record["chamada"]).stat().st_mtime > KEPT_DAYS * 86400:
            _path(store, record["chamada"]).unlink(missing_ok=True)
    return moved


# Issues --------------------------------------------------------------
def link_issue(store, cfg, record, ref, cache=None):
    """Issue que o ajudante criou: liga ao card declarado, sem abrir outro, e devolve (aviso, ligada).

    None quando vale o caminho de sempre: ajudante sem card, de outro papel, card fechado ou épico, ou a issue com o marcador
    `YABook-Tasks-Origem`. Com dois cards, ou se o card já tem outra issue (cada um aceita uma), a issue fica sem card até
    alguém escolher."""
    from . import issueflow
    from .commands import Tasks
    if not record or not record["dev"] or not record["cards"]:
        return None
    with store.lock(LOCK_WAIT):
        if found := issueflow.find(store, ref, offline=True):
            return "YABook Tasks: %s vinculada à tarefa @%s." % (ref, found["data"].get("numero")), True
        open_cards = [task for task, _ in (_task(store, card) for card in record["cards"]) if task]
        if len(record["cards"]) == 1:
            if not open_cards:
                return None
            data = open_cards[0]["data"]
            if not data.get("issue"):
                Tasks(store, cfg).edit(data["id"], dict(issue=[ref]))
                return "YABook Tasks: %s vinculada à tarefa @%s, a do pedido." % (ref, data.get("numero")), True
    if "YABook-Tasks-Origem:" in (issueflow._issue_info(ref, {} if cache is None else cache).get("body") or ""):
        return None
    with _locked(store):
        current = load(store, record["chamada"])
        if current and ref not in current["issues"]:
            _save(store, dict(current, issues=[*current["issues"], ref]))
    numbers = ", ".join("@%s" % task["data"].get("numero") for task in open_cards)
    why = ("o pedido traz mais de um card (%s); ligue ao certo com task edit <card> --issue %s" % (numbers or "todos fechados", ref)
           if len(record["cards"]) > 1 else "%s já tem a issue %s" % (numbers, open_cards[0]["data"]["issue"][0]))
    return "YABook Tasks: %s ficou sem card: %s. Se é outro trabalho, crie o card com task issue --criar --ref %s." % (ref, why, ref), False


def loose_issues(store):
    """Issues que esperam a escolha do card: a conciliação não abre outro para elas enquanto o registro existe."""
    return {ref for record in records(store) for ref in record["issues"]}


# Tela ----------------------------------------------------------------
def shown(store, path, agent):
    """Registro do ajudante de uma conversa, para a tela; None quando ele começou sem registro."""
    return of_event(store, dict(transcript_path=path, agent_id=agent))
