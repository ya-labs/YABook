"""Ficha de horas sugerida a partir das janelas de atividade e dos lançamentos manuais.

A captura deduplica janelas simultâneas. O rateio sugere margem de até 50%,
limitada a 1h por código e ao saldo da jornada, sem forçar seu preenchimento.
Demanda (chamado) dispensa observação. Nas demais linhas a observação resume o
que foi feito no dia para colar no sistema de horas: `Desenvolvimento: item;
item.`, com o texto curto `ficha` de cada tarefa (ou o título), sem registro,
datas nem números de demanda ou issue.
"""
import datetime
import json
import math
import re
import uuid
from pathlib import Path

from . import tree
from .events import _machine

LEGACY_WINDOW_MINUTES = 15
WINDOW_MINUTES = 30
_CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]|24:00")


def _clock_minutes(value):
    if not isinstance(value, str) or not _CLOCK.fullmatch(value):
        return None
    return int(value[:2]) * 60 + int(value[3:])


def manual_time(hours, inicio=None, fim=None):
    """Valida a duração ou deriva as horas de um intervalo do mesmo dia."""
    if inicio is not None or fim is not None:
        start, end = _clock_minutes(inicio), _clock_minutes(fim)
        if start is None or end is None or start >= end:
            raise ValueError("Informe início e fim em HH:MM, com fim após o início no mesmo dia")
        if hours is not None:
            raise ValueError("Informe a duração ou o intervalo; a duração do intervalo é calculada")
        return dict(horas=(end - start) / 60, inicio=inicio, fim=fim)
    try:
        value = float(str(hours).replace(",", ".").rstrip("hH"))
    except (TypeError, ValueError) as error:
        raise ValueError("Informe horas ou um intervalo com início e fim") from error
    if not 0 < value <= 24:
        raise ValueError("Horas fora do intervalo do dia")
    return dict(horas=value)


def attribution(data, index=None):
    """(tipo, código) na ficha, ou None quando a tarefa é pessoal (extra).

    O código é o do próprio tipo da tarefa; sem ele, o do ancestral mais próximo
    na cadeia de `pai` (o do tipo dele, senão demanda ou projeto). Trabalho sem
    código entra como linha `trabalho` para a pessoa ajustar.
    """
    index = index or {data["id"]: data}
    if tree.personal(data, index):
        return None
    found = tree.nearest_code(data, index)
    if data.get("tipo") == "especificacao" and found:
        return "especificacao", found[1]
    return found or ("trabalho", "")


def window_records(root, day, machine=None, joined=None):
    """Janelas corrigidas, horas sem horário, observações e intervalos informados.

    `joined`: dicionário que recebe, por linha da ficha, as janelas originais reunidas nela."""
    if machine is not None and not isinstance(machine, str):
        raise ValueError("ficha.maquina precisa ser um identificador de máquina em texto")
    # As janelas usam o identificador normalizado. Lançamentos manuais antigos
    # podem estar em um arquivo com o identificador original.
    selected = {f"{day[:7]}-{name}.jsonl" for name in {machine, _machine(machine)}} if machine else set()
    entries = (
        (entry, not selected or path.name in selected)
        for path in sorted(Path(root, "horas").glob(day[:7] + "-*.jsonl"))
        for entry in _hour_entries(path)
        if entry.get("data") == day
    )
    return _resolve_windows(entries, joined)


def _hour_entries(path):
    try:
        lines = path.read_text(encoding="utf-8").split("\n")  # splitlines quebraria a observação em U+2028
    except FileNotFoundError:
        return
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("tarefa"):
            yield entry


