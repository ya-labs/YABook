"""Fila dos ajudantes (card @1369): o card acompanha o ajudante sem depender de quem o abriu.

O card vem de uma linha própria do pedido, `Card: @123` ou `Cards: @123, @124` (`helper_request.declared`); nada é adivinhado
do texto. Cada ajudante tem um registro em `local/ajudantes/<tool_use_id>.json`, só deste PC e sem o texto do pedido:

- PreToolUse do Agent grava o pedido e avisa quem pediu desenvolvimento sem card;
- SubagentStart (também na retomada) e a resposta do Agent marcam `trabalhando`, e o card vai para o papel ativo;
- SubagentStop marca `parou`, que não é o fim: o ajudante pode esperar um teste em segundo plano e voltar sem evento. O card não
  muda, e PR ou gravação nova depois disso valem;
- `interrompido` só com prova: o TaskStop ou o aviso do Claude, na conversa que o abriu, de que ele foi encerrado. Silêncio não é.

Só ajudante de desenvolvimento mexe no card. O que falta fazer fica em `fazer` e `novos` (PRs) e sai de lá quando é feito: repetir
o evento não desfaz o que a pessoa mudou depois. O que falha fica em `falha`, aparece na tela Agentes e a conferência repete.
"""
import contextlib
import datetime
import json
import re
import time
from pathlib import Path

from memory_runtime.file_lock import file_lock
from .helper_request import FOLDER, _index, _path, _save, cards_of, declared, now

KEPT_DAYS = 7
PENDING_MINUTES = 10  # tempo em que um pedido ainda pode ser o do ajudante que acabou de começar
LOCK_WAIT = 8  # segundos pela trava dos cards: quem chama roda fora do turno
RESUMED = 30  # segundos entre o recado que retoma o ajudante e o começo do turno: os dois eventos chegam em qualquer ordem
STARTED = "Desenvolvimento iniciado por um ajudante."
STOPPED = "Ajudante interrompido antes de entregar; a etapa não mudou."
GRACE = 60  # segundos: o Claude ainda grava o encerramento depois dele
KILLED = re.compile(r"<status>(?:stopped|killed)</status>")
CLOSED = ("concluido", "arquivado")


def _at(value):
    return datetime.datetime.fromisoformat(value)


# Registros -----------------------------------------------------------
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
    if key := _meta(event, agent):  # a ficha diz o pedido; sem registro dele, não há outro que sirva
        return load(store, key)
    known = records(store)
    if found := next((record for record in known if record.get("agente") == agent), None):
        return found
    limit = datetime.datetime.now().astimezone() - datetime.timedelta(minutes=PENDING_MINUTES)
    waiting = [record for record in known if record["estado"] == "pedido" and record["sessao"] == event.get("session_id")
               and record["papel"] == event.get("agent_type") and _at(record["pedido"]) > limit] if starting else []
    return waiting[0] if len(waiting) == 1 else None


# Eventos -------------------------------------------------------------
def _named(store, event, who):
    """O registro do ajudante chamado pelo id ou, na mesma conversa, pelo nome; do nome repetido vale o último."""
    known = records(store)
    return (next((record for record in known if who and record["agente"] == who), None)
            or max((record for record in known if who and record["nome"] == who and record["sessao"] == event.get("session_id")),
                   key=lambda record: record["pedido"], default=None))


def _change(store, key, change):
    """Aplica `change` no registro, com a trava. False sem ele."""
    with _locked(store):
        record = load(store, key)
        if not record:
            return False
        before = json.dumps(record)
        change(record)
        if json.dumps(record) != before:
            _save(store, record)
    return True


def working(store, cfg, key, agent, moment, recording=None):
    """O ajudante começou ou voltou. Repetido, ou atrasado em relação à parada, não muda nada."""
    def change(record):
        record.update(agente=agent, gravacao=str(recording or record["gravacao"] or ""))
        if record["estado"] != "trabalhando" and not (record["fim"] and _at(moment) < _at(record["fim"])):
            record.update(estado="trabalhando", inicio=moment, prova=False, fazer="comecar", falha=None)
            _resumed(record)
    return _change(store, key, change) and apply(store, cfg, key)


