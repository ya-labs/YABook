"""Uso e avaliação da memória injetada pelo hook: heurística de uso, relatório e conjunto de casos."""
import json
import re
import time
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
