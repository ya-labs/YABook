"""Tela Semana (#965): uso das contas, meta de cada dia e o próximo card de cada plano, em `plano/<maquina>.jsonl`.

Cada máquina grava só o próprio arquivo, somente acréscimo, então o sync nunca gera conflito; vale o registro mais
recente entre todas: a lista de contas em `conta`, a leitura em `uso` e os limites em `limites`. Registros `dia`,
do antigo planejamento de tarefas por dia, são ignorados.
O Codex é lido das sessões locais; o Claude, pela leitura de `accounts.py` ou pela que o agente registrar.
"""
import datetime
import json
import os

from . import fronts, reminders, rounds
from .accounts import DEFAULT_ACCOUNTS as CLAUDE_ACCOUNTS, DEFAULT_RESERVE, GOAL, MORNING, OLD, day_goal
from .events import _append, _machine
from .precommit_hook import find_terms
from .store import slug

DIRECTORY = "plano"
DEFAULT_ACCOUNTS = {"claude": "Claude pessoal", "claude-empresa": "Claude da empresa", "codex": "Codex"}
LIMITS = (75, 90)  # desenvolvimento e máximo, até a pessoa mudar
FIRST_DAILY = 35  # a conta gasta primeiro sobe isto por dia desde a renovação, até 100%: acaba em três dias
MAX_TEXT = 160
MAX_NAME = 40
WEEK_MINUTES, SHORT_MINUTES = 10080, 300
RECENT_TRANSCRIPTS = 8  # conversa antiga retomada muda a ordem dos arquivos; as mais recentes bastam
DAYS = 8  # hoje e os sete seguintes
NIGHT = datetime.timedelta(hours=12)  # leitura da véspera que ainda serve como começo do dia


def _now():
    return datetime.datetime.now().astimezone()


def _record(store, machine, entry):
    entry = dict(ts=_now().isoformat(timespec="microseconds"), **entry)
    _append(store.root / DIRECTORY / (_machine(machine) + ".jsonl"), entry)


def _entries(store):
    """Registros válidos de todas as máquinas, do mais antigo para o mais recente."""
    found = []
    folder = store.root / DIRECTORY
    for path in folder.glob("*.jsonl") if folder.is_dir() else ():
        for line in rounds._lines(path, None):
            try:
                item = json.loads(line)
            except ValueError:
                continue
            moment = rounds._moment(item.get("ts")) if isinstance(item, dict) else None
            if moment:
                found.append((moment, item))
    return [item for _, item in sorted(found, key=lambda pair: pair[0])]


def _text(store, value, field):
    value = " ".join((value or "").split())
    if not value:
        raise ValueError("Informe " + field)
    if len(value) > MAX_TEXT:
        raise ValueError("%s passa de %d caracteres" % (field, MAX_TEXT))
    if find_terms(value, store.terms):
        raise ValueError("%s com termo confidencial; reescreva" % field)
    return value


def _roles(entries):
    """Papel de cada conta, no mesmo registro de `accounts`: True é a reserva, False é gasta primeiro."""
    roles = {account: account in DEFAULT_RESERVE for account in CLAUDE_ACCOUNTS}
    roles.update((e["conta"], bool(e.get("reserva"))) for e in entries if e.get("tipo") == "papel" and e.get("conta"))
    return roles


def _start(entries, account, renews, now):
    """Uso no começo de hoje: a leitura da noite anterior ou a primeira do dia. Zero se a semana começou hoje."""
    begin = renews - datetime.timedelta(minutes=WEEK_MINUTES)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if begin >= midnight:
        return 0
    read = [(rounds._moment(e["ts"]), e["usado"]) for e in entries if e.get("tipo") == "uso" and e.get("conta") == account
            and isinstance(e.get("usado"), (int, float))]
    night = [used for moment, used in read if max(begin, midnight - NIGHT) <= moment < midnight]
    return night[-1] if night else next((used for moment, used in read if midnight <= moment <= now), None)


def _goal(start, used, renews, date, today):
    """Meta de uso no dia. A de hoje sai do começo do dia e não sobe conforme se usa; as seguintes dividem o que sobrar."""
    after = (date - renews).days
    if after > 0:  # próximos ciclos, a partir de zero
        return round(GOAL * min(1, ((after - 1) % 7 + 1) / (6 + MORNING)), 1)
    left, ahead = (renews - today).days, (date - today).days
    goal = day_goal(used if start is None else min(start, used), left)
    if ahead:
        base = max(used, goal)
        goal = base + (GOAL - base) * min(1, ahead / (left - 1 + MORNING)) if base < GOAL else GOAL
    return round(goal, 1)


