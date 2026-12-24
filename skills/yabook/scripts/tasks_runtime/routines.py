"""Rotinas: o que se repete e nunca termina (#926), em `rotinas/<maquina>.jsonl`, somente acréscimo.

A aba Rotinas da tela Semana mostra e registra; não agenda nem dispara. Cada máquina grava só o próprio arquivo, como em
`plano/`: vale a definição mais recente de cada rotina, e toda vez registrada fica no histórico.
"""
import datetime
import json
import re
import secrets
import shutil
from pathlib import Path

from . import reviews, rounds
from .events import _append, _machine
from .general_docs import CRITICAL, LOCAL_PATH
from .precommit_hook import find_terms
from .store import slug

DIRECTORY = "rotinas"
WHO = {"pessoa": "Pessoa", "pedido": "Agente, a pedido", "agente": "Agente sozinho"}
SITUATIONS = ("ativa", "desligada", "proposta", "encerrada")
DAYS = ("seg", "ter", "qua", "qui", "sex", "sab", "dom")
DELIVERIES = "entregas"  # a única rotina por quantidade é a `plan retro`, pelo contador `tasks.retro`
FREE = "sem-dia"  # acontece quando surge assunto: só tem próxima vez com data marcada e nunca atrasa
RULE = re.compile(r"^(todo-dia|(?:%s)(?:,(?:%s))*)(?: (\d{2}:\d{2})(?:-(\d{2}:\d{2}))?)?$" % (("|".join(DAYS),) * 2))
TOLERANCE = datetime.timedelta(hours=1)  # hora sem faixa: só acusa atraso depois disso
MAX_TEXT = 200
RUN_ID = re.compile(r"vez-[0-9a-f]{8}")


def _now():
    return datetime.datetime.now().astimezone().replace(tzinfo=None)


def _text(store, value, field, required=True):
    value = " ".join((value or "").split())
    if required and not value:
        raise ValueError("Informe " + field)
    if len(value) > MAX_TEXT:
        raise ValueError("%s passa de %d caracteres" % (field, MAX_TEXT))
    if find_terms(value, store.terms):
        raise ValueError("%s com termo confidencial; reescreva" % field)
    kind = next((kind for kind, _, pattern in CRITICAL if pattern.search(value)), "caminho local" if LOCAL_PATH.search(value) else None)
    if kind:
        raise ValueError("%s com %s; este registro vai para todas as máquinas" % (field, kind))
    return value


def _rule(value):
    """`todo-dia 07:00`, `qua 16:00`, `seg,ter 22:30-06:30`, `sab`, `entregas`, `sem-dia` ou vazio (horário a definir)."""
    value = " ".join((value or "").lower().replace("á", "a").split())
    match = RULE.match(value)
    if value and value not in (DELIVERIES, FREE) and not match:
        raise ValueError('Quando inválido. Use "todo-dia 07:00", "qua 16:00", "seg,ter 22:30-06:30", "sab", "entregas" ou "sem-dia"')
    for clock in match.groups()[1:] if match else ():
        if clock:
            datetime.time.fromisoformat(clock)
    return value


def _state(store):
    """Definição atual e vezes de cada rotina, somando todas as máquinas."""
    lines = []
    folder = store.root / DIRECTORY
    for path in folder.glob("*.jsonl") if folder.is_dir() else ():
        for line in rounds._lines(path, None):
            try:
                item = json.loads(line)
            except ValueError:
                continue
            moment = rounds._moment(item.get("ts")) if isinstance(item, dict) and item.get("rotina") else None
            if moment:
                lines.append((moment, item))
    found = {}
    for moment, item in sorted(lines, key=lambda pair: pair[0]):
        current = found.setdefault(item["rotina"], dict(definicao=None, desde=None, vezes=[], decididas={}))
        if item.get("tipo") == "vez":
            current["vezes"].append(item)
        elif item.get("tipo") == "decidida":
            current["decididas"][item.get("vez")] = item.get("resposta") or ""
        elif item.get("tipo") == "definicao":
            before = current["definicao"] or {}
            # O atraso só conta a partir de quando a rotina passou a valer com este horário.
            if any(before.get(key) != item.get(key) for key in ("quando", "situacao", "inicio")):
                current["desde"] = moment.astimezone().replace(tzinfo=None)
            current["definicao"] = item
    return {key: value for key, value in found.items() if value["definicao"]}


