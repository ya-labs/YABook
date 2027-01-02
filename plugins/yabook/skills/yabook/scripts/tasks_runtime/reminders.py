"""Lembretes direcionados do YABook Tasks em `lembretes/<maquina>.jsonl`, somente acréscimo.

Cada linha é um evento (`criado`, `exibido`, `lido`, `concluido`) e cada máquina grava só o próprio
arquivo, então o sync nunca gera conflito. O estado de um lembrete é a soma dos eventos de todas as
máquinas: ler não conclui, e concluir em qualquer máquina encerra os avisos em todos os destinos.

Destinos (um por lembrete):
- `maquina:<nome>` ou `maquina:qualquer` — início de sessão da máquina;
- `tarefa:<id>` e `epico:<id>` — ao iniciar ou retomar o item (o épico vale também para os filhos);
- `agente:$n[@máquina]` — próxima interação do chat vinculado ao agente `$n`, em Claude ou Codex (#694);
  `agente:<provedor>` (legado) — qualquer conversa daquele provedor;
- `conversa:<provedor>:<id>` — só nessa conversa ou, no aplicativo do Claude, na que continuou o mesmo chat (#1304).

`data` adia o aviso em todos os destinos: dia (vale desde o início dele) ou dia e hora com deslocamento (#820).
"""
import datetime
import hashlib
import json
import os
import re
from pathlib import Path

from .events import _machine
from .precommit_hook import find_terms

