"""Aba Testes da tela Análises (#915): roda `tests/fluxos/rodar.py` no PC e mostra os resultados que ele grava.

O pacote instalado não leva os testes, então eles vêm de uma pasta do repositório do YABook: `tasks.testes` da
configuração, o próprio checkout do quadro ou um dos projetos configurados. O histórico é a pasta `resultados/` do
executor, fora do Git; rodadas feitas no terminal também aparecem.
"""
import ast
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

RUNNER = "skills/yabook/tests/fluxos/rodar.py"
READ_LIMIT = 200  # rodadas lidas do histórico
SHOWN_RUNS = 20
SHOWN_VERSIONS = 8
DONE = re.compile(r"^(?:passou|falhou) +(\S+) +[\d.]+ s$", re.M)  # linha do executor; o texto de uma falha pode parecer com ela
_lock = threading.Lock()
_run = {}  # uma rodada por vez neste quadro: processo, fluxos pedidos, saída e arquivo do resultado


def runner(cfg=None):
    """Executor dos fluxos no primeiro checkout que o tiver, ou None."""
    cfg = cfg or {}
    folders = [cfg["testes"]] if cfg.get("testes") else [Path(__file__).resolve().parents[4], *cfg.get("projetos", ())]
    return next((path for folder in folders if (path := Path(folder).expanduser() / RUNNER).is_file()), None)


def catalog(path):
    """{id: nome} dos fluxos do checkout, lidos sem importar o código dele."""
    try:
        body = ast.parse((path.parent / "fluxos.py").read_text(encoding="utf-8")).body
    except (OSError, SyntaxError, ValueError):
        return {}
    names = {item.name: ast.get_docstring(item) for item in body if isinstance(item, ast.FunctionDef)}
    flows = next((item.value for item in body if isinstance(item, ast.Assign) and isinstance(item.value, ast.Dict)
                  and any(getattr(target, "id", "") == "FLUXOS" for target in item.targets)), None)
    found = {}
    for key, value in zip(flows.keys, flows.values) if flows else ():
        function = next((word.value.id for word in getattr(value, "keywords", ())
                         if word.arg == "roda" and isinstance(word.value, ast.Name)), None)
        found[ast.literal_eval(key)] = names.get(function) or ast.literal_eval(key)
    return found


def _results(path):
    """Rodadas gravadas, da mais antiga para a mais nova; arquivo pela metade ou de outro formato fica de fora."""
    found = []
    for file in sorted((path.parent / "resultados").glob("*.json"))[-READ_LIMIT:]:
        try:
            value = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(value, dict) and value.get("formato") == 1:
            found.append(value)
    return sorted(found, key=lambda item: item["quando"])


def _flow(identifier, name, runs):
    """Última rodada, histórico, início da falha atual e indicadores por versão de um fluxo."""
    if not runs:
        return dict(id=identifier, nome=name, ultima=None, historico=[], falha_desde=None, passou_a_falhar=False, versoes=[])
    streak = 0
    while streak < len(runs) and runs[-1 - streak]["resultado"] == "falhou":
        streak += 1
    versions = {}
    for run in runs:
        code = run["codigo"]
        key = (code["revisao"], bool(code["alterado"]))
        if run.get("indicadores"):
            versions.pop(key, None)  # a versão testada de novo vai para o fim, com os números mais novos
            versions[key] = dict(codigo=code, quando=run["quando"], indicadores=run["indicadores"])
    return dict(id=identifier, nome=name, ultima=runs[-1],
                historico=[dict(quando=run["quando"], resultado=run["resultado"], codigo=run["codigo"]) for run in runs[-SHOWN_RUNS:]],
                falha_desde=runs[-streak]["quando"] if streak else None, passou_a_falhar=0 < streak < len(runs),
                versoes=list(versions.values())[-SHOWN_VERSIONS:])


def _progress():
    """Rodada deste quadro: em curso, ou o erro da que terminou sem gravar resultado."""
    if not _run:
        return dict(rodando=False, erro=None)
    log = _run["log"].read_text(encoding="utf-8", errors="replace") if _run["log"].is_file() else ""
    if _run["processo"].poll() is None:
        return dict(rodando=True, desde=_run["desde"], fluxos_pedidos=_run["fluxos"], prontos=DONE.findall(log), erro=None)
    return dict(rodando=False, erro=None if _run["saida"].is_file() else log.strip()[-2000:] or "A rodada terminou sem gravar resultado")


def overview(cfg=None):
    path = runner(cfg)
    if path is None:
        return dict(disponivel=False)
    with _lock:
        progress = _progress()
    runs, names = {}, catalog(path)
    selectable = list(names)
    for result in _results(path):
        for item in result.get("fluxos", ()):
            runs.setdefault(item["id"], []).append(dict(item, quando=result["quando"], codigo=result["codigo"]))
            if item["id"] not in selectable:
                names[item["id"]] = item["nome"]
    flows = [dict(_flow(key, name, runs.get(key)), rodavel=key in selectable) for key, name in names.items()]
    return dict(progress, disponivel=True, fluxos=flows)


def signature(cfg=None):
    """Muda quando a aba precisa ser relida: resultado novo, fluxo pronto ou fim da rodada."""
    path = runner(cfg)
    if path is None:
        return None
    try:
        files = [(entry.name, entry.stat().st_mtime_ns) for entry in os.scandir(path.parent / "resultados")]
    except OSError:
        files = []
    with _lock:
        state = _progress()
    return sorted(files), state["rodando"], len(state.get("prontos", ())), state["erro"]


def start(cfg, body):
    """Inicia uma rodada em segundo plano, com prioridade baixa: todos os fluxos ou só os pedidos."""
    path = runner(cfg)
    if path is None:
        raise ValueError("Os testes não estão neste computador")
    names = body.get("fluxos", []) if isinstance(body, dict) else None
    known = catalog(path)
    if not isinstance(names, list) or any(name not in known for name in names):
        raise ValueError("Fluxo de teste desconhecido")
    with _lock:
        if _run and _run["processo"].poll() is None:
            raise ValueError("Já há uma rodada de testes em andamento")
        now = datetime.datetime.now().astimezone()
        output = path.parent / "resultados" / (now.strftime("%Y-%m-%d-%H%M%S") + ".json")
        log = Path(tempfile.gettempdir()) / ("yabook-testes-%d.log" % os.getpid())
        flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 0
        with log.open("wb") as stream:
            process = subprocess.Popen([sys.executable, str(path), *names, "--saida", str(output)], cwd=str(path.parent),
                                       stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, creationflags=flags,
                                       start_new_session=os.name != "nt")
        _run.update(processo=process, log=log, saida=output, desde=now.isoformat(timespec="seconds"), fluxos=names or list(known))
        return _progress()
