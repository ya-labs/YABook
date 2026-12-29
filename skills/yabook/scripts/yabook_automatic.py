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
OTHER = "Já há uma rodada automática neste PC, ligada de outro jeito"


def names(parts):
    return " e ".join(launcher.NAMES[part] for part in parts)


def state(config):
    """{ligada, pode, manual, outra, texto, horas} para a janela.

    `manual` diz que nada sincroniza sem a pessoa pedir; `outra`, que quem manda é a rodada a cada 5 minutos."""
    import yabook_pcs
    cfg = launcher._read(config)
    mine = cfg.get("pcs_iguais") or {}
    if mine.get("ligado"):
        return dict(ligada=False, pode=False, manual=not launcher.automatic_round(cfg), outra=True, texto=OTHER + ".", horas=HOURS)
    window, active = mine.get("janela"), yabook_pcs.folders(cfg)
    parts = [part for part in (window["partes"] if window else PARTS) if part in active]
    if os.name == "nt":
        text = "Por enquanto, só no Linux."
    elif parts:
        text = "%s, a cada %d horas e quando o PC liga. O Docs só sincroniza quando você pedir." % (names(parts), HOURS)
    else:
        text = "Só Memória e Tasks sincronizam sozinhos, e nenhum dos dois está ligado em Partes."
    # ligada sem nenhuma parte, ainda dá para desligar
    return dict(ligada=bool(window), pode=bool(window) or bool(parts) and os.name != "nt", manual=not window or not parts, outra=False, texto=text, horas=HOURS)


def choose(config, part, wanted):
    """Põe ou tira uma parte da lista que a janela sincroniza. Com a rodada a cada 5 minutos ligada, a lista é dela, e a janela não mexe."""
    import yabook_pcs
    cfg = yabook_pcs.task_init.read_config(config)
    mine = dict(cfg.get("pcs_iguais") or {})
    if mine.get("ligado"):
        raise ValueError(OTHER)
    if part not in yabook_pcs.folders(dict(cfg, pcs_iguais={})):
        raise ValueError("%s não está na configuração deste PC" % launcher.NAMES[part])
    yabook_pcs.folders(cfg)  # lista inválida: não troca por cima
    listed = mine.get("repositorios", list(launcher.NAMES))
    chosen = [name for name in launcher.NAMES if (wanted if name == part else name in listed)]
    mine.pop("repositorios", None)
    if len(chosen) < len(launcher.NAMES):
        mine["repositorios"] = chosen
    window = mine.get("janela")
    if wanted and window and part in PARTS:  # a sincronização sozinha guarda as partes de quando foi ligada
        mine["janela"] = dict(window, partes=[name for name in PARTS if name == part or name in window["partes"]])
    cfg["pcs_iguais"] = mine
    if not mine:
        del cfg["pcs_iguais"]
    yabook_pcs.task_init.write_config(config, cfg)
    return "%s: %s da sincronização da janela." % (launcher.NAMES[part], "dentro" if wanted else "fora")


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
        raise ValueError("A Memória e o Tasks estão desligados ou fora da configuração deste PC")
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
    parser.add_argument("--parte", choices=tuple(launcher.NAMES), help="Só põe ou tira esta parte da sincronização da janela")
    args = parser.parse_args(argv)
    try:
        if args.parte:
            print(choose(args.config, args.parte, args.acao == "ligar"))
            return 0
        print(on(args.config) if args.acao == "ligar" else off(args.config))
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
