#!/usr/bin/env python3
"""Modo Direto: regras curtas de implementação, entregues com a primeira mensagem da conversa. Ligado por padrão.

ligar | desligar [--maquina | --projeto PASTA]   vale para as conversas abertas depois
ver [--projeto PASTA]                            como está neste projeto e de onde vem a escolha
medir [--dias N] [--json]                        entregas com e sem o Direto: tempo, tokens e correções
ligar | desligar --subagentes [--maquina | --projeto PASTA]   entrega aos subagentes; desligada por padrão
subagente                                        hook SubagentStart: as regras para o subagente que escreve código e, com
                                                 `"pedir_veredito": true` no config.json, a linha do veredito ao revisor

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

RULES = """
Modo Direto ligado. Ao implementar nesta conversa:
1. Procure primeiro onde fica o que a issue descreve. Depois, faça numa única rodada todas as leituras que faltam, em paralelo e só dos trechos necessários. Confira os outros lugares que usam a função ou o campo antes de decidir.
2. Escreva código e testes de uma vez, num só passo, e rode os testes no mesmo passo.
3. Se falhar, corrija só o que falhou. Não releia arquivos que acabou de alterar nem repita teste que já passou.
4. Resumo final com até 8 linhas."""
QUESTION = "O Direto gasta menos por entrega sem aumentar as correções?"
ANSWER = "Se sim, deixe ligado. Se as correções subirem, desligue: yabook_direto.py desligar --maquina"


def _tokens():  # import tardio: o hook do subagente sai antes de carregar o tasks_runtime
    from tasks_runtime import tokens
    return tokens


def _model_usage():
    from tasks_runtime import model_usage
    return model_usage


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


def _raw():
    try:
        found = json.loads((folder() / "direto.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def subagent_choice(cwd):
    """(ligada, origem) da entrega aos subagentes, em `direto.json` > `subagentes`. Desligada por padrão: o ganho das
    regras só foi medido na conversa principal. Sem nada ligado, responde sem perguntar ao Git."""
    found = _raw().get("subagentes")
    found = found if isinstance(found, dict) else {}
    projects = found.get("projetos") if isinstance(found.get("projetos"), dict) else {}
    if projects:
        key = Path(project_key(cwd))
        for path in (key, *key.parents):
            if path.as_posix() in projects:
                return projects[path.as_posix()] is True, "projeto " + path.as_posix()
    if "maquina" in found:
        return found["maquina"] is True, "máquina"
    return False, "padrão"


def change(enabled, project=None, subagents=False):
    """Grava a escolha. Sem projeto, vale para a máquina toda e apaga as escolhas por projeto. Com `subagents`, grava
    a da entrega aos subagentes; cada escolha preserva a outra."""
    raw = _raw()
    kept = raw.get("subagentes") if isinstance(raw.get("subagentes"), dict) else None
    found = settings() or dict(padrao="ligado", maquina=True, projetos={})
    if subagents:
        kept = dict(maquina=False, projetos={}) if kept is None else dict(kept)
        if not isinstance(kept.get("projetos"), dict):
            kept["projetos"] = {}
        if project is None:
            kept = dict(maquina=enabled, projetos={})
        else:
            kept["projetos"][project_key(project)] = enabled
    elif project is None:
        found = dict(padrao="ligado", maquina=enabled, projetos={})
    else:
        found["projetos"][project_key(project)] = enabled
    if kept is not None:
        found["subagentes"] = kept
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
                                     inicio=_tokens().offset(transcript), correcao=bool(state.get("turno_correcao")))


def turn_end(state, session, transcript, effort=None, task=None):
    """Mede a resposta: só contagens, nunca texto. O Stop repetido não conta de novo."""
    turn, rules = state.pop("direto_turno", None), state.pop("direto_regras", None)
    if not turn or not transcript:
        return
    now = datetime.datetime.now().astimezone()
    counts = _tokens().turn(transcript, turn["inicio"])
    if not counts["requisicoes"]:
        return
    row = dict(ts=now.isoformat(timespec="seconds"), sessao=session, tarefa=turn.get("tarefa") or task,
               direto=bool(state.get("direto")), regras=rules,  # "pedido" ou "abertura" quando saíram para esta resposta
               segundos=round((now - datetime.datetime.fromisoformat(turn["desde"])).total_seconds()),
               correcao=turn.get("correcao", False), esforco=effort, **counts)
    with (folder() / "direto-uso.jsonl").open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")


# Subagentes (#1042): decide só pelo papel. Recebem todos, menos os papéis nativos de leitura, porque as regras falam
# de editar e testar. O Claude Code não repete o contexto e o repõe depois da compactação: só a linha do log é única.
PAPEIS_LEITURA = ("Explore", "Plan", "web-fetch", "claude-code-guide", "statusline-setup")
SUBAGENTES = "direto-subagentes.jsonl"
CAUDA = 512_000  # bytes finais do log lidos para não gravar o mesmo subagente duas vezes
# No subagente, o resumo curto vale só para quem implementou: relatório de revisor ou pesquisador vai inteiro.
RULES_SUBAGENTE = RULES.lstrip("\n").replace(
    "4. Resumo final com até 8 linhas.",
    "4. Ao terminar uma implementação, resumo final com até 8 linhas; relatório de revisão ou de pesquisa vai inteiro.")


def _log_subagent(event, agent, kind):
    """Uma linha por agent_id: ts, sessão, agente, papel e regras. Nunca o texto do pedido."""
    path = folder() / SUBAGENTES
    try:
        with path.open("rb") as stream:
            stream.seek(max(0, stream.seek(0, os.SEEK_END) - CAUDA))
            seen = stream.read().decode("utf-8", "replace").splitlines()
    except OSError:
        seen = []
    for line in seen:
        try:
            if agent and json.loads(line).get("agente") == agent:
                return
        except (ValueError, AttributeError):  # linha corrompida ou cortada pela cauda não para o log
            continue
    path.parent.mkdir(parents=True, exist_ok=True)
    row = dict(ts=datetime.datetime.now().astimezone().isoformat(timespec="seconds"), sessao=event.get("session_id"),
               agente=agent, papel=kind, regras=True)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def subagent_start(event):
    """Regras para o subagente que pode editar, sempre que o evento disparar, com o Direto e a opção `subagentes`
    ligados. Com a opção desligada, sai antes de ler o log."""
    kind, cwd = event.get("agent_type") or "general-purpose", event.get("cwd") or os.getcwd()
    if kind in PAPEIS_LEITURA or not subagent_choice(cwd)[0] or not choice(cwd)[0]:
        return ""
    try:  # a falha no log nunca apaga a entrega
        _log_subagent(event, str(event.get("agent_id") or ""), kind)
    except Exception:  # noqa: BLE001
        pass
    return RULES_SUBAGENTE


REVISOR = "yabook:revisor-as-cegas"  # o evento não traz o título: revisão feita por papel genérico não recebe o pedido
PEDIDO_VEREDITO = """Se revisou um só PR, a última linha do relatório é esta, sozinha e sem marcação:
VEREDITO: passou | PR <número> | commit <SHA completo, 40 caracteres> | barram 0
Se algo barra o PR, `barrou` e quantos apontamentos barram."""


def verdict_request(event):
    """Pedido da linha do veredito (#1282), só ao revisor e só com `"pedir_veredito": true` no config.json."""
    if event.get("agent_type") != REVISOR:
        return ""
    config = Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser()
    return PEDIDO_VEREDITO if json.loads(config.read_text(encoding="utf-8-sig")).get("pedir_veredito") is True else ""


def subagent_hook(stream=None, out=None):
    """Entrada do SubagentStart (`hooks/claude.json`). Nunca falha a abertura do subagente."""
    stream, out = stream or sys.stdin, out or sys.stdout
    texts = []
    try:
        event = json.loads(stream.read() or "{}")
    except Exception:  # noqa: BLE001 - sem o evento, o subagente segue normal
        return 0
    for part in (subagent_start, verdict_request):
        try:  # uma parte que falha não apaga a outra
            texts.append(part(event))
        except Exception:  # noqa: BLE001
            pass
    if text := "\n\n".join(filter(None, texts)):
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


def measure(days=30, cwd="."):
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
                          uso=_model_usage().summarize(rows)))
    helpers = {}
    for row in _rows(SUBAGENTES, days):
        helpers[str(row.get("papel"))] = helpers.get(str(row.get("papel")), 0) + 1
    failures = sum(row.get("event") == "Direto" and row.get("result") == "erro" for row in _rows("hook-stats.jsonl", days))
    option = subagent_choice(cwd)
    return dict(dias=days, entregas=items, subagentes=helpers,
                subagentes_opcao=dict(ligada=option[0], origem=option[1]), falhas=failures, pergunta=QUESTION, resposta=ANSWER)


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
    option = data.get("subagentes_opcao") or {}
    lines.append("Entrega aos subagentes: %s (%s)" % ("ligada" if option.get("ligada") else "desligada",
                                                      option.get("origem", "padrão")))
    found = data.get("subagentes", {})
    lines.append("Subagentes com as regras: %d%s" % (sum(found.values()), "".join(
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
        commands.choices[name].add_argument("--subagentes", action="store_true",
                                            help="só a entrega das regras aos subagentes; desligada por padrão")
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
        change(args.acao == "ligar", None if args.maquina else args.projeto, args.subagentes)
    enabled, origin = choice(args.projeto)
    print("Direto %s (%s)." % ("ligado" if enabled else "desligado", origin))
    helpers, origin = subagent_choice(args.projeto)
    print("Entrega aos subagentes %s (%s)." % ("ligada" if helpers else "desligada", origin))
    if args.acao != "ver":
        print("Vale para as conversas abertas a partir de agora.")
    return 0


if __name__ == "__main__":
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    raise SystemExit(main())