def _record(store, machine, entry):
    entry = dict(ts=datetime.datetime.now().astimezone().isoformat(timespec="microseconds"), **entry)
    _append(store.root / DIRECTORY / (_machine(machine) + ".jsonl"), entry)


def define(store, machine, name, when=None, who=None, place=None, situation=None, note=None, start=None, marked=None):
    """Cria a rotina ou muda só os campos informados."""
    name = _text(store, name, "o nome da rotina")
    key = slug(name)
    if start:
        datetime.date.fromisoformat(start)
    if marked:
        _moment(marked)
    with store.lock():
        before = (_state(store).get(key) or {}).get("definicao") or {}
        entry = dict(tipo="definicao", rotina=key, nome=name,
                     quando=_rule(when) if when is not None else before.get("quando", ""),
                     quem=who or before.get("quem") or "pessoa",
                     onde=_text(store, place, "--onde", False) if place is not None else before.get("onde", ""),
                     situacao=situation or before.get("situacao") or "ativa",
                     nota=_text(store, note, "--nota", False) if note is not None else before.get("nota", ""),
                     inicio=start if start is not None else before.get("inicio", ""),
                     marcada=marked if marked is not None else before.get("marcada", ""))
        if entry["quem"] not in WHO or entry["situacao"] not in SITUATIONS:
            raise ValueError("Quem: %s. Situação: %s" % (", ".join(WHO), ", ".join(SITUATIONS)))
        if entry["marcada"] and entry["quando"] != FREE:
            raise ValueError("Data marcada é só para rotina sem dia fixo (--quando sem-dia)")
        _record(store, machine, entry)
    return next(item for item in listing(store, include_closed=True)["rotinas"] if item["id"] == key)


def _base(store, cfg):
    """Pasta dos documentos confidenciais, sempre fora do repositório que sincroniza."""
    value = (cfg or {}).get("confidential")
    if not value or not Path(value).expanduser().is_dir():
        raise ValueError("Base confidencial indisponível nesta máquina")
    base = Path(value).expanduser().resolve()
    root = Path(store.root).resolve()
    if base == root or root in base.parents:
        raise ValueError("A base confidencial precisa ficar fora do repositório de tarefas")
    return base / DIRECTORY


def _original(store, cfg, run_id):
    """Original confidencial de uma vez, ou None quando ele está em outra máquina."""
    if not RUN_ID.fullmatch(run_id or ""):
        return None
    try:
        folder = _base(store, cfg) / run_id
    except ValueError:
        return None
    return next((path for path in sorted(folder.glob("*")) if path.is_file()), None)


def document(store, cfg, run_id):
    path = _original(store, cfg, run_id)
    if not path:
        raise KeyError("O documento original não está nesta máquina")
    return path.name, path.read_bytes()