def _resolve_windows(entries, joined=None):
    windows, corrections, manual, notes, timed = {}, {}, {}, {}, {}
    for entry, include_hours in entries:
        kind = entry.get("tipo")
        if kind == "janela" and include_hours and entry.get("janela"):
            key = (entry["janela"], entry["tarefa"])
            minutes = entry.get("minutos", LEGACY_WINDOW_MINUTES)
            if isinstance(minutes, int) and minutes in (LEGACY_WINDOW_MINUTES, WINDOW_MINUTES):
                windows[key] = max(windows.get(key, 0), minutes)
        elif kind == "correcao" and entry.get("janela") and isinstance(entry.get("ignorar"), bool):
            key = (entry["janela"], entry["tarefa"])
            order = (entry.get("ts", ""), entry.get("id", ""))
            if key not in corrections or order > corrections[key][0]:
                corrections[key] = (order, entry["ignorar"], entry.get("para") or None)
        elif kind == "manual" and include_hours:
            task = entry["tarefa"]
            start, end = _clock_minutes(entry.get("inicio")), _clock_minutes(entry.get("fim"))
            if start is not None and end is not None and start < end:
                key = (entry["inicio"], entry["fim"], task)
                timed[key] = dict(janela=key[0], fim=key[1], tarefa=task, minutos=end - start, ignorar=False)
            else:
                manual[task] = manual.get(task, 0) + float(entry.get("horas", 0))
            if entry.get("obs"):
                notes.setdefault(task, []).append(entry["obs"])
    # Chaves iguais no destino representam uma única janela. Prefira a janela
    # vigente mais longa e, na mesma duração, a que já estava no destino.
    rows = {}
    for (start, task), minutes in sorted(windows.items()):
        _, ignored, target = corrections.get((start, task), (None, False, None))
        key = (start, target or task)
        if joined is not None:
            joined.setdefault(key, []).append((task, ignored))
        previous = rows.get(key)
        priority = (not ignored, minutes, not target)
        if previous and priority <= (not previous["ignorar"], previous["minutos"], "origem" not in previous):
            continue
        rows[key] = dict(janela=start, tarefa=key[1], minutos=minutes, ignorar=ignored,
                         **({"origem": task} if target else {}))
    return [rows[key] for key in sorted(rows)], manual, notes, [timed[key] for key in sorted(timed)]


def activity(root, day):
    """Horas estimadas por tarefa, respeitando correções sem apagar o histórico."""
    windows, manual, notes, intervals = window_records(root, day)
    return accumulated_activity(windows, manual, intervals), notes


def accumulated_activity(windows, manual, intervals=()):
    return activity_totals(windows, manual, intervals)[2]


def correct_windows(store, machine, day, corrections):
    """Acrescenta correções reversíveis; a chave representa a janela entre máquinas."""
    with store.lock():
        selected = store.config().get("ficha", {}).get("maquina")
        joined = {}
        available = {(r["janela"], r["tarefa"]): r for r in window_records(store.root, day, selected, joined)[0]}
        seen, entries = set(), []
        for item in corrections:
            key = (item.get("janela"), item.get("tarefa"))
            row = available.get(key)
            if row is None or key in seen or not isinstance(item.get("ignorar", row["ignorar"]), bool):
                raise ValueError("Correção de janela inválida ou desatualizada")
            seen.add(key)
            target = item.get("para", row["tarefa"])
            if target and target != row["tarefa"]:
                store.get(target)  # destino precisa existir
            # A linha pode reunir janelas de várias tarefas: sem corrigir todas, a escondida reaparece.
            origins = dict(joined[key])
            if target != row["tarefa"] and (not target or target in origins):  # desfaz: só a que veio de lá volta
                back = target or row.get("origem", row["tarefa"])
                origins = {back: origins[back]}
            for raw, ignored in origins.items():
                entries.append(dict(janela=item["janela"], tarefa=raw, ignorar=item.get("ignorar", ignored),
                                    para=None if target == raw else target))
        path = Path(store.root, "horas", "%s-%s.jsonl" % (day[:7], _machine(machine)))
        path.parent.mkdir(exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            for item in entries:
                entry = dict(tipo="correcao", data=day, janela=item["janela"], tarefa=item["tarefa"],
                             ignorar=item["ignorar"], ts=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="microseconds"),
                             id=uuid.uuid4().hex, **({"para": item["para"]} if item["para"] else {}))
                stream.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n")



