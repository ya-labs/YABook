#!/usr/bin/env python3
"""Modo Direto: regras curtas de implementação, entregues com a primeira mensagem da conversa. Desligado por padrão.

ligar | desligar [--maquina | --projeto PASTA]   vale para as conversas abertas depois
ver [--projeto PASTA]                            como está neste projeto e de onde vem a escolha
medir [--dias N] [--json]                        entregas com e sem o Direto: tempo, tokens e correções

O ajuste fica em `direto.json` e a medição em `direto-uso.jsonl`, ao lado do config.json desta máquina. Sem o
ajuste, nada é entregue nem medido.
"""
import argparse
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tasks_runtime import model_usage, tokens  # noqa: E402

RULES = """
Modo Direto ligado. Ao implementar nesta conversa:
1. Procure primeiro onde fica o que a issue descreve. Depois, faça numa única rodada todas as leituras que faltam, em paralelo e só dos trechos necessários. Confira os outros lugares que usam a função ou o campo antes de decidir.
2. Escreva código e testes de uma vez, num só passo, e rode os testes no mesmo passo.
3. Se falhar, corrija só o que falhou. Não releia arquivos que acabou de alterar nem repita teste que já passou.
4. Resumo final com até 8 linhas."""
EFFORT = "low"
EFFORT_HELP = ("O plugin não muda o esforço do modelo, e o Direto foi medido com esforço baixo. Em cada conversa, "
               "digite /effort e escolha low (a tecla s vale só para a conversa), ou abra com: claude --effort low")
QUESTION = "O Direto gasta menos por entrega sem aumentar as correções?"
ANSWER = "Se sim, deixe ligado. Se as correções subirem, desligue: yabook_direto.py desligar --maquina"


def folder():
    return Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser().parent


