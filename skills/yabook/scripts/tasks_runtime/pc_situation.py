"""Situação dos PCs (#1012): cada um grava a sua em `situacao/<maquina>.json`, e o quadro e o comando mostram a de todos."""
import json
from datetime import datetime, timedelta
from pathlib import Path

from .events import _machine
from .precommit_hook import find_terms
from .store import atomic_write, data_lock
from .working import duration

NAMES = dict(tasks="Tasks", memoria="Memória", docs="Docs")
EVERY, STALE = timedelta(minutes=30), timedelta(minutes=45)
AHEAD = timedelta(minutes=5)  # diferença comum entre os relógios de dois PCs
LOCK_WAIT = 60
SEM_TERMOS = "%s sem lista de termos restritos neste PC: nome de empresa ou cliente não é conferido"


def moment(value):
    return datetime.fromisoformat(value)


def _minutes(since, now):
    return max(0, int((now - since).total_seconds() // 60))


def describe(item, now):
    """Texto do aviso. O arquivo sincronizado leva só o código dele: nome de arquivo poderia ter termo restrito."""
    name = NAMES.get(item["repositorio"], item["repositorio"])
    since = duration(_minutes(moment(item["desde"]), now))
    return dict(
        conflito="%s com conflito para resolver" % name,
        divergiu="%s mudou nos dois PCs e falta juntar" % name,
        interrompido="%s com uma operação do Git pela metade" % name,
        parado="%s sem enviar nem receber %s" % (name, since),
        sem_commit="%s parado %s: alteração sem commit" % (name, since),
        falta_termos="%s com commit sem enviar: falta a lista de termos restritos neste PC" % name,
        sem_termos=SEM_TERMOS % name,
        ocupado="%s sem baixar %s: a pasta está em uso" % (name, since),
        retido="%s com commit sem enviar: possível senha, chave ou termo restrito" % name,
        destino="%s com commit sem enviar: falta confirmar que o destino é privado" % name,
        manual="%s com commit manual à espera de envio" % name,
        ignorado="%s sem baixar: trocaria um arquivo que o Git ignora neste PC" % name,
    ).get(item["codigo"], "%s precisa de conferência" % name)


def publish(store, machine, notices, complete, now):
    """Grava a situação quando muda ou a cada 30 minutos. As outras chaves do arquivo são de outros programas."""
    path = store.root / "situacao" / (_machine(machine) + ".json")
    with data_lock(store.root, timeout=LOCK_WAIT):
        try:
            content = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            content = {}
        try:
            old = content["sincronizacao"]  # data futura, de um relógio que estava adiantado, conta como vencida
            if old["avisos"] == notices and timedelta(0) <= now - moment(old["em"]) < EVERY:
                return False
        except (KeyError, TypeError, ValueError):
            pass
        content["sincronizacao"] = dict(em=now.isoformat(timespec="seconds"), em_dia=complete, avisos=notices)
        text = json.dumps(content, ensure_ascii=False, indent=2) + "\n"
        if find_terms(path.name + "\n" + text, store.terms):
            raise ValueError("a situação deste PC tem um termo restrito e não foi gravada")
        atomic_write(path, text)
    return True


def _clock(when, now):
    when = when.astimezone(now.tzinfo)
    day = {0: "", 1: " de ontem"}.get((now.date() - when.date()).days, when.strftime(" de %d/%m"))
    return when.strftime("às %Hh%M") + day


def _read(root, now):
    """(um texto por PC, os PCs sem notícia, se algum tem aviso)."""
    now, parts, silent, alert = now or datetime.now().astimezone(), [], [], False
    for path in sorted((Path(root) / "situacao").glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))["sincronizacao"]
            last, name = moment(data["em"]), path.stem.capitalize()
            alert = alert or bool(data["avisos"])
            if data["avisos"]:
                parts.append("%s: %s" % (name, "; ".join(describe(item, now) for item in data["avisos"])))
            else:
                parts.append("%s em dia %s" % (name, _clock(moment(data["em_dia"]), now)) if data["em_dia"]
                             else name + " ainda não completou uma rodada")
        except (OSError, ValueError, KeyError, TypeError):
            continue  # arquivo de outro programa ou de outra versão
        if now - last > STALE:
            silent.append("%s sem notícia %s" % (name, duration(_minutes(last, now))))
        elif last - now > AHEAD:
            silent.append("%s com horário adiantado: confira o relógio dos PCs" % name)
    return parts, silent, alert or bool(silent)


def lines(root, now=None):
    """A linha da situação e, abaixo dela, os PCs sem notícia."""
    parts, silent, _ = _read(root, now)
    return [" · ".join(parts) or "Nenhum PC gravou a situação ainda", *silent]


def panel(root, now=None):
    """O mesmo texto para o rodapé do quadro; vazio enquanto nenhum PC tem a sincronização ligada."""
    parts, silent, alert = _read(root, now)
    return dict(linhas=[" · ".join(parts), *silent] if parts else [], alerta=alert)