def _chats_by_start(store, day, source):
    """{início: conversas que marcaram a janela da tarefa}; janela antiga não diz a conversa."""
    found = {}
    for path in sorted((store.root / "horas").glob("%s-*.jsonl" % day[:7])):
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("tipo") == "janela" and row.get("data") == day and row.get("tarefa") == source:
                found.setdefault(row.get("janela"), set()).add(row.get("conversa"))
    return found


def move_windows(store, machine, day, source, target, starts=None, chat=None):
    """Move as janelas de um dia de uma tarefa para outra (todas ou as indicadas). Com `chat`, só as que só essa conversa
    marcou; as que outra também marcou ficam e voltam em `compartilhadas`."""
    if source == target:
        raise ValueError("Origem e destino são a mesma tarefa")
    store.get(target)
    selected = store.config().get("ficha", {}).get("maquina")
    rows = [r for r in window_records(store.root, day, selected)[0]
            if r["tarefa"] == source and (not starts or r["janela"] in starts)]
    shared = []
    if chat:
        by_start = _chats_by_start(store, day, source)
        shared = sorted(r["janela"] for r in rows if chat in by_start.get(r["janela"], ()) and len(by_start[r["janela"]]) > 1)
        rows = [r for r in rows if by_start.get(r["janela"]) == {chat}]
    if not rows:
        raise ValueError("Nenhuma janela de %s em %s%s" % (source, day, " só desta conversa" if chat else ""))
    correct_windows(store, machine, day, [dict(janela=r["janela"], tarefa=source, para=target) for r in rows])
    return dict(dict(data=day, de=source, para=target, janelas=[r["janela"] for r in rows]),
                **(dict(compartilhadas=shared) if chat else {}))


def _active_slots(windows):
    """Indexa cada minuto para combinar janelas automáticas e horários informados."""
    slots = {}
    for entry in windows:
        start = _clock_minutes(entry["janela"])
        if start is None or entry["ignorar"]:
            continue
        end = min(1440, start + entry.get("minutos", LEGACY_WINDOW_MINUTES))
        for minute in range(start, end):
            slots.setdefault(minute, set()).add(entry["tarefa"])
    return slots


def _hours_by_task(slots, split):
    minutes = {}
    for identifiers in slots.values():
        share = 1 / len(identifiers) if split else 1
        for identifier in identifiers:
            minutes[identifier] = minutes.get(identifier, 0) + share
    return {task: value / 60 for task, value in minutes.items()}


def captured_activity(windows):
    """Reparte o tempo simultâneo entre as tarefas de cada intervalo."""
    return _hours_by_task(_active_slots(windows), split=True)


def activity_totals(windows, manual, intervals):
    """Prioriza o horário informado e mantém separadas as horas sem horário."""
    automatic = _active_slots(windows)
    timed = _active_slots(intervals)
    for minute in timed:
        automatic.pop(minute, None)
    captured = _hours_by_task(automatic, split=True)
    informed = dict(manual)
    for task, duration in _hours_by_task(timed, split=True).items():
        informed[task] = informed.get(task, 0) + duration
    accumulated = dict(informed)
    for task, duration in _hours_by_task(automatic, split=False).items():
        accumulated[task] = accumulated.get(task, 0) + duration
    return captured, informed, accumulated, timed


def recorded_hours_by_task(root, excluded=()):
    """Soma a captura repartida e o tempo informado de cada tarefa ao longo dos dias."""
    days = {}
    excluded = {_machine(machine) for machine in excluded}
    for path in sorted(Path(root, "horas").glob("*.jsonl")):
        included = _machine(path.stem[8:]) not in excluded
        for entry in _hour_entries(path):
            day = entry.get("data")
            if isinstance(day, str) and path.name.startswith(day[:7] + "-"):
                days.setdefault(day, []).append((entry, included))

    totals = {}
    for entries in days.values():
        windows, manual, _, intervals = _resolve_windows(entries)
        captured, informed, _, _ = activity_totals(windows, manual, intervals)
        for identifier in captured.keys() | informed.keys():
            total = totals.setdefault(identifier, dict(capturado=0.0, informado=0.0))
            total["capturado"] += captured.get(identifier, 0)
            total["informado"] += informed.get(identifier, 0)
    return totals


