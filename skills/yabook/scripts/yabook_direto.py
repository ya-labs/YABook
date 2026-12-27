#!/usr/bin/env python3
"""Modo Direto: regras curtas de implementação, entregues com a primeira mensagem da conversa. Ligado por padrão.

ligar | desligar [--maquina | --projeto PASTA]   vale para as conversas abertas depois
ver [--projeto PASTA]                            como está neste projeto e de onde vem a escolha
medir [--dias N] [--json]                        entregas com e sem o Direto: tempo, tokens e correções
subagente                                        hook SubagentStart: as regras para o subagente que escreve código

O ajuste fica em `direto.json` e a medição em `direto-uso.jsonl`, ao lado do config.json desta máquina. Sem o
ajuste, vale ligado.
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
QUESTION = "O Direto gasta menos por entrega sem aumentar as correções?"
ANSWER = "Se sim, deixe ligado. Se as correções subirem, desligue: yabook_direto.py desligar --maquina"


def folder():
    return Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser().parent


def settings():
    """{maquina: bool, projetos: {pasta: bool}}; None sem ajuste. Arquivo ilegível vale ligado, como sem ajuste."""
    try:
        found = json.loads((folder() / "direto.json").read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        found = {}
    found = found if isinstance(found, dict) else {}
    projects = found.get("projetos")
    projects = projects if isinstance(projects, dict) else {}
    # Sem "padrao", o arquivo é de quando o modo vinha desligado: ligar um projeto gravava a máquina desligada.
    old = bool(projects) and "padrao" not in found
    return dict(padrao="ligado", maquina=old or found.get("maquina") is not False, projetos=projects)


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
        return True, "padrão"
    if found["projetos"]:
        key = Path(project_key(cwd))
        for path in (key, *key.parents):
            if path.as_posix() in found["projetos"]:
                return found["projetos"][path.as_posix()] is True, "projeto " + path.as_posix()
    return found["maquina"], "máquina"


def change(enabled, project=None):
    """Grava a escolha. Sem projeto, vale para a máquina toda e apaga as escolhas por projeto."""
    found = settings() or dict(padrao="ligado", maquina=True, projetos={})
    if project is None:
        found = dict(padrao="ligado", maquina=enabled, projetos={})
    else:
        found["projetos"][project_key(project)] = enabled
    path = folder() / "direto.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("direto.json.%d.tmp" % os.getpid())
    temporary.write_text(json.dumps(found, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def session_start(state, source, cwd):
    """Regras para o início da conversa. A escolha é feita só na abertura: mudar o ajuste não afeta conversa aberta.
    Na conversa nova, o hook as guarda para a primeira mensagem (`hold_direto`)."""
    if source in ("startup", "clear"):
        state["direto"] = choice(cwd)[0]
    # Na retomada as regras já estão no histórico; a compactação as descarta.
    return RULES if state.get("direto") and source != "resume" else ""


def turn_start(state, transcript):
    state.pop("direto_turno", None)
    if state.get("direto_regras") == "pedido":  # a resposta anterior foi interrompida: a entrega dela não conta nesta
        del state["direto_regras"]
    if state.get("direto") or (folder() / "direto.json").exists():
        state["direto_turno"] = dict(desde=datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                                     inicio=tokens.offset(transcript), correcao=bool(state.get("turno_correcao")))


def turn_end(state, session, transcript, effort=None, task=None):
    """Mede a resposta: só contagens, nunca texto. O Stop repetido não conta de novo."""
    turn, rules = state.pop("direto_turno", None), state.pop("direto_regras", None)
    if not turn or not transcript:
        return
    now = datetime.datetime.now().astimezone()
    counts = tokens.turn(transcript, turn["inicio"])
    if not counts["requisicoes"]:
        return
    row = dict(ts=now.isoformat(timespec="seconds"), sessao=session, tarefa=turn.get("tarefa") or task,
               direto=bool(state.get("direto")), regras=rules,  # "pedido" ou "abertura" quando saíram para esta resposta
               segundos=round((now - datetime.datetime.fromisoformat(turn["desde"])).total_seconds()),
               correcao=turn.get("correcao", False), esforco=effort, **counts)
    with (folder() / "direto-uso.jsonl").open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")


# Subagentes (#1042): o SubagentStart não traz o pedido. A chamada Agent vem do .meta.json do subagente (toolUseId) ou,
# sem ele, da primeira chamada do mesmo papel ainda sem subagente na resposta atual da conversa que o abriu.
PAPEIS_CODIGO = ("general-purpose", "claude", "fork")
SEM_CODIGO = ("leitura", "decisao", "revisao")  # tipos do modelo_sombra que não editam: as regras falam de editar e testar
SUBAGENTES = "direto-subagentes.jsonl"
CAUDA = 512_000


def _tail(path, size=CAUDA):
    try:
        with open(path, "rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - size))
            return stream.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError, ValueError):
        return []


def _agent_calls(transcript):
    """Chamadas Agent/Task da resposta atual, em ordem: {id: entrada}."""
    calls = {}
    for line in _tail(transcript):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        message = item.get("message") if isinstance(item, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if item.get("type") == "user" and not (isinstance(content, list) and any(
                isinstance(part, dict) and part.get("type") == "tool_result" for part in content)):
            calls = {}  # pedido novo da pessoa: as chamadas de antes já tiveram seu subagente
        elif item.get("type") == "assistant" and isinstance(content, list):
            calls.update((part.get("id"), part.get("input") or {}) for part in content if isinstance(part, dict)
                         and part.get("type") == "tool_use" and part.get("name") in ("Agent", "Task"))
    return calls


def _call(event, agent, used):
    """Entrada da chamada que abriu este subagente, ou (None, {})."""
    transcript = event.get("transcript_path") or ""
    calls = _agent_calls(transcript)
    meta = Path(transcript).with_suffix("") / "subagents" / ("agent-%s.meta.json" % agent.removeprefix("agent-"))
    try:
        wanted = json.loads(meta.read_text(encoding="utf-8")).get("toolUseId")
    except (OSError, ValueError, AttributeError):
        wanted = None
    if wanted in calls:
        return wanted, calls[wanted]
    kind = event.get("agent_type") or "general-purpose"
    for key, value in calls.items():
        if key not in used and (value.get("subagent_type") or "general-purpose") == kind:
            return key, value
    return None, {}


def subagent_start(event):
    """Regras para o subagente que pode escrever código, uma vez por subagente e só com o Direto ligado.
    Mede no `direto-subagentes.jsonl` quem recebeu e de que tipo; o texto do pedido nunca sai daqui."""
    import modelo_sombra
    if not choice(event.get("cwd") or os.getcwd())[0]:
        return ""
    agent, kind = str(event.get("agent_id") or ""), event.get("agent_type") or "general-purpose"
    rows = []
    for line in _tail(folder() / SUBAGENTES):
        try:
            rows.append(dict(json.loads(line)))
        except (ValueError, TypeError):
            continue
    if not agent or any(row.get("agente") == agent for row in rows):
        return ""
    task = "papel"
    call, given = (None, {}) if kind not in PAPEIS_CODIGO else _call(event, agent, {row.get("chamada") for row in rows})
    if kind in PAPEIS_CODIGO:
        task = modelo_sombra.tipo_da_tarefa(dict(given, subagent_type=kind))[0] if call else "sem-chamada"
    deliver = kind in PAPEIS_CODIGO and task not in SEM_CODIGO
    row = dict(ts=datetime.datetime.now().astimezone().isoformat(timespec="seconds"), sessao=event.get("session_id"),
               agente=agent, papel=kind, tipo=task, chamada=call, regras=deliver)
    path = folder() / SUBAGENTES
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return RULES.lstrip("\n") if deliver else ""


def subagent_hook(stream=None, out=None):
    """Entrada do SubagentStart (`hooks/claude.json`). Nunca falha a abertura do subagente."""
    stream, out = stream or sys.stdin, out or sys.stdout
    try:
        text = subagent_start(json.loads(stream.read() or "{}"))
    except Exception:  # noqa: BLE001 - sem as regras, o subagente segue normal
        text = ""
    if text:
        out.write(json.dumps(dict(hookSpecificOutput=dict(hookEventName="SubagentStart", additionalContext=text)),
                             ensure_ascii=False))
    return 0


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
    helpers = {}
    for row in _rows(SUBAGENTES, days):
        helpers.setdefault("com" if row.get("regras") else "sem", {}).setdefault(str(row.get("papel")), 0)
        helpers["com" if row.get("regras") else "sem"][str(row.get("papel"))] += 1
    failures = sum(row.get("event") == "Direto" and row.get("result") == "erro" for row in _rows("hook-stats.jsonl", days))
    return dict(dias=days, entregas=items, subagentes=helpers, falhas=failures, pergunta=QUESTION, resposta=ANSWER)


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
    for side, label in (("com", "com as regras"), ("sem", "sem as regras")):
        found = data.get("subagentes", {}).get(side, {})
        lines.append("Subagentes %s: %d%s" % (label, sum(found.values()), "".join(
            ", %s %d" % pair for pair in sorted(found.items()))))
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
    commands.add_parser("subagente", help="entrada do hook SubagentStart (lê o evento da entrada)")
    args = parser.parse_args(argv)
    if args.acao == "subagente":
        return subagent_hook()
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
    return 0


if __name__ == "__main__":
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    raise SystemExit(main())
