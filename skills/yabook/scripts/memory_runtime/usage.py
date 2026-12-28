"""Uso e avaliação da memória injetada pelo hook: heurística de uso, relatório e conjunto de casos."""
import json
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from .search import STOPWORDS, fold, identifiers

FLOOR = 3  # nota mínima da melhor correspondência para o hook injetar registros
LIMIT = 2  # registros com conteúdo por mensagem (#750); os demais vão só com o título


def clue_options(cfg):
    """Piso e limite das pistas do hook: `memory_floor` e `memory_limit` da configuração; valor inválido usa o padrão."""
    def number(name, default):
        value = cfg.get(name)
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else default
    return dict(floor=number("memory_floor", FLOOR), limit=number("memory_limit", LIMIT))
SIGNALS = ("citado", "consulta", "acao")
QUALITY_DAYS = 14  # janela para o aprendido voltar a ser usado, corrigido ou removido
STALE_PROPOSAL_DAYS = 7
ACTION_LIMIT = 600
MEMORY_CALL = re.compile(r"yabook_memory\.py\b")


def _distinctive(text):
    """Nomes técnicos do conteúdo (arquivo, comando, tabela): sinal de uso quando aparecem nas ações do turno."""
    return sorted({fold(term) for term in identifiers(text or "")})[:12]


def injected(result):
    """Id, título e nomes técnicos do que o hook entregou, para marcar o uso no fim da resposta.

    Fica só no estado local da sessão e sai dele no fim do turno."""
    return [dict(id=item["id"], revision=item.get("revision"), title=item.get("title", ""),
                 terms=_distinctive(item.get("content") or item.get("summary") or ""))
            for item in result.get("knowledge", []) + result.get("topics", []) if item.get("id")]


def action_terms(state, *texts):
    """Acumula no estado os termos das ações do turno (comandos, caminhos, trechos editados)."""
    if not state.get("memory_injected"):
        return
    terms = set(state.get("turno_acoes") or [])
    for text in texts:
        if text:
            terms.update(fold(term) for term in re.findall(r"[\w./-]{4,}", str(text)[:4000]))
    state["turno_acoes"] = sorted(terms)[:ACTION_LIMIT]
    calls = [str(text) for text in texts if text and MEMORY_CALL.search(str(text))]
    if calls:
        state["turno_memoria"] = (state.get("turno_memoria") or [])[-9:] + [call[:600] for call in calls]


def _cited(text, item):
    if fold(item["id"]) in text or (item.get("title") and fold(item["title"]) in text):
        return True
    terms = {t for t in re.findall(r"[\w-]+", fold(item.get("title", ""))) if len(t) > 3 and t not in STOPWORDS}
    return len(terms) >= 2 and sum(1 for t in terms if re.search(r"\b" + re.escape(t) + r"\b", text)) >= max(2, int(len(terms) * 0.7 + 0.5))


def used_by_signal(message, items, actions=(), memory_calls=()):
    """Uso por sinal, do mais forte ao mais fraco: citado na resposta, consultado pelo id na CLI da memória
    ou com dois nomes técnicos do conteúdo nas ações do turno."""
    text = fold(message or "")
    calls = fold(" ".join(memory_calls))
    actions = set(actions)
    found = {}
    for item in items:
        terms = item.get("terms") or []
        if _cited(text, item):
            found[item["id"]] = "citado"
        elif fold(item["id"]) in calls:
            found[item["id"]] = "consulta"
        elif sum(1 for term in terms if term in actions) >= min(2, len(terms)) and terms:
            found[item["id"]] = "acao"
    return found


def used(message, items):
    """Heurística antiga, só pela resposta: o registro foi citado pelo id, pelo título ou pelos termos do título."""
    return [item_id for item_id, signal in used_by_signal(message, items).items() if signal == "citado"]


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
            tokens += entry.get("tokens", 0)  # mensagem só com títulos não tem ids, mas gasta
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


def _receipts(root):
    """Recibos aplicados, lidos uma vez por processo enquanto a pasta não muda."""
    folder = Path(root) / "history"
    try:
        stamp = (folder.stat().st_mtime_ns, sum(1 for _ in folder.glob("P-*.json")))
    except OSError:
        return []
    cached = _RECEIPTS.get(str(folder))
    if cached and cached[0] == stamp:
        return cached[1]
    receipts = []
    for path in folder.glob("P-*.json"):
        try:
            receipts.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    receipts.sort(key=lambda receipt: str(receipt.get("created_at")))
    _RECEIPTS[str(folder)] = (stamp, receipts)
    return receipts


_RECEIPTS = {}