def register(store, machine, name, result, pending=None, when=None, failed=False, tasks=(), decision=None,
             document=None, confidential=False, cfg=None):
    """Acrescenta uma vez ao histórico; `when` aceita AAAA-MM-DD ou AAAA-MM-DD HH:MM, padrão agora.

    O arquivo confidencial é copiado para a base local, e o registro não leva o nome nem o caminho dele.
    """
    key = slug(name or "")
    result = _text(store, result, "--resultado")
    pending = _text(store, pending, "--pendente", False)
    decision = _text(store, decision, "--decisao", False)
    tasks = list(dict.fromkeys(store.resolve(item) for item in tasks or ()))
    for item in tasks:
        store.get(item)
    if confidential and not document:
        raise ValueError("Informe o arquivo em --documento")
    source = Path(document).expanduser() if confidential else None
    if source and not source.is_file():
        raise ValueError("Documento confidencial não encontrado")
    if document and not confidential and not re.match(r"https?://\S+$", document):
        raise ValueError("--documento é um endereço http(s); para arquivo deste computador, acrescente --confidencial")
    reference = "" if confidential else _text(store, document, "--documento", False)
    now = _now()
    when = (when or now.isoformat(sep=" ", timespec="minutes")).strip()
    if _moment(when) > now:
        raise ValueError("A vez registrada não pode estar no futuro")
    with store.lock():
        if key not in _state(store):
            raise KeyError("Rotina inexistente: %s; veja task rotina" % name)
        run_id = "vez-" + secrets.token_hex(4)
        if source:
            folder = _base(store, cfg) / run_id
            folder.mkdir(parents=True)
            shutil.copyfile(source, folder / source.name)
        _record(store, machine, dict(tipo="vez", id=run_id, rotina=key, data=when, resultado=result, pendente=pending,
                                     situacao="falhou" if failed else "rodou", tarefas=tasks, decisao=decision,
                                     documento=reference, confidencial=bool(source), maquina=_machine(machine)))
    return next(item for item in listing(store, cfg or dict(machine=machine), include_closed=True)["rotinas"] if item["id"] == key)


def decide(store, machine, run_id, answer=None):
    """A pessoa resolveu o que a vez trouxe para decidir; sai de "Precisa de você" e fica no histórico."""
    answer = _text(store, answer, "--resposta", False)
    with store.lock():
        key = next((key for key, item in _state(store).items() for run in item["vezes"]
                    if run_id and run.get("id") == run_id and run.get("decisao")), None)
        if not key:
            raise KeyError("Decisão inexistente: %s; veja task rotina" % run_id)
        _record(store, machine, dict(tipo="decidida", rotina=key, vez=run_id, resposta=answer))
    return next(item for item in listing(store, dict(machine=machine), include_closed=True)["rotinas"] if item["id"] == key)


def handle(store, machine, body):
    if not isinstance(body, dict):
        raise ValueError("Ação de rotina inválida")
    return decide(store, machine, str(body.get("vez") or ""))


def _moment(value):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?", value):
        raise ValueError("Data: AAAA-MM-DD ou AAAA-MM-DD HH:MM")
    return datetime.datetime.fromisoformat(value)


def _done(value):
    """Momento da vez; sem hora, vale o dia inteiro."""
    return datetime.datetime.fromisoformat(value if " " in value else value + " 23:59")


def _occurrences(rule, start_day, count, first=None):
    """Início e fim de cada ocorrência prevista em `count` dias a partir de `start_day`, nunca antes de `first`."""
    days, start, end = RULE.match(rule).groups()
    wanted = set(range(7)) if days == "todo-dia" else {DAYS.index(day) for day in days.split(",")}
    for offset in range(count):
        day = start_day + datetime.timedelta(days=offset)
        if day.weekday() not in wanted or (first and day < first):
            continue
        begin = datetime.datetime.combine(day, datetime.time.fromisoformat(start or "00:00"))
        if not start:
            finish = begin + datetime.timedelta(days=1)
        elif not end:
            finish = begin + TOLERANCE
        else:
            finish = datetime.datetime.combine(day, datetime.time.fromisoformat(end))
            if finish <= begin:
                finish += datetime.timedelta(days=1)
        yield begin, finish, bool(end)


def _schedule(rule, since, last, now, first=None):
    """Próxima vez, a que está no horário agora e a que passou sem registro."""
    def covered(begin, ranged):
        # Feita mais cedo no mesmo dia também vale; na faixa da noite, a manhã do dia é da noite anterior.
        return last is not None and (last >= begin or (not ranged and last.date() == begin.date()))

    result = dict(proxima=None, agora=False, atrasada=None)
    base = max(now.date(), first) if first else now.date()  # rotina que ainda vai começar
    for begin, finish, ranged in _occurrences(rule, base - datetime.timedelta(days=8), 23, first):
        if covered(begin, ranged):
            continue
        if finish <= now:
            if begin >= since:
                result["atrasada"] = begin.isoformat(sep=" ", timespec="minutes")
            continue
        result.update(proxima=begin.isoformat(sep=" ", timespec="minutes"), agora=begin <= now)
        break
    return result


