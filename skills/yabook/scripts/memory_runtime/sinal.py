"""Quantas vezes cada registro da memória chegou e quantas deu sinal de ter ajudado.

O log do hook gira a cada 2 MB e perde o histórico em horas; aqui fica um arquivo por mês, só desta máquina.
Guarda dia, conversa, caminho da entrega e ids: nenhum texto. Só mede: não muda a busca nem a entrega.
Silêncio não é sinal: regra seguida sem comentário também aparece só como entregue."""
import contextlib
import json
import time
from pathlib import Path

from .file_lock import file_lock

CASES = 100  # casos com sinal para refazer a prova de aprender com o uso
WAYS = {"UserPromptSubmit": "pedido", "MemoriaAcao": "acao", "MemoriaFonte": "arquivo", "MemoriaCommit": "commit",
        "PostToolUseFailure": "erro"}
WAIT = 0.1  # segundos pela trava; esgotada, grava assim mesmo


def record(folder, host, conversation, field, kind, ids):
    """`field`: `chegou`, com o caminho da entrega, ou `sinal`, com o sinal que veio depois dela."""
    if not ids:
        return
    day = time.strftime("%Y-%m-%d")
    row = dict(dia=day, host=host, conversa=conversation, ids=list(ids), **{field: kind})
    try:
        # No Windows, dois processos no mesmo fim de arquivo perdem linha; a trava é outro arquivo para não barrar a leitura.
        with (Path(folder) / "memoria-sinal.lock").open("a") as lock, contextlib.ExitStack() as held:
            with contextlib.suppress(OSError):
                held.enter_context(file_lock(lock, timeout=WAIT))
            with (Path(folder) / ("memoria-sinal-%s.jsonl" % day[:7])).open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:  # medição nunca atrapalha
        pass


def rows(folder):
    """(dia, conversa, campo, caminho ou sinal, ids) de cada linha inteira."""
    for path in sorted(Path(folder).glob("memoria-sinal-*.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
                field = "chegou" if "chegou" in row else "sinal"
                yield row["dia"], row["conversa"], field, row[field], [str(identifier) for identifier in row["ids"]]
            except (ValueError, KeyError, TypeError):  # linha cortada
                continue


def summary(folder, limit=20, marks=None):
    """Caso é um registro numa conversa: repetir na mesma conversa não infla a conta. `marks`: as de `retorno`."""
    delivered, signals, days = {}, {}, set()
    for day, conversation, field, kind, ids in rows(folder):
        days.add(day)
        for identifier in ids:
            target = delivered if field == "chegou" else signals
            target.setdefault(identifier, {}).setdefault(kind, set()).add(conversation)
    count = lambda kinds: len(set().union(*kinds.values())) if kinds else 0
    total = lambda source: {kind: sum(len(kinds.get(kind, ())) for kinds in source.values())
                            for kind in sorted({kind for kinds in source.values() for kind in kinds})}
    table = [dict(id=identifier, chegou=count(delivered.get(identifier)), com_sinal=count(signals.get(identifier)),
                  sinais={kind: len(found) for kind, found in sorted(signals.get(identifier, {}).items())},
                  marca=((marks or {}).get(identifier) or {}).get("marca"))
             for identifier in set(delivered) | set(signals)]
    table.sort(key=lambda row: (-row["com_sinal"], -row["chegou"], row["id"]))
    cases = sum(row["com_sinal"] for row in table)
    return dict(dias=len(days), desde=min(days, default=None), chegou=sum(row["chegou"] for row in table),
                casos_com_sinal=cases, faltam=max(0, CASES - cases), por_caminho=total(delivered),
                por_sinal=total(signals), registros=table[:limit])
