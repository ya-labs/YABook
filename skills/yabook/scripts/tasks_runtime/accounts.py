"""Uso das contas do Claude (#815): estimativa pelos tokens locais, correção pela leitura real e avisos.

Roda no hook de fim de resposta: lê só o trecho novo da conversa, grava poucos números e termina. Não chama IA,
não abre credencial, não bloqueia e não troca de conta.

A leitura real vem do próprio Claude Code: `claude -p /usage`, em segundo plano, grava em `.claude.json` o percentual,
a renovação e a hora, sem mensagem ao modelo. O histórico do aplicativo ficou como segunda fonte: ele grava quando a
janela carrega e pode passar horas sem gravar de novo, com conversas em uso. Foi por isso que a leitura parou (#965).

Em `plano/`, sincronizado pelo Tasks, cada máquina grava só os próprios arquivos:
- `<maquina>.jsonl`: registros `uso` (leitura real), `conta`, `identidade`, `papel` e `aviso`, somente acréscimo;
- `gasto-<maquina>.json`: gasto por hora e calibração, reescrito.
O detalhe por 5 minutos e a posição já lida de cada conversa ficam em `local/uso.json`.

O gasto é o preço de tabela dos tokens em dólar: só um peso entre tipos e modelos, não uma cobrança.
"""
import datetime
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import tokens
from .events import _append, _machine
from .precommit_hook import find_terms
from .store import atomic_write, slug

DIRECTORY = "plano"
DEFAULT_ACCOUNTS = {"claude": "Claude pessoal", "claude-empresa": "Claude da empresa"}
DEFAULT_RESERVE = {"claude"}  # a maior fica de reserva; as outras são gastas primeiro
OUT_OF_SCOPE = {"codex"}  # a tela Semana também lista o Codex, que não entra aqui
MAX_NAME = 40
WEEK, SHORT, DAY, HOUR = 7 * 86400, 5 * 3600, 86400, 3600
SLOT = 300  # detalhe local do gasto, em segundos
KEEP = 8 * DAY
SEEN = 2 * DAY  # bifurcar a conversa copia as mensagens; as desta janela são reconhecidas
PUBLISH = 0.5  # gasto acumulado, em dólar, que vale regravar o arquivo sincronizado
CHAIN = 20 * 60  # leituras mais próximas que isso: o aplicativo estava aberto e o gasto foi nesta máquina
ASK, ASK_NEAR = 15 * 60, 5 * 60  # intervalo entre leituras: normal e perto de um limite
NEAR = 75  # percentual, da semana ou das 5 horas, a partir do qual a leitura fica mais frequente
OLD = 30 * 60  # leitura mais velha que isso aparece como antiga
SNAPSHOT = 90  # o Claude Code reaproveita a própria leitura por cerca de um minuto; não adianta pedir outra antes
WAIT = 20  # espera máxima pela leitura; costuma levar um segundo
GOAL = 94  # meta até a manhã da renovação; o resto é garantia, para gastar antes da hora em que renova
MORNING = 1 / 3  # parte do dia da renovação que entra na divisão da meta
NIGHT = 12 * HOUR  # leitura da véspera que ainda serve como começo do dia
MIN_POINTS = 3  # pontos percentuais observados antes de confiar na calibração
# Dólar por milhão de tokens: entrada, saída e leitura de cache. A escrita custa 1,25x (5 min) ou 2x (1 h) a entrada.
# Conferido em PRICED_ON na tabela oficial: https://platform.claude.com/docs/en/about-claude/pricing
# É a única tabela do YABook: quem precisa de custo usa `cost`, `record_cost` ou `points`. A ordem importa.
PRICED_ON = "2026-12-27"
PRICES = {"fable": (8, 40, .2), "opus": (4, 20, .2), "sonnet": (2, 10, .1), "haiku-4": (1, 5, .1), "haiku": (.1, .5, .01)}
LONG_PROMPT = {"haiku": (100_000, 5)}  # acima deste pedido (com o cache), todos os preços são multiplicados
POINT = 1.0  # um ponto é este tanto de dólar de uso: vale igual em qualquer plano e pessoa


# Conta em uso e fontes ------------------------------------------------------------
def _short(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12] if value else ""


def _claude_state(environ):
    """Arquivo de estado do Claude Code, que não guarda credencial."""
    base = environ.get("CLAUDE_CONFIG_DIR")
    return _json((Path(base) if base else Path.home()) / ".claude.json")


def current_identity(environ=None):
    """Identificador curto da organização conectada: do ambiente do Claude ou do arquivo de estado. Só o resumo é gravado."""
    environ = os.environ if environ is None else environ
    account = _claude_state(environ).get("oauthAccount") if not environ.get("CLAUDE_CODE_ORGANIZATION_UUID") else None
    return _short(environ.get("CLAUDE_CODE_ORGANIZATION_UUID") or (account or {}).get("organizationUuid"))


def claude_reading(environ=None):
    """Última leitura que o Claude Code guardou: (momento, identificador, campos do registro `uso`), ou None.

    Só vale quando a conta da leitura é a conectada nesta conversa; na dúvida, nada é atribuído."""
    environ = os.environ if environ is None else environ
    try:
        data = _claude_state(environ)
        account, cache = data["oauthAccount"], data["cachedUsageUtilization"]
        organization = account["organizationUuid"]
        if (cache["accountUuid"] != account["accountUuid"]
                or environ.get("CLAUDE_CODE_ORGANIZATION_UUID") not in (None, "", organization)):
            return None
        windows, entry = cache["utilization"], {}
        for name, target in (("seven_day", entry), ("five_hour", entry.setdefault("curta", {}))):
            window = windows.get(name) or {}
            if isinstance(window.get("utilization"), (int, float)):
                target["usado"] = window["utilization"]
                if _epoch(window.get("resets_at")):
                    target["renova"] = _iso(_epoch(window["resets_at"]))
        if "usado" not in entry:
            return None
        if not entry["curta"]:
            del entry["curta"]
        return cache["fetchedAtMs"] / 1000, _short(organization), entry
    except (KeyError, TypeError, AttributeError):
        return None


