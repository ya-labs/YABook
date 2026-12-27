"""Tela Testes: os duelos deste computador, ao vivo e só para leitura.

Um duelo põe dois jeitos de trabalhar para fazer as mesmas tarefas. O programa `duelo.py` roda, julga e faz a conta; aqui só se
lê o que ele grava em `duelos/<nome>/`. O placar vem do próprio programa, para a tela nunca ter outra conta.

Opção em `tasks` do config:
  duelos   pasta do programa; sem ela, `~/.local/share/yabook/duelo`
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import authors

PROGRAM = "duelo.py"
TIMEOUT = 60
LOG_TAIL = 64 * 1024
FAILED_WAIT = 300  # o programa que falhou só roda de novo depois disso, ou quando um resultado mudar
STOPPED = re.compile(r"^(\d\d/\d\d \d\d:\d\d):\d\d (?:para aqui|não começa nada novo): (.+?) \| para seguir: retomar (\S+)\s*$", re.M)
ORDER = ("rodando", "parado", "interrompido", "pronto", "inválido", "terminado")
# O motivo do programa fala de faixa e desafiante; a tela diz o mesmo sem os termos da conta.
PLAIN = {"custo ou tempo do modelo maior, com a faixa inteira acima de zero": "custou mais ou demorou mais, e a diferença não parece sorte",
         "a faixa de custo ou de tempo do modelo inclui zero ou piora": "a diferença de custo ou de tempo pode ser sorte"}
_quick = {}  # {pasta do duelo: (marca dos arquivos, resumo sem placar)}
_scores = {}  # {pasta do duelo: (marca dos arquivos, placar ou None, horário)}
_lock = threading.Lock()


def folder(cfg=None):
    return Path((cfg or {}).get("duelos") or Path.home() / ".local/share/yabook/duelo").expanduser()


def _json(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _duels(root):
    return sorted(path.parent for path in (root / "duelos").glob("*/duelo.json"))


def _busy(root):
    """Há um duelo rodando? Lê a trava do programa sem tomá-la: tomar por um instante impediria um duelo de começar."""
    try:
        handle = os.open(root / "trava", os.O_RDONLY)
    except OSError:
        return False
    try:
        os.read(handle, 1)
        return False
    except PermissionError:
        return True
    finally:
        os.close(handle)


def _changed(path):
    """Hora da última gravação do duelo."""
    times = [0]
    for item in (path / "duelo.json", path / "resultados", path / "saidas"):
        try:
            times.append(item.stat().st_mtime_ns)
        except OSError:
            pass
    return max(times)


def _mark(path):
    """Muda quando uma entrega é gravada ou julgada."""
    try:
        files = sorted((entry.name, entry.stat().st_mtime_ns) for entry in os.scandir(path / "resultados") if entry.name.endswith(".json"))
    except OSError:
        files = []
    duel = path / "duelo.json"
    return files, duel.stat().st_mtime_ns if duel.is_file() else 0


def _score(root, path):
    """Conta e veredito do programa, refeitos só quando um resultado muda. None quando ele não responde."""
    mark = _mark(path)
    with _lock:
        known = _scores.get(path)
        if known and known[0] == mark and (known[1] is not None or time.monotonic() - known[2] < FAILED_WAIT):
            return known[1]
        try:
            # Sem DUELO_MEDIR=0, cada consulta entraria nas medições do programa.
            done = subprocess.run([sys.executable, "-B", "-X", "utf8", PROGRAM, "placar", path.name, "--json"], cwd=root, capture_output=True,
                                  text=True, encoding="utf-8", timeout=TIMEOUT, stdin=subprocess.DEVNULL,
                                  env=dict(os.environ, DUELO_MEDIR="0"), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            score = json.loads(done.stdout)[path.name][0]
        except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.TimeoutExpired):
            score = None
        _scores[path] = mark, score, time.monotonic()
        return score


def _plain(text, other):
    """Motivo do programa em frase comum."""
    text = PLAIN.get(text, text).replace("o desafiante", other).replace("a conta inclui 1 entrega(s) reprovada(s)", "a conta inclui 1 entrega reprovada")
    return re.sub(r"^1 tarefas diferentes", "só 1 tarefa", text).replace("entrega(s) reprovada(s)", "entregas reprovadas")


def _percent(value):
    return "%d%%" % round(abs(value) * 100)


def _sentence(score, names):
    """O resultado em uma frase."""
    base, other = names[score["base"]], names[score["des"]]
    cost = (score["medidas"].get("equivalente_usd") or {}).get("dif")
    spent = "custou o mesmo" if cost is None or round(cost * 100) == 0 else "custou %s a %s" % (_percent(cost), "mais" if cost > 0 else "menos")
    sides = score["lados"]
    a, b = sides[score["base"]], sides[score["des"]]
    approved = "aprovou %d de %d %s, contra %d de %d" % (b["aprovadas"], b["julgadas"], "entrega" if b["julgadas"] == 1 else "entregas", a["aprovadas"], a["julgadas"])
    if score["veredito"] == "venceu":
        return "%s venceu %s: %s e %s." % (other, base, spent, approved)
    if score["veredito"] == "perdeu":
        return "%s perdeu para %s: %s e %s." % (other, base, spent, approved)
    return "Ainda não dá para dizer qual é melhor: %s %s e %s." % (other, spent, approved)


def _state(data, path, running, reasons, done):
    """(situação, motivo)."""
    if data.get("invalido"):
        return "inválido", str(data["invalido"])
    if data.get("concluido"):
        return "terminado", None
    if running:
        return "rodando", None
    if (path / "PARADO").exists():
        return "parado", "parado a pedido"
    if path.name in reasons:
        return "parado", "%s, em %s" % (reasons[path.name][1], reasons[path.name][0])
    return ("interrompido", "o programa fechou no meio") if done else ("pronto", None)


def _duel(root, path, labels, running, reasons, scored=True):
    data = _json(path / "duelo.json")
    pairs, ways = data.get("grupos") or [], data.get("jeitos") or []
    contract, names = data.get("contrato") or {}, {way: (labels.get(way) or {}).get("nome") or way for way in ways}
    sides = {way: dict(nome=names[way], entregas=0, aprovadas=0, julgadas=0, gasto=0.0) for way in ways}
    done, current, missing = 0, None, {way: 0 for way in ways}
    for pair in pairs:
        complete = True
        for way in pair["ordem"]:
            item = _json(path / "resultados" / ("%s-%s-r%s.json" % (pair["tarefa"].replace("/", "_"), way, pair["rodada"])))
            if not item:
                missing[way] += 1
                complete = False
                continue
            side = sides[way]
            side["entregas"] += 1
            side["gasto"] += item.get("equivalente_usd") or 0
            if item.get("julgado"):
                side["julgadas"] += 1
                side["aprovadas"] += bool(item.get("passou"))
            elif contract.get("juiz " + pair["tarefa"]):
                complete = False
        done += complete
        if not complete and current is None:
            current = pair
    state, reason = _state(data, path, running, reasons, any(side["entregas"] for side in sides.values()))
    score = _score(root, path) if done and scored else None
    left = sum(sides[way]["gasto"] / sides[way]["entregas"] * count for way, count in missing.items() if count and sides[way]["entregas"])
    known = all(sides[way]["entregas"] for way, count in missing.items() if count)
    measures = (score or {}).get("medidas") or {}
    result = None
    if state == "inválido":
        result = "Este duelo não vale: algo mudou no meio."
    elif state == "terminado" and score and score.get("lados"):
        result = _sentence(score, names)
    base, other = (list(names.values()) + ["", ""])[:2]
    why = [_plain(text, names.get(score["des"], "")) for text in (score or {}).get("porque", ())] if state == "terminado" else []
    return dict(id=path.name, nome=data.get("titulo") or "%s contra %s" % (other, base),
                pergunta=data.get("pergunta") or "%s entrega o mesmo que %s, gastando menos?" % (other, base),
                situacao=state, motivo=reason, criado=data.get("criado"), concluido=data.get("concluido"),
                tarefas=len(data.get("tarefas") or []), rodadas=data.get("rodadas") or 1, pares=len(pairs), prontos=done,
                atual=dict(tarefa=current["tarefa"], rodada=current["rodada"]) if state == "rodando" and current else None,
                lados=[dict(sides[way], custo=(measures.get("equivalente_usd") or {}).get(key), tempo=(measures.get("api_seg") or {}).get(key))
                       for way, key in zip(ways, ("de", "para"))],
                gasto=round(sum(side["gasto"] for side in sides.values()), 2),
                falta_gastar=None if state in ("terminado", "inválido") or not known else round(left, 2),
                resultado=result, porque=why, aviso=_plain(score["aviso"], "") if state == "terminado" and score and score.get("aviso") else None)


def folders(cfg=None):
    """A pasta configurada ou, sem ela, todas as `duelo*` que têm o programa e os duelos."""
    if (cfg or {}).get("duelos"):
        return [folder(cfg)]
    base = folder(cfg)
    return [path for path in sorted(base.parent.glob("duelo*")) if (path / PROGRAM).is_file() and (path / "duelos").is_dir()]


def _reasons(root):
    try:
        with open(root / "registro.log", "rb") as handle:
            handle.seek(max(0, os.fstat(handle.fileno()).st_size - LOG_TAIL))
            log = handle.read().decode("utf-8", "replace").replace("\r\n", "\n")
    except OSError:
        log = ""
    return {name: (moment, reason) for moment, reason, name in STOPPED.findall(log)}


def _running(root, paths):
    """O duelo que roda agora nesta pasta: o programa roda um por vez."""
    open_ones = [path for path in paths if not (data := _json(path / "duelo.json")).get("concluido") and not data.get("invalido")]
    return max(open_ones, key=_changed) if open_ones and _busy(root) else None


def quick(cfg=None):
    """Os duelos de todas as pastas só com o que está nos arquivos, sem esperar o placar."""
    found = []
    for root in folders(cfg):
        paths = _duels(root)
        running, reasons, labels = _running(root, paths), _reasons(root), _json(root / "jeitos" / "jeitos.json")
        for path in paths:
            mark = _mark(path), path == running, (path / "PARADO").exists()
            if path not in _quick or _quick[path][0] != mark:  # ler centenas de resultados a cada pedido custa segundos
                try:
                    _quick[path] = mark, _duel(root, path, labels, path == running, reasons, scored=False)
                except (KeyError, TypeError, AttributeError, ValueError):
                    continue
            item = dict(_quick[path][1])
            item["mudou"] = _changed(path) // 1_000_000_000
            found.append(item)
    return found


def overview(cfg=None):
    root = folder(cfg)
    if not (root / PROGRAM).is_file():
        return dict(disponivel=False, duelos=[])
    paths = _duels(root)
    open_ones = [path for path in paths if not (data := _json(path / "duelo.json")).get("concluido") and not data.get("invalido")]
    running = max(open_ones, key=_changed) if open_ones and _busy(root) else None  # o programa roda um por vez
    try:
        with open(root / "registro.log", "rb") as handle:
            handle.seek(max(0, os.fstat(handle.fileno()).st_size - LOG_TAIL))
            log = handle.read().decode("utf-8", "replace").replace("\r\n", "\n")
    except OSError:
        log = ""
    reasons = {name: (moment, reason) for moment, reason, name in STOPPED.findall(log)}
    labels, found, broken = _json(root / "jeitos" / "jeitos.json"), [], []
    for path in paths:
        try:
            found.append(_duel(root, path, labels, path == running, reasons))
        except (KeyError, TypeError, AttributeError, ValueError):  # arquivo de outra versão do programa
            broken.append(path.name)
    found.sort(key=lambda item: item["concluido"] or item["criado"] or "", reverse=True)
    found.sort(key=lambda item: ORDER.index(item["situacao"]))
    return dict(disponivel=True, duelos=found, ilegiveis=broken)


def signature(cfg=None):
    """Muda quando a aba precisa ser relida: entrega gravada ou julgada, começo, parada e fim."""
    root = folder(cfg)
    return [(path.name, _mark(path), (path / "PARADO").exists()) for path in _duels(root)], _busy(root), authors.answered()
