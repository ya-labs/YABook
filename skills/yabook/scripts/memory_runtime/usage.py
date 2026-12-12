"""Uso e avaliação da memória injetada pelo hook: heurística de uso, relatório e conjunto de casos."""
import json
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from .search import STOPWORDS, fold

FLOOR = 3  # nota mínima da melhor correspondência para o hook injetar registros


def injected(result):
    """Id e título do que o hook entregou, para marcar o uso no fim da resposta."""
    return [dict(id=item["id"], title=item.get("title", "")) for item in result.get("knowledge", []) + result.get("topics", [])
            if item.get("id")]


def used(message, items):
    """Heurística: o registro foi usado se a resposta cita o id, o título ou a maior parte dos termos do título."""
    text = fold(message or "")
    found = []
    for item in items:
        if fold(item["id"]) in text or (item.get("title") and fold(item["title"]) in text):
            found.append(item["id"])
            continue
        terms = {t for t in re.findall(r"[\w-]+", fold(item.get("title", ""))) if len(t) > 3 and t not in STOPWORDS}
        if len(terms) >= 2 and sum(1 for t in terms if re.search(r"\b" + re.escape(t) + r"\b", text)) >= max(2, int(len(terms) * 0.7 + 0.5)):
            found.append(item["id"])
    return found


def report(stats_path, days=7):
    """Taxa de uso e custo por período, lidos do log local de estatísticas do hook."""
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * 86400))
    prompts = with_memory = records = tokens = useful = 0
    try:
        lines = Path(stats_path).read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("ts", "") < since:
            continue
        if entry.get("event") == "UserPromptSubmit" and entry.get("result") in ("sem_busca", "sem_pistas", "pistas", "ja_entregue"):
            prompts += 1
            if entry.get("ids"):
                with_memory += 1
                records += len(entry["ids"])
                tokens += entry.get("tokens", 0)
        elif entry.get("event") == "MemoriaUso":
            useful += len(entry.get("usados", []))
    return dict(dias=days, prompts=prompts, prompts_com_memoria=with_memory, registros_injetados=records,
                registros_usados=useful, taxa_de_uso=round(useful / records, 2) if records else None,
                tokens_injetados=tokens, tokens_por_registro_util=round(tokens / useful) if useful else None)


def _rows(path):
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def learning(root, first_day, last_day=None, machine=None):
    """Aprendizado aplicado (recibos em history/) e descartado ou pendente (locais) entre dois dias.

    `machine` restringe os recibos à máquina que os criou; recibos antigos, sem máquina, ficam de fora."""
    root = Path(root)
    last_day = last_day or first_day
    inside = lambda stamp: first_day <= _local_day(stamp) <= last_day
    applied = []
    for path in (root / "history").glob("P-*.json"):
        try:
            receipt = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if inside(receipt.get("created_at")) and (machine is None or receipt.get("machine") == machine):
            applied.append(receipt)
    count = lambda key: dict(sorted(Counter(key(r) for r in applied).items()))
    learned = lambda r: (r.get("assessment") or {}).get("learning") or {}
    discarded = [r for r in _rows(root / ".yabook-local" / "descartes.jsonl") if inside(r.get("ts"))]
    return dict(aplicadas=len(applied),
                por_agente=count(lambda r: r.get("actor") or "?"),
                por_gatilho=count(lambda r: learned(r).get("trigger") or "manual"),
                por_modo=count(lambda r: "automatico" if learned(r).get("mode") == "automatic" else "pedido"),
                por_maquina=count(lambda r: r.get("machine") or "sem registro"),
                descartadas=len(discarded),
                pendentes=len(list((root / ".yabook-local" / "proposals").glob("P-*.json"))))


def _local_day(stamp):
    """Dia no fuso desta máquina; os recibos gravam UTC."""
    try:
        return datetime.fromisoformat(str(stamp)).astimezone().date().isoformat()
    except ValueError:
        return ""


def evaluate(vault, cases, k=3, floor=FLOOR):
    """precisão@k, recall@k e acerto dos casos sem injeção esperada, com as opções do hook."""
    from .retrieval import retrieve
    rows, precisions, recalls, quiet = [], [], [], []
    for case in cases:
        scopes = [["Pessoa"]] + ([case["escopo"].split("/")] if case.get("escopo") else [])
        result = retrieve(vault, case["prompt"], scopes, budget=3500, excerpt=300, other=2, floor=floor)
        got = [item["id"] for item in result["knowledge"]][:k]
        wanted = set(case.get("esperados", []))
        hits = len([i for i in got if i in wanted])
        row = dict(prompt=case["prompt"][:60], recebidos=got, esperados=sorted(wanted))
        if wanted:
            precisions.append(hits / len(got) if got else 0.0)
            recalls.append(hits / len(wanted))
        else:
            quiet.append(not got)
        rows.append(row)
    mean = lambda values: round(sum(values) / len(values), 2) if values else None
    return dict(k=k, floor=floor, casos=len(cases), precisao_k=mean(precisions), recall_k=mean(recalls),
                sem_injecao_ok=f"{sum(quiet)}/{len(quiet)}" if quiet else None, detalhe=rows)