def app_history(environ=None):
    """Arquivo em que o aplicativo desktop guarda as porcentagens do plano; formato interno, pode mudar ou sumir."""
    environ = os.environ if environ is None else environ
    found = []
    if environ.get("LOCALAPPDATA"):
        found += Path(environ["LOCALAPPDATA"]).glob("Claude-Data/claude_*/plan-usage-history.json")
    if environ.get("APPDATA"):
        found.append(Path(environ["APPDATA"]) / "Claude/plan-usage-history.json")
    found += [Path.home() / ".config/Claude/plan-usage-history.json",
              Path.home() / "Library/Application Support/Claude/plan-usage-history.json"]
    found = [path for path in found if path.is_file()]
    return max(found, key=lambda path: path.stat().st_mtime) if found else None


def app_samples(path):
    """[(momento, identificador, semana, 5 horas)], do mais antigo ao mais recente."""
    samples = []
    try:
        for item in json.loads(Path(path).read_text(encoding="utf-8"))["samples"]:
            week, short = item["u"].get("sd"), item["u"].get("fh")
            if isinstance(week, (int, float)) and isinstance(item.get("org"), str):
                samples.append((item["t"] / 1000, _short(item["org"]), week, short))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return []
    return sorted(samples, key=lambda sample: sample[0])


def _epoch(value):
    try:
        moment = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return (moment if moment.tzinfo else moment.astimezone()).timestamp()
    except (AttributeError, ValueError):
        return None


def _iso(value):
    return datetime.datetime.fromtimestamp(value).astimezone().isoformat(timespec="seconds")


def _price(model, prompt):
    """(entrada, saída, leitura) do modelo para um pedido com `prompt` tokens; modelo desconhecido conta como Opus."""
    name = next((name for name in PRICES if name in model), "opus")
    limit, factor = LONG_PROMPT.get(name, (0, 1))
    return tuple(price * factor for price in PRICES[name]) if limit and prompt > limit else PRICES[name]