def stopped(store, cfg, key, moment, prs=(), proof=False, agent=None, recording=None):
    """O ajudante parou. `prs`: os que ele criou até aqui; o que ainda não foi visto vale mesmo fora de ordem. `proof`: foi
    encerrado, e não só terminou o turno."""
    def change(record):
        new = [url for url in prs if url not in record["prs"]]
        record.update(prs=record["prs"] + new, novos=record["novos"] + new, agente=agent or record["agente"],
                      gravacao=str(recording or record["gravacao"] or ""))
        if record["inicio"] and _at(moment) < _at(record["inicio"]):  # ele já recomeçou: a hora da parada só serve ao recado
            if record.get("recado"):
                record["fim"] = max(record["fim"] or moment, moment, key=_at)
                _resumed(record)
            return
        if record["estado"] == "pedido":  # o começo se perdeu
            record["fazer"] = "comecar"
        record.update(estado="parou", fim=max(record["fim"] or moment, moment, key=_at))
        if proof and not record["prova"]:
            record.update(prova=True, fazer="marcar")
        _resumed(record)
    return _change(store, key, change) and apply(store, cfg, key)


def redeclared(store, cfg, record, text):
    """Recado ao ajudante com a linha do card: vale no lugar do que o pedido trazia."""
    numbers, _ = declared(text)
    cards, _ = cards_of(store, numbers)
    if not record or not cards or record["cards"] == cards:
        return False

    def change(current):
        current.update(cards=cards, numeros=[], fazer="comecar" if current["estado"] == "trabalhando" else current["fazer"])
    return _change(store, record["chamada"], change) and apply(store, cfg, record["chamada"])


def _resumed(record):
    """Passa o último recado para `agora` quando foi ele que retomou o ajudante: chegou depois da parada ou junto do novo começo.
    Conferido no recado, na parada e no começo, que chegam em qualquer ordem. O recado do meio do turno não muda nada."""
    note, now_ = record.get("recado"), record.get("agora")
    if not note or not record["fim"] or now_ and _at(now_["em"]) >= _at(record["fim"]):
        return
    told_, began = _at(note["em"]), record["estado"] == "trabalhando" and _at(record["inicio"])
    if abs((told_ - began).total_seconds()) < RESUMED if began and began >= _at(record["fim"]) else told_ >= _at(record["fim"]):
        record.update(agora=note, recado=None)


def told(store, record, args, moment):
    """O trabalho de agora do ajudante que recebeu recado, só para a tela: a fila continua com `cards`. O recado que o retoma
    (`_resumed`), ou que troca o card, vale no lugar do pedido inteiro. O que ele não diz fica vazio: o do primeiro pedido não serve."""
    from modelo_sombra import acao_da_chamada
    from . import helper_card
    if not record:
        return
    text, title = args["message"], str(args.get("summary") or "").strip()[:200]
    cards = cards_of(store, declared(text)[0])[0]
    said = cards
    if not said and len(cited := helper_card.cited(title + "\n" + text[:helper_card.REQUEST], None)[1]) == 1:
        said = cards_of(store, list(cited))[0]
    action, origin = acao_da_chamada(dict(prompt=text))

    def change(current):
        before = current.get("agora")
        shown_ = before["cards"] if before else current["cards"]
        kept = (before or current).get("acao") if said and said == shown_ else None
        current["recado"] = dict(em=moment, descricao=title, cards=said, acao=action if origin else kept)
        _resumed(current)
        if not current["recado"]:
            return
        if cards and shown_ and cards != shown_:
            current.update(agora=current["recado"], recado=None)
        elif cards and before:
            current["agora"] = dict(before, cards=cards)
    _change(store, record["chamada"], change)