def _reviews(store):
    """A `plan retro` já grava cada revisão no Tasks; a rotina por entregas lê de lá, sem registro repetido."""
    return [dict(data=item["data"], gerou=item["propostas"] > 0, resultado="Entregas avaliadas: %d; propostas: %d" % (
        sum(item["avaliacoes"].values()), item["propostas"])) for item in reviews.listing(store)["revisoes"]]


def _run(store, cfg, run, answers, cards):
    """Uma vez do histórico, com os cards atuais e onde está o documento."""
    row = {field: run.get(field) or "" for field in ("id", "data", "resultado", "pendente", "decisao", "documento", "maquina")}
    tasks = run.get("tarefas") or []
    row.update(situacao=run.get("situacao") or "rodou", tarefas=[cards[item] for item in tasks if item in cards],
               gerou=bool(run.get("gerou") or tasks or row["decisao"]), confidencial=bool(run.get("confidencial")),
               decidida=row["id"] in answers, resposta=answers.get(row["id"], ""))
    row["nesta_maquina"] = row["maquina"] == _machine((cfg or {}).get("machine"))
    row["disponivel"] = row["confidencial"] and _original(store, cfg, row["id"]) is not None
    return row


def listing(store, cfg=None, now=None, include_closed=False):
    """Rotinas com a próxima e a última vez: atrasadas primeiro, depois pela data, e as propostas no fim."""
    now, rows, state = now or _now(), [], _state(store)
    cards = {}
    if any(run.get("tarefas") for item in state.values() for run in item["vezes"]):
        cards = {task["data"]["id"]: {field: task["data"].get(field) for field in ("id", "numero", "titulo", "coluna")}
                 for task in store.list()}
    for key, item in state.items():
        data = item["definicao"]
        if data["situacao"] == "encerrada" and not include_closed:
            continue
        by_deliveries = data["quando"] == DELIVERIES
        runs = [_run(store, cfg, run, item["decididas"], cards)
                for run in item["vezes"] + (_reviews(store) if by_deliveries else [])]
        runs.sort(key=lambda run: _done(run["data"]), reverse=True)
        last = runs[0] if runs else None
        row = dict({field: data.get(field, "") for field in ("nome", "quando", "quem", "onde", "situacao", "nota", "inicio")},
                   id=key, quem_nome=WHO.get(data["quem"], data["quem"]), vezes=len(runs), geraram=sum(run["gerou"] for run in runs), historico=runs,
                   ultima=last, desde=item["desde"].isoformat(sep=" "),
                   proxima=None, agora=False, atrasada=None, contador=None)
        if data["situacao"] == "ativa":
            if by_deliveries:
                row["contador"] = reviews.trigger(store, cfg, now.date())
            elif data["quando"] == FREE:
                marked = data.get("marcada") or ""
                # A data vale até o fim do dia dela ou até a vez ser registrada; depois, fica sem data marcada.
                if marked[:10] >= now.date().isoformat() and not (last and last["data"][:10] >= marked[:10]):
                    row["proxima"] = marked
            elif data["quando"]:
                row.update(_schedule(data["quando"], item["desde"], _done(last["data"]) if last else None, now,
                                     datetime.date.fromisoformat(data["inicio"]) if data.get("inicio") else None))
        rows.append(row)
    ready = lambda row: bool(row["contador"] and row["contador"]["pronta"])
    rows.sort(key=lambda row: (SITUATIONS.index(row["situacao"]), not (row["atrasada"] or ready(row)),
                               row["proxima"] or "9999", row["nome"].casefold()))
    return dict(rotinas=rows)