def _day_usage(accounts, entries, starts, date, today):
    """Por conta: até onde ir no dia, de hoje em diante, ou a última leitura de um dia passado.

    A conta gasta primeiro sobe FIRST_DAILY por dia desde a renovação, até 100%; sem leitura, só diz para
    usá-la primeiro. Nas outras vale `_goal`, e no dia da renovação a garantia pode ser gasta até a hora
    dela (`limite_final`). É referência: sem leitura não há número, e nada trava.
    """
    result, roles = [], _roles(entries)
    for account in accounts:
        item = dict(conta=account["conta"], nome=account["nome"])
        first = roles.get(account["conta"]) is False
        if date < today:
            read = [e["usado"] for e in entries if e.get("tipo") == "uso" and e.get("conta") == account["conta"]
                    and isinstance(e.get("usado"), (int, float)) and rounds._moment(e["ts"]).astimezone().date() == date]
            if read:
                item["usado"] = read[-1]
            result.append(item)
            continue
        if first and "usado" not in account:
            item["primeiro"] = True
        if account.get("renova"):
            renews = datetime.datetime.fromisoformat(account["renova"])
            renewal = date >= renews.date() and (date - renews.date()).days % 7 == 0
            if renewal:
                item["renova"] = "" if account.get("sem_hora") else renews.strftime("%H:%M")
            if first and "usado" in account:
                item["limite"] = min(100, FIRST_DAILY * (((date - renews.date()).days - 1) % 7 + 1))
            if not first and "usado" in account:
                item["limite"] = _goal(starts.get(account["conta"]), account["usado"], renews.date(), date, today)
                if renewal:
                    item["limite_final"] = 100
        result.append(item)
    return result


def week(store, first, today, machine=None, now=None):
    """Oito dias a partir de `first`: a meta de uso e os lembretes com data. Os prazos a tela já tem, no estado dos cards."""
    now, entries, accounts = now or _now(), _entries(store), usage(store, now)
    current, dated = datetime.date.fromisoformat(today), {}
    for item in reminders.dated(store.root, machine):
        dated.setdefault(item["data"][:10], []).append(dict(texto=item["texto"], hora=item["data"][11:16]))
    starts = {item["conta"]: _start(entries, item["conta"], datetime.datetime.fromisoformat(item["renova"]), now)
              for item in accounts if item.get("renova")}
    for account, goal in zip(accounts, _day_usage(accounts, entries, starts, current, current)):
        account["meta"] = goal
    days = [datetime.date.fromisoformat(first) + datetime.timedelta(days=n) for n in range(DAYS)]
    return dict(inicio=first, hoje=today, contas=accounts, pegar=fronts.next_cards(store),
                concluidos=fronts.delivered(store, today=current),
                dias=[dict(data=day.isoformat(), uso=_day_usage(accounts, entries, starts, day, current),
                           lembretes=sorted(dated.get(day.isoformat(), []), key=lambda item: item["hora"])) for day in days])


# Contas, uso e limites --------------------------------------------------------
def _accounts(entries):
    """Contas da pessoa: as iniciais, mais as adicionadas, menos as removidas."""
    accounts = dict(DEFAULT_ACCOUNTS)
    for entry in entries:
        if entry.get("tipo") == "conta" and entry.get("conta"):
            accounts.pop(entry["conta"], None)
            if not entry.get("removida"):
                accounts[entry["conta"]] = entry.get("nome") or entry["conta"]
    return accounts


def _account(accounts, value):
    """Aceita o identificador ou o nome da conta."""
    wanted = (value or "").strip().casefold()
    found = next((key for key, name in accounts.items() if wanted in (key.casefold(), name.casefold())), None)
    if not found:
        raise ValueError("Conta não encontrada; use uma destas: " + (", ".join(accounts.values()) or "nenhuma cadastrada"))
    return found