def quality(root, stats, day, machine=None, days=QUALITY_DAYS):
    """Coorte do aprendizado de `day - days` nesta máquina: quantos registros novos foram injetados, usados,
    corrigidos ou removidos nos `days` dias seguintes. Só contagens; `stats` é o log local do hook."""
    cohort_day = (date.fromisoformat(day) - timedelta(days=days)).isoformat()
    receipts = _receipts(root)
    created = {}
    for receipt in receipts:
        if _local_day(receipt.get("created_at")) != cohort_day or (machine and receipt.get("machine") != machine):
            continue
        for change in receipt.get("changes") or []:
            if change.get("collection") == "records" and change.get("before") is None and not change.get("delete"):
                created[change["id"]] = receipt["created_at"]
    if not created:
        return dict(dia_coorte=cohort_day, criados=0)
    changed, removed = set(), set()
    for receipt in receipts:
        when = _local_day(receipt.get("created_at"))
        if not cohort_day <= when <= day:
            continue
        for change in receipt.get("changes") or []:
            item = change.get("id")
            if item not in created or str(receipt.get("created_at")) <= created[item]:
                continue
            if change.get("delete") or (change.get("after") or {}).get("state") in ("archived", "superseded"):
                removed.add(item)
            elif change.get("before") is not None:
                changed.add(item)
    injected_ids, used_ids = set(), set()
    for entry in stats:
        if not cohort_day <= str(entry.get("ts", ""))[:10] <= day:
            continue
        if entry.get("event") == "UserPromptSubmit":
            injected_ids.update(entry.get("ids") or [])
        elif entry.get("event") == "MemoriaUso":
            used_ids.update(entry.get("usados") or [])
    count = lambda ids: len(set(created) & ids)
    return dict(dia_coorte=cohort_day, criados=len(created), injetados=count(injected_ids), usados=count(used_ids),
                corrigidos=count(changed - removed), removidos=count(removed))


def stale_proposals(root, today=None, days=STALE_PROPOSAL_DAYS):
    """Propostas pendentes de revisão há mais de `days` dias."""
    limit = time.time() - days * 86400
    try:
        return sum(1 for path in (Path(root) / ".yabook-local" / "proposals").glob("P-*.json") if path.stat().st_mtime < limit)
    except OSError:
        return 0


def _local_day(stamp):
    """Dia no fuso desta máquina; os recibos gravam UTC."""
    try:
        return datetime.fromisoformat(str(stamp)).astimezone().date().isoformat()
    except ValueError:
        return ""


def _commit():
    """Commit do código avaliado, quando o plugin roda de um checkout Git."""
    import subprocess
    try:
        out = subprocess.run(["git", "-C", str(Path(__file__).resolve().parent), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _percentile(values, fraction):
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(fraction * len(ordered)))], 1) if ordered else None


def _kind(snapshot, identifier):
    for collection in ("records", "entities", "groups"):
        entry = snapshot.get(collection, {}).get(identifier)
        if entry:
            return entry.get("kind") or collection
    return "ausente"


def _summary(rows, k):
    """Métricas de um grupo de casos: por posição, sem injeção e proibidos."""
    found = [r for r in rows if r["esperados"]]
    quiet = [r for r in rows if not r["esperados"]]
    banned = [r for r in rows if r["proibidos"]]
    mean = lambda values: round(sum(values) / len(values), 2) if values else None
    hit = lambda r, n: r["posicao"] is not None and r["posicao"] <= n
    return dict(
        casos=len(rows),
        precisao_k=mean([len(set(r["recebidos"][:k]) & set(r["esperados"])) / len(r["recebidos"][:k]) if r["recebidos"] else 0.0
                         for r in found]),
        recall_k=mean([len(set(r["recebidos"][:k]) & set(r["esperados"])) / len(r["esperados"]) for r in found]),
        acerto_1=mean([1.0 if hit(r, 1) else 0.0 for r in found]),
        acerto_k=mean([1.0 if hit(r, k) else 0.0 for r in found]),
        mrr=mean([1 / r["posicao"] if r["posicao"] else 0.0 for r in found]),
        sem_injecao_ok=f"{sum(not r['recebidos'] for r in quiet)}/{len(quiet)}" if quiet else None,
        proibidos_ok=f"{sum(not r['proibidos_recebidos'] for r in banned)}/{len(banned)}" if banned else None)