def distribute(weights, total, step):
    """Divide `total` em múltiplos de `step` proporcionalmente, somando exatamente `total`."""
    units = int(round(total / step))
    whole = sum(weights.values())
    if not weights or whole <= 0 or units <= 0:
        return {}
    exact = {k: units * v / whole for k, v in weights.items()}
    result = {k: math.floor(v) for k, v in exact.items()}
    for key in sorted(exact, key=lambda k: (-(exact[k] - result[k]), -weights[k], k))[:units - sum(result.values())]:
        result[key] += 1
    return {k: round(v * step, 2) for k, v in result.items() if v}


def bounded_rateio(bases, jornada):
    """Sugere margem limitada por código; nenhuma base é reduzida ou inventada."""
    bases = {k: max(0, v) for k, v in bases.items()}
    limits = {k: min(v * .5, 1.0) for k, v in bases.items()}
    available = max(0, jornada - sum(bases.values()))
    maximum = sum(limits.values())
    factor = min(1, available / maximum) if maximum else 0
    return {k: round(v + limits[k] * factor, 6) for k, v in bases.items()}


def _item_text(data):
    text = (data.get("ficha") or data.get("titulo") or "").strip().rstrip(".")
    if len(text) > 1 and text[0].isupper() and not text[1].isupper():
        text = text[0].lower() + text[1:]
    return text


def observation(items, notes):
    """`Atividade: item; item.` — Especificação só quando todos os itens são especificações."""
    verb = "Especificação" if items and all(d.get("tipo") == "especificacao" for d in items) else "Desenvolvimento"
    parts = list(dict.fromkeys(p for p in [_item_text(d) for d in items] + [n.strip().rstrip(".") for n in notes] if p))
    return "%s: %s." % (verb, "; ".join(parts)) if parts else verb + "."


def _round_step(value, step):
    return round(max(step, round(value / step) * step), 2) if value > 0 else 0