def add_account(store, machine, name):
    """Cadastra uma conta. Uma conta removida volta com as leituras e os limites que tinha."""
    name = _text(store, name, "o nome da conta")
    if len(name) > MAX_NAME:
        raise ValueError("O nome da conta passa de %d caracteres" % MAX_NAME)
    with store.lock():
        accounts = _accounts(_entries(store))
        known = {title.casefold(): key for key, title in DEFAULT_ACCOUNTS.items()}
        key = known.get(name.casefold()) or slug(name, limit=MAX_NAME)
        if key in accounts or name.casefold() in (title.casefold() for title in accounts.values()):
            raise ValueError("Já existe uma conta com esse nome")
        _record(store, machine, dict(tipo="conta", conta=key, nome=name))
    return dict(contas=usage(store))


def remove_account(store, machine, account):
    with store.lock():
        key = _account(_accounts(_entries(store)), account)
        _record(store, machine, dict(tipo="conta", conta=key, removida=True))
    return dict(contas=usage(store))


def handle(store, machine, body):
    """Ações do site sobre as contas."""
    action = {"adicionar": add_account, "remover": remove_account}.get(body.get("acao"))
    if not action or not isinstance(body.get("conta"), str):
        raise ValueError("Ação de conta inválida")
    return action(store, machine, body["conta"])