def _day_of(row, run):
    """Dia em que a vez aparece: o dela ou, na faixa que cruza a meia-noite, o dia em que a noite começou."""
    done = _done(run["data"])
    match = RULE.match(row["quando"])
    if match and match.group(3):
        near = _occurrences(row["quando"], done.date() - datetime.timedelta(days=1), 2)
        begin = max((begin for begin, _, _ in near if begin <= done < begin + datetime.timedelta(days=1)), default=None)
        if begin:
            return begin.date()
    return done.date()


def _planned(row, start, now):
    """Dias da semana em que a rotina ativa ainda vai rodar ou passou sem registro."""
    if row["situacao"] != "ativa":
        return
    if not RULE.match(row["quando"]):
        if row["proxima"]:
            begin = _moment(row["proxima"])
            yield begin.date(), "vai", row["proxima"][11:]
        return
    since, runs = datetime.datetime.fromisoformat(row["desde"]), [_done(run["data"]) for run in row["historico"]]
    first = datetime.date.fromisoformat(row["inicio"]) if row["inicio"] else None
    found = list(_occurrences(row["quando"], start, 15, first))  # a seguinte diz até quando vale o registro tardio
    for index, (begin, finish, ranged) in enumerate(found):
        clock = begin.strftime("%H:%M") if RULE.match(row["quando"]).group(2) else ""
        if finish > now:
            yield begin.date(), "agora" if ranged and begin <= now else "vai", clock
            continue
        following = found[index + 1][0] if index + 1 < len(found) else datetime.datetime.max
        if begin >= since and not any(begin <= done < following for done in runs):
            yield begin.date(), "sem_registro", clock


def week(store, cfg=None, day=None, now=None):
    """Aba Rotinas: o dia de hoje, a semana de `day` de segunda a domingo e o que espera decisão."""
    now = now or _now()
    # A encerrada só continua aqui enquanto tiver decisão esperando, e fora dos dias.
    rows = [row for row in listing(store, cfg, now, include_closed=True)["rotinas"]
            if row["situacao"] != "encerrada" or any(run["decisao"] and not run["decidida"] for run in row["historico"])]

    def days(reference):
        start = reference - datetime.timedelta(days=reference.weekday())
        found = {start + datetime.timedelta(days=offset): [] for offset in range(7)}
        for row in rows:
            if row["situacao"] == "encerrada":
                continue
            seen = set()
            clock = (RULE.match(row["quando"]) or [None] * 4)[2] or ""
            for run in row["historico"]:  # a mais recente do dia vale
                date = _day_of(row, run)
                if date in found and date not in seen:
                    seen.add(date)
                    found[date].append(dict(rotina=row["id"], estado=run["situacao"], hora=run["data"][11:] or clock, vez=run))
            for date, state, hour in _planned(row, start, now):
                if date in found and date not in seen:
                    found[date].append(dict(rotina=row["id"], estado=state, hora=hour, vez=None))
        return [dict(data=date.isoformat(), itens=sorted(items, key=lambda item: item["hora"] or "99")) for date, items in found.items()]

    today = days(now.date())[now.weekday()]
    # O que começou ontem e ainda está no horário, ou terminou hoje, também é notícia de hoje.
    yesterday = now.date() - datetime.timedelta(days=1)
    night = [item for item in days(yesterday)[yesterday.weekday()]["itens"]
             if (item["vez"]["data"][:10] == today["data"] if item["vez"] else item["estado"] != "sem_registro")]
    reference = datetime.date.fromisoformat(day) if day else now.date()
    decisions = [dict(rotina=row["id"], vez=run) for row in rows for run in row["historico"] if run["decisao"] and not run["decidida"]]
    decisions.sort(key=lambda item: _done(item["vez"]["data"]), reverse=True)
    return dict(hoje=today["data"], itens_hoje=night + today["itens"], dias=days(reference), decisoes=decisions, rotinas=rows)
