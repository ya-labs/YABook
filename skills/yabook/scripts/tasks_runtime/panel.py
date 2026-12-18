"""Painel de métricas: soma os resumos diários em Tarefas, Memória, Plugin, Tokens e Comandos.

O mesmo agregado serve ao comando `yabook metricas` e à aba Métricas da tela Análises.
Só lê os resumos de `metricas/`; resumo de versão antiga sem um bloco conta como zero.
"""
from collections import Counter

from .tokens import FIELDS

try:
    from friction import LABELS, NOT_FRICTION  # nomes legíveis dos tipos de atrito, na pasta de scripts do plugin
except ImportError:
    LABELS = {}
    NOT_FRICTION = {"autocorrecao", "reincidencia", "reflexao_feita", "reflexao_ausente"}

TOP = 5


def _sum(counter, values):
    for key, value in (values or {}).items():
        if isinstance(value, (int, float)):
            counter[key] += value
    return counter


def _top(counter, limit=TOP):
    return [dict(nome=name, total=round(total, 1)) for name, total in counter.most_common(limit) if total]


def _rate(part, whole):
    return round(part / whole, 2) if whole else None


def _median(values):
    """Mediana das medianas diárias: aproximação estável para o período."""
    return sorted(values)[len(values) // 2] if values else None


def _reminder_line(data):
    created = data.get("criados") or {}
    if not (created or data.get("exibidos") or data.get("concluidos") or data.get("quadro")):
        return "nenhum"
    return (f"{created.get('pedido', 0)} criados por pedido, {created.get('agente', 0)} pelo agente; "
            f"{data.get('exibidos', 0)} exibidos no destino, {data.get('concluidos', 0)} concluídos "
            f"({data.get('concluidos_ate_2_dias', 0)} em até 2 dias)" + _board_line(data.get("quadro") or {})
            + _agent_line(data.get("agente") or {}))


def _agent_line(data):
    if not (data.get("entregues") or data.get("sem_entrega_7_dias")):
        return ""
    hours = data.get("horas_ate_entrega")
    return (f"; por agente: {data.get('entregues', 0)} entregues no chat"
            + (f" (mediana {hours} h)" if hours is not None else "")
            + f", {data.get('sem_entrega_7_dias', 0)} sem entrega há mais de 7 dias")


def _finding_line(data):
    triaged = data.get("triados") or {}
    if not (data.get("registrados") or triaged or data.get("fichas_abertas") or data.get("visao_agentes")):
        return "nenhum"
    hours = data.get("horas_ate_triagem")
    return (f"{data.get('registrados', 0)} registrados; {sum(triaged.values())} triados "
            f"({triaged.get('tarefa', 0)} viraram tarefa, {triaged.get('anexado', 0)} anexados, "
            f"{triaged.get('descartado', 0)} descartados)"
            + (f", mediana de {hours} h até a triagem" if hours is not None else "")
            + (f"; ficha do agente aberta {data.get('fichas_abertas', 0)} vezes, "
               f"{data.get('triados_pelo_quadro', 0)} triados pelo quadro" if data.get("fichas_abertas") or data.get("triados_pelo_quadro") else "")
            + (f"; visão Agentes aberta {sum(view.values())} vezes ("
               + ", ".join(f"{name} {count}" for name, count in sorted(view.items())) + ")" if (view := data.get("visao_agentes")) else ""))


def _conversation_line(events):
    """Uso da tela Conversas (#859): decide se vale responder por ela."""
    return (f"tela aberta {events.get('conversas_tela', 0)} vezes, {events.get('conversas_lida', 0)} respostas lidas nela, "
            f"botão Abrir usado {events.get('conversas_abrir', 0)} vezes")


def _board_line(board):
    if not board:
        return ""
    return (f"; quadro: {board.get('aviso', 0)} avisos, {board.get('sino', 0)} aberturas pelo sino, "
            f"{board.get('concluidos', 0)} concluídos, notificação permitida {board.get('notificacao_permitida', 0)}x"
            f" e negada {board.get('notificacao_negada', 0)}x")


def build(rows):
    """Agregado de `rows` (resumos de `metrics.read`), de uma ou várias máquinas."""
    days = sorted({row.get("dia") for row in rows if row.get("dia")})
    machines = Counter(row.get("maquina") or "?" for row in rows)
    acts, minutes, rounds = Counter(), 0, 0
    origins = {}
    memory, learning, modes, triggers = Counter(), Counter(), Counter(), Counter()
    hook_events, errors, blocks, released = Counter(), Counter(), Counter(), Counter()
    frictions = Counter()
    issues = Counter()
    cleanup = Counter()
    issue_size_sync = {}
    latency, context, reply = {}, Counter(), dict(n=0, mediana=0.0, p90=0.0)
    tokens, by_task, by_agent = Counter(), {}, {}
    commands = Counter()
    epics, epics_day = None, ""
    reminders, reminder_created, reminder_board = Counter(), Counter(), Counter()
    reminder_agent, findings, finding_results = Counter(), Counter(), Counter()
    agent_view = Counter()
    delivery_hours, triage_hours = [], []
    quality, stale, stale_day = Counter(), None, ""
    for row in rows:
        tasks = row.get("tarefas") or {}
        if tasks.get("epicos_contexto") and (row.get("dia") or "") >= epics_day:
            epics, epics_day = tasks["epicos_contexto"], row.get("dia") or ""  # estado do quadro: vale o dia mais recente
        _sum(acts, tasks.get("eventos"))
        day_reminders = tasks.get("lembretes") or {}
        _sum(reminder_created, day_reminders.get("criados"))
        _sum(reminders, {key: day_reminders.get(key) for key in ("exibidos", "concluidos", "concluidos_ate_2_dias")})
        _sum(reminder_board, day_reminders.get("quadro"))
        day_agent = day_reminders.get("agente") or {}
        _sum(reminder_agent, {"entregues": day_agent.get("entregues")})
        if day_agent.get("sem_entrega_7_dias") is not None and (row.get("dia") or "") >= epics_day:
            reminder_agent["sem_entrega_7_dias"] = day_agent["sem_entrega_7_dias"]  # estado: vale o dia mais recente
        if day_agent.get("horas_ate_entrega") is not None:
            delivery_hours.append(day_agent["horas_ate_entrega"])
        day_findings = tasks.get("achados") or {}
        _sum(agent_view, tasks.get("visao_agentes"))  # #739: aberturas da visão Agentes por recorte
        day_events = tasks.get("eventos") or {}  # #738: ficha aberta e triagem feita pelo quadro
        _sum(findings, {"registrados": day_findings.get("registrados"), "fichas": day_events.get("agente_ficha"),
                        "pelo_quadro": day_events.get("agente_triar_quadro")})
        _sum(finding_results, day_findings.get("triados"))
        if day_findings.get("horas_ate_triagem") is not None:
            triage_hours.append(day_findings["horas_ate_triagem"])
        minutes += tasks.get("minutos") or 0
        rounds += tasks.get("rodadas") or 0
        hook = row.get("hook") or {}
        for kind, values in (hook.get("acoes_tasks") or {}).items():
            _sum(origins.setdefault(kind, Counter()), values)
        mem = row.get("memoria") or {}
        _sum(memory, {key: mem.get(key) for key in ("prompts", "prompts_com_memoria", "injetados",
                                                     "tokens_injetados", "usados", "uso_citado", "uso_consulta", "uso_acao")})
        _sum(quality, {key: value for key, value in (mem.get("qualidade") or {}).items() if key != "dia_coorte"})
        if mem.get("propostas_antigas") is not None and (row.get("dia") or "") >= stale_day:
            stale, stale_day = mem["propostas_antigas"], row.get("dia") or ""
        learned = mem.get("aprendizado") or {}
        _sum(learning, {key: learned.get(key) for key in ("aplicadas", "descartadas")})
        _sum(cleanup, mem.get("faxina"))
        _sum(modes, learned.get("por_modo"))
        _sum(triggers, learned.get("por_gatilho"))
        _sum(hook_events, hook.get("eventos"))
        _sum(errors, hook.get("erros"))
        _sum(blocks, hook.get("bloqueios"))
        _sum(released, hook.get("liberados"))
        _sum(frictions, hook.get("atritos"))
        _sum(issues, hook.get("issues"))
        for source, statuses in (hook.get("issue_size_sync") or {}).items():
            _sum(issue_size_sync.setdefault(source, Counter()), statuses)
        for name, values in (hook.get("latencia_ms") or {}).items():
            current = latency.setdefault(name, dict(n=0, p50=0.0, p95=0.0))
            count = values.get("n") or 0
            # Média dos percentis diários ponderada pelo número de execuções: aproximação barata e estável.
            current["p50"] += (values.get("p50") or 0) * count
            current["p95"] += (values.get("p95") or 0) * count
            current["n"] += count
        _sum(commands, hook.get("comandos"))
        _sum(context, (row.get("contexto") or {}).get("componentes"))
        day_tokens = row.get("tokens") or {}
        _sum(tokens, {key: day_tokens.get(key) for key in FIELDS + ("requisicoes", "turnos")})
        day_reply = day_tokens.get("resposta") or {}
        for key in ("mediana", "p90"):  # ponderada pelos turnos do dia, como a latência
            reply[key] += (day_reply.get(key) or 0) * (day_reply.get("n") or 0)
        reply["n"] += day_reply.get("n") or 0
        for target, source in ((by_task, day_tokens.get("por_tarefa")), (by_agent, day_tokens.get("por_agente"))):
            for name, values in (source or {}).items():
                _sum(target.setdefault(name, Counter()), values)
    entrada = sum(tokens[key] for key in ("entrada", "cache_leitura", "cache_escrita"))
    weight = lambda values: sum(values[key] for key in FIELDS)
    return dict(
        dias=len(days), de=days[0] if days else None, ate=days[-1] if days else None,
        maquinas=dict(machines),
        tarefas=dict(horas=round(minutes / 60, 1), rodadas=rounds, acoes=_top(acts, 8),
                     origem={kind: dict(values) for kind, values in sorted(origins.items())},
                     epicos_contexto=epics,
                     lembretes=dict(criados=dict(reminder_created), exibidos=reminders["exibidos"],
                                    concluidos=reminders["concluidos"],
                                    concluidos_ate_2_dias=reminders["concluidos_ate_2_dias"],
                                    quadro=dict(reminder_board),
                                    agente=dict(entregues=reminder_agent["entregues"],
                                                sem_entrega_7_dias=reminder_agent["sem_entrega_7_dias"],
                                                horas_ate_entrega=_median(delivery_hours))),
                     achados=dict(registrados=findings["registrados"], triados=dict(finding_results),
                                  fichas_abertas=findings["fichas"], triados_pelo_quadro=findings["pelo_quadro"],
                                  visao_agentes=dict(agent_view),
                                  horas_ate_triagem=_median(triage_hours)),
                     conversas={name: acts[name] for name in ("conversas_tela", "conversas_lida", "conversas_abrir") if acts[name]}),
        memoria=dict(prompts=memory["prompts"], prompts_com_memoria=memory["prompts_com_memoria"],
                     injetados=memory["injetados"], usados=memory["usados"],
                     taxa_de_uso=_rate(memory["usados"], memory["injetados"]),
                     uso_por_sinal=dict(citado=memory["uso_citado"], consulta=memory["uso_consulta"], acao=memory["uso_acao"]),
                     qualidade=dict(criados=quality["criados"], injetados=quality["injetados"], usados=quality["usados"],
                                    corrigidos=quality["corrigidos"], removidos=quality["removidos"],
                                    reuso=_rate(quality["usados"], quality["criados"])),
                     propostas_antigas=stale,
                     tokens_injetados=memory["tokens_injetados"],
                     aprendizado=dict(aplicadas=learning["aplicadas"], descartadas=learning["descartadas"],
                                      por_modo=dict(modes), por_gatilho=dict(triggers)),
                     faxina=dict(sugeridos=cleanup["sugeridos"], arquivados=cleanup["arquivados"],
                                 recusados=cleanup["recusados"], restaurados=cleanup["restaurados"],
                                 taxa_aceite=_rate(cleanup["arquivados"], cleanup["sugeridos"]))),
        plugin=dict(eventos=sum(hook_events.values()), erros=sum(errors.values()),
                    bloqueios=_top(blocks), liberados=_top(released),
                    atritos=[dict(item, nome=LABELS.get(item["nome"], item["nome"]))
                             for item in _top(Counter({k: v for k, v in frictions.items() if k not in NOT_FRICTION}), 6)],
                    correcoes=dict(pessoa=frictions["correcao"], agente=frictions["autocorrecao"],
                                   reflexoes=frictions["reflexao_feita"],
                                   reflexoes_ausentes=frictions["reflexao_ausente"],
                                   reflexao_pct=_rate(frictions["reflexao_feita"], frictions["correcao"])
                                   if frictions["reflexao_feita"] + frictions["reflexao_ausente"] else None,
                                   reincidencias=frictions["reincidencia"],
                                   reincidencia_pct=_rate(frictions["reincidencia"], frictions["correcao"]),
                                   por_100_mensagens=round(frictions["correcao"] * 100 / hook_events["UserPromptSubmit"], 1)
                                   if hook_events["UserPromptSubmit"] else None,
                                   agente_pct=_rate(frictions["autocorrecao"],
                                                    frictions["correcao"] + frictions["autocorrecao"])),
                    issues=dict(com_medir=issues["com_medir"], sem_medir=issues["sem_medir"], correcao=issues["correcao"],
                                taxa_medir=_rate(issues["com_medir"], issues["com_medir"] + issues["sem_medir"])),
                    issue_size_sync={source: dict(statuses) for source, statuses in sorted(issue_size_sync.items())},
                    latencia_ms={name: dict(n=v["n"], p50=round(v["p50"] / v["n"], 1), p95=round(v["p95"] / v["n"], 1))
                                 for name, v in sorted(latency.items()) if v["n"]},
                    contexto_tokens=sum(context.values()), contexto=_top(context)),
        tokens=dict({key: tokens[key] for key in FIELDS + ("requisicoes", "turnos")},
                    contexto_injetado_pct=round(100 * sum(context.values()) / entrada, 2) if entrada else None,
                    por_tarefa=[dict(nome=name, total=weight(values), saida=values["saida"])
                                for name, values in sorted(by_task.items(), key=lambda item: -weight(item[1]))[:TOP]],
                    por_agente={name: weight(values) for name, values in sorted(by_agent.items())},
                    resposta=dict(n=reply["n"], mediana=round(reply["mediana"] / reply["n"]) if reply["n"] else None,
                                  p90=round(reply["p90"] / reply["n"]) if reply["n"] else None)),
        comandos=dict(total=sum(commands.values()), mais_usados=_top(commands, 10),
                      bypass=sum(v for k, v in commands.items() if k.startswith("bypass"))))


def _number(value):
    if value is None:
        return "—"
    if isinstance(value, float) and not value.is_integer():
        return f"{value:.1f}".replace(".", ",")
    value = int(value)
    for limit, suffix in ((1_000_000, " mi"), (1_000, " mil")):
        if value >= limit:
            return f"{value / limit:.1f}".replace(".", ",") + suffix
    return str(value)


def _items(entries):
    return ", ".join(f"{entry['nome']} ({_number(entry['total'])})" for entry in entries) or "nenhum"


def _epic_line(epics):
    if not epics or not epics.get("elegiveis"):
        return "nenhum épico elegível"
    labels = dict(ausente="sem contexto", fora_do_padrao="fora do padrão", sem_data="sem data",
                  desatualizado="desatualizado")
    others = ", ".join(f"{epics[name]} {label}" for name, label in labels.items() if epics.get(name))
    return f"{epics['em_dia']} de {epics['elegiveis']} em dia" + (f" ({others})" if others else "")


def _issue_size_sync_line(sources):
    labels = {"hook_issue_create": "hook", "branch": "branch", "cli_issue_create": "CLI"}
    states = {"sincronizado": "sincronizados", "pendente": "pendentes", "falhou": "falhas", "erro": "erros"}
    return "; ".join("%s: %s" % (labels.get(source, source), ", ".join(
        "%s %s" % (count, states.get(status, status)) for status, count in sorted(counts.items())))
        for source, counts in sorted(sources.items())) or "nenhum registro"


def _quality_line(quality, stale):
    pending = f"; {stale} propostas pendentes há mais de 7 dias" if stale else ""
    if not quality["criados"]:
        return "sem registros novos nas coortes do período" + pending
    reuse = f" ({round(quality['reuso'] * 100)}%)" if quality["reuso"] is not None else ""
    return (f"{quality['criados']} registros, {quality['usados']} usados depois{reuse}, {quality['injetados']} injetados, "
            f"{quality['corrigidos']} corrigidos, {quality['removidos']} removidos" + pending)


def render(panel):
    """Texto curto em Markdown, para a resposta do agente ou o terminal."""
    if not panel["dias"]:
        return "Sem resumos de métricas no período. Rode `task metricas --atualizar` nesta máquina."
    machines = ", ".join(f"{name} ({days} d)" for name, days in sorted(panel["maquinas"].items()))
    tasks, memory, plugin, tokens = panel["tarefas"], panel["memoria"], panel["plugin"], panel["tokens"]
    learned = memory["aprendizado"]
    origin = "; ".join(f"{kind}: {values.get('pedida', 0)} pedidas, {values.get('espontanea', 0)} espontâneas"
                       for kind, values in tasks["origem"].items()) or "nenhuma"
    latency = ", ".join(f"{name} {_number(v['p95'])} ms" for name, v in plugin["latencia_ms"].items()
                        if name in ("UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "SessionStart")) or "—"
    rate = memory["taxa_de_uso"]
    lines = [
        f"**Métricas de {panel['de']} a {panel['ate']}** · {machines}",
        "",
        "**Tarefas**",
        f"- {_number(tasks['horas'])} h capturadas, {tasks['rodadas']} rodadas.",
        f"- Ações: {_items(tasks['acoes'])}.",
        f"- Anexos, anotações, links e reestimativas: {origin}.",
        f"- Épicos com contexto: {_epic_line(tasks['epicos_contexto'])}.",
        f"- Lembretes: {_reminder_line(tasks.get('lembretes') or {})}.",
        f"- Achados dos agentes: {_finding_line(tasks.get('achados') or {})}.",
        *([f"- Conversas: {_conversation_line(tasks['conversas'])}."] if tasks.get("conversas") else []),
        "",
        "**Memória**",
        f"- {memory['prompts']} prompts, {memory['prompts_com_memoria']} com memória; "
        f"{memory['injetados']} registros injetados, {memory['usados']} usados"
        + (f" ({round(rate * 100)}%)" if rate is not None else "")
        + f": {memory['uso_por_sinal']['citado']} citados, {memory['uso_por_sinal']['consulta']} consultados, "
        f"{memory['uso_por_sinal']['acao']} pelas ações.",
        f"- Aprendido há 14 dias: {_quality_line(memory['qualidade'], memory['propostas_antigas'])}.",
        f"- Aprendizado: {learned['aplicadas']} aplicados, {learned['descartadas']} descartados; "
        f"modos {learned['por_modo'] or '—'}; gatilhos {learned['por_gatilho'] or '—'}.",
        f"- Faxina: {memory['faxina']['sugeridos']} frios sugeridos para arquivar, {memory['faxina']['arquivados']} "
        f"arquivados, {memory['faxina']['recusados']} recusados, {memory['faxina']['restaurados']} restaurados.",
        "",
        "**Plugin**",
        f"- {_number(plugin['eventos'])} eventos do hook, {plugin['erros']} erros; latência p95: {latency}.",
        f"- Bloqueios: {_items(plugin['bloqueios'])}. Liberados depois: {_items(plugin['liberados'])}.",
        f"- Atritos: {_items(plugin['atritos'])}.",
        f"- Correções: {plugin['correcoes']['pessoa']} apontadas pela pessoa, {plugin['correcoes']['agente']} "
        f"reconhecidas pelo agente ({'—' if plugin['correcoes']['agente_pct'] is None else str(round(plugin['correcoes']['agente_pct'] * 100)) + '%'}); "
        f"{plugin['correcoes']['por_100_mensagens'] if plugin['correcoes']['por_100_mensagens'] is not None else '—'} por 100 mensagens; "
        f"{plugin['correcoes']['reincidencias']} reincidências "
        f"({'—' if plugin['correcoes']['reincidencia_pct'] is None else str(round(plugin['correcoes']['reincidencia_pct'] * 100)) + '%'}).",
        f"- Reflexão em correções: {plugin['correcoes']['reflexoes']}/{plugin['correcoes']['pessoa']} turnos com causa e ajuste "
        f"({'—' if plugin['correcoes']['reflexao_pct'] is None else str(round(plugin['correcoes']['reflexao_pct'] * 100)) + '%'}).",
        f"- Issues criadas: {plugin['issues']['com_medir']} com Como medir, {plugin['issues']['sem_medir']} sem, "
        f"{plugin['issues']['correcao']} correções.",
        f"- Sincronização de Size por caminho: {_issue_size_sync_line(plugin.get('issue_size_sync') or {})}.",
        f"- Contexto injetado: {_number(plugin['contexto_tokens'])} tokens estimados ({_items(plugin['contexto'])}).",
        "",
        "**Tokens**",
        f"- {tokens['turnos']} turnos, {_number(tokens['requisicoes'])} requisições: entrada {_number(tokens['entrada'])}, "
        f"cache lido {_number(tokens['cache_leitura'])}, cache escrito {_number(tokens['cache_escrita'])}, "
        f"saída {_number(tokens['saida'])}.",
        f"- Contexto injetado sobre a entrada: "
        + (f"{tokens['contexto_injetado_pct']:.2f}%.".replace(".", ",", 1) if tokens["contexto_injetado_pct"] is not None
           else "—."),
        f"- Por tarefa: {_items([dict(nome=t['nome'], total=t['total']) for t in tokens['por_tarefa']])}.",
        f"- Resposta final: mediana {_number(tokens['resposta']['mediana'])} caracteres, "
        f"p90 {_number(tokens['resposta']['p90'])} ({tokens['resposta']['n']} respostas).",
        "",
        "**Comandos**",
        f"- {panel['comandos']['total']} usos: {_items(panel['comandos']['mais_usados'])}.",
    ]
    if panel.get("issues"):
        lines += ["", "**Issues entregues**"] + issue_lines(panel["issues"])
    if panel.get("fluxo"):
        lines += ["", "**Aderência ao fluxo**"] + flow_lines(panel["fluxo"])
    if panel.get("retro"):
        from .reviews import trigger_line
        lines += ["", "**Próxima retro**", "- " + trigger_line(panel["retro"])]
    return "\n".join(lines)


def flow_lines(flow):
    pct = "—" if flow["completas_pct"] is None else f"{round(flow['completas_pct'] * 100)}%"
    return [f"- {flow['completas']} de {flow['entregas']} PRs integrados com o fluxo completo ({pct}); "
            f"retrato do GitHub de {flow['atualizado']}.",
            f"- Passos pulados: {_items(flow['pulados'])}. Ajustes por bypass, à parte: {flow['bypass']}."]


def _duration(minutes):
    if minutes is None:
        return "—"
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes / 60:.1f} h".replace(".", ",")


def issue_lines(issues):
    """Custo por issue concluída no período, de `issue_cost.by_issue`."""
    sizes = "; ".join(f"Size {size}: {group['n']} issues, mediana {_number(group['horas_mediana'])} h e "
                      f"{_number(group['tokens_mediana'])} tokens ({group['com_tokens']} com tokens)"
                      for size, group in issues["por_size"].items()) or "nenhuma"
    share = issues["trocas_so_aviso_pct"]
    memory_share = round(100 * issues.get("com_memoria", 0) / issues["issues"]) if issues.get("issues") else None
    attachment_share = round(100 * issues.get("com_anexo", 0) / issues["issues"]) if issues.get("issues") else None
    annotation_share = round(100 * issues.get("com_anotacao", 0) / issues["issues"]) if issues.get("issues") else None
    expensive = ", ".join(f"@{row['numero']} {_number(row['tokens'])} tokens, {row['rodadas']} rodadas"
                          for row in issues["mais_caras"]) or "nenhuma"
    steps = issues.get("tempos") or {}
    times = "; ".join(f"{label} {_duration(steps[name]['mediana'])} (p90 {_duration(steps[name]['p90'])}, {steps[name]['n']})"
                      for name, label in (("ciclo", "ciclo"), ("ate_inicio", "até o início"),
                                          ("desenvolvimento", "início ao PR"), ("revisao", "PR ao merge"))
                      if steps.get(name, {}).get("n")) or "sem fases registradas"
    return [f"- {issues['issues']} concluídas. {sizes}.",
            f"- Tempo mediano da issue ao merge: {times}.",
            f"- Trocas de agente: {issues['trocas']}, {issues['retomadas']} com `task retomar`"
            + (f"; {share}% resolvidas só com o aviso." if share is not None else "."),
            f"- Memória vinculada: {issues.get('com_memoria', 0)} de {issues['issues']} issues concluídas"
            + (f" ({memory_share}%)." if memory_share is not None else "."),
            f"- Cards com anexo: {issues.get('com_anexo', 0)} de {issues['issues']} issues concluídas"
            + (f" ({attachment_share}%); com anotação: {issues.get('com_anotacao', 0)} de {issues['issues']}"
               f" ({annotation_share}%)." if annotation_share is not None else "; sem issues concluídas."),
            f"- Mais caras: {expensive}."]
