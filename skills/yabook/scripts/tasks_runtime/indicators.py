"""Indicador de cada entrega, de uma lista pronta e medido por programa (#758).

O assunto do card escolhe o indicador; quem planeja pode trocar no campo `indicador`. Defeito não recebe.
Partida e valor atual saem dos registros diários do Tasks: os 7 dias antes e os 7 dias depois do merge.
Por isso nada precisa ser escrito na issue, e entregas antigas também são medidas.
"""
from __future__ import annotations

import unicodedata
from collections import namedtuple
from datetime import date, datetime, timedelta

from repo_identity import identity

from . import events, metrics, tree

WINDOW = 7  # dias de cada lado do merge
NOISE = 0.05  # variação menor que isto conta como igual
NONE = "nenhum"
# `assunto` é o nome do assunto que recebe o indicador sozinho; os outros só entram por escolha.
Indicator = namedtuple("Indicator", "nome meta unidade assunto")
CATALOG = {
    "memoria-uso": Indicator("Registros de memória usados entre os entregues", "subir", "%", "memoria"),
    "contexto-mensagem": Indicator("Tokens inseridos por mensagem", "cair", "tokens", None),
    "cards-etapas": Indicator("Tarefas com issue concluídas sem passar pela validação", "cair", "%", "tasks"),
    "cards-reabertas": Indicator("Tarefas reabertas a cada 100 concluídas", "cair", "por 100", None),
    "pr-espera": Indicator("Tempo mediano entre abrir e integrar o PR", "cair", "min", None),
    "hook-tempo": Indicator("Tempo de resposta do hook em cada mensagem (p95)", "cair", "ms", None),
    "agente-correcoes": Indicator("Correções da pessoa a cada 100 mensagens", "cair", "por 100", "agentes"),
}
RESULTS = ("melhorou", "igual", "piorou", "sem dado", "em medição")


def _plain(text):
    text = unicodedata.normalize("NFKD", str(text or "").casefold())
    return "".join(char for char in text if not unicodedata.combining(char)).strip()


def choose(task, index, subjects, *, bug=False):
    """(indicador, motivo): a escolha gravada no card prevalece; depois, a regra por assunto."""
    chosen = task.get("indicador")
    if chosen in CATALOG:
        return chosen, "escolhido no card"
    if chosen == NONE:
        return None, "dispensado no card"
    if bug:
        return None, "defeito"
    subject = tree.subject(task, index, subjects)[0]
    name = _plain(subjects.get(subject))
    found = next((key for key, item in CATALOG.items() if item.assunto and item.assunto == name), None)
    return found, "assunto %s" % subjects[subject] if subject else "sem assunto"


def _ratio(part, whole, scale=100):
    return round(scale * part / whole, 1) if whole else None


def _field(row, path):
    for name in path:
        row = (row or {}).get(name)
    return row or 0