def measured(path):
    """PRs criados pelo ajudante, pela gravação dele."""
    import modelo_sombra
    turns = modelo_sombra.medir(path, modelo_sombra.ficha(path), parou=True)["turnos"]
    return list(dict.fromkeys(url for turn in turns for url in turn["prs"]))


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
        record = _named(store, event, str(args.get("task_id") or ""))
        return bool(record) and stopped(store, cfg, record["chamada"], moment, measured(transcript(event, record["agente"])), proof=True)
    if tool == "SendMessage" and isinstance(args.get("message"), str):
        record = _named(store, event, str(args.get("to") or ""))
        told(store, record, args, moment)
        return redeclared(store, cfg, record, args["message"])
    return False


# Cards ---------------------------------------------------------------
def apply(store, cfg, key):
    """Faz o que falta no registro, uma vez. A falha fica nele."""
    record = load(store, key)
    if record and record["numeros"]:  # o pedido saiu antes de a lista de cards ficar pronta
        cards = cards_of(store, record["numeros"])[0]
        _change(store, key, lambda current: current.update(cards=cards, numeros=[]))
        record = load(store, key)
    if not record or not record["dev"] or not record["cards"] or not (record["fazer"] or record["novos"]):
        return False
    moved, failure, done = False, None, []
    try:
        moved = _deliver(store, cfg, record, done)
        if record["fazer"]:
            moved = (_begin if record["fazer"] == "comecar" else _mark)(store, cfg, record) or moved
    except Exception as error:  # noqa: BLE001 - o ajudante não para por causa do registro
        failure = type(error).__name__

    def change(current):
        current.update(novos=[url for url in current["novos"] if url not in done], falha=failure)
        if not failure and all(current[field] == record[field] for field in ("fazer", "inicio", "cards")):
            current["fazer"] = None
    _change(store, key, change)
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


def _deliver(store, cfg, record, done):
    """PRs do ajudante que ainda não foram vistos. Sem resposta do GitHub, o card não muda até a conferência seguinte."""
    from . import issueflow
    moved, alone = False, record["cards"] if len(record["cards"]) == 1 else ()
    for url in record["novos"]:
        info = issueflow.pull(url)
        if info is None:
            raise ConnectionError("GitHub sem resposta")
        if info.get("state") in ("OPEN", "MERGED"):
            moved = bool(issueflow.opened_pr(store, cfg, url, info=info, cards=alone)) or moved
        if info.get("state") == "MERGED":
            moved = bool(issueflow.conclude_pr(store, cfg, url, info["number"]).get("movida")) or moved
        done.append(url)
    return moved


def _mark(store, cfg, record):
    """`interrompido` no card que continua no papel ativo, se nenhum outro ajudante está nele."""
    from .commands import Tasks
    others, moved = {card for other in records(store) if other["estado"] == "trabalhando" and other["dev"] for card in other["cards"]}, False
    for card in record["cards"]:
        with store.lock(LOCK_WAIT):
            task, role = _task(store, card)
            if task and role == "ativo" and card not in others and not task["data"].get("interrompido"):
                Tasks(store, cfg).edit(card, dict(interrompido=now()[:19]), append=STOPPED)
                moved = True
    return moved


def _killed(store, record, path, last, tails):
    """O Claude avisou, na conversa que abriu o ajudante, que ele foi encerrado, e ele não gravou nada depois disso?"""
    from . import rounds
    parent = path.parent.parent.with_name(path.parent.parent.name + ".jsonl")
    if "ativo" not in (_task(store, card)[1] for card in record["cards"]):
        return False  # não há o que marcar
    if parent not in tails:
        tails[parent] = [line for line in rounds._lines(parent) if "<task-notification>" in line]
    named = re.compile(r"(?<![\w-])%s(?![\w-])" % re.escape(record["agente"]))
    for line in tails[parent]:
        with contextlib.suppress(ValueError, KeyError, TypeError, AttributeError):
            item = json.loads(line)
            when = _at(item["timestamp"].replace("Z", "+00:00"))
            text = rounds._text(item["message"]["content"], ("text",))
            if (item["origin"]["kind"] == "task-notification" and KILLED.search(text) and named.search(text)
                    and when > _at(record["inicio"]) and when.timestamp() + GRACE >= last):
                return True
    return False


