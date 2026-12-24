"""Contrato local entre o Tasks e o programa que roda trabalhos sozinho (a fila).

Uma pasta com três tipos de arquivo, cada um com um único autor:

  situacao.json              o programa grava: como está a fila e cada trabalho
  pedidos/<id>.json          o Tasks grava: um clique da pessoa
  confirmacoes/<id>.json     o programa grava: `recebido` e depois `cumprido` ou `recusado`

A tela só mostra como feito o que está em `confirmacoes`. Os pedidos levam a um estado, e não a um passo a mais:
cumprir de novo depois de uma queda dá no mesmo. `publish`, `pending` e `confirm` são a parte do programa.
"""
import datetime
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

VERSION = 1
SILENCE_SECONDS = 90  # sem gravar a situação por mais tempo que isso, o programa está sem sinal
RECENT_MINUTES = 10   # pedido já respondido continua na tela por este tempo
KEEP_DAYS = 7
STATES = ("agendado", "rodando", "parado", "segurado", "terminado", "falhou", "espera ok")
MODES = ("ligada", "terminando", "parada")
QUEUE_ACTIONS = ("ligar", "terminar", "parar tudo")
JOB_ACTIONS = ("parar", "continuar", "rodar agora", "subir", "segurar", "soltar")
DONE = ("cumprido", "recusado")
IDENTIFIER = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_lock = threading.Lock()


def folder(cfg=None):
    """Pasta do contrato: `tasks.fila` da configuração ou a padrão desta máquina."""
    return Path((cfg or {}).get("fila") or Path.home() / ".local/share/yabook/fila").expanduser()