def cost(message):
    """Peso da resposta em dólar de tabela; modelo desconhecido conta como Opus."""
    usage, model = message.get("usage") or {}, message.get("model") or ""
    if model == "<synthetic>":
        return 0
    total = 0
    for part in tokens.parts(usage):
        number = lambda key: part.get(key) or 0
        created, cached = number("cache_creation_input_tokens"), number("cache_read_input_tokens")
        entry, out, read = _price(model, number("input_tokens") + created + cached)
        hour = (part.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0
        total += (number("input_tokens") * entry + number("output_tokens") * out + cached * read
                  + max(0, created - hour) * entry * 1.25 + hour * entry * 2)
    return total / 1e6


def record_cost(record):
    """O mesmo para um registro somado do Tasks (`entrada`, `saida`, `cache_leitura`, `cache_escrita`, `modelo`).

    O registro não separa a escrita de 1 h da de 5 min nem os pedidos: a escrita conta como de 1 h, a das conversas,
    e o tamanho do pedido é a média das `requisicoes`."""
    number = lambda key: record.get(key) or 0
    prompt = number("entrada") + number("cache_leitura") + number("cache_escrita")
    entry, out, read = _price(record.get("modelo") or "", prompt / (number("requisicoes") or 1))
    return (number("entrada") * entry + number("saida") * out + number("cache_leitura") * read
            + number("cache_escrita") * entry * 2) / 1e6


def points(dollars):
    """Pontos como se mostram: inteiro, ou "menos de 1"."""
    value = dollars / POINT
    return "menos de 1" if value < 1 else str(int(value + .5))


def read_new(path, start=0):
    """Trecho novo da conversa: (posição, {mensagem: (momento, gasto)}, limites recusados).

    O Claude grava um registro por bloco da resposta, com o mesmo id; vale o maior. Linha pela metade fica para depois."""
    found, limits, position = {}, [], 0 if start > tokens.offset(path) else start
    try:
        for position, entry in tokens.entries(path, position, (b'"usage"', b'"quotaLimits"'), partial=False):
            moment = _epoch(entry.get("timestamp")) if entry and entry.get("type") == "assistant" else None
            if not moment:
                continue
            message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
            quota = entry.get("quotaLimits")
            if isinstance(quota, dict) and quota.get("status") == "rejected" and quota.get("resetsAt"):
                limits.append((moment, quota.get("rateLimitType"), quota["resetsAt"]))
            key = message.get("id") or entry.get("requestId")
            if key and isinstance(message.get("usage"), dict):
                key = hashlib.sha256(key.encode("utf-8")).hexdigest()[:10]
                found[key] = (moment, max(cost(message), found.get(key, (0, 0))[1]))
    except (OSError, TypeError):
        return start, {}, []
    return position, found, limits


# Gravação -------------------------------------------------------------------------
def _json(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _state(store):
    state = _json(store.root / "local" / "uso.json")
    for key in ("arquivos", "vistos", "gasto", "leituras", "publicado"):
        state.setdefault(key, {})
    state.setdefault("desde", time.time())
    return state


def _save(store, state, now):
    state["vistos"] = {key: at for key, at in state["vistos"].items() if at > now - SEEN}
    state["arquivos"] = {key: item for key, item in state["arquivos"].items() if item[1] > now - KEEP}
    for slots in state["gasto"].values():
        for slot in [slot for slot in slots if int(slot) * SLOT < now - KEEP]:
            del slots[slot]
    # Troca atômica sem forçar o disco, que custaria mais que todo o resto: se a energia cair, a próxima leitura corrige.
    target = store.root / "local" / "uso.json"
    target.parent.mkdir(exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")
    os.replace(temporary, target)


def _record(store, machine, entry, moment=None):
    moment = time.time() if moment is None else moment
    ts = datetime.datetime.fromtimestamp(moment).astimezone().isoformat(timespec="microseconds")
    _append(store.root / DIRECTORY / (_machine(machine) + ".jsonl"), dict(ts=ts, **entry))


class Book:
    """Registros de todas as máquinas, já lidos: contas, leituras, gasto e calibração."""

    def __init__(self, store, machine, state=None):
        self.machine, self.accounts, self.reserve = _machine(machine), dict(DEFAULT_ACCOUNTS), set(DEFAULT_RESERVE)
        self.identities, self.readings, self.sent, self.present = {}, {}, set(), time.time()
        self.ages = {}  # idade da leitura, em minutos, quando cada aviso saiu
        folder, rows = store.root / DIRECTORY, []
        for path in folder.glob("*.jsonl") if folder.is_dir() else ():
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    item = json.loads(line)
                    rows.append((_epoch(item["ts"]), item))
                except (ValueError, KeyError, TypeError):
                    continue  # linha parcial de outra máquina
        void = {(item.get("conta"), item.get("de")) for _, item in rows if item.get("tipo") == "anula"}
        for moment, item in sorted((row for row in rows if row[0]), key=lambda row: row[0]):
            if item.get("tipo") != "uso" or (item.get("conta"), item["ts"]) not in void:
                self._apply(moment, item)
        own = {key: {int(slot) * SLOT: value for slot, value in slots.items()}
               for key, slots in (_state(store) if state is None else state)["gasto"].items()}
        self.spent, self.calibration = [(SLOT, own)], {}
        for path in folder.glob("gasto-*.json") if folder.is_dir() else ():
            data = _json(path)
            for key, item in (data.get("calibragem") or {}).items():
                total = self.calibration.setdefault(key, [0, 0])
                total[0] += item["custo"]
                total[1] += item["pontos"]
            if path.stem != "gasto-" + self.machine:
                self.spent.append((HOUR, {key: {int(hour) * HOUR: value for hour, value in hours.items()}
                                          for key, hours in (data.get("gasto") or {}).items()}))

    def _apply(self, moment, item):
        kind, account = item.get("tipo"), item.get("conta")
        if not account or account in OUT_OF_SCOPE:
            return
        if kind == "conta":
            self.accounts.pop(account, None)
            if not item.get("removida"):
                self.accounts[account] = item.get("nome") or account
        elif kind == "identidade":
            self.identities[item["id"]] = (account, moment)
        elif kind == "papel":
            (self.reserve.add if item.get("reserva") else self.reserve.discard)(account)
        elif kind == "uso":
            self.readings.setdefault(account, []).append((moment, item))
        elif kind == "aviso":
            self.sent.add((account, item.get("aviso"), item.get("ciclo")))
            if isinstance(item.get("leitura_min"), (int, float)):
                self.ages.setdefault(account, []).append((moment, item["leitura_min"]))

    def account_of(self, identity):
        return self.identities.get(identity, (None, 0))[0]

    def ids(self, account):
        return [key for key, (name, _) in self.identities.items() if name == account]

    def since(self, account):
        """Quando a conta passou a ser acompanhada."""
        return min((self.identities[key][1] for key in self.ids(account)), default=0)

    def comparison(self, account, moment):
        """Estimativa no momento de uma leitura nova, para medir o erro; vazio se a base é anterior ao acompanhamento."""
        estimate = self.week(account, moment, before=moment)
        if not estimate or estimate["base"] < self.since(account):
            return {}
        return dict(estimado=round(estimate["usado"], 1), horas=round((moment - estimate["base"]) / HOUR, 1))

    def spending(self, account, start, end):
        """Gasto da conta no período, em todas as máquinas; a faixa cortada entra na proporção."""
        return sum(_between(table.get(key) or {}, width, start, end, self.present)
                   for width, table in self.spent for key in self.ids(account))

    def rate(self, account):
        """Dólar de tabela por ponto percentual da semana, ou None sem observação suficiente."""
        totals = [self.calibration[key] for key in self.ids(account) if key in self.calibration]
        money, points = sum(item[0] for item in totals), sum(item[1] for item in totals)
        return money / points if money > 0 and points >= MIN_POINTS else None

    def cycle(self, account, now):
        """(início, fim, aproximado) da semana vigente, projetada da última renovação conhecida."""
        known = [(_epoch(item.get("renova")), bool(item.get("aproximada"))) for _, item in self.readings.get(account, ())]
        known = [item for item in known if item[0]]
        exact = [item for item in known if not item[1]]
        if not known:
            return None
        end, approximate = (exact or known)[-1]
        end += max(0, -(-(now - end) // WEEK)) * WEEK
        while end - WEEK > now:
            end -= WEEK
        if end <= now:
            end += WEEK
        return end - WEEK, end, approximate

    def week(self, account, now, before=None):
        """Uso da semana em `now`: última leitura do ciclo mais o gasto desde ela. None sem base.

        Depois da renovação o ciclo começa em zero, mesmo sem leitura nova. `before` ignora leituras a partir dele."""
        cycle, limit = self.cycle(account, now), now if before is None else before
        start = cycle[0] if cycle else now - WEEK
        readings = self.readings.get(account, ())
        real = [(at, item["usado"]) for at, item in readings if isinstance(item.get("usado"), (int, float)) and at <= now]
        inside = [item for item in real if start <= item[0] and (item[0] < limit or before is None)]
        if inside:
            base, used = inside[-1]
        elif real and cycle:
            base, used = start, 0
        else:
            return None
        spent, rate = self.spending(account, base, now), self.rate(account)
        extra = spent / rate if rate else 0
        return dict(usado=min(100, used + extra), base=base, lido=inside[-1][0] if inside else None,
                    leitura=used if inside else None, real=bool(inside) and extra < 0.5 and (bool(rate) or spent < 0.01),
                    sem_calibragem=not rate and spent >= 0.01)

    def short(self, account, now):
        """Última leitura da janela de 5 horas que ainda vale. A do aplicativo vem sem renovação e usa a já conhecida."""
        rows = self.readings.get(account, ())
        known = [_epoch((item.get("curta") or {}).get("renova")) for _, item in rows]
        for at, item in reversed(rows):
            data = item.get("curta") or {}
            if isinstance(data.get("usado"), (int, float)):
                end = _epoch(data.get("renova")) or next((end for end in reversed(known) if end and end - SHORT <= at < end), None)
                return (data["usado"], at, end) if at <= now < (end or at + SHORT) else None
        return None


def _between(table, width, start, end, present=None):
    """Gasto no período. A faixa em andamento vai só até `present`: o que ela tem já aconteceu."""
    total = 0
    for slot, value in table.items():
        stop = min(slot + width, max(present, slot + 1)) if present else slot + width
        if stop > start and slot < end:
            total += value * (min(end, stop) - max(start, slot)) / (stop - slot)
    return total


# Leitura do fim da resposta -------------------------------------------------------
def _collect(state, identity, transcript, now):
    """Soma o trecho novo da conversa e dos subagentes dela, que o Claude grava ao lado. Devolve os limites recusados."""
    limits, slots = [], state["gasto"].setdefault(identity, {})
    paths = [Path(transcript), *Path(transcript).with_suffix("").glob("subagents/**/agent-*.jsonl")]
    for path in paths:
        key = _short(str(path))
        position, _ = state["arquivos"].get(key) or (0, 0)
        try:
            if path.stat().st_size == position:
                continue
        except OSError:
            continue
        position, messages, refused = read_new(path, position)
        state["arquivos"][key] = [position, now]
        oldest = max(state["desde"], now - SEEN)  # antes da instalação a conta usada é desconhecida
        limits += [item for item in refused if item[0] >= oldest]
        for message, (moment, value) in messages.items():
            if moment < oldest or message in state["vistos"]:
                continue
            state["vistos"][message] = int(moment)
            slot = str(int(moment // SLOT))
            slots[slot] = round(slots.get(slot, 0) + value, 5)
    return limits


def _drop(samples):
    """Primeira leitura depois da última queda da semana: renovação aproximada, quando ninguém a informou."""
    found = None
    for before, after in zip(samples, samples[1:]):
        if after[2] < before[2] and after[0] - before[0] < WEEK:
            found = after[0]
    return found


def _import(store, machine, state, book, samples):
    """Leituras novas do aplicativo viram registros `uso`, com a estimativa do mesmo momento para medir o erro."""
    changed = False
    for identity in {sample[1] for sample in samples}:
        account = book.account_of(identity)
        if not account:
            continue
        own, last = [item for item in samples if item[1] == identity], state["leituras"].get(identity)
        fresh = [item for item in own if not last or item[0] > last[0]]
        for moment, _, week, short in fresh if last else fresh[-1:]:
            if last and last[1] == week and moment - last[0] < HOUR:
                continue
            cycle = book.cycle(account, moment)
            entry = dict(tipo="uso", conta=account, usado=week, fonte="aplicativo")
            # A renovação já conhecida não é copiada: o aplicativo não a informa, e a cópia valeria mais que uma mudança
            # de data lida em outra máquina.
            if (not cycle or cycle[2]) and _drop(own):
                entry.update(renova=_iso(_drop(own) + WEEK), aproximada=True)
            entry.update(book.comparison(account, moment))
            if isinstance(short, (int, float)):
                entry["curta"] = dict(usado=short)
            _record(store, machine, entry, moment)
            book._apply(moment, entry)
            last, changed = [moment, week], True
        if last:
            state["leituras"][identity] = last
    return changed


def _keep(store, machine, state, book, now):
    """Leitura guardada pelo Claude Code vira registro `uso`, com a estimativa do mesmo momento para medir o erro."""
    found = claude_reading()
    account = book.account_of(found[1]) if found else None
    if not account or found[0] > now + 60 or found[0] <= (state["leituras"].get(found[1]) or (0,))[0]:
        return False
    moment, identity, fields = found
    entry = dict(tipo="uso", conta=account, fonte="claude", **fields, **book.comparison(account, moment))
    _record(store, machine, entry, moment)
    book._apply(moment, entry)
    book.readings[account].sort(key=lambda row: row[0])
    state["leituras"][identity] = [moment, fields["usado"]]
    return True


def _wanted(book, account, state, now):
    """Já é hora de pedir outra leitura? A cada 15 minutos de uso, ou 5 perto de um limite."""
    last = max((at for at, item in book.readings.get(account, ()) if isinstance(item.get("usado"), (int, float))), default=0)
    week, short = book.week(account, now), book.short(account, now)
    near = (week and week["usado"] >= NEAR) or (short and short[0] >= NEAR)
    return now - max(last, state.get("consulta", 0)) >= (ASK_NEAR if near else ASK)


def ask():
    """Pede a leitura em segundo plano: a resposta não espera por ela."""
    from background import launch
    launch([sys.executable, Path(__file__).resolve().parents[1] / "yabook_tasks.py", "uso", "atualizar"])


def _run_usage(folder):
    """Roda `claude -p /usage` só até a leitura chegar. O resto do comando resume as conversas do computador, o que demora."""
    from host_claude import find_claude
    before, binary = claude_reading(), os.environ.get("CLAUDE_CODE_EXECPATH")
    binary = binary if binary and Path(binary).is_file() else find_claude()
    if not binary:
        return False
    session = ("CLAUDECODE", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_MESSAGING_SOCKET",
               "CLAUDE_CODE_MESSAGING_TOKEN")
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # Modo seguro: sem hooks, plugins nem MCP, este comando não chama a si mesmo nem deixa conversa gravada.
    folder.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen([binary, "-p", "/usage", "--safe-mode", "--no-session-persistence"], cwd=folder,
                               env={key: value for key, value in os.environ.items() if key not in session},
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **quiet)
    try:
        end = time.monotonic() + WAIT
        while time.monotonic() < end:
            finished = process.poll() is not None
            found = claude_reading()
            if found and (not before or found[0] > before[0]):
                return True
            if finished:
                return False
            time.sleep(.25)
        return False
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()


def update(store, machine):
    """Leitura real agora, para a conta conectada. Sem Claude Code ou sem resposta, fica a última, com a hora dela."""
    found, identity = claude_reading(), current_identity()
    login = current_identity(dict(os.environ, CLAUDE_CODE_ORGANIZATION_UUID=""))
    # Com outra conta no login desta máquina, a leitura seria da conta errada: nem pede.
    if login == identity and (not found or time.time() - found[0] > SNAPSHOT):
        _run_usage(store.root / "local")
    with store.lock():
        now, state = time.time(), _state(store)
        book = Book(store, machine, state)
        fresh = _keep(store, machine, state, book, now)
        _save(store, state, now)
        # Sem notificação do sistema, o aviso fica para o fim da próxima resposta, que o mostra na conversa.
        texts = _warn(store, machine, book, now) if fresh and can_notify() else []
    if texts:
        notify("\n".join(texts))
    return dict(atualizado=fresh, conta=Book(store, machine).account_of(identity))


def chains(samples):
    """Trechos com o aplicativo aberto e o percentual subindo: (identificador, início, fim, pontos)."""
    previous = {}
    for sample in samples:
        before = previous.get(sample[1])
        previous[sample[1]] = sample
        if before and sample[0] - before[0] <= CHAIN and sample[2] >= before[2]:
            yield sample[1], before[0], sample[0], sample[2] - before[2]


def _calibrate(state, samples, now):
    """Refaz a calibração desta máquina: a importada do histórico mais o observado depois dela."""
    base = state.get("calibragem") or {}
    result = {key: dict(value) for key, value in (base.get("contas") or {}).items()}
    start = max(base.get("ate", 0), state["desde"], now - KEEP)
    for identity, begin, end, points in chains(samples):
        if begin >= start:
            item = result.setdefault(identity, dict(custo=0, pontos=0))
            spent = {int(slot) * SLOT: value for slot, value in state["gasto"].get(identity, {}).items()}
            item["custo"] += _between(spent, SLOT, begin, end)
            item["pontos"] += points
    return {key: dict(custo=round(item["custo"], 2), pontos=item["pontos"]) for key, item in result.items() if item["custo"]}


def _publish(store, machine, state, calibration, force=False):
    """Grava o gasto por hora para as outras máquinas, só quando mudou o bastante."""
    totals = {key: round(sum(slots.values()), 2) for key, slots in state["gasto"].items()}
    before = state["publicado"]
    if not force and all(abs(value - before.get(key, 0)) < PUBLISH for key, value in totals.items()):
        return
    hours = {}
    for key, slots in state["gasto"].items():
        table = hours.setdefault(key, {})
        for slot, value in slots.items():
            hour = str(int(slot) * SLOT // HOUR)
            table[hour] = table.get(hour, 0) + value
        hours[key] = {hour: round(value, 2) for hour, value in sorted(table.items())}
    atomic_write(store.root / DIRECTORY / ("gasto-%s.json" % _machine(machine)),
                 json.dumps(dict(gasto=hours, calibragem=calibration), indent=1, sort_keys=True) + "\n")
    state["publicado"] = totals


def after_reply(cfg, transcript, limited=False, wait=None):
    """Fim da resposta: conta o trecho novo, corrige pela leitura real e devolve o texto que não pôde ser notificado."""
    from .capture import open_store
    store, tasks_cfg = open_store(cfg)
    identity = current_identity() if store and transcript else ""
    if not identity:
        return ""
    machine, now = tasks_cfg.get("machine"), time.time()
    with store.lock(wait):
        state = _state(store)
        limits = _collect(state, identity, transcript, now)
        for _ in range(3 if limited and not limits else 0):  # o registro da recusa pode chegar ao arquivo depois do hook
            time.sleep(0.3)
            limits = _collect(state, identity, transcript, now)
            if limits:
                break
        book = Book(store, machine, state)
        account = book.account_of(identity)
        refused = {(kind, renews): moment for moment, kind, renews in limits}  # cada tentativa repete a recusa
        # A conversa retomada vira outro arquivo, com a recusa antiga dentro: o instante diz que ela já foi lida, por esta
        # máquina ou pelo registro, e ela não passa para a conta conectada agora (#1038).
        read = {round(at, 3) for rows in book.readings.values() for at, item in rows if item.get("fonte") == "limite"}
        read |= {round(at, 3) for at, _, _ in limits if "recusa:%.3f" % at in state["vistos"]}
        state["vistos"].update(("recusa:%.3f" % at, int(at)) for at, _, _ in limits)
        refused = {key: moment for key, moment in refused.items() if round(moment, 3) not in read}
        for (kind, renews), moment in refused.items() if account else ():
            full = dict(usado=100, renova=_iso(renews))
            entry = dict(tipo="uso", conta=account, fonte="limite")
            entry.update(dict(curta=full) if kind == "five_hour" else full if kind == "seven_day" else {})
            if len(entry) > 3 and renews > now:
                _record(store, machine, entry, moment)
                book._apply(moment, entry)
        path = app_history()
        stamp = path.stat().st_mtime if path else None
        samples = app_samples(path) if path and stamp != state.get("aplicativo") else []
        calibration = None
        if samples:
            calibration = _calibrate(state, samples, now)
            _import(store, machine, state, book, samples)
            state["aplicativo"] = stamp
        _keep(store, machine, state, book, now)
        wanted = bool(account) and _wanted(book, account, state, now)
        if wanted:
            state["consulta"] = now  # gravado antes de pedir: outra conversa não pede de novo
        published = _json(store.root / DIRECTORY / ("gasto-%s.json" % _machine(machine))).get("calibragem") or {}
        if calibration is not None:  # dias sem o aplicativo deixam poucos pontos na janela: vale a calibração já publicada
            kept = {key: value for key, value in published.items()
                    if calibration.get(key, {}).get("pontos", 0) < min(MIN_POINTS, value.get("pontos", 0))}
            calibration = {**calibration, **kept}
        _publish(store, machine, state, published if calibration is None else calibration,
                 force=calibration is not None and calibration != published)
        _save(store, state, now)
        if calibration is not None:
            book = Book(store, machine, state)
        texts = _warn(store, machine, book, now)
    if wanted:
        ask()
    if not texts or notify("\n".join(texts)):
        return ""
    return "\n".join(texts)


def _warn(store, machine, book, now):
    """Textos dos avisos novos, gravados antes de notificar para outra conversa não repetir, com a idade da leitura."""
    accounts = summary(book, now)
    read = {item["conta"]: _epoch((item.get("leitura") or {}).get("lido")) for item in accounts}
    texts = []
    for account, notice, cycle, text in due(book, accounts, now):
        age = dict(leitura_min=max(0, round((now - read[account]) / 60))) if read[account] else {}
        _record(store, machine, dict(tipo="aviso", conta=account, aviso=notice, ciclo=cycle, **age))
        if text:
            texts.append(text)
    return texts


# Resumo e avisos ------------------------------------------------------------------
def summary(book, now=None):
    """Uma linha por conta, na ordem de uso: as que são gastas primeiro e, por último, a reserva."""
    now, result = time.time() if now is None else now, []
    for account, name in sorted(book.accounts.items(), key=lambda item: (item[0] in book.reserve, item[1])):
        item = dict(conta=account, nome=name, reserva=account in book.reserve, estado="sem_dados",
                    identificada=bool(book.ids(account)))
        cycle, week, short = book.cycle(account, now), book.week(account, now), book.short(account, now)
        if cycle:
            item.update(renova=_iso(cycle[1]), renova_aproximada=cycle[2])
        if week:
            item.update(estado="real" if week["real"] else "estimado", usado=round(week["usado"], 1),
                        resta=round(100 - week["usado"], 1))
            if week["lido"]:
                item["lido"] = _iso(week["lido"])
                item["leitura"] = dict(usado=week["leitura"], lido=item["lido"], antiga=now - week["lido"] > OLD)
            if week["sem_calibragem"]:
                item["sem_calibragem"] = True
            if item["reserva"] and cycle:
                item["meta"] = _goal(book, account, now, cycle, week["usado"])
        item["curta"] = dict(usado=short[0], lido=_iso(short[1]), antiga=now - short[1] > OLD) if short else None
        if short and short[2]:
            item["curta"]["renova"] = _iso(short[2])
        result.append(item)
    usable = next((item for item in result if item["estado"] != "sem_dados" and not _full(item)), None)
    if usable:
        usable["usar_agora"] = True
    return result


def _full(item):
    return item.get("usado", 0) >= 99.5 or (item.get("curta") or {}).get("usado", 0) >= 99.5


def day_start(readings, begin, now):
    """Uso no começo de hoje, pelas leituras reais [(momento, usado)] da semana que começou em `begin`.

    Vale a da noite anterior, a primeira do dia ou a última que houver. Zero se a semana começou hoje; None sem leitura."""
    midnight = datetime.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    if begin >= midnight:
        return 0
    inside = [row for row in readings if begin <= row[0] <= now]
    night = [used for at, used in inside if midnight - NIGHT <= at < midnight]
    return night[-1] if night else next((used for at, used in inside if at >= midnight), inside[-1][1] if inside else None)


def day_goal(start, days):
    """Até onde ir hoje: o que faltava para GOAL no começo do dia, em partes iguais até a manhã da renovação, em `days` dias."""
    return start + (GOAL - start) * min(1, 1 / (days + MORNING)) if start < GOAL else GOAL


def _goal(book, account, now, cycle, used):
    """Meta do dia, a mesma da tela Semana. A sobra passa adiante; na manhã da renovação ela chega a GOAL."""
    start = day_start([(at, item["usado"]) for at, item in book.readings.get(account, ())
                       if isinstance(item.get("usado"), (int, float))], cycle[0], now)
    start = used if start is None else min(start, used)
    date = lambda moment: datetime.date.fromtimestamp(moment)
    until = day_goal(start, (date(cycle[1]) - date(now)).days)
    return dict(pontos=round(max(0, until - start), 1), usado_hoje=round(used - start, 1), ate=round(until, 1))


def _percent(value):
    return ("%g" % round(value)) + "%"


def _clock(iso):
    moment = datetime.datetime.fromisoformat(iso)
    days = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
    return "%s às %s" % (days[moment.weekday()], moment.strftime("%Hh%M").replace("h00", "h"))


def due(book, accounts, now):
    """Avisos ainda não dados: (conta, aviso, ciclo, texto). Texto vazio marca o que um aviso maior já cobriu.

    Limite e meta só avisam pela leitura real: a estimativa pode passar do valor do aplicativo e avisar antes da hora."""
    found = []
    for item in accounts:
        if item["estado"] == "sem_dados" or not item["identificada"]:
            continue
        name, cycle, read = item["nome"], (item.get("renova") or "")[:10], item.get("leitura")
        real = read["usado"] if read else 0
        used = "%s da semana, lido às %s" % (_percent(real), read["lido"][11:16].replace(":", "h")) if read else ""
        others = [other for other in accounts if other is not item and other["estado"] != "sem_dados" and not _full(other)]
        switch = " Use %s: restam %s%s." % (others[0]["nome"], "cerca de " if others[0]["estado"] == "estimado" else "",
                                            _percent(others[0]["resta"])) if others else \
            " Nenhuma outra conta com limite conhecido: hora de parar."
        steps = []  # do maior para o menor; só o maior vira texto
        if real >= 99.5:
            steps.append(("limite", cycle, "%s chegou ao limite da semana.%s" % (name, switch)))
        if item["reserva"]:
            for mark in (90, 75):
                if real >= mark:
                    steps.append((str(mark), cycle, "%s está em %s. Renova %s." % (
                        name, used, _clock(item["renova"]) if cycle else "em data desconhecida")))
        found += _highest(book, item["conta"], steps)
        short = item["curta"] or {}
        if short.get("usado", 0) >= 99.5:
            until = " Volta às %s." % short["renova"][11:16].replace(":", "h") if short.get("renova") else ""
            found += _highest(book, item["conta"], [("limite-5h", short.get("renova") or short["lido"],
                                                     "%s chegou ao limite de 5 horas.%s%s" % (name, until, switch))])
        bounds = book.cycle(item["conta"], now)
        if not bounds:
            continue
        if bounds[0] > book.since(item["conta"]):
            found += _highest(book, item["conta"], [("renovou", cycle, "%s renovou o limite da semana." % name)])
        if not read or not item["reserva"]:
            continue
        if bounds[1] - now <= DAY:
            if real <= 90 and not read["antiga"]:
                found += _highest(book, item["conta"], [("sobra", cycle, "%s renova %s e ainda restam %s: pode usar." % (
                    name, _clock(item["renova"]), _percent(100 - real)))])
            continue
        goal, today, steps = _goal(book, item["conta"], now, bounds, real), _iso(now)[:10], []
        if not goal["pontos"]:  # o dia já começou acima da meta: os avisos de 75% e 90% cobrem
            continue
        if goal["usado_hoje"] >= goal["pontos"]:
            steps.append(("meta", today, "Meta de hoje atingida em %s: %s usados. Está em %s." % (
                name, _percent(goal["usado_hoje"]), used)))
        if goal["usado_hoje"] >= goal["pontos"] * .8:
            steps.append(("meta-perto", today, "Perto da meta de hoje em %s: %s de %s." % (
                name, _percent(goal["usado_hoje"]), _percent(goal["pontos"]))))
        found += _highest(book, item["conta"], steps)
    return found


def _highest(book, account, steps):
    new = [(account, notice, cycle, text) for notice, cycle, text in steps if (account, notice, cycle) not in book.sent]
    if not new or (account, steps[0][0], steps[0][1]) in book.sent:
        return [(*item[:3], "") for item in new]  # o maior já foi dado
    return [new[0]] + [(*item[:3], "") for item in new[1:]]


# O texto vai por variável de ambiente, nunca dentro do comando.
_TOAST = r"""
[void][Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]
$x=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(1)
$t=$x.GetElementsByTagName('text')
[void]$t.Item(0).AppendChild($x.CreateTextNode($env:YABOOK_TITULO))
[void]$t.Item(1).AppendChild($x.CreateTextNode($env:YABOOK_TEXTO))
if($env:YABOOK_LINK){ $x.DocumentElement.SetAttribute('activationType','protocol'); $x.DocumentElement.SetAttribute('launch',$env:YABOOK_LINK) }
$id='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""


def can_notify():
    import shutil
    return os.name == "nt" or (sys.platform != "darwin" and bool(shutil.which("notify-send")))


def notify(text, title="Limite do Claude", link=""):
    """Notificação do sistema, que abre `link` no clique (só no Windows); False quando não há como mostrar, e o texto volta para a conversa."""
    import base64
    from background import launch
    if not can_notify():
        return False
    try:
        if os.name == "nt":
            script = base64.b64encode(_TOAST.encode("utf-16-le")).decode()
            launch(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", script],
                   env=dict(os.environ, YABOOK_TITULO=title, YABOOK_TEXTO=text, YABOOK_LINK=link))
            return True
        return not subprocess.run(["notify-send", "--app-name=YABook", "--", title, text], timeout=3,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    except (OSError, subprocess.SubprocessError):
        return False


# Comando `task uso` e tela Agentes ------------------------------------------------
def overview(store, machine, now=None):
    """O que a tela e o comando mostram. Conta vista sem nome aparece à parte, para ser nomeada uma vez."""
    book = Book(store, machine)
    path = app_history()
    seen = {key for _, table in book.spent for key in table} | {sample[1] for sample in (app_samples(path) if path else ())}
    current = current_identity()
    return dict(contas=summary(book, now), conectada=book.account_of(current),
                sem_nome=sorted(key for key in seen | ({current} - {""}) if not book.account_of(key)))


def name_account(store, machine, name, identity=None, reserve=None):
    """Liga um nome à conta conectada (ou à informada por `identity`) e define se ela é a reserva."""
    name = " ".join((name or "").split())
    if not name or len(name) > MAX_NAME:
        raise ValueError("Informe --conta com até %d caracteres" % MAX_NAME)
    if find_terms("\n".join((name, slug(name, limit=MAX_NAME), identity or "")), store.terms):
        raise ValueError("Nome ou identificador da conta com termo confidencial; reescreva")
    with store.lock():
        book = Book(store, machine)
        known = {title.casefold(): key for key, title in {**DEFAULT_ACCOUNTS, **book.accounts}.items()}
        key = known.get(name.casefold()) or (name if name in book.accounts else slug(name, limit=MAX_NAME))
        if key in OUT_OF_SCOPE:
            raise ValueError("O Codex fica fora desta leitura")
        identity = identity or (current_identity() if reserve is None or not book.ids(key) else None)
        if key not in book.accounts:
            _record(store, machine, dict(tipo="conta", conta=key, nome=name))
        if identity and book.account_of(identity) != key:
            _record(store, machine, dict(tipo="identidade", conta=key, id=identity))
        if reserve is not None:
            _record(store, machine, dict(tipo="papel", conta=key, reserva=reserve))
        state, path = _state(store), app_history()
        if path:
            _import(store, machine, state, Book(store, machine, state), app_samples(path))
        _save(store, state, time.time())
    return overview(store, machine)


def _reading(used, renews, label, longest):
    if used is not None and not 0 <= used <= 100:
        raise ValueError("Informe --usado%s entre 0 e 100" % label)
    end = _epoch(renews)
    if end is None:
        raise ValueError("Informe --renova%s como AAAA-MM-DD HH:MM" % label)
    if not time.time() < end <= time.time() + longest:
        raise ValueError("A data de --renova%s está fora da janela desse limite" % label)
    return dict({} if used is None else dict(usado=used), renova=_iso(end))


def record_reading(store, machine, account, used=None, renews=None, short_used=None, short_renews=None):
    """Leitura que o aplicativo ou a extensão mostram; a renovação sozinha também vale."""
    entry = dict(tipo="uso", fonte="informada")
    if used is not None or renews:
        entry.update(_reading(used, renews, "", WEEK + DAY))
    if short_used is not None or short_renews:
        entry["curta"] = _reading(short_used, short_renews, "-5h", SHORT + 600)
    if len(entry) == 2:
        raise ValueError("Informe --usado e --renova, ou --usado-5h e --renova-5h")
    with store.lock():
        book, wanted = Book(store, machine), (account or "").strip().casefold()
        entry["conta"] = next((key for key, name in book.accounts.items() if wanted in (key, name.casefold())), None)
        if not entry["conta"]:
            raise ValueError("Conta não encontrada; use uma destas: " + ", ".join(book.accounts.values()))
        now = time.time()
        if used is not None:
            entry.update(book.comparison(entry["conta"], now))
        _record(store, machine, entry, now)
    return overview(store, machine)


def calibrate_history(store, machine, projects=None, days=15):
    """Calibra uma vez pelas conversas já gravadas e pelas leituras antigas do aplicativo. Lê tudo: fora do hook."""
    path, now = app_history(), time.time()
    if not path:
        raise ValueError("Sem histórico do aplicativo nesta máquina; a calibração chega pelo sync das outras")
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    folder = Path(projects) if projects else (Path(base) if base else Path.home() / ".claude") / "projects"
    messages = {}
    for file in folder.rglob("*.jsonl"):
        if file.stat().st_mtime > now - days * DAY:
            for key, item in read_new(file)[1].items():
                messages[key] = max(item, messages.get(key, item), key=lambda value: value[1])
    samples, totals = [item for item in app_samples(path) if item[0] > now - days * DAY], {}
    for identity, begin, end, points in chains(samples):
        item = totals.setdefault(identity, dict(custo=0, pontos=0))
        item["custo"] += sum(value for moment, value in messages.values() if begin < moment <= end)
        item["pontos"] += points
    with store.lock():
        state = _state(store)
        state["calibragem"] = dict(ate=samples[-1][0] if samples else now, contas=totals)
        calibration = _calibrate(state, samples, now)
        _publish(store, machine, state, calibration, force=True)
        _save(store, state, now)
        book = Book(store, machine, state)
    return dict(contas=[dict(conta=name, pontos=sum(calibration.get(key, {}).get("pontos", 0) for key in book.ids(account)),
                             dolar_por_ponto=round(book.rate(account), 2) if book.rate(account) else None)
                        for account, name in book.accounts.items()])


def void_copies(store, machine, preview=False):
    """Anula a recusa gravada em mais de uma conta: vale a primeira, de quem a recebeu (#1038).

    Nada é apagado: cada cópia ganha um registro `anula`, que as contas passam a respeitar."""
    with store.lock():
        files, void = [], set()
        for path in sorted((store.root / DIRECTORY).glob("*.jsonl")):
            rows = []
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    item = json.loads(line)
                    rows.append((round(_epoch(item["ts"]), 3), item))
                except (ValueError, KeyError, TypeError):
                    continue
            files.append(rows)
            void |= {(item.get("conta"), item.get("de")) for _, item in rows if item.get("tipo") == "anula"}
        copies = []
        for rows in files:  # a ordem do arquivo é a da gravação
            first = {}
            for moment, item in rows:
                if item.get("tipo") == "uso" and item.get("fonte") == "limite":
                    original = first.setdefault(moment, item.get("conta"))
                    if item.get("conta") != original and (item.get("conta"), item["ts"]) not in void:
                        copies.append(dict(conta=item.get("conta"), quando=item["ts"], recebida_por=original))
        if preview:
            return dict(copias=copies, previa=True)
        for item in copies:
            _record(store, machine, dict(tipo="anula", conta=item["conta"], de=item["quando"]))
    return dict(copias=copies)


def errors(store, machine, days=7, now=None):
    """Diferença entre a estimativa e a leitura real, por conta (#815), e a idade da leitura quando um aviso saiu (#965)."""
    now, book, result = time.time() if now is None else now, Book(store, machine), []
    for account, name in book.accounts.items():
        rows = [(abs(item["usado"] - item["estimado"]), item.get("horas", 0)) for at, item in book.readings.get(account, ())
                if at > now - days * DAY and "estimado" in item and "usado" in item]
        worst, ages = max(rows, default=None), [age for at, age in book.ages.get(account, ()) if at > now - days * DAY]
        result.append(dict(conta=name, comparacoes=len(rows), erro_maximo=round(worst[0], 1) if worst else None,
                           horas_sem_leitura=worst[1] if worst else None,
                           erro_medio=round(sum(row[0] for row in rows) / len(rows), 1) if rows else None,
                           avisos=len(ages), leitura_no_aviso_max_min=max(ages, default=None)))
    return dict(dias=days, limite=3, contas=result)