def settings():
    """{maquina: bool, projetos: {pasta: bool}}; None sem ajuste. Arquivo ilegível vale como desligado."""
    try:
        found = json.loads((folder() / "direto.json").read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        found = {}
    found = found if isinstance(found, dict) else {}
    projects = found.get("projetos")
    return dict(maquina=found.get("maquina") is True, projetos=projects if isinstance(projects, dict) else {})


def project_key(cwd):
    """Pasta do projeto; as worktrees do Git valem como o checkout principal."""
    try:
        result = subprocess.run(["git", "-C", str(cwd), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8)
        common = Path(result.stdout.strip()) if result.returncode == 0 and result.stdout.strip() else None
    except (OSError, subprocess.TimeoutExpired):
        common = None
    path = Path(cwd) if common is None else common.parent if common.name == ".git" else common
    return Path(os.path.normcase(path.resolve())).as_posix()


def choice(cwd):
    """(ligado, origem): a pasta mais próxima com ajuste próprio vence a máquina."""
    found = settings()
    if found is None:
        return False, "padrão"
    if found["projetos"]:
        key = Path(project_key(cwd))
        for path in (key, *key.parents):
            if path.as_posix() in found["projetos"]:
                return found["projetos"][path.as_posix()] is True, "projeto " + path.as_posix()
    return found["maquina"], "máquina"


def change(enabled, project=None):
    """Grava a escolha. Sem projeto, vale para a máquina toda e apaga as escolhas por projeto."""
    found = settings() or dict(maquina=False, projetos={})
    if project is None:
        found = dict(maquina=enabled, projetos={})
    else:
        found["projetos"][project_key(project)] = enabled
    path = folder() / "direto.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("direto.json.%d.tmp" % os.getpid())
    temporary.write_text(json.dumps(found, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def session_start(state, source, cwd, now=False):
    """A escolha é feita só na abertura: mudar o ajuste não afeta conversa aberta. As regras saem em `turn_start`,
    junto da primeira mensagem; a compactação as descarta e pode vir no meio da resposta, então ali saem na hora.
    now: a abertura atrasada já sai junto da mensagem."""
    if source in ("startup", "clear"):
        state["direto"] = choice(cwd)[0]
        state["direto_junto"] = state["direto"] and not now
    # Na retomada as regras já estão no histórico.
    return RULES if state.get("direto") and source != "resume" and not state.get("direto_junto") else ""


def turn_start(state, transcript):
    """Regras para a primeira mensagem da conversa; vazio nas demais."""
    state.pop("direto_turno", None)
    first = state.pop("direto_junto", False)
    if (folder() / "direto.json").exists():
        state["direto_turno"] = dict(desde=datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                                     inicio=tokens.offset(transcript), correcao=bool(state.get("turno_correcao")))
    return RULES.strip("\n") if first else ""


def turn_end(state, session, transcript, effort=None, task=None):
    """Mede a resposta: só contagens, nunca texto. O Stop repetido não conta de novo."""
    turn = state.pop("direto_turno", None)
    if not turn or not transcript:
        return
    now = datetime.datetime.now().astimezone()
    counts = tokens.turn(transcript, turn["inicio"])
    if not counts["requisicoes"]:
        return
    row = dict(ts=now.isoformat(timespec="seconds"), sessao=session, tarefa=turn.get("tarefa") or task,
               direto=bool(state.get("direto")),
               segundos=round((now - datetime.datetime.fromisoformat(turn["desde"])).total_seconds()),
               correcao=turn.get("correcao", False), esforco=effort, **counts)
    with (folder() / "direto-uso.jsonl").open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def _rows(name, days):
    limit = (datetime.datetime.now() - datetime.timedelta(days=days)).isoformat()
    try:
        lines = (folder() / name).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    found = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and str(item.get("ts") or "") >= limit:
            found.append(item)
    return found


def measure(days=30):
    """Uma entrega é um card; resposta sem card conta pela conversa. Card com respostas dos dois jeitos fica em `misto`."""
    deliveries = {}
    for row in _rows("direto-uso.jsonl", days):
        deliveries.setdefault(row.get("tarefa") or "conversa " + str(row.get("sessao")), []).append(row)
    items = []
    for name, rows in deliveries.items():
        used = {row.get("direto") is True for row in rows}
        items.append(dict(entrega=name, modo="misto" if len(used) > 1 else "ligado" if used == {True} else "desligado",
                          segundos=sum(row.get("segundos") or 0 for row in rows),
                          correcoes=sum(row.get("correcao") is True for row in rows),
                          esforcos=sorted({row.get("esforco") or "sem dado" for row in rows}),
                          uso=model_usage.summarize(rows)))
    failures = sum(row.get("event") == "Direto" and row.get("result") == "erro" for row in _rows("hook-stats.jsonl", days))
    return dict(dias=days, entregas=items, falhas=failures, pergunta=QUESTION, resposta=ANSWER)


def render(data):
    lines = ["Direto nos últimos %d dias, em média por entrega (tempo inclui a espera por permissão):" % data["dias"]]
    for mode in ("ligado", "desligado", "misto"):
        items = [item for item in data["entregas"] if item["modo"] == mode]
        if not items:
            lines.append("- %s: nenhuma entrega medida" % mode)
            continue
        mean = lambda value: sum(map(value, items)) / len(items)
        total = lambda *fields: mean(lambda item: sum(item["uso"]["total"][field] for field in fields))
        lines.append("- %s: %d entrega(s), %.1f min, %d tokens de saída, %d de entrada (%d do cache), %.1f correção(ões), "
                     "esforço %s" % (mode, len(items), mean(lambda item: item["segundos"]) / 60, total("saida"),
                                     total("entrada", "cache_leitura", "cache_escrita"), total("cache_leitura"),
                                     mean(lambda item: item["correcoes"]),
                                     "/".join(sorted({level for item in items for level in item["esforcos"]}))))
    if any(item["modo"] == "ligado" and item["esforcos"] != [EFFORT] for item in data["entregas"]):
        lines.append("Há entregas com o Direto sem esforço low em todas as respostas. " + EFFORT_HELP)
    lines += ["Falhas do Direto no hook: %d" % data["falhas"], "Pergunta: " + data["pergunta"], data["resposta"]]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="acao", required=True)
    for name in ("ligar", "desligar"):
        where = commands.add_parser(name).add_mutually_exclusive_group()
        where.add_argument("--maquina", action="store_true", help="todos os projetos desta máquina")
        where.add_argument("--projeto", default=".", help="pasta do projeto; padrão: a atual")
    commands.add_parser("ver").add_argument("--projeto", default=".")
    report = commands.add_parser("medir")
    report.add_argument("--dias", type=int, default=30)
    report.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.acao == "medir":
        data = measure(args.dias)
        print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else render(data))
        return 0
    if not Path(args.projeto).is_dir():
        parser.error("pasta não encontrada: " + args.projeto)
    if args.acao != "ver":
        change(args.acao == "ligar", None if args.maquina else args.projeto)
    enabled, origin = choice(args.projeto)
    print("Direto %s (%s)." % ("ligado" if enabled else "desligado", origin))
    if args.acao != "ver":
        print("Vale para as conversas abertas a partir de agora.")
    if enabled:
        print(EFFORT_HELP)
    return 0


if __name__ == "__main__":
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    raise SystemExit(main())
