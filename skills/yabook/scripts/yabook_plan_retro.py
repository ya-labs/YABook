#!/usr/bin/env python3
"""Prepara um rascunho revisável de `$yabook plan retro` a partir das fontes atuais."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from stdio_utf8 import utf8_stdio
from tasks_runtime import choice, indicators, init as task_init
from tasks_runtime.materials import SAO_PAULO
from tasks_runtime.reviews import TRIGGER
from tasks_runtime.store import TaskStore

INITIAL_MARKER = (390, "2026-12-03")
CONFIG = os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))
METRICS_SCRIPT = Path(__file__).with_name("yabook_metricas.py")

FRICTION_GUIDANCE = {
    "correcao": ("O contrato pode não cobrir uma decisão recorrente.",
                 "Revisar o contrato da rota afetada e esclarecer a regra que gerou correções.",
                 "reincidência de correções nos mesmos arquivos em 30 dias"),
    "confusao": ("A explicação pode omitir pré-requisitos ou contexto de uso.",
                 "Completar a referência e o exemplo do comando associado.",
                 "contagem de confusões por comando após a revisão"),
    "pergunta_repetida": ("A resposta inicial pode não registrar a decisão reutilizável.",
                           "Adicionar a resposta confirmada ao ponto de entrada da referência.",
                           "perguntas repetidas do mesmo tema por período"),
    "comando_refeito": ("A instrução pode não deixar claro o comando ou seus parâmetros.",
                        "Simplificar o exemplo e explicitar os parâmetros necessários.",
                        "execuções repetidas do mesmo comando"),
    "bloqueio_repetido": ("A regra de bloqueio pode não explicar como seguir.",
                          "Revisar a mensagem e o caminho de recuperação do hook.",
                          "bloqueios repetidos e pedidos liberados depois"),
    "retrabalho_pos_troca": ("O checkpoint pode não preservar o estado necessário para outra sessão.",
                             "Registrar decisão, evidência e próxima ação no card da tarefa.",
                             "reincidência de comandos após troca de agente"),
}
FRICTION_KINDS = {
    "correção": "correcao", "explicação não entendida": "confusao",
    "pergunta repetida": "pergunta_repetida", "comando refeito igual": "comando_refeito",
    "bloqueio repetido": "bloqueio_repetido", "retrabalho após troca de agente": "retrabalho_pos_troca",
}


def _run(args, *, cwd=None):
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                            encoding="utf-8", timeout=120)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout or "comando falhou").strip()[:500])
    return result.stdout


def previous_marker(folder):
    """Lê a cobertura da revisão mais recente ou a marca inicial documentada."""
    records = sorted(Path(folder).glob("*-retro.json"), reverse=True)
    for path in records:
        try:
            coverage = json.loads(path.read_text(encoding="utf-8"))["cobertura"]
            return int(coverage["ate_pr"]), str(coverage["ate"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    readme = Path(folder) / "README.md"
    try:
        text = readme.read_text(encoding="utf-8")
        import re
        match = re.search(r"PR\s+#(\d+),\s+de\s+(\d{2})/(\d{2})/(\d{4})", text)
        if match:
            number, day, month, year = match.groups()
            return int(number), f"{year}-{month}-{day}"
    except OSError:
        pass
    return INITIAL_MARKER


def _issue_refs(pr):
    refs = []
    for item in pr.get("closingIssuesReferences", []):
        repo = item.get("repository") or {}
        owner = (repo.get("owner") or {}).get("login")
        name = repo.get("name")
        full = repo.get("nameWithOwner") or (f"{owner}/{name}" if owner and name else None)
        if full and item.get("number"):
            refs.append(f"{full}#{item['number']}")
    return refs


def _format_metrics(data):
    if not data or not data.get("dias"):
        return ["Métricas: sem resumo disponível para o período; nenhuma avaliação automática foi inferida."]
    tasks, plugin, tokens = data.get("tarefas", {}), data.get("plugin", {}), data.get("tokens", {})
    memory = data.get("memoria", {})
    friction_text = ", ".join("%s (%s)" % (item["nome"], item["total"])
                               for item in plugin.get("atritos", [])) or "nenhum"
    return [
        f"- Período efetivamente disponível: {data.get('de')} a {data.get('ate')} ({data.get('dias')} dias); máquinas: {', '.join(sorted(data.get('maquinas', {}))) or 'nenhuma'}.",
        f"- Tarefas: {tasks.get('horas', 0)} h capturadas; {tasks.get('rodadas', 0)} rodadas.",
        f"- Plugin: {plugin.get('eventos', 0)} eventos; atritos: {friction_text}.",
        f"- Memória vinculada/usada: {memory.get('usados', 0)} usos de {memory.get('injetados', 0)} registros injetados.",
        f"- Tokens das sessões: {tokens.get('turnos', 0)} turnos; entrada {tokens.get('entrada', 0)}, cache lido {tokens.get('cache_leitura', 0)}, cache escrito {tokens.get('cache_escrita', 0)}, saída {tokens.get('saida', 0)}.",
    ]


def _outcome(key, item):
    """Valor observado e resultado de uma entrega ou de um conjunto."""
    if item["resultado"] == "em medição":
        return f"em medição até {item['pronto_em']:%d/%m}"
    return f"{indicators.text(key, item['atual'])}: {item['resultado']}"


def _indicator_lines(measured):
    """Resumo por indicador: o conjunto das entregas, quem ficou sem e quais indicadores não ajudam."""
    if measured is None:
        return ["Tasks indisponível nesta máquina: nenhum indicador foi medido."]
    deliveries, groups = measured["entregas"], measured["conjuntos"]
    lines = ["Partida: 7 dias antes do primeiro merge. Atual: 7 dias depois do último ou, se for recente, os últimos 7 completos. "
             "O número é do conjunto; não atribua a mudança a uma entrega só.", ""]
    if groups:
        lines += ["| Indicador | Entregas | Partida | Meta | Atual e resultado |", "|---|---|---|---|---|"]
        for key, item in sorted(groups.items(), key=lambda pair: -len(pair[1]["prs"])):
            lines.append(f"| {indicators.CATALOG[key].nome} (`{key}`) | {len(item['prs'])}: "
                         + ", ".join(f"#{number}" for number in item["prs"])
                         + f" | {indicators.text(key, item['partida'])} | {indicators.CATALOG[key].meta} | {_outcome(key, item)} |")
        lines.append("")
    without = Counter(item["motivo"] for item in deliveries.values() if not item["indicador"])
    lines.append(f"- Sem indicador: {sum(without.values())} de {len(deliveries)} entregas"
                 + (" (" + ", ".join(f"{reason}: {count}" for reason, count in without.most_common()) + ")" if without else "") + ".")
    results = {key: {deliveries[number]["resultado"] for number in item["prs"]} - {"em medição"} for key, item in groups.items()}
    for label, expected in (("Nunca mudaram", "igual"), ("Sem dado", "sem dado")):
        names = [f"`{key}`" for key, found in results.items() if found == {expected}]
        lines.append(f"- {label}: {', '.join(names) or 'nenhum'}.")
    lines.append(f"- Fora de uso no período: {', '.join(f'`{key}`' for key in indicators.CATALOG if key not in groups) or 'nenhum'}.")
    lines.append("- Preencher na revisão: quais indicadores ajudaram a decidir e quais devem sair ou ser trocados.")
    return lines


def _choice_lines(repo, found):
    """Entregas por origem da escolha; a pessoa preenche a última coluna. O rascunho é público: só cita card com issue deste repositório."""
    if found is None:
        return ["Tasks indisponível nesta máquina: a origem das entregas não foi lida."]
    if not found:
        return ["- Nenhuma entrega do período tem a origem gravada."]
    totals = Counter(item["origem"] for item in found)
    lines = ["- " + "; ".join(f"{name}: {totals[key]}" for key, name in choice.LABELS.items()) + ".",
             "- Marque as importantes com `sim`. Limite combinado: manter a regra com pelo menos 15 em 20 das escolhidas pela prioridade.", ""]
    rows = []
    for item in found:
        ref = next((ref for ref in item["issue"] if ref.lower().startswith(repo.lower() + "#")), None)
        if ref:
            title = item["titulo"].replace("|", "/")
            rows.append(f"| {choice.LABELS[item['origem']]} | {item['posicao'] or '—'} | "
                        f"[{title}](https://github.com/{ref.replace('#', '/issues/')}) | |")
    if rows:
        lines += ["| Origem | Posição na fila | Entrega | Importante |", "|---|---|---|---|"] + rows
    if len(rows) < len(found):
        lines += ["", f"- Outras {len(found) - len(rows)} entregas, sem issue deste repositório, entram só na contagem."]
    return lines


def render_draft(repo, marker, prs, data, today, elapsed_seconds, measured=None, choices=None):
    last = prs[-1] if prs else None
    end_pr = int(last["number"]) if last else marker[0]
    end_date = last["mergedAt"][:10] if last else marker[1]
    end_issues = ", ".join(_issue_refs(last)) if last and _issue_refs(last) else "sem issue de fechamento detectada"
    lines = [f"# Rascunho da revisão de {today.strftime('%d/%m/%Y')}", "",
             f"Cobertura proposta: PR #{marker[0]} ({marker[1]}) até PR #{end_pr} ({end_date}).",
             f"Issue fechada pelo último PR listado: {end_issues}.",
             f"Repositório: `{repo}`. Preparação automatizada em {elapsed_seconds:.1f} s.",
             f"Gatilho: {len(prs)} entregas e {(today - date.fromisoformat(marker[1])).days} dias desde a marca "
             f"(mínimos de {TRIGGER['entregas']} entregas e {TRIGGER['dias']} dias; rodar antes continua permitido).", "",
             "Este arquivo é um rascunho. Confirme a cobertura, a linha de base e cada avaliação antes de promover para `AAAA-MM-DD-retro.md`.", "",
             "## PRs integrados desde a marca", ""]
    if prs:
        for pr in prs:
            issues = ", ".join(f"`{ref}`" for ref in _issue_refs(pr)) or "sem issue de fechamento detectada"
            url = pr.get("url") or "https://github.com/%s/pull/%s" % (repo, pr["number"])
            lines.append(f"- PR [#{pr['number']}]({url}) — {pr.get('title', 'sem título')} ({pr['mergedAt'][:10]}); {issues}.")
    else:
        lines.append("- Nenhum PR integrado depois da marca anterior.")
    lines += ["", "## Métricas do período", ""]
    lines.extend(_format_metrics(data))
    lines += ["", "## Atritos e hipóteses para revisão", ""]
    frictions = (data or {}).get("plugin", {}).get("atritos", [])
    if frictions:
        for row in frictions[:3]:
            kind = FRICTION_KINDS.get(row.get("nome"))
            if kind:
                hypothesis, change, measure = FRICTION_GUIDANCE[kind]
                lines.append(f"- **{row['nome']} ({row['total']})** — hipótese a validar: {hypothesis} Mudança sugerida: {change} Como medir: {measure}.")
            else:
                lines.append(f"- **{row.get('nome', 'atrito')} ({row.get('total', 0)})** — hipótese e mudança sugerida pendentes de revisão humana; o hook guarda somente tipo e contagem.")
    else:
        lines.append("- Sem sinal de atrito agregado no período; isso não demonstra ausência de problemas.")
    blocks = (data or {}).get("plugin", {}).get("bloqueios", [])
    released = (data or {}).get("plugin", {}).get("liberados", [])
    lines += ["", "## Contratos observados pelo hook", ""]
    if blocks or released:
        lines.append("O hook observou as regras abaixo por contagem agregada. Trate como candidatos para conferir nos contratos; o rascunho não afirma causalidade.")
        for row in blocks:
            release_count = next((item["total"] for item in released if item["nome"] == row["nome"]), 0)
            lines.append(f"- `{row['nome']}`: {row['total']} bloqueios; {release_count} liberados depois.")
    else:
        lines.append("Nenhuma regra de bloqueio agregada no período; o hook não registra texto de prompt nem conteúdo de contratos observados.")
    lines += ["", "## Indicadores", ""] + _indicator_lines(measured)
    lines += ["", "## Entregas por origem da escolha", ""] + _choice_lines(repo, choices)
    lines += ["", "## Melhorias avaliadas", "",
              "| Entrega (issue fechada pelo PR) | Efeito pretendido | Observado | Avaliação |", "|---|---|---|---|"]
    if prs:
        for pr in prs:
            refs = ", ".join(f"[{ref}](https://github.com/{ref.replace('#', '/issues/')})" for ref in _issue_refs(pr)) or "sem issue"
            item = ((measured or {}).get("entregas") or {}).get(pr["number"]) or {}
            key = item.get("indicador")
            wanted = (f"{indicators.CATALOG[key].nome}: {indicators.CATALOG[key].meta} a partir de {indicators.text(key, item['partida'])}"
                      if key else f"Sem indicador ({item.get('motivo', 'não medido')})")
            observed = _outcome(key, item) if key else "Preencher com a fonte e o valor observado"
            lines.append(f"| PR #{pr['number']} — {refs} | {wanted} | {observed} | `sem dados` até revisão humana |")
    else:
        lines.append("| Sem novas entregas | — | — | — |")
    lines += ["", "## Propostas", "",
              "Revisar as hipóteses acima; registrar no máximo três alternativas aprovadas e a respectiva métrica. O gerador não cria issues.",
              f"- Sugestões candidatas geradas: {len([row for row in frictions[:3] if FRICTION_KINDS.get(row.get('nome'))]) + len(blocks)}.",
              "- Para medir aceitação, registre no `propostas` do JSON final somente as alternativas aprovadas; a quantidade desse campo é a contagem aceita.", "",
              "## Marca de cobertura proposta", "",
              f"PR #{end_pr}, integrado em {end_date}; issue fechada: {end_issues}.", "",
              "## Custo da preparação", "",
              f"- Tempo do gerador: {elapsed_seconds:.1f} s.",
              f"- Tokens estimados no rascunho (caracteres ÷ 4): {(sum(len(line) for line in lines) + len(lines)) // 4}. Não inclui tokens da análise humana nem estima faturamento.", ""]
    return "\n".join(lines)


def _open_store(config):
    root = (task_init.read_config(config or CONFIG).get("tasks") or {}).get("root")
    return TaskStore(root) if root else None


def merge_day(pr):
    """Dia do merge no horário de São Paulo, o mesmo dos registros diários; o GitHub responde em UTC."""
    return datetime.fromisoformat(pr["mergedAt"].replace("Z", "+00:00")).astimezone(SAO_PAULO).date().isoformat()


def _measure(store, repo, prs, today, runner):
    """Indicadores das entregas; None sem o Tasks. Sem a lista de defeitos, ninguém é tratado como defeito."""
    if store is None or not prs:
        return None if store is None else dict(entregas={}, conjuntos={})
    try:
        found = json.loads(runner(["gh", "issue", "list", "--repo", repo, "--state", "closed", "--label", "bug",
                                   "--search", "closed:>=" + prs[0]["mergedAt"][:10], "--json", "number", "--limit", "1000"]))
        bugs = [f"{repo}#{item['number']}" for item in found]
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError):
        bugs = []
    rows = [dict(numero=pr["number"], dia=merge_day(pr), issues=_issue_refs(pr)) for pr in prs]
    return indicators.report(store, rows, bugs, today)


def generate(repo, folder, *, config=None, today=None, runner=_run, save=True, store=None):
    started = time.monotonic()
    today = today or date.today()
    marker = previous_marker(folder)
    cutoff = json.loads(runner(["gh", "pr", "view", str(marker[0]), "--repo", repo,
                                 "--json", "mergedAt"]))["mergedAt"]
    if not cutoff:
        raise ValueError(f"PR #{marker[0]} da marca anterior ainda não foi integrado")
    pr_rows = json.loads(runner(["gh", "pr", "list", "--repo", repo, "--state", "merged",
                                 "--search", "merged:>=" + cutoff,
                                 "--json", "number,title,mergedAt,closingIssuesReferences,url", "--limit", "1000"]))
    if len(pr_rows) >= 1000:
        raise ValueError("A consulta de PRs atingiu o limite do GitHub. A cobertura seria incompleta.")
    prs = sorted((row for row in pr_rows if (row.get("mergedAt") or "", row["number"]) > (cutoff, marker[0])),
                 key=lambda row: (row["mergedAt"], row["number"]))
    days = max(1, (today - date.fromisoformat(marker[1])).days)
    metrics_args = [sys.executable, str(METRICS_SCRIPT), "--dias", str(days), "--json"]
    if config:
        metrics_args += ["--config", str(config)]
    try:
        data = json.loads(runner(metrics_args))
        if not isinstance(data, dict):
            data = {}
    except (RuntimeError, ValueError, OSError):
        data = {}
    measured = _measure(store, repo, prs, today, runner)
    choices = choice.delivered(store, days, today) if store else None
    elapsed = time.monotonic() - started
    draft = render_draft(repo, marker, prs, data, today, elapsed, measured, choices)
    if not save:
        return draft
    output = Path(folder) / (today.isoformat() + "-retro-rascunho.md")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(draft)
    return output


def main(argv=None):
    utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", help="Repositório GitHub owner/name; padrão pelo remoto origin")
    parser.add_argument("--repo-dir", type=Path, default=Path.cwd())
    parser.add_argument("--gravar-rascunho", action="store_true", help="Grava o Markdown em produto/revisoes/")
    parser.add_argument("--config", help="Configuração YABook; padrão yabook_metricas.py")
    args = parser.parse_args(argv)
    try:
        repo = args.repo or _run(["gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"], cwd=args.repo_dir).strip()
        output = generate(repo, args.repo_dir / "produto" / "revisoes", config=args.config,
                          save=args.gravar_rascunho, store=_open_store(args.config))
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Erro ao preparar o rascunho: {exc}", file=sys.stderr)
        return 1
    print(f"Rascunho criado: {output}" if args.gravar_rascunho else output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