KINDS = ("maquina", "tarefa", "epico", "agente", "conversa")
ANY_MACHINE = "qualquer"
ORIGINS = ("agente", "pedido")
MAX_TEXT = 500
_AGENT_ID = re.compile(r"^[$%>]?(\d+)(?:@([\w-]+))?$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
PROVIDERS = ("claude", "codex", "kilo")


def _dir(root):
    return Path(root) / "lembretes"


def _append(root, machine, *entries):
    from .store import append_lock
    path = _dir(root) / ("%s.jsonl" % _machine(machine))
    path.parent.mkdir(parents=True, exist_ok=True)
    # Sem a trava, o que entra durante a sincronização some quando ela desfaz a integração.
    with append_lock(root), path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.writelines(json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n" for entry in entries)
        stream.flush()
        os.fsync(stream.fileno())
    return entries[0]


def _now():
    return datetime.datetime.now().astimezone()


def _events(root):
    for path in sorted(_dir(root).glob("*.jsonl")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue  # linha parcial de outra máquina não derruba a leitura
            if isinstance(item, dict) and item.get("id") and item.get("evento"):
                yield item


def parse_target(value, store=None):
    """`tipo:valor` validado; tarefa e épico aceitam @n e viram o id do card."""
    kind, sep, rest = (value or "").partition(":")
    kind, rest = kind.strip().lower(), rest.strip()
    if not sep or kind not in KINDS or not rest:
        raise ValueError("Destino inválido; use " + ", ".join(k + ":<valor>" for k in KINDS))
    if kind == "maquina":
        rest = ANY_MACHINE if rest.lower() == ANY_MACHINE else _machine(rest)
    elif kind in ("tarefa", "epico"):
        if store is not None:
            rest = store.resolve(rest)
            level = store.get(rest)["data"].get("nivel")
            if (level == "epico") != (kind == "epico"):
                raise ValueError("%s não é %s; use o destino %s" % (rest, kind, "epico" if level == "epico" else "tarefa"))
    elif kind == "agente":
        number = _AGENT_ID.match(rest)
        if number:
            rest = "$%d" % int(number.group(1)) + ("@" + _machine(number.group(2)) if number.group(2) else "")
            if store is not None:
                from .agents import get, reference
                rest = reference(get(store, rest))  # inexistente ou ambíguo é recusado; o número repete entre máquinas
        else:
            rest = rest.lower()
            if rest not in PROVIDERS:
                raise ValueError("Agente inexistente: %s; use agente:$n, agente:$n@máquina ou agente:<%s>"
                                 % (rest, "|".join(PROVIDERS)))
    else:
        provider, sep2, conversation = rest.partition(":")
        if not sep2 or not provider.strip() or not conversation.strip():
            raise ValueError("Conversa exige provedor e identificador exatos: conversa:<provedor>:<id>")
        rest = provider.strip().lower() + ":" + conversation.strip()
    return dict(tipo=kind, valor=rest)


def parse_due(value):
    """Dia (`AAAA-MM-DD`) ou dia e hora; sem deslocamento, a hora é a do fuso desta máquina."""
    value = " ".join(str(value).split())
    try:
        if _DAY.match(value):
            return datetime.date.fromisoformat(value).isoformat()
        if not _DAY.match(value[:10]) or ":" not in value:
            raise ValueError(value)
        moment = datetime.datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("Data inválida: %s; use AAAA-MM-DD ou \"AAAA-MM-DD HH:MM\"" % value) from None
    return (moment if moment.tzinfo else moment.astimezone()).isoformat(timespec="minutes")


def create(root, machine, text, target, *, due=None, task=None, origin="pedido", store=None, author=None):
    text = " ".join((text or "").split())
    if not text:
        raise ValueError("Informe o texto do lembrete")
    if len(text) > MAX_TEXT:
        raise ValueError("Lembrete com mais de %d caracteres; resuma e use a tarefa para os detalhes" % MAX_TEXT)
    if origin not in ORIGINS:
        raise ValueError("Origem inválida; use agente ou pedido")
    if store is not None and find_terms("%s\n%s" % (text, target or ""), store.terms):
        raise ValueError("Lembrete com termo confidencial; reescreva")
    due = parse_due(due) if due else None
    destination = parse_target(target, store)
    if task and store is not None:
        task = store.resolve(task)
    when = _now()
    digest = hashlib.sha256(("%s\0%s\0%s" % (when.isoformat(), machine, text)).encode("utf-8")).hexdigest()[:6]
    identifier = "lb-%s-%s" % (when.strftime("%Y%m%d-%H%M%S"), digest)
    entry = dict(id=identifier, evento="criado", ts=when.isoformat(timespec="seconds"), maquina=_machine(machine),
                 texto=text, destino=destination, origem=origin)
    if due:
        entry["data"] = due
    if task:
        entry["tarefa"] = task
    if author:
        entry["autor"] = author  # agente `$n`, provedor e conversa que criaram (#694)
    _append(root, machine, entry)
    return state(root)[identifier]


def state(root):
    """Lembretes por id, com leitura, conclusão e primeira exibição somadas de todas as máquinas."""
    items = {}
    for event in sorted(_events(root), key=lambda e: (e.get("ts", ""), e["evento"] != "criado")):
        kind, ident = event["evento"], event["id"]
        if kind == "criado":
            items[ident] = dict({k: v for k, v in event.items() if k != "evento"}, criado=event["ts"],
                                lido=None, concluido=None, exibido=None)
            items[ident].pop("ts", None)
            continue
        item = items.get(ident)
        if item is None:
            continue
        if kind == "exibido" and not item["exibido"]:
            item["exibido"] = event["ts"]
        # Entrega no chat é independente da exibição no quadro; `exibido` com `para` é o formato da #694.
        if kind in ("entregue", "exibido") and event.get("para") and not item.get("entregue_a"):
            item["entregue_a"], item["entregue"] = event["para"], event["ts"]
        elif kind == "lido" and not item["lido"]:
            item["lido"] = event["ts"]
        elif kind == "concluido" and not item["concluido"]:
            item["concluido"] = event["ts"]
    return items


def pending(root):
    return [item for item in state(root).values() if not item["concluido"]]


def _mark(root, machine, identifier, kind, channel=None):
    items = state(root)
    if identifier not in items:
        raise ValueError("Lembrete inexistente: %s" % identifier)
    item = items[identifier]
    if item.get(kind):
        return dict(item, alterado=False)
    if item["concluido"] and kind == "lido":
        return dict(item, alterado=False)
    when = _now().isoformat(timespec="seconds")
    entry = dict(id=identifier, evento=kind, ts=when, maquina=_machine(machine))
    if channel:
        entry["canal"] = channel
    _append(root, machine, entry)
    return dict(item, **{kind: when}, alterado=True)


def read(root, machine, identifier, channel=None):
    return _mark(root, machine, identifier, "lido", channel)


def conclude(root, machine, identifier, channel=None):
    return _mark(root, machine, identifier, "concluido", channel)


BOARD_ACTIONS = ("aviso", "sino", "notificacao_permitida", "notificacao_negada")


def for_board(root, machine, now=None):
    """Elegíveis para o quadro desta máquina: máquina (própria ou qualquer), tarefa, épico e agente.

    Os exclusivos de conversa ficam fora do sino, do contador e das notificações."""
    now = now or _now()
    return [item for item in _on_board(root, machine) if is_due(item, now)]


def dated(root, machine):
    """Lembretes com data deste quadro, inclusive os que ainda não chegaram: as reuniões e os avisos da tela Semana."""
    return [item for item in _on_board(root, machine) if item.get("data") and not other_machine(item, machine)]


def other_machine(item, machine):
    """Destinado a agente de outra máquina (`$n@máquina`): o quadro daqui lista, mas não avisa (#858)."""
    kind, value = item["destino"]["tipo"], item["destino"]["valor"]
    owner = value.partition("@")[2] if kind == "agente" else ""
    return bool(owner) and owner != _machine(machine)


def next_due(root, machine, now=None):
    """Quando o próximo lembrete adiado passa a valer neste quadro, para ele avisar na hora (#820)."""
    now = now or _now()
    moments = [_due_at(item) for item in _on_board(root, machine) if not is_due(item, now)]
    return min(moments).isoformat() if moments else None


def _on_board(root, machine):
    own = _machine(machine)
    return [item for item in pending(root) if item["destino"]["tipo"] != "conversa"
            and (item["destino"]["tipo"] != "maquina" or item["destino"]["valor"] in (own, ANY_MACHINE))]


def board_event(root, machine, action, ids=()):
    """Contagem de uso do quadro; `aviso` também grava a primeira exibição dos lembretes avisados."""
    if action not in BOARD_ACTIONS:
        raise ValueError("Ação do quadro inválida")
    if action == "aviso" and ids:
        items = state(root)
        record_shown(root, machine, [items[i] for i in ids if i in items])
    _append(root, machine, dict(id="quadro", evento="quadro", acao=action,
                                ts=_now().isoformat(timespec="seconds"), maquina=_machine(machine)))
    return dict(acao=action, registrado=True)


def _due_at(item):
    """Instante em que o lembrete passa a valer; None quando não foi adiado ou a data não é legível."""
    try:
        moment = datetime.datetime.fromisoformat(item["data"])
    except (KeyError, TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.astimezone()


def is_due(item, now=None):
    moment = _due_at(item)
    return moment is None or moment <= (now or _now())


def _waiting_since(item):
    """Criação ou, se adiado, o instante em que passou a valer: a espera antes dele não é atraso."""
    created, moment = datetime.datetime.fromisoformat(item["criado"]), _due_at(item)
    return max(created, moment) if moment else created


def for_machine(root, machine, now=None):
    """Pendentes desta máquina (ou de qualquer uma) que já valem."""
    now = now or _now()
    own = _machine(machine)
    return [item for item in pending(root) if item["destino"]["tipo"] == "maquina"
            and item["destino"]["valor"] in (own, ANY_MACHINE) and is_due(item, now)]


def for_task(root, chain_ids, now=None):
    """Pendentes da tarefa ativa; `chain_ids` é a tarefa seguida dos ancestrais (épico vale para os filhos)."""
    now = now or _now()
    if not chain_ids:
        return []
    own, ancestors = chain_ids[0], set(chain_ids)
    found = []
    for item in pending(root):
        kind, value = item["destino"]["tipo"], item["destino"]["valor"]
        if (kind == "tarefa" and value == own) or (kind == "epico" and value in ancestors):
            if is_due(item, now):
                found.append(item)
    return found


def for_agent(root, agent, conversation="", now=None, agent_id=None, agent_ref=None, former=(), others=()):
    """Pendentes do agente deste chat (`$n@máquina`; `$n` nos antigos), do provedor (legado) e os exclusivos
    desta conversa ou das `others`, que são do mesmo chat."""
    now = now or _now()
    agent = (agent or "").lower()
    if not agent or agent == "desconhecido":
        return []  # sem vínculo confirmado, fica pendente sem redirecionar
    names = {agent} | ({"$%d" % agent_id} if agent_id else set()) | ({agent_ref} if agent_ref else set()) | set(former)
    exact = {"%s:%s" % (agent, item) for item in (conversation, *others) if item}
    return [item for item in pending(root) if is_due(item, now) and (
        (item["destino"]["tipo"] == "agente" and item["destino"]["valor"] in names)
        or (item["destino"]["tipo"] == "conversa" and item["destino"]["valor"] in exact))]


def record_shown(root, machine, items, to=None):
    """Grava a primeira exibição de cada lembrete nesta máquina, para métricas e tempo até a conclusão.

    `to` diz em qual chat foi entregue (agente `$n`, provedor e conversa) e grava a primeira entrega,
    mesmo que o quadro já tenha exibido o lembrete (#730)."""
    events = list(_events(root))  # gerador: é percorrido duas vezes
    seen = {e["id"] for e in events if e["evento"] == "exibido" and e.get("maquina") == _machine(machine)}
    delivered = {e["id"] for e in events if e["evento"] in ("entregue", "exibido") and e.get("para")}
    when, entries = _now().isoformat(timespec="seconds"), []
    for item in items:
        if item["id"] not in seen:
            entries.append(dict(id=item["id"], evento="exibido", ts=when, maquina=_machine(machine)))
        if to and item["id"] not in delivered:
            entries.append(dict(id=item["id"], evento="entregue", ts=when, maquina=_machine(machine), para=to))
    if entries:  # uma gravação só: cada uma pode esperar 8 s pela sincronização
        _append(root, machine, *entries)


def line(item, store=None):
    """Uma linha: id, origem, destino e texto, sem substituir o próximo passo."""
    target = item["destino"]
    where = "%s:%s" % (target["tipo"], target["valor"])
    if store is not None and target["tipo"] in ("tarefa", "epico") and store.exists(target["valor"]):
        number = store.get(target["valor"])["data"].get("numero")
        where = "%s @%s" % (target["tipo"], number) if number else where
    source = ""
    if item.get("tarefa"):
        number = store.get(item["tarefa"])["data"].get("numero") if store is not None and store.exists(item["tarefa"]) else None
        source = " de @%s" % number if number else " de %s" % item["tarefa"]
    read_mark = " (lido)" if item.get("lido") else ""
    return "%s [%s%s, via %s]%s %s" % (item["id"], where, source, item.get("maquina", "?"), read_mark, item["texto"])


def counts(root, machine, day):
    """Só contagens do dia nesta máquina: criados por origem, exibidos, concluídos e horas até a conclusão;
    nos de agente (#733), entregas no chat, horas até a entrega e os sem entrega há mais de 7 dias."""
    own, created, shown, done, hours, board = _machine(machine), {}, 0, 0, [], {}
    delivered, to_delivery = 0, []
    items = state(root)
    events = list(_events(root))  # gerador: é percorrido duas vezes
    first = {}
    for event in events:  # primeira entrega de cada lembrete, em qualquer máquina
        if event["evento"] in ("entregue", "exibido") and event.get("para"):
            first.setdefault(event["id"], event)
    for event in events:
        if event.get("maquina") != own or str(event.get("ts", ""))[:10] != day:
            continue
        if event.get("para") and first.get(event["id"]) is event:
            delivered += 1
            if event["id"] in items:
                delta = datetime.datetime.fromisoformat(event["ts"]) - _waiting_since(items[event["id"]])
                to_delivery.append(round(max(delta.total_seconds(), 0) / 3600, 1))
        if event["evento"] == "criado":
            created[event.get("origem") or "pedido"] = created.get(event.get("origem") or "pedido", 0) + 1
        elif event["evento"] == "exibido":
            shown += 1
        elif event["evento"] == "quadro":
            board[event.get("acao") or "?"] = board.get(event.get("acao") or "?", 0) + 1
        elif event["evento"] == "concluido":
            done += 1
            if event.get("canal") == "quadro":
                board["concluidos"] = board.get("concluidos", 0) + 1
            item = items.get(event["id"]) or {}
            start = item.get("exibido") or item.get("criado")
            if start:
                delta = datetime.datetime.fromisoformat(event["ts"]) - datetime.datetime.fromisoformat(start)
                hours.append(round(max(delta.total_seconds(), 0) / 3600, 1))
    limit = (datetime.date.fromisoformat(day) - datetime.timedelta(days=7)).isoformat()
    stale = sum(1 for item in items.values() if item["destino"]["tipo"] == "agente"
                and item["destino"]["valor"].startswith("$") and not item["concluido"]
                and not item.get("entregue_a") and item.get("maquina") == own
                and _waiting_since(item).date().isoformat() < limit)
    if not (created or shown or done or board or delivered or stale):
        return None
    return dict(criados=created, exibidos=shown, concluidos=done, quadro=board,
                horas_ate_conclusao=sorted(hours)[len(hours) // 2] if hours else None,
                concluidos_ate_2_dias=sum(1 for value in hours if value <= 48),
                agente=dict(entregues=delivered, sem_entrega_7_dias=stale,
                            horas_ate_entrega=sorted(to_delivery)[len(to_delivery) // 2] if to_delivery else None))


def chain_ids(store, identifier):
    """Id da tarefa seguido dos ancestrais, para casar destinos de tarefa e épico."""
    from . import tree
    if not identifier or not store.exists(identifier):
        return []
    index = tree.index_for(store, identifier)
    return [item["id"] for item in tree.chain(index[identifier], index)] if identifier in index else [identifier]


def _same_chat(waiting, agent, conversation):
    """As conversas anteriores do chat do aplicativo com lembrete à espera."""
    if agent != "claude" or not conversation:
        return ()
    targets = {item["destino"]["valor"] for item in waiting if item["destino"]["tipo"] == "conversa"} - {"claude:" + conversation}
    try:
        import continuacao
        return continuacao.conversas(conversation, lambda item: "claude:" + item in targets) if targets else ()
    except Exception:  # sem o vínculo, vale só a conversa exata
        return ()


def deliver(store, machine, *, task=None, agent="", conversation="", already=(), agent_id=None, now=None):
    """Lembretes de tarefa/épico, agente e conversa ainda não avisados neste evento; grava a exibição."""
    waiting = [item for item in pending(store.root) if item["destino"]["tipo"] != "maquina"]
    if not waiting:
        return []  # caminho de cada prompt: sem ler o quadro quando não há lembrete de contexto
    from .agents import current_number, find_chat, former_refs, reference
    owner = find_chat(store, agent, conversation)
    former = ()
    if agent_id:  # o chat pode guardar o número de antes da união, e o recado, apontar para ele
        agent_id = current_number(store, agent_id)
        former = former_refs(store, agent_id) | {"$%d" % agent_id}
    found = for_task(store.root, chain_ids(store, task), now) + for_agent(
        store.root, agent, conversation, now, agent_id=agent_id, agent_ref=reference(owner) if owner else None, former=former,
        others=_same_chat([item for item in waiting if item["id"] not in already], agent, conversation))
    fresh, seen = [], set(already)
    for item in found:
        if item["id"] not in seen:
            seen.add(item["id"])
            fresh.append(item)
    if fresh:
        to = {key: value for key, value in dict(agente_id=agent_id, provedor=agent, conversa=conversation).items() if value}
        record_shown(store.root, machine, fresh, to or None)
    return fresh


NOTICE = ("Avise a pessoa na primeira resposta. Ler não conclui: use task lembrete ler <id> ao mostrar e "
          "task lembrete concluir <id> quando a pendência for resolvida.")