class Source:
    """Registros do Tasks lidos uma vez, de todas as máquinas, para medir vários períodos."""

    def __init__(self, store, today=None):
        self.today = today or date.today()
        self.rows = metrics.read(store.root, days=3650, today=self.today)
        self.roles = {column["id"]: column["papel"] for column in store.columns()}
        tasks = [item["data"] for item in store.list()]
        self.index = {task["id"]: task for task in tasks}
        self.by_issue = {}
        for task in tasks:
            if task.get("nivel") != "epico":
                for ref in task.get("issue") or []:
                    self.by_issue.setdefault(identity(ref), task)
        self.moves = [item for item in events.read_all(store.root) if item.get("acao") == "mover" and item.get("tarefa")]

    def value(self, key, start, end):
        """Valor do indicador entre dois dias, inclusive; None quando não há dado."""
        first, last = start.isoformat(), end.isoformat()
        if key.startswith(("cards-", "pr-")):
            return self._cards(key, first, last)
        rows = [row for row in self.rows if first <= row.get("dia", "") <= last]

        messages = ("hook", "eventos", "UserPromptSubmit")
        for name, part, whole, scale in (
                ("memoria-uso", ("memoria", "usados"), ("memoria", "injetados"), 100),
                ("contexto-mensagem", ("contexto", "tokens"), messages, 1),
                ("agente-correcoes", ("hook", "atritos", "correcao"), messages, 100)):
            if key == name:
                since = self._since(part)
                counted = [row for row in rows if row["dia"] >= since.get(row.get("maquina"), "9999")]
                return _ratio(sum(_field(row, part) for row in counted), sum(_field(row, whole) for row in counted), scale)
        latency = [item for row in rows if (item := ((row.get("hook") or {}).get("latencia_ms") or {}).get("UserPromptSubmit"))]
        return _ratio(sum(item["p95"] * item["n"] for item in latency), sum(item["n"] for item in latency), 1)

    def _since(self, path):
        """Primeiro dia em que cada máquina registrou o dado: antes dele, zero é falta de registro."""
        days = {}
        for row in self.rows:  # já em ordem de dia
            if _field(row, path):
                days.setdefault(row.get("maquina"), row["dia"])
        return days

    def _cards(self, key, first, last):
        opened, done, skipped, reopened, waits = {}, 0, 0, 0, []
        for item in self.moves:
            task, day = item["tarefa"], str(item.get("ts"))[:10]
            before, after = self.roles.get(item.get("de")), self.roles.get(item.get("para"))
            if day > last:
                break
            if after == "validacao":
                opened.setdefault(task, item["ts"])
            card = self.index.get(task) or {}
            inside = card if day >= first and card.get("issue") else None
            if after == "concluido":
                if inside and inside.get("motivo_conclusao", "entregue") == "entregue":  # cancelada ou repassada não tem etapas
                    done += 1
                    skipped += task not in opened
                    if task in opened:
                        waits.append((datetime.fromisoformat(item["ts"]) - datetime.fromisoformat(opened[task])).total_seconds() / 60)
                opened.pop(task, None)
            elif before == "concluido" and after != "arquivado" and inside:
                reopened += 1
        if key == "pr-espera":
            return round(sorted(waits)[len(waits) // 2], 1) if waits else None
        return _ratio(skipped if key == "cards-etapas" else reopened, done)

    def compare(self, key, first, last=None):
        """Partida, valor atual e resultado: os 7 dias antes e os 7 depois do merge.

        Com `last`, vale para o conjunto de merges de `first` a `last`. O fim pode ser recente, então o valor atual
        usa os últimos 7 dias completos, desde que todos venham depois do primeiro merge."""
        end = (last or first) + timedelta(days=WINDOW)
        if last:
            end = min(end, self.today - timedelta(days=1))
        start = end - timedelta(days=WINDOW - 1)
        measuring = end >= self.today or start <= first
        before = self.value(key, first - timedelta(days=WINDOW), first - timedelta(days=1))
        after = None if measuring else self.value(key, start, end)
        return dict(partida=before, atual=after, pronto_em=first + timedelta(days=WINDOW + 1),
                    resultado="em medição" if measuring else result(key, before, after))


def result(key, before, after):
    if before is None or after is None:
        return "sem dado"
    if abs(after - before) <= NOISE * abs(before):
        return "igual"
    return "melhorou" if (after > before) == (CATALOG[key].meta == "subir") else "piorou"


def text(key, value):
    if value is None:
        return "sem dado"
    unit = CATALOG[key].unidade
    return f"{value:.1f}".rstrip("0").rstrip(".").replace(".", ",") + ("%" if unit == "%" else " " + unit)


def report(store, prs, bugs=(), today=None):
    """Indicador de cada PR integrado e o resumo por indicador; `prs` traz número, dia do merge e issues."""
    from .subjects import listing
    source = Source(store, today)
    subjects = {item["id"]: item["nome"] for item in listing(store)}
    bugs = {identity(ref) for ref in bugs}
    deliveries, groups = {}, {}
    for pr in prs:
        refs = [identity(ref) for ref in pr["issues"]]
        options = [choose(source.by_issue[ref], source.index, subjects, bug=ref in bugs) for ref in refs if ref in source.by_issue]
        key, reason = next((item for item in options if item[0]),
                           options[0] if options else (None, "defeito" if any(ref in bugs for ref in refs) else "sem card"))
        merged = date.fromisoformat(pr["dia"])
        deliveries[pr["numero"]] = dict(indicador=key, motivo=reason, **(source.compare(key, merged) if key else {}))
        if key:
            groups.setdefault(key, []).append((merged, pr["numero"]))
    joint = {key: dict(source.compare(key, min(rows)[0], max(rows)[0]), prs=[number for _, number in sorted(rows)],
                       de=min(rows)[0], ate=max(rows)[0]) for key, rows in groups.items()}
    return dict(entregas=deliveries, conjuntos=joint)
