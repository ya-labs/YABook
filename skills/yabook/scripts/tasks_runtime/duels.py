"""Tela Testes: os duelos deste computador, ao vivo e só para leitura.

Um duelo põe dois jeitos de trabalhar para fazer as mesmas tarefas. O programa `duelo.py` roda, julga e faz a conta; aqui só se
lê o que ele grava em `duelos/<nome>/`. O placar vem do próprio programa, para a tela nunca ter outra conta.

Opção em `tasks` do config:
  duelos        pasta do programa; sem ela, todas as `duelo*` de `~/.local/share/yabook`
  placar_duelos arquivo onde o placar já calculado fica guardado; sem ela, `~/.local/share/yabook/placar-duelos.json`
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


def _gain(score, names):
    """Quem ganhou e por quanto. Sem vencedor no placar do programa, nunca é vitória. `medida` é o campo dos lados que deu o
    destaque: custo, tempo ou aprovadas. `tambem` é o que mais ele ganhou, e `mas`, o que ele gastou a mais."""
    if not score or not score.get("lados"):
        return None
    base, other = score["base"], score["des"]
    if score["veredito"] not in ("venceu", "perdeu"):
        same = score["lados"][base]["aprovadas"] == score["lados"][other]["aprovadas"]
        cost = (score["medidas"].get("equivalente_usd") or {}).get("dif")
        return dict(vencedor=None, contra=names[base], destaque="Empate" if same and not round((cost or 0) * 100) else "Sem diferença clara", tambem=None, mas=None,
                    medida="aprovadas" if cost is None else "custo")
    won = score["veredito"] == "venceu"
    said, cheaper = [], False
    for key, field, less, more in (("equivalente_usd", "custo", "mais barato", "mais caro"), ("api_seg", "tempo", "mais rápido", "mais lento")):
        dif = (score["medidas"].get(key) or {}).get("dif")
        if dif is None or not round(dif * 100) or (not won and dif <= -1):
            continue  # com o desafiante a custo zero não há razão a mostrar
        # quanto o vencedor gasta a menos que o outro; a conta do programa é do desafiante sobre a base
        value = dif if won else 1 / (1 + dif) - 1
        said.append(("%s %s" % (_percent(value), less if value < 0 else more), field, value > 0))
        cheaper = cheaper or (key == "equivalente_usd" and value < 0)
    winner, loser = score["lados"][other if won else base], score["lados"][base if won else other]
    if not cheaper and winner["aprovadas"] > loser["aprovadas"]:  # o destaque é o motivo da vitória, nunca o que ela custou a mais
        headline = "Aprovou mais (%d de %d contra %d de %d)" % (winner["aprovadas"], winner["julgadas"], loser["aprovadas"], loser["julgadas"])
        measure, rest = "aprovadas", said
    else:
        said.sort(key=lambda item: item[2])  # o que ele ganhou vem antes do que ele gastou a mais
        near = [field for key, field in (("equivalente_usd", "custo"), ("api_seg", "tempo"))
                if (dif := (score["medidas"].get(key) or {}).get("dif")) is not None and not round(dif * 100)]
        # venceu sem ganho a mostrar: a diferença some no arredondamento, só há piora ou não há medida (sem dado, ou custo zero, que não dá razão)
        plain = (("Diferença abaixo de 1%", near[0], False) if near else ("Sem ganho de custo ou tempo", said[0][1], False) if said
                 else ("Sem medida do ganho", None, False))
        (headline, measure, _), *rest = said if said and not said[0][2] else [plain, *said]
    better, worse = ([item for item in rest if item[2] is kind] for kind in (False, True))
    join = lambda items: " e ".join(item[0] for item in items)
    return dict(vencedor=names[other if won else base], contra=names[base if won else other],
                destaque=headline, tambem=join(better) or None,
                mas=("saiu " if worse[0][1] == "custo" else "foi ") + join(worse) if worse else None, medida=measure)


def _task_name(root, ref):
    """O título da tarefa, na primeira linha do pedido dela; sem ele, None: o código não diz nada à pessoa."""
    project, _, task = ref.partition("/")
    home = root / "projetos" / project
    try:
        with open(home / _json(home / "projeto.json")["tarefas"][task]["issue"], encoding="utf-8") as handle:
            return re.sub(r"\s*\(#\d+\)$", "", handle.readline().lstrip("\ufeff").lstrip("#").strip()) or None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _effect(data):
    """O que mudou no YABook com o teste, na frase de quem o fez. O programa grava; aqui só se lê."""
    text = data.get("efeito")
    return " ".join(text.split()) or None if isinstance(text, str) else None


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


def _duel(root, path, labels, running, reasons, scored=None):
    """`scored(root, path)` dá o placar de um duelo terminado; sem ele, o resumo sai sem resultado."""
    data = _json(path / "duelo.json")
    if not data:  # vazio, cortado no meio ou que não abre: conta como ilegível, em vez de sumir
        raise ValueError("duelo.json ilegível")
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
    score = scored(root, path) if scored and done and state == "terminado" else None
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
    return dict(id=path.name, ganho=_gain(score, names), nome=data.get("titulo") or "%s contra %s" % (other, base),
                pergunta=data.get("pergunta") or "%s entrega o mesmo que %s, gastando menos?" % (other, base),
                situacao=state, motivo=reason, criado=data.get("criado"), concluido=data.get("concluido"),
                tarefas=len(data.get("tarefas") or []), rodadas=data.get("rodadas") or 1, pares=len(pairs), prontos=done,
                atual=dict(tarefa=current["tarefa"], rodada=current["rodada"], nome=_task_name(root, current["tarefa"])) if state == "rodando" and current else None,
                efeito=_effect(data),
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
    open_ones = [path for path in paths if (data := _json(path / "duelo.json")) and not data.get("concluido") and not data.get("invalido")]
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
                    _quick[path] = mark, _duel(root, path, labels, path == running, reasons)
                except (KeyError, TypeError, AttributeError, ValueError):
                    continue
            item = dict(_quick[path][1])
            item["mudou"] = _changed(path) // 1_000_000_000
            found.append(item)
    return found


_computing = threading.Lock()
_full = {}  # {pasta do duelo: (marca, resumo com placar, falta calcular)}; ler todos os resultados a cada pedido custa segundos


def _cache(cfg):
    return Path((cfg or {}).get("placar_duelos") or Path.home() / ".local/share/yabook/placar-duelos.json").expanduser()


def _stored(path, cache):
    """O placar já calculado, na memória ou no disco, desde que nenhum resultado tenha mudado."""
    mark = json.dumps(_mark(path))
    known = _scores.get(path)
    if known and json.dumps(known[0]) == mark:
        return True, known[1]
    saved = cache.get(str(path))
    if isinstance(saved, dict) and json.dumps(saved.get("marca")) == mark:
        return True, saved.get("placar")
    return False, None


def _fill(waiting, target):
    """Calcula por trás o que faltava e guarda; a próxima leitura já encontra pronto."""
    try:
        for root, path in waiting:
            mark = _mark(path)  # antes da conta: resultado gravado no meio dela não pode guardar o placar velho como atual
            score = _score(root, path)
            if score is None:
                continue
            saved = _json(target)
            saved[str(path)] = dict(marca=mark, placar=score)
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".novo")
            temporary.write_text(json.dumps(saved), encoding="utf-8")
            os.replace(temporary, target)
    except OSError:
        pass  # sem guardar, o placar só volta a ser calculado
    finally:
        _computing.release()


def overview(cfg=None, wait=True):
    """Os duelos de todas as pastas. Sem `wait`, o que ainda não tem placar é calculado por trás e contado em `calculando`."""
    roots = [root for root in folders(cfg) if (root / PROGRAM).is_file()]
    if not roots:
        return dict(disponivel=False, duelos=[])
    target = _cache(cfg)
    cache, waiting, found, broken = {} if wait else _json(target), [], [], []

    def read(root, path, labels, running, reasons):
        mark = None if wait else (_mark(path), running, (path / "PARADO").exists(), _stored(path, cache), reasons.get(path.name))
        if mark and path in _full and _full[path][0] == mark:
            item, missing = _full[path][1:]
        else:
            missing = []

            def scored(root, path):
                if wait:
                    return _score(root, path)
                known, score = mark[3]
                if not known:
                    missing.append((root, path))
                return score

            item = _duel(root, path, labels, running, reasons, scored)
            _full[path] = mark, item, missing
        waiting.extend(missing)
        return dict(item, mudou=_changed(path) // 1_000_000_000)

    for root in roots:
        paths = _duels(root)
        running, reasons, labels = _running(root, paths), _reasons(root), _json(root / "jeitos" / "jeitos.json")
        for path in paths:
            try:
                found.append(read(root, path, labels, path == running, reasons))
            except (KeyError, TypeError, AttributeError, ValueError):  # arquivo de outra versão do programa
                broken.append(path.name)
    found.sort(key=lambda item: item["concluido"] or item["criado"] or "", reverse=True)
    found.sort(key=lambda item: ORDER.index(item["situacao"]))
    if waiting and _computing.acquire(blocking=False):
        threading.Thread(target=_fill, args=(waiting, target), daemon=True).start()
    return dict(disponivel=True, duelos=found, ilegiveis=broken, calculando=len(waiting))


def signature(cfg=None):
    """Muda quando a aba precisa ser relida: entrega gravada ou julgada, começo, parada e fim."""
    roots = folders(cfg)
    return [(path.name, _mark(path), (path / "PARADO").exists()) for root in roots for path in _duels(root)], [_busy(root) for root in roots], authors.answered()