def evaluate(vault, cases, k=3, floor=FLOOR, authority=0.0, usage=None, limit=LIMIT):
    """Avalia a recuperação do hook sobre um conjunto de casos, com as mesmas opções do hook.

    Cada caso: prompt, esperados (ids; vazio = nada deve ser injetado), proibidos (ids superados
    ou arquivados que não podem aparecer), escopo e tipo opcionais. Mede precisão, recall, acerto
    no 1º lugar e em k, posição média do primeiro acerto (MRR), latência e tokens entregues,
    no geral e por tipo de registro e por escopo. A saída identifica casos, base e código."""
    import hashlib
    from .ranking import signature
    from .retrieval import retrieve
    snapshot = vault.snapshot(read_only=True)
    rows = []
    for case in cases:
        scopes = [["Pessoa"]] + ([case["escopo"].split("/")] if case.get("escopo") else [])
        started = time.perf_counter()
        result = retrieve(vault, case["prompt"], scopes, budget=3500, excerpt=300, other=2, floor=floor, limit=limit,
                          authority=authority, usage=usage)
        elapsed = (time.perf_counter() - started) * 1000
        got = [item["id"] for item in result["knowledge"]]
        seen = set(got) | {item["id"] for item in result.get("others", [])}  # proibido não pode chegar nem por título
        wanted = list(dict.fromkeys(case.get("esperados", [])))
        banned = set(case.get("proibidos", []))
        position = next((index + 1 for index, item in enumerate(got) if item in wanted), None)
        kind = case.get("tipo") or (_kind(snapshot, wanted[0]) if wanted else "sem_injecao")
        injected = result["knowledge"] or result.get("topics")
        rows.append(dict(prompt=case["prompt"][:60], recebidos=got[:k], esperados=sorted(wanted), posicao=position,
                         proibidos=sorted(banned), proibidos_recebidos=sorted(banned & seen),
                         tipo=kind, escopo=case.get("escopo") or "Pessoa", ms=round(elapsed, 1),
                         tokens=len(json.dumps(result, ensure_ascii=False)) // 4 if injected else 0))
    report = dict(k=k, floor=floor, limite=limit, autoridade=authority, **_summary(rows, k))
    times = [r["ms"] for r in rows]
    tokens = [r["tokens"] for r in rows if r["tokens"]]
    report.update(
        latencia_ms=dict(p50=_percentile(times, 0.5), p95=_percentile(times, 0.95)),
        tokens_medios=round(sum(tokens) / len(tokens)) if tokens else 0,
        por_tipo={name: _summary([r for r in rows if r["tipo"] == name], k) for name in sorted({r["tipo"] for r in rows})},
        por_escopo={name: _summary([r for r in rows if r["escopo"] == name], k) for name in sorted({r["escopo"] for r in rows})},
        identidade=dict(
            casos=hashlib.sha256(json.dumps(cases, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16],
            base=result["revision"][:16] if cases else None, codigo=_commit(),
            ranking=signature() if (floor, limit) == (FLOOR, LIMIT) else None),  # outras opções não representam o hook
        detalhe=rows)
    return report


def compare(before, after):
    """Diferença entre duas avaliações: métricas gerais e por tipo, e os casos que melhoraram ou pioraram.

    Um caso melhora quando o primeiro acerto sobe de posição, quando para de receber proibidos ou,
    sem esperados, quando deixa de injetar; piora no sentido inverso.

    O detalhe guarda só o começo da pergunta. Com os mesmos casos, cada um é comparado com o da mesma posição;
    com casos diferentes, pelo começo e pelos esperados, se não se repetem em nenhum dos lados. `sem_par` conta o
    que sobrou nos dois lados."""
    metrics = ("precisao_k", "recall_k", "acerto_1", "acerto_k", "mrr")

    def delta(a, b):
        return {name: round(b[name] - a[name], 2) for name in metrics if a.get(name) is not None and b.get(name) is not None}

    by_kind = {kind: delta(before.get("por_tipo", {}).get(kind, {}), after.get("por_tipo", {}).get(kind, {}))
               for kind in sorted(set(before.get("por_tipo", {})) | set(after.get("por_tipo", {})))}
    p95 = [report.get("latencia_ms", {}).get("p95") for report in (before, after)]

    def rank(row):
        if row.get("esperados"):
            return (row.get("posicao") or 999) + (100 if row.get("proibidos_recebidos") else 0)
        return (1 if row.get("recebidos") else 0) + (100 if row.get("proibidos_recebidos") else 0)

    rows, others = after.get("detalhe", []), before.get("detalhe", [])
    same_cases = before.get("identidade", {}).get("casos") == after.get("identidade", {}).get("casos")
    if same_cases and before.get("identidade", {}).get("casos") and len(rows) == len(others):
        pairs = list(zip(others, rows))
    else:
        key = lambda row: (row["prompt"], *row.get("esperados", []))
        times = [Counter(map(key, side)) for side in (others, rows)]
        old = {key(row): row for row in others}
        pairs = [(old[key(row)], row) for row in rows if all(count[key(row)] == 1 for count in times)]
    better, worse = [], []
    for previous, row in pairs:
        change = dict(prompt=row["prompt"], tipo=row.get("tipo"), antes=previous.get("posicao"), depois=row.get("posicao"))
        if rank(row) < rank(previous):
            better.append(change)
        elif rank(row) > rank(previous):
            worse.append(change)
    return dict(mesmos_casos=same_cases, geral=delta(before, after), por_tipo=by_kind,
                latencia_p95_ms=None if None in p95 else round(p95[1] - p95[0], 1),
                tokens_medios=(after.get("tokens_medios") or 0) - (before.get("tokens_medios") or 0),
                melhoraram=better, pioraram=worse, sem_par=len(rows) + len(others) - 2 * len(pairs),
                identidade=dict(antes=before.get("identidade"), depois=after.get("identidade")))
