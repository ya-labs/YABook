#!/usr/bin/env python3
"""Rodada automática da janela do YABook (#1135): a cada 2 horas e ao ligar o PC, só Memória e Tasks. Vem desligada.

Quem chama é o agendador da pessoa: abre, sincroniza e fecha. Percorre só o que o Sincronizar da extensão já percorre, com
a mesma trava do botão da janela. Desligar tira da configuração só o que ligar pôs. Problema novo vira um aviso do sistema.
"""
import argparse
import contextlib
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import yabook_launcher as launcher  # noqa: E402
from stdio_utf8 import utf8_stdio  # noqa: E402

HOURS = 2
PARTS = ("memoria", "tasks")
NOTIFY = ["notify-send"]
ICON = Path(__file__).resolve().parents[1] / "assets/janela/aplicativo.png"
ASKED = "Só sincroniza quando você pedir."
OTHER = "Já há uma rodada automática neste PC, ligada de outro jeito"


def _mine(config):
    return launcher._read(config).get("pcs_iguais") or {}


def names(parts):
    return " e ".join(launcher.NAMES[part] for part in parts)


def alone(parts):
    word = "sozinhos" if len(parts) > 1 else "sozinha" if parts[0] == "memoria" else "sozinho"
    return "%s, %s a cada %d horas." % (names(parts), word, HOURS)


def state(config):
    """{ligada, pode, texto, horas} para o rodapé da janela."""
    mine = _mine(config)
    if mine.get("ligado"):
        return dict(ligada=False, pode=False, texto="" if launcher.automatic_round(dict(pcs_iguais=mine)) else ASKED)
    if mine.get("janela"):
        return dict(ligada=True, pode=True, texto=alone(mine["janela"]["partes"]), horas=HOURS)
    return dict(ligada=False, pode=os.name != "nt", texto=ASKED)


def on(config):
    import yabook_pcs
    if os.name == "nt":
        raise ValueError("Por enquanto, só no Linux")
    cfg = yabook_pcs.task_init.read_config(config)
    mine = cfg.get("pcs_iguais") or {}
    if mine.get("ligado"):
        raise ValueError(OTHER)
    parts = [part for part in PARTS if part in yabook_pcs.folders(cfg)]
    if not parts:
        raise ValueError("A Memória e o Tasks não estão na configuração deste PC")
    try:
        yabook_pcs.turn_on(config, window=parts, minutes=HOURS * 60)
    except (OSError, ValueError):
        if not mine.get("janela"):  # nada pela metade: sem registro na configuração, ninguém tiraria o agendamento depois
            with contextlib.suppress(OSError, ValueError):
                yabook_pcs.scheduler.off()
            (yabook_pcs._folder(config) / "iniciar.py").unlink(missing_ok=True)
        raise
    return "Ligada: %s, a cada %d horas e ao ligar o PC." % (names(parts), HOURS)


def off(config):
    import yabook_pcs
    cfg = yabook_pcs.task_init.read_config(config)
    window = (cfg.get("pcs_iguais") or {}).pop("janela", None)
    if not window:
        return "A automática já estava desligada."
    other = cfg["pcs_iguais"].get("ligado")  # ligada por uma versão antiga, que não tira esta opção: o agendamento agora é da outra rodada
    if not other:
        yabook_pcs.scheduler.off(window["agendador"])  # primeiro o agendador: se ele falhar, ainda consta como ligada e dá para repetir
    if not cfg["pcs_iguais"]:
        del cfg["pcs_iguais"]
    yabook_pcs.task_init.write_config(config, cfg)
    for name in ("avisados.json",) if other else ("iniciar.py", "avisados.json"):
        (yabook_pcs._folder(config) / name).unlink(missing_ok=True)
    return "Automática desligada."


def warn(config, broken):
    """Avisa uma vez de cada problema novo. O que a janela trata como espera não avisa. Sem o `notify-send`, fica só na janela."""
    found = {"rodada": "A rodada automática parou no meio."} if broken else {}
    for item in launcher.parts(config):
        if item["id"] in launcher.automatic_parts(launcher._read(config)) and item["estado"] in ("erro", "aviso"):
            found[item["id"] + ":" + item["rotulo"].partition(" desde ")[0]] = "%s: %s" % (item["nome"], item["texto"])
    path = Path(config).parent / "pcs-iguais/avisados.json"
    told = launcher._read(path).get("problemas") or []
    new = [text for key, text in found.items() if key not in told]
    if new:
        env = dict(os.environ)
        bus = Path("/run/user/%d/bus" % os.getuid()) if hasattr(os, "getuid") else None
        if bus and not env.get("DBUS_SESSION_BUS_ADDRESS") and bus.exists():  # o cron não traz este endereço
            env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=%s" % bus
        try:
            shown = subprocess.run([*NOTIFY, "--app-name=YABook", "--icon=%s" % ICON, "O YABook não sincronizou", "\n".join(new)],
                                   env=env, capture_output=True, timeout=20).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            shown = False
        if not shown:  # tenta avisar de novo na próxima
            return
    from tasks_runtime.store import atomic_write
    atomic_write(path, json.dumps(dict(problemas=sorted(found)), ensure_ascii=False) + "\n")


def main(argv=None):
    utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=launcher.default_config())
    parser.add_argument("acao", choices=("ligar", "desligar"))
    args = parser.parse_args(argv)
    try:
        print(on(args.config) if args.acao == "ligar" else off(args.config))
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