def sweep(store, cfg):
    """Conferência periódica: repete o que falhou, vê o que o ajudante gravou sem evento e apaga registro antigo."""
    from . import rounds
    moved, tails = False, {}
    _index(store)  # pronto para a próxima abertura
    for record in records(store):
        key, path = record["chamada"], Path(record["gravacao"] or "")
        moved = apply(store, cfg, key) or moved
        last = path.stat().st_mtime if record["gravacao"] and path.is_file() else 0
        if time.time() - max(last, _path(store, key).stat().st_mtime) > KEPT_DAYS * 86400:
            _path(store, key).unlink(missing_ok=True)
        elif last and record["inicio"] and record["dev"] and record["cards"]:
            seen = _at(record["inicio"]).timestamp() if record["estado"] == "trabalhando" else _at(record["fim"]).timestamp() + GRACE
            if last > seen:
                if rounds._subagent_finished(path):
                    moved = stopped(store, cfg, key, now(), measured(path)) or moved
                else:
                    moved = working(store, cfg, key, record["agente"], now()) or moved
            if not record["prova"] and _killed(store, record, path, last, tails):
                moved = stopped(store, cfg, key, now(), measured(path), proof=True) or moved
    return moved


# Issues --------------------------------------------------------------
def link_issue(store, cfg, record, ref, cache=None, wait=LOCK_WAIT):
    """Issue que o ajudante criou: vai para o card do pedido que o texto dela cita, sem abrir outro. Devolve (aviso, ligada).

    None quando vale o caminho de sempre: ajudante sem card, de outro papel, ou a issue com o marcador `YABook-Tasks-Origem`.
    A que não cita um card, cita dois ou cita o que já tem outra issue (cada um aceita uma) fica sem card até alguém escolher."""
    from . import helper_card, issueflow
    from .commands import Tasks
    if not has_card(record):
        return None
    info = issueflow._issue_info(ref, {} if cache is None else cache)
    title, body = info.get("title") or "", info.get("body") or ""
    if "YABook-Tasks-Origem:" in body:
        return None
    numbers = helper_card.cited(title + "\n" + body, None)[1]
    with store.lock(wait):
        if found := issueflow.find(store, ref, offline=True):
            return "YABook Tasks: %s vinculada à tarefa @%s." % (ref, found["data"].get("numero")), True
        cards = [task["data"] for task, _ in (_task(store, card) for card in record["cards"]) if task]
        said = [data for data in cards if data.get("numero") in numbers or issueflow._same_scope(data, title, body)]
        if len(said) == 1 and not said[0].get("issue"):
            Tasks(store, cfg).edit(said[0]["id"], dict(issue=[ref]))
            return "YABook Tasks: %s vinculada à tarefa @%s, a do pedido." % (ref, said[0].get("numero")), True

    def change(current):
        current["issues"] = list(dict.fromkeys([*current["issues"], ref]))
    _change(store, record["chamada"], change)
    why = ("a tarefa @%s já tem a issue %s" % (said[0].get("numero"), said[0]["issue"][0]) if len(said) == 1
           else "o texto dela cita mais de um card do pedido" if said else "o texto dela não cita o card do pedido")
    return ("YABook Tasks: %s ficou sem card: %s. Ligue com task edit <card> --issue %s ou, se é outro trabalho, crie o card com "
            "task issue --criar --ref %s." % (ref, why, ref, ref)), False


def has_card(record):
    """Ajudante de desenvolvimento com card no pedido: a issue ou a branch dele não abre outro card."""
    return bool(record and record["dev"] and (record["cards"] or record["numeros"]))


def loose_issues(store):
    """Issues que esperam a escolha do card: a conciliação não abre outro para elas enquanto o registro existe."""
    return {ref for record in records(store) for ref in record["issues"]}


# Tela ----------------------------------------------------------------
def shown(store, path, agent):
    """Registro do ajudante de uma conversa, para a tela; None quando ele começou sem registro."""
    return of_event(store, dict(transcript_path=path, agent_id=agent))