def day_sheet(store, day, complement=None):
    cfg = store.config()
    ficha = cfg.get("ficha", {})
    machine = ficha.get("maquina")
    labels = cfg.get("rotulos", {})
    per_day, step = float(ficha.get("horas_dia", 8)), float(ficha.get("arredondamento", 1))
    windows, manual, notes, intervals = window_records(store.root, day, machine)
    captured, informed, hours, timed = activity_totals(windows, manual, intervals)
    tasks = {t["data"]["id"]: t for t in store.list()}
    index = {k: t["data"] for k, t in tasks.items()}
    for entry in windows + intervals:
        entry["titulo"] = index.get(entry["tarefa"], {}).get("titulo", entry["tarefa"])
    if timed:
        for window in windows:
            start = _clock_minutes(window["janela"])
            if start is not None and not window["ignorar"]:
                window["minutos_cobertos"] = sum(minute in timed for minute in range(start, start + window["minutos"]))
    groups, extras = {}, []

    def group_for(key):
        return groups.setdefault(key, dict(tarefas=[], capturado=0.0, informado=0.0))

    for identifier in sorted(hours):
        task = index.get(identifier)
        key = attribution(task, index) if task else None
        direct, declared = captured.get(identifier, 0), informed.get(identifier, 0)
        if key is None:
            extras.append(dict(tarefa=identifier, titulo=task["titulo"] if task else identifier,
                               horas=_round_step(hours.get(identifier, 0), step),
                               capturado=round(direct, 6), informado=round(declared, 6), registrado=round(direct + declared, 6)))
            continue
        group = group_for(key)
        group["capturado"] += direct
        group["informado"] += declared
        group["tarefas"].append(identifier)

    # A data da última edição é compartilhada e não identifica a máquina de origem.
    touched = [] if machine else [d for d in index.values()
                                  if (d.get("atualizada") or "")[:10] == day
                                  and d.get("tipo") != "pergunta" and d["id"] not in hours]
    for data in touched:
        key = attribution(data, index)
        if key not in groups and key and key[0] == "demanda" and any(
                ancestor["id"] in captured for ancestor in tree.chain(data, index)[1:]):
            group_for(key)
        if key in groups:
            groups[key].setdefault("tocadas", []).append(data["id"])
    bases = {k: g["capturado"] + g["informado"] for k, g in groups.items()}
    totals = bounded_rateio(bases, per_day)
    rows = []
    for key, group in groups.items():
        total = totals.get(key, 0)
        if not total and not group["capturado"] and not group["informado"] and not group.get("tocadas"):
            continue
        observacao = ""
        if key[0] != "demanda":
            worked = group["tarefas"] + group.get("tocadas", [])
            covered = set().union(*(set(d["id"] for d in tree.chain(index[i], index)[1:]) for i in worked)) if worked else set()
            items = [index[i] for i in worked if i not in covered]
            items.sort(key=lambda d: (d.get("nivel") != "historia", d.get("ordem", 0), d["titulo"]))
            observacao = observation(items, [n for i in group["tarefas"] for n in notes.get(i, [])])
        label = labels.get(key[0], "Sem código" if key[0] == "trabalho" else key[0])
        row = dict(tipo=key[0], rotulo=label, codigo=key[1], inicio=None, fim=None,
                   total=round(total, 6), estimado=round(bases[key], 6), tarefas=group["tarefas"] or group.get("tocadas", []),
                   capturado=round(group["capturado"], 6), informado=round(group["informado"], 6),
                   registrado=round(group["capturado"] + group["informado"], 6), observacao=observacao)
        if complement:
            extra = [c for c in (complement(i) for i in group["tarefas"]) if c]
            if extra:
                row["complemento"] = "\n".join(extra)
        rows.append(row)
    rows.sort(key=lambda r: (-r["total"], r["tipo"], str(r["codigo"])))
    capture_total = sum(captured.values())
    manual_total = sum(informed.values())
    timed_total = len(timed) / 60
    registered = sum(r["registrado"] for r in rows)
    return dict(data=day, horas_dia=per_day, total=round(sum(r["total"] for r in rows), 6), linhas=rows, divididas={},
                acumulado_total=round(sum(hours.values()), 6),
                saldo_rateado=round(max(0, per_day - sum(r["total"] for r in rows)), 6),
                margem_percentual=50, margem_limite=1,
                capturado_total=round(capture_total, 6), informado_total=round(manual_total, 6),
                informado_com_horario=round(timed_total, 6), atividade_com_horario=round(capture_total + timed_total, 6),
                registrado_total=round(capture_total + manual_total, 6), registrado_ficha=round(registered, 6),
                extras_registrado=round(sum(e["registrado"] for e in extras), 6),
                falta=round(max(0, per_day - registered), 6), excedente=round(max(0, registered - per_day), 6),
                extras=extras, janelas=windows, intervalos_informados=intervals)


def week_sheet(store, day, complement=None):
    date = datetime.date.fromisoformat(day)
    monday = date - datetime.timedelta(days=date.weekday())
    days = [day_sheet(store, (monday + datetime.timedelta(days=i)).isoformat(), complement) for i in range(7)]
    days = [d for d in days if d["linhas"] or d["extras"]]
    summary = {}
    for sheet in days:
        for row in sheet["linhas"]:
            if row["total"] <= 0:
                continue
            key = (row["tipo"], str(row["codigo"]))
            summary[key] = round(summary.get(key, 0) + row["total"], 6)
    return dict(inicio=monday.isoformat(), dias=days,
                totais=[dict(tipo=k[0], codigo=k[1], total=v) for k, v in sorted(summary.items(), key=lambda i: -i[1])])