def _reading(used, renews, label, longest):
    """Valida uma janela informada; a renovação sozinha vale sem percentual."""
    if used is not None and not 0 <= used <= 100:
        raise ValueError("Informe --usado%s entre 0 e 100" % label)
    try:
        moment = datetime.datetime.fromisoformat((renews or "").strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Informe --renova%s como AAAA-MM-DD HH:MM" % label) from None
    dateless = not label and len(renews.strip()) == 10  # só o dia: vale até o fim dele, sem inventar a hora
    if dateless:
        moment = moment.replace(hour=23, minute=59)
    moment = moment.astimezone()  # sem deslocamento, vale o fuso desta máquina
    if not _now() < moment <= _now() + longest:
        raise ValueError("A data de --renova%s está fora da janela desse limite" % label)
    return {key: value for key, value in (("usado", used), ("renova", moment.isoformat(timespec="minutes")),
                                          ("sem_hora", dateless or None)) if value is not None}


def record_usage(store, machine, account, used=None, renews=None, short_used=None, short_renews=None):
    """Leitura informada pelo aplicativo ao agente: janela semanal, de 5 horas ou as duas."""
    entry = dict(tipo="uso")
    if used is not None or renews:
        entry.update(_reading(used, renews, "", datetime.timedelta(days=8)))
    if short_used is not None or short_renews:
        entry["curta"] = _reading(short_used, short_renews, "-5h", datetime.timedelta(minutes=SHORT_MINUTES + 10))
    if len(entry) == 1:
        raise ValueError("Informe --usado e --renova, ou --usado-5h e --renova-5h")
    with store.lock():
        entry["conta"] = _account(_accounts(_entries(store)), account)
        _record(store, machine, entry)
    return next(item for item in usage(store) if item["conta"] == entry["conta"])


def set_limits(store, machine, account=None, develop=None, maximum=None):
    """Limites de uma conta ou, sem `account`, de todas. O não informado continua como está."""
    if develop is None and maximum is None:
        raise ValueError("Informe --desenvolver ou --maximo")
    with store.lock():
        entries, changes = _entries(store), []
        accounts, current = _accounts(entries), _limits(entries)
        for key in [_account(accounts, account)] if account else accounts:
            low, high = current.get(key, LIMITS)
            low, high = low if develop is None else develop, high if maximum is None else maximum
            if not 0 < low < high <= 100:
                raise ValueError("O limite de desenvolvimento precisa ser menor que o máximo, entre 0 e 100")
            changes.append(dict(tipo="limites", conta=key, desenvolver=low, maximo=high))
        for change in changes:
            _record(store, machine, change)
    return dict(contas=usage(store))


def _limits(entries):
    return {e["conta"]: (e["desenvolver"], e["maximo"]) for e in entries if e.get("tipo") == "limites" and e.get("conta")}


def _modified(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


def _codex_usage():
    """Última leitura de cada janela nas sessões locais do Codex: minutos -> (lido, usado, renova)."""
    latest = {}
    paths = sorted(rounds._codex_transcripts().values(), key=_modified, reverse=True)[:RECENT_TRANSCRIPTS]
    for path in paths:
        missing = {WEEK_MINUTES, SHORT_MINUTES}
        for _, moment, payload in rounds._codex_events(path, {"token_count"}):
            limits = payload.get("rate_limits")
            if not isinstance(limits, dict) or limits.get("limit_id") not in (None, "codex"):
                continue  # outro limite do mesmo plano, como o de um modelo específico
            for window in (limits.get("primary"), limits.get("secondary")):
                minutes = window.get("window_minutes") if isinstance(window, dict) else None
                if minutes not in missing or window.get("used_percent") is None or not window.get("resets_at"):
                    continue
                missing.discard(minutes)
                if minutes not in latest or moment > latest[minutes][0]:
                    renews = datetime.datetime.fromtimestamp(window["resets_at"], datetime.timezone.utc).astimezone()
                    latest[minutes] = (moment, window["used_percent"], renews)
            if not missing:
                break  # os eventos vêm do mais recente para o mais antigo
    return latest


def _renewal_of(moment, renewal, length, repeats):
    """Renovação do ciclo em que caiu `moment`, a partir da última conhecida; None se for de um ciclo anterior.

    A semana do Claude volta sempre no mesmo horário, então uma renovação já passada avança de semana em semana.
    A janela de 5 horas começa no primeiro uso e não se repete sozinha."""
    while repeats and renewal <= moment:
        renewal += length
    return renewal if renewal - length <= moment < renewal else None


def _window(entries, account, part, local, now, length=datetime.timedelta(minutes=WEEK_MINUTES), repeats=True):
    """Estado de uma janela. Sem fonte não há percentual, e depois da renovação o antigo é omitido.

    A leitura do aplicativo pode chegar sem a renovação (#950): ela usa a renovação conhecida da conta."""
    reading = renewal = undated = None
    dateless = False
    for entry in entries:
        data = (part(entry) or {}) if entry.get("tipo") == "uso" and entry.get("conta") == account else {}
        renews = rounds._moment(data.get("renova"))
        used = data.get("usado") if isinstance(data.get("usado"), (int, float)) else None
        if renews:
            renewal, dateless = renews, bool(data.get("sem_hora"))
            if used is not None:
                reading = (rounds._moment(entry["ts"]), used, renews)
        elif used is not None:
            undated = (rounds._moment(entry["ts"]), used)
    if undated and renewal and (not reading or undated[0] > reading[0]):
        cycle = _renewal_of(undated[0], renewal, length, repeats)
        if cycle:
            reading = (undated[0], undated[1], cycle)
            if cycle > renewal:
                renewal, dateless = cycle, False
    if local and (not reading or local[0] > reading[0]):
        reading, renewal, dateless = local, local[2], False
    item = dict(estado="sem_dados")
    if renewal and renewal > now:
        item["renova"] = renewal.astimezone().isoformat(timespec="minutes")
        if dateless:
            item["sem_hora"] = True
    if reading:
        read, used, renews = reading
        item.update(estado="atual" if renews > now else "renovado", lido=read.astimezone().isoformat(timespec="seconds"))
        if renews > now:
            if (now - read).total_seconds() > OLD:
                item["antiga"] = True
            item.update(usado=used, resta=max(0, round(100 - used, 1)))
    return item


def usage(store, now=None):
    """Uso de cada conta: a janela semanal, com limites e aviso, e a de 5 horas em `curta`."""
    now, entries = now or _now(), _entries(store)
    limits, local, result = _limits(entries), _codex_usage(), []
    roles = _roles(entries)
    order = lambda pair: roles.get(pair[0], 2)  # a gasta primeiro, a reserva e as outras
    for account, name in sorted(_accounts(entries).items(), key=order):
        develop, maximum = limits.get(account, LIMITS)
        own = local if account == "codex" else {}
        item = dict(conta=account, nome=name, desenvolver=develop, maximo=maximum,
                    **_window(entries, account, lambda entry: entry, own.get(WEEK_MINUTES), now),
                    curta=_window(entries, account, lambda entry: entry.get("curta"), own.get(SHORT_MINUTES), now,
                                  datetime.timedelta(minutes=SHORT_MINUTES), repeats=False))
        # A conta gasta primeiro vai até 100%: as marcas não valem para ela, como nos avisos de `accounts.py`.
        if item.get("usado", 0) > develop and roles.get(account) is not False:
            item["aviso"] = "maximo" if item["usado"] > maximum else "desenvolver"
        result.append(item)
    return result