def _now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _patient(action):
    """No Windows, trocar ou ler um arquivo que o outro lado está usando falha por um instante."""
    for attempt in range(20):
        try:
            return action()
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def _read(path):
    try:
        value = json.loads(_patient(lambda: Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _write(path, value):
    """Troca o arquivo de uma vez. Sem fsync: a situação é regravada a cada poucos segundos, e o disco ocupado travaria a fila."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(".%s.%s.tmp" % (path.stem, uuid.uuid4().hex))
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        _patient(lambda: os.replace(temporary, path))
    finally:
        temporary.unlink(missing_ok=True)


def _age(stamp):
    """Segundos desde `stamp`; infinito quando não dá para ler a data."""
    try:
        moment = datetime.datetime.fromisoformat(stamp)
        return (datetime.datetime.now().astimezone() - moment.astimezone()).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


def _requests(root):
    """Pedidos em ordem de clique, com a confirmação de cada um."""
    found = []
    for path in (Path(root) / "pedidos").glob("*.json"):
        request = _read(path)
        if not request or request.get("id") != path.stem or not IDENTIFIER.fullmatch(path.stem):
            continue
        answer = _read(Path(root) / "confirmacoes" / path.name) or {}
        if not answer and not path.is_file():  # a limpeza apagou os dois agora: não é um pedido novo
            continue
        found.append(dict(request, situacao=answer.get("situacao") or "enviado", detalhe=answer.get("detalhe"),
                          respondido_em=answer.get("em")))
    return sorted(found, key=lambda item: item.get("ordem") or 0)


# Tasks --------------------------------------------------------------------------
def overview(root):
    """Situação da fila para a tela. `programa`: ausente, desligado, sem sinal ou ligado."""
    root = Path(root)
    state = _read(root / "situacao.json")
    requests = [item for item in _requests(root)
                if item["situacao"] not in DONE or _age(item["respondido_em"]) < RECENT_MINUTES * 60]
    if state is None:
        broken = (root / "situacao.json").is_file()
        return dict(programa="sem sinal" if broken else "ausente", trabalhos=[], pedidos=requests)
    program = "desligado" if state.get("encerrada") else "sem sinal" if _age(state.get("gravada")) > SILENCE_SECONDS else "ligado"
    jobs = [job for job in state.get("trabalhos") or [] if isinstance(job, dict) and job.get("id")]
    return dict(programa=program, gravada=state.get("gravada"), modo=state.get("modo"), vagas=state.get("vagas"),
                uso=state.get("uso") or {}, trabalhos=jobs, pedidos=requests)


def signature(root):
    """Muda quando a tela precisa ser relida, inclusive quando o programa deixa de dar sinal."""
    marks = []
    for path in [Path(root) / "situacao.json", *sorted(Path(root).glob("pedidos/*.json")), *sorted(Path(root).glob("confirmacoes/*.json"))]:
        try:
            stat = path.stat()
        except OSError:
            continue
        marks.append((path.name, stat.st_mtime_ns, stat.st_size))
        if path.name == "situacao.json":
            marks.append(time.time() - stat.st_mtime > SILENCE_SECONDS)
    return marks


def _target(item):
    return item.get("trabalho") or ("vagas" if item["acao"] == "vagas" else "fila")


def request(root, body):
    """Grava o clique da pessoa. O mesmo id, ou o mesmo pedido ainda sem resposta, devolve o que já existe."""
    if not isinstance(body, dict):
        raise ValueError("Pedido inválido")
    identifier, action = body.get("id"), body.get("acao")
    if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
        raise ValueError("Pedido sem identificador válido")
    if action not in (*QUEUE_ACTIONS, *JOB_ACTIONS, "vagas"):
        raise ValueError("Ação da fila inválida")
    root = Path(root)
    with _lock:
        known = _requests(root)
        same = next((item for item in known if item["id"] == identifier), None)
        if same:
            return same
        item = dict(versao=VERSION, id=identifier, acao=action, pedido_em=_now(),
                    ordem=max(time.time_ns(), (known[-1].get("ordem") or 0) + 1 if known else 0))  # o relógio pode repetir ou voltar
        if action == "vagas":
            slots = body.get("vagas")
            if isinstance(slots, bool) or not isinstance(slots, int) or slots < 1:
                raise ValueError("Informe quantos trabalhos rodam ao mesmo tempo, a partir de 1")
            item["vagas"] = slots
        elif action in JOB_ACTIONS:
            jobs = overview(root)["trabalhos"]
            job = next((entry for entry in jobs if entry["id"] == body.get("trabalho")), None)
            if job is None:
                raise ValueError("Trabalho não está na fila")
            item["trabalho"] = job["id"]
            if action == "subir":  # o destino fica no pedido: cumprir duas vezes não sobe duas posições
                before = [entry["id"] for entry in jobs[:jobs.index(job)]
                          if entry.get("situacao") == "agendado" and entry.get("grupo") == job.get("grupo")]
                if not before:
                    raise ValueError("O trabalho já é o próximo")
                item["antes_de"] = before[-1]
        # Só o último pedido do mesmo alvo ou da fila inteira conta: parar, continuar (ou ligar) e parar de novo são três pedidos.
        last = next((entry for entry in reversed(known) if _target(entry) in (_target(item), "fila") and entry["situacao"] not in DONE), None)
        if last and all(last.get(key) == item.get(key) for key in ("acao", "trabalho", "vagas", "antes_de")):
            return last
        _write(root / "pedidos" / (identifier + ".json"), item)
        _clean(root, known)
    return dict(item, situacao="enviado", detalhe=None, respondido_em=None)


def _clean(root, requests):
    for item in requests:
        if item["situacao"] in DONE and KEEP_DAYS * 86400 < _age(item["respondido_em"]) < float("inf"):
            # O pedido sai antes da confirmação: ao contrário, ele pareceria novo para o programa.
            try:
                for name in ("pedidos", "confirmacoes"):
                    (root / name / (item["id"] + ".json")).unlink(missing_ok=True)
            except OSError:  # em uso no Windows: o clique novo já foi gravado, e a próxima limpeza tenta de novo
                continue


# Programa da fila ----------------------------------------------------------------
def publish(root, mode, jobs, slots=None, usage=None, closed=False):
    """Grava a situação. Chame a cada 15 segundos, mesmo sem mudança, e com `closed=True` ao encerrar."""
    if mode not in MODES:
        raise ValueError("Modo da fila inválido: %s" % mode)
    for job in jobs:
        if not job.get("id") or job.get("situacao") not in STATES:
            raise ValueError("Trabalho sem id ou com situação inválida: %s" % job)
    _write(Path(root) / "situacao.json", dict(versao=VERSION, gravada=_now(), encerrada=bool(closed), modo=mode, vagas=slots,
                                               uso=usage or {}, trabalhos=jobs))


def pending(root):
    """Pedidos que o programa ainda precisa cumprir, na ordem dos cliques."""
    return [item for item in _requests(root) if item["situacao"] not in DONE]


def confirm(root, identifier, state, detail=None):
    """Responde um pedido. Resposta final não muda. Publique a situação nova antes de confirmar `cumprido`."""
    if state not in ("recebido", *DONE) or not IDENTIFIER.fullmatch(identifier):
        raise ValueError("Confirmação inválida")
    path = Path(root) / "confirmacoes" / (identifier + ".json")
    if (_read(path) or {}).get("situacao") in DONE:
        return
    _write(path, dict(versao=VERSION, id=identifier, situacao=state, detalhe=detail, em=_now()))
