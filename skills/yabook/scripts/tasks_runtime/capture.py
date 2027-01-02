"""Captura do YABook Tasks pelos hooks do plugin (Claude Code e Codex).

- SessionStart: pull rápido, tarefa ativa sugerida, perguntas, prazos e eventos.
- UserPromptSubmit: marca a janela de 30 minutos, pendente até a primeira tarefa da sessão.
- Stop: commit local idempotente; push em lote, em segundo plano.

Nada aqui pode bloquear o prompt: o despachante captura qualquer erro.
"""
import contextlib
import datetime
import hashlib
import json
import os
import re
import subprocess
import time
import unicodedata
import sys
from pathlib import Path

from background import launch, run_apart
from repo_identity import identity
from . import agents, events, participations, rounds, tokens
from .sheet import LEGACY_WINDOW_MINUTES, WINDOW_MINUTES, window_records
from .store import TaskStore, atomic_write, local_only, now
try:
    from . import front_queue, fronts
except ImportError:  # plugins separados: sem a parte de Agentes
    front_queue = fronts = None
try:
    from . import reminders
except ImportError:  # plugins separados: sem a parte do Tasks
    reminders = None

PENDING_DAYS = 7  # horas sem tarefa mais antigas deixam de ser oferecidas
# #984: o detalhe de cada comando fica em references/task.md e no --help (SESSION_RULE e epic_context.GUIDANCE);
# aqui só o que o agente precisa fazer sem ser perguntado.
QUEUE_RULE = "O que começar: task fila. "  # sai do contexto com tarefa em andamento (#917)
RULES = (QUEUE_RULE + "Manter o Tasks não pede do nem confirmação: em automatic, grave sem pedir autorização; "
         "conversa sem registro vira task capture e pendência de outra máquina, task lembrete add --destino "
         "maquina:<nome> --origem agente. Regras de cada comando: references/task.md e --help.")
COMMIT_MESSAGE = "chore: registra atividade do YABook Tasks"
_GIT_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="true")


def _git(root, *args, timeout=8):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout, env=_GIT_ENV, encoding="utf-8", errors="replace")


def _read(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _session_file(store, session):
    return store.root / "local" / "sessoes" / (session + ".json")


def _late_file(store, session):
    """Pedidos que não couberam no prazo do hook, um por linha, à espera do próximo hook da conversa."""
    return _session_file(store, session).with_suffix(".pedidos")


def _turn_file(store, session):
    return store.root / "local" / "turnos" / (session + ".json")


def open_store(cfg):
    tasks = (cfg or {}).get("tasks") or {}
    if not tasks.get("root") or not Path(tasks["root"], "quadro.yml").is_file():
        return None, tasks
    return TaskStore(tasks["root"], tasks.get("terms")), tasks


def active(store, session):
    """Tarefa ativa da sessão; sem escolha na sessão, a última iniciada na máquina."""
    state = _read(_session_file(store, session), {})
    if state.get("epico") and not state.get("ativa"):
        return None
    candidate = state.get("ativa") or _read(store.root / "local" / "ativa.json", {}).get("id")
    if candidate and store.exists(candidate) and store.get(candidate)["data"].get("nivel") == "epico":
        return None
    return candidate


def chosen(store, session, *, include_epic=False):
    """Escolha da própria sessão, sem a sugestão da máquina."""
    state = _read(_session_file(store, session), {})
    candidate = state.get("ativa")
    if include_epic:
        return candidate or state.get("epico")
    if candidate and store.exists(candidate) and store.get(candidate)["data"].get("nivel") == "epico":
        return None
    return candidate


def _write_session(path, state):
    atomic_write(path, json.dumps(state, ensure_ascii=False) + "\n")


def set_without_task(store, session):
    """Registra na sessão a decisão explícita de trabalhar sem tarefa."""
    path = _session_file(store, session)
    with store.lock():
        state = _read(path, {})
        state.update(sem_tarefa=now(), escolha_em=time.time())
        _write_session(path, state)
        _update_turn_focus(store, session, state)


def pending_windows(state, when):
    """Janelas sem tarefa dos últimos dias, como [data, início, minutos] em ordem (#878)."""
    today = datetime.date.fromisoformat(window(when)[0])
    oldest = (today - datetime.timedelta(days=PENDING_DAYS - 1)).isoformat()
    pending = {}
    for date, start, *duration in state.get("pendentes", []):
        if oldest <= date <= today.isoformat():
            minutes = duration[0] if duration else LEGACY_WINDOW_MINUTES
            pending[date, start] = max(pending.get((date, start), 0), minutes)
    return [[date, start, minutes] for (date, start), minutes in sorted(pending.items())]


def _split_pending(state, when):
    """(janelas de hoje, janelas de dias anteriores)."""
    day, windows = window(when)[0], pending_windows(state, when)
    return [item for item in windows if item[0] == day], [item for item in windows if item[0] != day]


def _keep_pending(state, windows):
    if windows:
        state["pendentes"] = windows
    else:
        state.pop("pendentes", None)


def attribute(store, cfg, target, windows):
    """Lança as janelas na tarefa, cada uma no seu dia, sem repetir as que ela já tem. Devolve as lançadas."""
    known, attributed = {}, []
    for day, start, minutes in windows:
        if day not in known:
            known[day] = {(row["janela"], row.get("origem", row["tarefa"])): row["minutos"]
                          for row in window_records(store.root, day)[0]}
        if known[day].get((start, target), 0) < minutes:
            moment = datetime.datetime.fromisoformat(day + "T" + start)
            if mark(store, cfg.get("machine"), target, moment, minutes=minutes):
                attributed.append([day, start, minutes])
    return attributed


def _retroactive_notice(plan, *, manual=False):
    starts = plan["janelas"] if manual else plan["atribuidas"]
    if not starts:
        return ""
    interval = starts[0] if len(starts) == 1 else starts[0] + "–" + starts[-1]
    if manual:
        return ("YABook Tasks: %d janela(s) anterior(es) desta sessão (%s) pendente(s) para %s. "
                "Mostre a prévia com task retroativo --sessao %s e só aplique após do task retroativo."
                % (len(starts), interval, plan["tarefa"], plan["sessao"]))
    return ("YABook Tasks: %d janela(s) anterior(es) desta sessão (%s) atribuída(s) a %s. "
            "Informe a pessoa. As janelas aparecem como Capturado na Ficha."
            % (len(starts), interval, plan["tarefa"]))


def retroactive(store, cfg, session, *, apply=False, approval_hash=None, when=None):
    """Prévia ou atribuição das janelas guardadas para a primeira escolha."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", session):
        raise ValueError("Identificador de sessão inválido")
    when = when or datetime.datetime.now().astimezone()
    path = _session_file(store, session)
    with store.lock():
        state = _read(path, {})
        target = state.get("retroativo_para")
        enabled = cfg.get("retroativo", True)
        pending, older = _split_pending(state, when) if enabled else ([], [])
        pending = pending if target else []
        plan = dict(sessao=session, tarefa=target, data=window(when)[0], janelas=[start for _, start, _ in pending])
        minutes = {start: amount for _, start, amount in pending}
        expected = hashlib.sha256(json.dumps(dict(plan, minutos=minutes), sort_keys=True).encode()).hexdigest()
        if not apply:
            return dict(plan, approval_hash=expected)
        if cfg.get("policy") == "manual" and not approval_hash:
            raise ValueError("Política manual: apresente a prévia e aplique com --approval-hash após do task retroativo")
        if approval_hash is not None and approval_hash != expected:
            raise ValueError("Prévia desatualizada. Confira novamente as janelas pendentes.")
        attributed = []
        if pending:
            store.get(target)
            attributed = [start for _, start, _ in attribute(store, cfg, target, pending)]
        if target:
            _keep_pending(state, older)
            state.pop("retroativo_para", None)
            _write_session(path, state)
        return dict(plan, atribuidas=attributed)


def _update_turn_focus(store, session, state):
    path = _turn_file(store, session)
    turn = _read(path, {})
    if turn:
        task = None if state.get("sem_tarefa") else state.get("ativa") or state.get("epico")
        turn.update(tarefa=task, epico=state.get("epico") if task else None)
        _write_session(path, turn)


def set_active(store, session, identifier, cfg=None, *, when=None, only_first=False):
    cfg = cfg or {}
    when = when or datetime.datetime.now().astimezone()
    path = _session_file(store, session)
    with store.lock():
        state = _read(path, {})
        first = not (state.get("ativa") or state.get("epico"))
        if only_first and not first:
            return ""
        task = store.get(identifier)["data"]
        closed = {column["id"] for column in store.columns() if column["papel"] in ("concluido", "arquivado")}
        if task["tipo"] == "pergunta" or task["coluna"] in closed:
            return ""
        state.pop("terminou", None)  # já há outro trabalho escolhido
        state["escolha_em"] = when.timestamp()  # um pedido adiado não troca uma escolha mais nova
        if task.get("demanda"):
            state["chamado"] = identifier
        if task.get("nivel") == "epico":
            for key in ("ativa", "retroativo_para", "sem_tarefa", "epico_anterior"):
                state.pop(key, None)
            state.update(epico=identifier, desde=now())
            _write_session(path, state)
            _update_turn_focus(store, session, state)
            return "YABook Tasks: trabalho geral registrado no épico %s." % identifier
        from . import tree
        index = tree.index_of(store.list())
        # A passagem por tarefa de outro épico guarda o da conversa, para a volta na conclusão (#799).
        previous = state.pop("epico_anterior", None)
        previous = state.pop("epico", None) or previous
        if previous:
            inside = previous in {item["id"] for item in tree.chain(task, index)}
            state["epico" if inside else "epico_anterior"] = previous
        state.pop("sem_tarefa", None)
        if first:
            pending, older = _split_pending(state, when) if cfg.get("retroativo", True) else ([], [])
            _keep_pending(state, older + pending)
            if pending:
                state["retroativo_para"] = identifier
        state.update(ativa=identifier, desde=now())
        _write_session(path, state)
        _update_turn_focus(store, session, state)
        if not first or not state.get("retroativo_para"):
            return ""
        manual = cfg.get("policy") == "manual"
        return _retroactive_notice(retroactive(store, cfg, session, apply=not manual, when=when), manual=manual)


def continue_card(cfg, session, earlier, wait=None):
    """O card ativo da conversa em que o chat do aplicativo estava antes (#1304), uma vez, se esta ainda não escolheu o
    seu. `earlier()` devolve a chave dela, ou None sem certeza: aí o próximo pedido tenta de novo."""
    store, tasks_cfg = open_store(cfg)
    path = _session_file(store, session) if store else None
    if not store or _read(path, {}).get("continuou") or not (key := earlier()):
        return ""
    with store.lock(wait):
        state = _read(path, {})
        _write_session(path, dict(state, continuou=True))
        last = _read(_session_file(store, key), {})
        target = None if last.get("sem_tarefa") else last.get("ativa") or last.get("epico")
        if not target or not store.exists(target) or any(map(state.get, ("ativa", "epico", "sem_tarefa"))):
            return ""
        notice = set_active(store, session, target, tasks_cfg)
        if target not in (_read(path, {}).get("ativa"), _read(path, {}).get("epico")):
            return ""  # encerrado
    return "\n".join(filter(None, ("YABook Tasks: %s continua ativa, como na conversa anterior deste chat." % target, notice)))


def pending_return(store, session):
    """(tarefa ativa concluída, épico para onde voltar). Só leitura, sem a trava: quem muda confere de novo com ela."""
    state = _read(_session_file(store, session), {})
    finished = store.get(state["ativa"])["data"]["coluna"] in store.column_ids("concluido")
    return finished, _epic_to_return(store, state) if finished else None


def return_to_epic(cfg, session, wait=None):
    """Retoma o épico em que a conversa estava quando a tarefa ativa dela foi concluída."""
    store, _ = open_store(cfg)
    if store is None:
        return ""
    with store.lock(wait):
        return _return_to_epic(store, session)


def _epic_to_return(store, state):
    """Épico aberto que recebe a conversa, ou None se a tarefa ativa não terminou ou não há épico."""
    from . import tree
    current = state.get("ativa")
    if not current or state.get("sem_tarefa") or not store.exists(current):
        return None
    task = store.get(current)["data"]
    roles = {column["id"]: column["papel"] for column in store.columns()}
    if roles.get(task["coluna"]) != "concluido":
        return None
    index = tree.index_for(store, task["id"], state.get("epico_anterior"))
    previous = index.get(state.get("epico_anterior"))
    epics = [item for item in ([previous] if previous else []) + tree.chain(task, index)[1:]
             if item.get("nivel") == "epico" and roles.get(item.get("coluna")) not in ("concluido", "arquivado")]
    wanted = (state.get("epico_anterior"), state.get("epico"))
    return next((item for item in epics if item["id"] in wanted), epics[0] if epics else None)


def _return_to_epic(store, session):
    path = _session_file(store, session)
    state = _read(path, {})
    epic = _epic_to_return(store, state)
    if not epic:
        return ""
    current = state["ativa"]
    for key in ("ativa", "epico_anterior"):
        state.pop(key, None)
    state.update(epico=epic["id"], desde=now(), terminou=current)
    _write_session(path, state)  # o turno em curso continua no card concluído: o custo da entrega é dele (#978)
    ref = "@%s" % epic["numero"] if epic.get("numero") else epic["id"]
    return "YABook Tasks: sessão de volta ao épico %s." % ref


def suggest(store, session):
    roles = {c["id"]: c["papel"] for c in store.columns()}
    tasks = {t["data"]["id"]: t["data"] for t in store.list() if t["data"].get("tipo") != "pergunta" and t["data"].get("nivel") != "epico"}
    current = active(store, session)
    if current in tasks and roles.get(tasks[current].get("coluna")) in ("ativo", "pronto", "validacao"):
        return tasks[current]
    for papel in ("ativo", "pronto"):
        candidates = sorted((t for t in tasks.values() if roles.get(t.get("coluna")) == papel),
                            key=lambda t: (t.get("ordem", 0), t["id"]))
        if candidates:
            return candidates[0]
    return None


SESSION_LIMIT = 1050  # regras fixas com cerca de 300 caracteres; o aviso de ações saiu e o espaço dele não é reaproveitado (#991)
MORE = " (+%d em task review)"
MORE_RE = re.compile(r" \(\+(\d+) em task review\)$")
CONTEXT_STATES = {"ausente": "ausente", "sem_data": "sem data", "desatualizado": "desatualizado",
                  "fora_do_padrao": "renomeie para contexto-<N>.md"}


def _short(task):
    """Rótulo compacto para listas: número do card e título curto."""
    if not task.get("numero"):
        return _label(task)
    title = _clip(task["titulo"], 60)
    codes = [task[k] for k in ("demanda", "projeto") if task.get(k)]
    return "@%s %s%s" % (task["numero"], title, (" [" + "/".join(codes) + "]") if codes else "")


def _clip(text, size):
    return text if len(text) <= size else text[:size - 1].rstrip() + "…"


def _context_label(epic):
    state = CONTEXT_STATES.get(epic["estado"], epic["estado"])
    if epic.get("dias"):
        state += " %dd" % epic["dias"]
    return "%s (%s)" % (_short(epic), state)


def _listing(prefix, items, label, limit=8):
    extra = MORE % (len(items) - limit) if len(items) > limit else ""
    return prefix + "; ".join(label(item) for item in items[:limit]) + extra


def _fit(lines, rules, limit):
    """Monta o contexto dentro do limite sem cortar item no meio; as regras ficam sempre."""
    budget, kept = limit - len(rules) - 1, []
    for line in lines:
        size = len(line) + 1
        if size <= budget:
            kept.append(line)
            budget -= size
            continue
        head, sep, rest = line.partition(": ")
        more = MORE_RE.search(rest)
        already = int(more[1]) if more else 0
        items, shown = (rest[:more.start()] if more else rest).split("; ") if sep else [], []
        for item in items:
            candidate = head + sep + "; ".join(shown + [item]) + MORE % (len(items) - len(shown) - 1 + already)
            if len(candidate) + 1 > budget:
                break
            shown.append(item)
        if shown:
            hidden = len(items) - len(shown) + already
            line = head + sep + "; ".join(shown) + (MORE % hidden if hidden else "")
            kept.append(line)
            budget -= len(line) + 1
    return "\n".join(kept + [rules])


def _label(task):
    codes = [task[k] for k in ("demanda", "projeto") if task.get(k)]
    return "%s — %s%s" % (task["id"], task["titulo"], (" [" + "/".join(codes) + "]") if codes else "")


def session_start(cfg, session, source="startup", wait=None):
    """`wait`: segundos de espera pela trava dos cards; esgotados, levanta BlockingIOError e o início segue sem o Tasks."""
    store, tasks_cfg = open_store(cfg)
    if store is None:
        return ""
    pulled = _start_sync(store, tasks_cfg, wait)
    from .commands import DEFAULT_RECIPIENT, Tasks
    tasks = Tasks(store, tasks_cfg)
    review = tasks.review(duplicates=False)  # comparar os textos aos pares levava segundos, e o início não mostra o resultado
    lines = ["YABook Tasks:"]
    path = _session_file(store, session)
    with store.lock(wait):
        state = _read(path, {})
        if source == "compact" and state.pop("assuntos_avisados", None):
            _write_session(path, state)  # o aviso saiu do contexto junto com o resto da conversa
        for old in path.parent.glob("*.pedidos"):  # conversa que não voltou
            with contextlib.suppress(OSError):
                if not old.name.startswith(session + ".") and time.time() - old.stat().st_mtime > LATE_DAYS * 86400:
                    old.unlink()
    # A compactação não é um início: o aviso da caixa sai uma vez e não volta no meio da conversa.
    inbox, in_inbox = front_queue.session_notice(store, state) if front_queue and source != "compact" else ([], set())
    lines[1:1] = inbox
    for key in ("perguntas", "aguardando"):  # `aguardando` leva o texto da pergunta, que não entra neste aviso
        review[key] = [item for item in review[key] if item["id"] not in in_inbox]
    machine_reminders = reminders.for_machine(store.root, tasks_cfg.get("machine")) if reminders else []
    if machine_reminders:
        reminders.record_shown(store.root, tasks_cfg.get("machine"), machine_reminders)
        lines.append("Lembretes nesta máquina (%d): %s. %s" % (
            len(machine_reminders), "; ".join(_clip(reminders.line(item, store), 160) for item in machine_reminders[:5]),
            reminders.NOTICE))
    current = suggest(store, session)
    epic = (_read(_session_file(store, session), {}).get("epico")
            or _read(store.root / "local" / "ativa.json", {}).get("epico"))
    if epic and store.exists(epic):
        lines.append("Trabalho geral no épico %s. Para trabalhar numa entrega, rode task start na história ou tarefa." % epic)
    elif current:
        lines.append("Tarefa ativa sugerida: %s. Confirme com a pessoa uma vez nesta sessão; após a resposta, "
                     "rode task start com a escolhida." % _label(current))
    else:
        lines.append("Sem tarefa ativa; pergunte uma vez se a sessão pertence a alguma tarefa (task start ou task add).")
    index = {t["data"]["id"]: t["data"] for t in store.list()}
    focused = tasks.focused_questions(current["id"], review["perguntas"], index) if current and current["id"] in index else []
    if focused:
        questions = sorted(focused, key=lambda q: -q["dias"])[:3]
        lines.append("Perguntas abertas deste trabalho: " + "; ".join(
            f"{_label(q)[:108]} (aguardando {q['destinatario']}, {q['dias']}d)" for q in questions
        ))
    personal = [q for q in review["perguntas"] if q["destinatario"] == DEFAULT_RECIPIENT and q not in focused]
    if personal:
        lines.append("Perguntas abertas para a pessoa: " + "; ".join(_label(q) for q in personal[:5]))
    due = review["atrasadas"] + review["proximas"]
    if due:
        lines.append("Prazos: " + "; ".join("%s (%s)" % (_short(t), t["prazo"]) for t in due[:5]))
    listed = {t["id"] for t in due[:5]}
    # Com trabalho em andamento, nada de prioridade ou fila entra no contexto (#917).
    roles = {column["id"]: column["papel"] for column in store.columns()}
    busy = bool(epic and store.exists(epic)) or bool(current and roles.get(current.get("coluna")) == "ativo")
    if urgent := [] if busy else [t for t in review["urgentes"] if t["id"] not in listed]:
        lines.append(_listing("Urgentes (P1): ", urgent, _short, limit=5))
    if review["aguardando"]:
        lines.append("Aguardando terceiros: " + "; ".join("%s (%s, %dd)" % (_short(t), _clip(t["aguardando"], 50), t["dias"])
                                                         for t in review["aguardando"][:5]))
    if review["sem_size"]:
        lines.append(_listing("Sem size (estime e grave com task edit --size): ", review["sem_size"], _short))
    if review.get("contexto_epicos"):
        lines.append(_listing("Contexto de épico (anexe ou revise conforme task/epicos.md): ",
                              review["contexto_epicos"], _context_label))
    if not pulled:
        lines.append("Pull do repositório de tarefas não concluído; dados podem estar atrasados.")
    return _fit(lines, RULES.replace(QUEUE_RULE, "") if busy else RULES, SESSION_LIMIT)


def _plain(text):
    return unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()


# Somente comandos inequivocamente administrativos são ignorados. Mensagens
# mistas ou desconhecidas continuam elegíveis após a escolha na sessão.
ADMIN_COMMAND = re.compile(r"^\s*(?:\$?yabook(?:[:/]yabook)?\s+)?(?:commit\s+(?:msg|mensagem)|(?:do\s+)?task\s+"
                           r"(?:review|show|search|recent|fila|board|summary|edit|move|analyze|sync|events|sheet|start|ask|answer|"
                           r"capture|retroativo|retomar|log|add|forget|clean|policy|anotacao|anexar|baixar-anexo|documento-geral|documento|assunto))\b", re.I)
ADMIN_NATURAL = re.compile(r"^\s*(?:pode\s+)?(?:consulte|consultar|mostre|mostrar|revise|revisar|atualize|atualizar|registre|registrar|mova|mover)\b.*\b(?:quadro|tarefas?|registros?|qa|ficha)\b", re.I)
WORK_REQUEST = re.compile(r"\b(?:implemente|implementar|desenvolva|desenvolver|corrija|corrigir|altere|alterar|crie|criar|teste|testar|investigue|investigar)\b", re.I)


def administrative(text):
    clean = _plain(text).strip()
    if not clean:
        return False
    if ADMIN_COMMAND.search(clean):
        return not (re.search(r"(?:&|\be depois\b)", clean) and WORK_REQUEST.search(clean))
    return bool(not WORK_REQUEST.search(clean) and ADMIN_NATURAL.search(clean))


# Só um pedido direto de trabalho é seletor. Menções no corpo, citações,
# perguntas de status e comandos de manutenção não escolhem outra tarefa.
FOCUS_REQUEST = re.compile(
    r"^\s*(?:(?:por favor|vamos|agora|pode|quero)\s+)*(?:implemente|implementar|desenvolva|desenvolver|"
    r"corrija|corrigir|teste|testar|investigue|investigar|retome|retomar|trabalhar)\s+"
    r"(?:(?:no|na|o|a|em)\s+)?(?P<target>(?:chamado|demanda|projeto|issue)\s+#?\d+|@\d+|[\w.-]+/[\w.-]+#\d+)"
    r"(?=$|[\s,.:;])", re.I)
FOCUS_REF = re.compile(r"\b(chamado|demanda|projeto|issue)\s+#?(\d+)\b|@(\d+)\b|([\w.-]+/[\w.-]+#\d+)", re.I)


def prompt_focus(store, text):
    """Resolve apenas seletores explícitos; sem inferência por título ou histórico."""
    clean = _plain(text)
    if administrative(text) or not FOCUS_REQUEST.search(clean):
        return None, False
    tasks = [item["data"] for item in store.list() if item["data"].get("tipo") != "pergunta"]
    roles = {c["id"]: c["papel"] for c in store.columns()}
    selected = set()
    # Mais de uma referência precisa ser resolvida pelo agente; não escolha pela ordem.
    refs = list(FOCUS_REF.finditer(clean))
    if len(refs) != 1:
        return None, True
    kind, code, number, issue = refs[0].groups()
    for task in tasks:
        if number:
            matches = str(task.get("numero")) == number
        elif issue:
            matches = identity(issue) in [identity(v) for v in task.get("issue", [])]
        elif kind == "issue":
            matches = any(v.rsplit("#", 1)[-1] == code for v in task.get("issue", []))
        else:
            matches = str(task.get("projeto" if kind == "projeto" else "demanda")) == code
        if matches:
            selected.add(task["id"])
    # Um código herdado em filhos não deve tirar a seleção do proprietário.
    selected -= {t["id"] for t in tasks if t["id"] in selected and t.get("pai") in selected}
    if len(selected) != 1:
        return None, True
    identifier = selected.pop()
    task = next(t for t in tasks if t["id"] == identifier)
    if roles.get(task.get("coluna")) in ("concluido", "arquivado"):
        return None, True
    return identifier, False


def prompt(cfg, session, when=None, text="", agent="", conversation="", transcript="", own=None, wait=None):
    """`wait`: como em `session_start`; nada é gravado quando a espera acaba e o hook guarda o pedido (`postpone`)."""
    store, tasks_cfg = open_store(cfg)
    if store is None:
        return ""
    when = when or datetime.datetime.now().astimezone()
    with store.lock(wait):
        _catch_up(store, tasks_cfg, session)
        return _register(store, tasks_cfg, session, when, text, agent, conversation, transcript, text if own is None else own)


def _register(store, tasks_cfg, session, when, text, agent, conversation, transcript, own, start=None, card=None):
    """`start`: pedido adiado, com a posição da transcrição e o card ativo naquela hora; o aviso dele sai no próximo pedido."""
    path, late = _session_file(store, session), start is not None
    state = _read(path, {})
    last = state.get("pedido") or {}
    if late and last.get("quando", 0) > when.timestamp():
        return ""  # um pedido mais novo já foi registrado: nada volta no tempo
    if late and last.get("quando") == when.timestamp():  # o hook registrou depois do prazo, sem entregar o aviso
        reply = ""
        if last["aviso"]:
            _write_session(path, dict(state, avisos_atrasados=[last["aviso"]], pedido=dict(last, aviso="")))
    else:
        reply = _prompt(store, tasks_cfg, session, when, text, agent, conversation, own, late, card)
        if notice := "" if late else _subject_notice(store, session, own):
            reply = "\n".join(filter(None, (reply, notice)))
    # Marca o início do turno para a extensão mostrar a conversa como "trabalhando".
    # Arquivo próprio e escrita simples (sem fsync): este caminho roda a cada prompt.
    state = _read(path, {})
    selected = None if state.get("sem_tarefa") else state.get("ativa") or state.get("epico")
    _open_turn(store, tasks_cfg, session, state, when, agent, conversation, transcript,
               start if late else tokens.offset(transcript), selected)
    return reply


def _open_turn(store, tasks_cfg, session, state, when, agent, conversation, transcript, start, task, **extra):
    turn = dict(desde=when.isoformat(timespec="seconds"), agente=agent or "desconhecido", conversa=conversation or "",
                tarefa=task, epico=state.get("epico") if task else None, transcricao=transcript,
                maquina=tasks_cfg.get("machine", ""), inicio=start, **extra)
    with contextlib.suppress(OSError):
        marker = _turn_file(store, session)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps(turn, ensure_ascii=False), encoding="utf-8")


LATE_DAYS = 1  # pedido adiado de conversa que não voltou é apagado na abertura de outra


def postpone(cfg, session, when, text="", agent="", conversation="", transcript="", own=""):
    """Guarda, sem a trava, o pedido que não coube no prazo do hook. Do texto ficam só as referências a cards."""
    store, tasks_cfg = open_store(cfg)
    if store is None:
        return ""

    def refs(value):
        return " ".join(match.group(0) for match in FOCUS_REF.finditer(_plain(value)))
    kind = ("task show" if administrative(text) else "corrija " + refs(text) if FOCUS_REQUEST.search(_plain(text))
            else "pedido" if text.strip() else "")
    _defer(store, session, quando=when.isoformat(), text=kind, agent=agent, conversation=conversation,
           transcript=transcript, own=refs(own), start=tokens.offset(transcript),
           card=chosen(store, session, include_epic=True))
    # O turno fica legível sem a trava: o Stop monta a rodada mesmo com o pedido ainda na fila.
    state = _read(_session_file(store, session), {})
    task = None if state.get("sem_tarefa") else prompt_focus(store, text)[0] or chosen(store, session, include_epic=True)
    _open_turn(store, tasks_cfg, session, state, when, agent, conversation, transcript, tokens.offset(transcript), task,
               adiado=True)
    return ""


def _defer(store, session, **item):
    """Acrescenta, sem a trava, um pedido ou uma rodada à fila da conversa."""
    path = _late_file(store, session)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write("\n" + json.dumps(item) + "\n")  # linha cortada por queda não leva a seguinte


def catch_up(cfg, session, wait):
    """`_catch_up` antes de quem lê o card ou o turno sem a trava; esgotada a espera, fica para o próximo hook."""
    store, tasks_cfg = open_store(cfg)
    if store is not None:
        with store.lock(wait):
            _catch_up(store, tasks_cfg, session)
    return ""


def _catch_up(store, tasks_cfg, session):
    """Registra os pedidos e as rodadas adiados da conversa, em ordem e sob a trava de quem chamou."""
    participations.drain(store, tasks_cfg.get("machine"))  # ajudante que terminou com a base ocupada
    path = _late_file(store, session)
    taken = path.with_suffix(".lendo" + path.suffix)  # outro nome: o pedido guardado durante a leitura não se perde
    with contextlib.suppress(OSError):  # arquivo preso: tenta no próximo hook; o que já foi registrado não se repete
        for _ in range(2):  # primeiro a sobra de um hook que morreu no meio
            if not taken.exists():
                if not path.exists():
                    return
                path.replace(taken)
            for line in taken.read_bytes().splitlines():
                with contextlib.suppress(ValueError, KeyError, TypeError, AttributeError):  # linha danificada ou card que sumiu
                    item = json.loads(line)
                    if ready := item.get("rodada"):
                        _write_round(store, tasks_cfg, session, ready)
                        _end_of(store, session, ready["inicio"])
                    else:
                        _register(store, tasks_cfg, session, datetime.datetime.fromisoformat(item.pop("quando")), **item)
            taken.unlink()


def _end_of(store, session, start):
    """O pedido relido reabre o turno que a rodada relida já tinha encerrado: fecha de novo."""
    marker, path = _turn_file(store, session), _session_file(store, session)
    if start and _read(marker, {}).get("desde") == start:
        with contextlib.suppress(OSError):
            marker.unlink()
    state = _read(path, {})
    if start and str(state.get("turno_trabalho", "")).startswith(start[:19]):
        del state["turno_trabalho"]
        _write_session(path, state)


def _subject_notice(store, session, text):
    """Documento do assunto citado na mensagem, uma vez por conversa (#897). Falha aqui não perde o resto do registro."""
    from . import subjects
    path = _session_file(store, session)
    state = _read(path, {})
    shown = state.get("assuntos_avisados") or []
    try:
        line, fresh = subjects.notice(store, text, shown)
    except (OSError, ValueError, KeyError):
        return ""
    if fresh:
        last = state.get("pedido") or {}
        _write_session(path, dict(state, assuntos_avisados=shown + fresh,
                                  pedido=dict(last, aviso="\n".join(filter(None, (last.get("aviso"), line))))))
    return line


def record_round(cfg, session, agent="", conversation="", transcript="", message="", when=None, commands=None, wait=None):
    """Fim de resposta: grava resultado e próxima etapa na tarefa ativa, sem gastar tokens.

    `commands` são hashes curtos dos comandos do turno, nunca o texto. Devolve quantos deles repetem os
    da rodada de outro agente logo depois de uma troca (retrabalho após troca). Com a base ocupada, a linha
    pronta vai para a fila e entra no evento seguinte (#979)."""
    store, tasks_cfg = open_store(cfg)
    if store is None:
        return ""
    marker = _turn_file(store, session)
    message = message or (rounds.last_assistant(transcript) if transcript else "")
    when = when or datetime.datetime.now().astimezone()

    def line():
        return _round_line(store, tasks_cfg, session, _read(marker, {}), agent, conversation, transcript, message,
                           when, commands)

    def close():  # fim do turno, com ou sem tarefa ativa
        with contextlib.suppress(OSError):
            marker.unlink()
    try:
        with store.lock(wait):
            _catch_up(store, tasks_cfg, session)  # antes do fim do turno, para o pedido adiado não o reabrir
            ready = line()
            close()
            return _write_round(store, tasks_cfg, session, ready)
    except BlockingIOError:
        _defer(store, session, rodada=line())
        close()
        raise


def _round_line(store, tasks_cfg, session, turn, agent, conversation, transcript, message, when, commands):
    """Rodada e tokens do turno prontos para gravar, calculados sem a trava: nada é refeito na releitura."""
    state = _read(_session_file(store, session), {})
    focus = turn.get("tarefa")
    finished = focus if focus and focus == state.get("terminou") else None  # concluído neste turno, não no épico
    pending = focus if turn.get("adiado") else None  # o pedido ainda na fila já diz o card
    card = finished or pending or state.get("ativa") or state.get("epico")
    if state.get("sem_tarefa") or not card or not store.exists(card):
        card = None
    elif not finished:  # tarefa já integrada não recebe os turnos seguintes da conversa (#597)
        roles = {column["id"]: column["papel"] for column in store.columns()}
        if roles.get(store.get(card)["data"].get("coluna")) in ("concluido", "arquivado"):
            card = None
    end = tokens.offset(transcript)
    counts, trail = _read_turn(turn)
    number = state.get("agente_id")
    if number is None and conversation:
        with contextlib.suppress(OSError, ValueError):
            chat = agents.find_chat(store, agent, conversation)
            number = chat["numero"] if chat else None
    # Identificador: conversa e início do turno; sem turno aberto, a própria resposta.
    start = "%s|%s" % (turn.get("desde"), turn.get("inicio")) if turn.get("desde") else message
    ident = hashlib.sha256(("%s|%s" % (conversation or session, start)).encode("utf-8")).hexdigest()[:16]
    entry = None
    if card and message:
        entry = rounds.entry(tasks_cfg.get("machine"), agent, conversation, transcript, message, when,
                             epic=state.get("epico"), commands=commands, agent_id=number,
                             model=(counts or {}).get("modelo") or tokens.last_model(transcript),
                             models=(counts or {}).get("modelos"), usage=counts or {})
    if entry:
        entry["id"] = ident
    spent = None
    if counts:
        task = focus or (None if state.get("sem_tarefa") else state.get("ativa") or state.get("epico"))
        spent = dict(turn=dict(turn, tarefa=task), counts=counts, reply=len(message or ""))
    # Onde o turno da pessoa começou e acabou na gravação: o que ficou antes dele, ou sem ele, é gasto automático (#1277).
    reading = dict(gravacao=str(transcript or ""), de=turn["inicio"] if trail else None, ids=trail.get("ids") or [],
                   ate=trail.get("ate", end), card=card)
    return dict(id=ident, inicio=turn.get("desde"), quando=when.isoformat(), tarefa=card, rodada=entry, tokens=spent, leitura=reading,
                resposta=hashlib.sha256((message or "").encode("utf-8")).hexdigest()[:16],
                agente=agent, conversa=conversation, comandos=list(commands or []))


def _write_round(store, tasks_cfg, session, line):
    """Grava a linha pronta; a que já entrou é pulada. Pede a trava de quem chama."""
    path = _session_file(store, session)
    state = _read(path, {})
    machine, card, entry = tasks_cfg.get("machine"), line["tarefa"], line["rodada"]
    number = (entry or {}).get("agente_id") or state.get("agente_id")
    rework = None
    moved = _automatic(store, tasks_cfg, session, state, line)
    repeated = state.get("ultima_rodada") == line["id"] or (
        not line["inicio"] and state.get("ultima_resposta") == line["resposta"])  # o Stop dispara de novo no mesmo turno
    if entry and card and store.exists(card) and not repeated and not rounds.has(store, card, machine, line["id"]):
        rework = _rework(state, card, line["comandos"])
        # A primeira rodada da conversa cria o agente `$n`, com a tarefa como frente (#693).
        with contextlib.suppress(OSError, ValueError):
            number = agents.ensure(store, line["agente"], machine, line["conversa"], card,
                                   datetime.datetime.fromisoformat(line["quando"]))["numero"]
            entry["agente_id"] = state["agente_id"] = number
        rounds.append(store, machine, card, entry)
        state.update(ultima_rodada=line["id"], ultima_resposta=line["resposta"])
        # A própria rodada passa a ser a referência: não gera aviso nesta conversa.
        state.setdefault("rodada_vista", {})[card] = _round_key(rounds.latest(store, card))
        moved = True
    if moved:
        _write_session(path, state)
    if spent := line["tokens"]:  # os tokens do turno são gravados mesmo sem rodada, com o `$n` da conversa (#949)
        _record_tokens(store, tasks_cfg, session, spent["turn"], datetime.datetime.fromisoformat(line["quando"]),
                       reply=spent["reply"], agent_id=number, counts=spent["counts"], ident=line["id"])
    return rework or ""


def _automatic(store, tasks_cfg, session, state, line):
    """Grava o gasto da conversa que ficou fora dos turnos da pessoa: resposta a aviso e pedido interrompido (#1277).

    `gasto_lido` guarda, na sessão, até onde a gravação já foi contada. Vai para `tokens/AAAA-MM-<maquina>-automatico.jsonl`:
    as métricas do dia e as versões antigas abrem só o arquivo sem o sufixo, e as fichas procuram card e `$n`, que aqui não há.
    A primeira leitura só marca o ponto: o passado da conversa não entra. Devolve se `state` mudou. Pede a trava de quem chama.

    Se a linha de um trecho não foi gravada, o ponto fica antes dele, e `gasto_pulado` guarda os turnos da pessoa que vieram
    depois, já contados no arquivo dela: [começo, fim, primeira e última resposta] de cada um."""
    reading = line.get("leitura") or {}
    path, end, size = reading.get("gravacao"), reading.get("ate"), tokens.offset(reading.get("gravacao"))
    if not end or not size:
        return False  # gravação ausente: o ponto guardado continua valendo
    ids, last = reading["ids"], None
    known = state.get("gasto_lido")
    if known:
        start, last = known
        if start <= size and end <= start:
            return False  # outro fim de resposta já contou este trecho
        if start <= size:  # a gravação trocada por uma menor só marca o ponto
            turns = list(state.get("gasto_pulado") or [])
            if reading["de"] is not None and [reading["de"], end, ids] not in turns:
                turns.append([reading["de"], end, ids])
            stretches = turns + ([[end, 0, []]] if reading["de"] is None else [])
            for index, (stop, after, inside) in enumerate(stretches):
                reached = _stretch(store, tasks_cfg, session, line, start, min(stop, size), last, inside[:1])
                if not reached:
                    state.update(gasto_lido=[start, last], gasto_pulado=turns[index:])
                    return True
                start, last = max(after, reached[0]), inside[-1] if inside else reached[1]
            end, ids = start, []
    state["gasto_lido"] = [end, ids[-1] if ids else last]
    state.pop("gasto_pulado", None)
    return True


def _stretch(store, tasks_cfg, session, line, start, stop, last, first):
    """Grava o gasto automático de `start` a `stop` e devolve [até onde leu, última resposta]; None se a linha não foi gravada.

    `last` e `first`: as respostas vizinhas, já contadas. A linha guarda o próprio `trecho`. A que entrou antes de uma queda, com
    o ponto ainda atrás dela, é achada por ele, e só o que veio depois é contado."""
    reading = line["leitura"]

    def read(end):
        counts, trail = tokens.read(reading["gravacao"], start, end, [key for key in (last, *first) if key], own=True)
        ident = "%s|%s|%s|%s" % (session, start, trail["ate"], (trail["ids"] or [None])[0])
        return counts, trail, hashlib.sha256(ident.encode("utf-8")).hexdigest()[:16]
    while start < stop:
        counts, trail, ident = read(stop)
        if not counts["requisicoes"] or str(trail["entrada"] or "").startswith("sdk"):
            return [trail["ate"], trail["ids"][-1] if trail["ids"] else last]
        try:
            for row in _stretches_from(store, tasks_cfg, start):
                again, old, same = read(row["trecho"][1])
                if row["rodada"] == same:
                    break
            else:
                row = None
        except OSError:
            return None  # sem saber o que já entrou, espera o próximo fim de resposta
        if row:  # com contagem diferente, a última resposta ficou fora da linha: era de um turno da pessoa
            start, last = old["ate"], old["ids"][-1] if again["requisicoes"] == row["requisicoes"] else None
            continue
        begun, final = (rounds._moment(trail[key]) or datetime.datetime.fromisoformat(line["quando"]) for key in ("comeco", "fim"))
        turn = dict(desde=begun.astimezone().isoformat(timespec="seconds"), agente=line["agente"], tarefa=None)
        extra = dict(automatico=True, card_do_chat=reading["card"], trecho=[start, trail["ate"]])
        if not _record_tokens(store, tasks_cfg, session, turn, final.astimezone(), counts=counts, automatic=extra, ident=ident):
            return None
        return [trail["ate"], trail["ids"][-1]]
    return [start, last]


def _stretches_from(store, tasks_cfg, start):
    """Linhas do gasto automático desta máquina cujo trecho começa no byte `start`."""
    mark = b'"trecho":[%d,' % start
    for path in (store.root / "tokens").glob("????-??-%s-automatico.jsonl" % events._machine(tasks_cfg.get("machine"))):
        for raw in path.read_bytes().split(b"\n"):
            if mark in raw:
                with contextlib.suppress(ValueError):
                    yield json.loads(raw)


def front_checkpoint(cfg, session, cwd, wait=None):
    """Fim de resposta: código do card do plano que ainda não saiu deste computador (#964)."""
    from . import fronts
    store, tasks_cfg = open_store(cfg)
    state = _read(_session_file(store, session), {}) if store else {}
    task = None if state.get("sem_tarefa") else state.get("ativa")
    if not task or not store.exists(task):
        return ""
    fronts.checkpoint(store, tasks_cfg.get("machine"), task, cwd, wait=wait)
    return ""


def _app_agent(store, tasks_cfg, state, agent, conversation, text=""):
    """Agente criado já na mensagem, só no aplicativo do Claude (#919). Sem relação com o Tasks, nada é criado."""
    if known := agents.continued(store, agent, tasks_cfg.get("machine"), conversation):
        return known  # o chat que já tinha número continua com ele, mesmo sem tarefa
    if state.get("sem_tarefa"):
        return None
    roles = {column["id"]: column["papel"] for column in store.columns()}
    task = state.get("ativa") or state.get("epico")
    if task and (not store.exists(task) or roles.get(store.get(task)["data"].get("coluna")) in ("concluido", "arquivado")):
        task = None
    cited = set() if task else _cited_tasks(store, text)
    if not task and not cited:
        return None
    # Com várias tarefas citadas, a frente fica para a primeira que a conversa assumir.
    return agents.ensure(store, agent, tasks_cfg.get("machine"), conversation, task or (cited.pop() if len(cited) == 1 else None))


def _app_title(store, path, state, data, automatic, current):
    """`$n` na frente do nome do chat. Só o nome automático do YABook acompanha a tarefa; qualquer outro é mantido.

    Chat aberto para um chamado fica só com o código dele; o nome que a pessoa deu não muda (#1219)."""
    applied = [title for title in (state.get("titulo_aplicado"), *state.get("titulos_anteriores", [])) if title]
    own = not current or current in applied or bool(agents.OLD_TITLE.match(current))
    name = automatic if own else current
    ticket = agents.tickets(store, [data])
    desired = agents.numbered(store, data, name) if name and not ticket else name
    # Uma vez por nome: se o aplicativo recusar ou a pessoa tirar o `$n`, o YABook não insiste.
    if not desired or desired == current or state.get("titulo_pedido") == desired:
        return ""
    state.update(titulo_pedido=desired, agente_id=data["numero"])
    if own:
        state.update(titulo_aplicado=desired, titulos_anteriores=applied[:5])
    _write_session(path, state)
    return desired


ROLE_UNNAMED = "cargo_sem_nome"  # a pessoa pediu o cargo e o nome dele ainda não saiu
ROLE_SENT = "cargo_enviado"  # [nome enviado, nome que ele substitui, vezes]
ROLE_NAMED = "teve_nome_de_cargo"


def role_assumed(store, session):
    """O chat acabou de assumir um cargo: o nome do cargo vale até sobre o que a pessoa digitou. Com a trava já tomada."""
    path = _session_file(store, session)
    _write_session(path, dict(_read(path, {}), **{ROLE_UNNAMED: True}))


def _role_title(store, path, state, data, sign, name, current):
    """Nome do cargo no VS Code e no terminal (#1294). Troca só o que o YABook pôs; o que a pessoa digitou, só quando ela assume.

    `sign`: o do cargo; vazio em quem já não tem cargo. Sem `current`, o nome de agora é desconhecido e cada nome sai uma vez;
    com ele igual ao que devia ter saído, o envio se perdeu e é repetido uma vez."""
    applied = [title for title in (state.get("titulo_aplicado"), *state.get("titulos_anteriores", [])) if title]
    waiting, own, wanted = state.get(ROLE_UNNAMED), current in applied, name
    if sign == "%" and not own:  # o dono de frente nunca fica com o `$` que o YABook pôs
        rest, dollar = name.split("%", 1)[1], "$%d " % data["numero"]
        own = current in ("$" + rest, dollar + "%" + rest)
        if not own and not waiting and current.startswith(dollar) and current == state.get("titulo_pedido"):
            own, wanted = True, "%" + current[1:]  # o texto é da pessoa: só o sinal muda
    sent = state.get(ROLE_SENT) or []
    times = sent[2] if sent[:2] == [wanted, current] and not waiting else 0
    if current == name:
        send = False
    elif waiting:
        send = True
    elif not current:
        send = state.get("titulo_aplicado") != name
    else:
        send = times < 2 if own else times == 1
    changed = dict(state, agente_id=data["numero"])
    changed.pop(ROLE_UNNAMED, None)
    if send:
        changed[ROLE_SENT] = [wanted, current, times + 1]
    elif not own or current == name:
        changed.pop(ROLE_SENT, None)
    if (send or current == name) and wanted == name:
        changed[ROLE_NAMED] = True
        if state.get("titulo_aplicado") != name:
            changed.update(titulo_aplicado=name, titulos_anteriores=applied[:5])
    if changed != state:
        _write_session(path, changed)
    return wanted if send else ""


def _role_or_ticket(store, data, task, ticket):
    """(sinal, nome) do cargo ou, enquanto o chat está num chamado, o do chamado com o número e o sinal do cargo."""
    from . import role_sheet, tree
    sign, name = role_sheet.role_name(store, data)
    if not sign or not task:
        return sign, name
    index = tree.index_for(store, task)
    card = index.get(task) or {}
    closed = {column["id"] for column in store.columns() if column["papel"] in ("concluido", "arquivado")}
    if card.get("coluna") in closed or not tree.ticket(card, index):
        return sign, name
    return sign, "%s%d %s" % (sign, data["numero"], agents.title(store, data, ticket if ticket in index else task))


def _after_role(store, data, task):
    """Nome de quem perdeu o cargo: o do card, como nos demais chats, ou `$n Agente`."""
    from . import role_sheet
    title = agents.title(store, data, task)
    if not title:
        return role_sheet.chat_name(store, data)
    return title if agents.tickets(store, [data]) else agents.numbered(store, data, title)


def _shown_name(store, session, current):
    """O nome dado ao chat: o do evento ou, sem ele, o último gravado na conversa; vazio quando não dá para saber."""
    from chat_title import chat_titles
    return current or chat_titles(_read(_turn_file(store, session), {}).get("transcricao")).get("custom", "")


def app_number(cfg, session, agent="", conversation="", wait=None):
    """Número da conversa que assumiu uma tarefa no meio da resposta; vazio se o `$n` já foi pedido."""
    store, tasks_cfg = open_store(cfg)
    if store is None or not conversation:
        return ""
    with store.lock(wait):
        path = _session_file(store, session)
        state = _read(path, {})
        if state.get("titulo_pedido") or state.get("numero_pedido"):
            return ""
        data = agents.find_chat(store, agent, conversation) or _app_agent(store, tasks_cfg, state, agent, conversation)
        if not data or agents.tickets(store, [data]):
            return ""
        state.update(numero_pedido=data["numero"], agente_id=data["numero"])
        _write_session(path, state)
        return "$%d" % data["numero"]


def chat_title(cfg, session, agent="", conversation="", current="", app=False, text="", number=False):
    """Título automático a aplicar nesta conversa.

    Conversa que assumiu um chamado mantém o título dele, mesmo com outra tarefa ativa ou renomeada (#804).
    Nas demais, vazio quando já foi aplicado ou quando `current` é um nome dado pela pessoa: fora dos últimos títulos
    aplicados aqui (a renomeação do Codex pode falhar) e do formato antigo, com `$n`.

    `app`: no aplicativo do Claude o agente nasce já na mensagem e o nome, de quem for, recebe o `$n` (#919).
    `number`: no VS Code e no terminal o nome também recebe o `$n`, só de quem já tem agente; com cargo, é o do cargo."""
    store, tasks_cfg = open_store(cfg)
    if store is None or not conversation:
        return ""
    with store.lock():
        path = _session_file(store, session)
        state = _read(path, {})
        data = agents.find_chat(store, agent, conversation)
        if not data and state.get("agente_id"):
            try:
                data = agents.get(store, state["agente_id"])
            except (KeyError, ValueError):
                data = None
        if not data and app:
            data = _app_agent(store, tasks_cfg, state, agent, conversation, text)
        if not data or data.get("estado") == "mesclado":
            return ""
        task = state.get("ativa") or state.get("epico")
        ticket = next((item for item in (state.get("chamado"), task)
                       if item and store.exists(item) and store.get(item)["data"].get("demanda")), None)
        if ticket and state.get("chamado") != ticket:
            state["chamado"] = ticket
            _write_session(path, state)
        sign, name = _role_or_ticket(store, data, task, ticket) if number else ("", "")
        if sign or number and state.get(ROLE_NAMED):
            shown = _shown_name(store, session, current)
            if not agents.orchestrates(shown):
                return _role_title(store, path, state, data, sign, name or _after_role(store, data, ticket or task), shown)
        desired = agents.title(store, data, ticket or task)
        if app or number:
            return _app_title(store, path, state, data, desired, current)
        applied = [title for title in (state.get("titulo_aplicado"), *state.get("titulos_anteriores", [])) if title]
        named = not ticket and current and current not in applied and not agents.OLD_TITLE.match(current)
        renamed = ticket and current and current != desired
        if not desired or named or (state.get("titulo_aplicado") == desired and not renamed):
            return ""
        state.update(titulo_aplicado=desired, titulos_anteriores=applied[:5], agente_id=data["numero"])
        _write_session(path, state)
        return desired


def mark_call(cfg, session, agent="", conversation="", subagent=False, wait=None):
    """Antes de um comando do Tasks: registra a conversa que chamou, para a autoria dos eventos (#693)."""
    store, _ = open_store(cfg)
    if store is None or not conversation:
        return ""
    with store.lock(wait):
        number = _read(_session_file(store, session), {}).get("agente_id")
        if number is None:
            found = agents.find_chat(store, agent, conversation)
            number = found["numero"] if found else None
        agents.mark_call(store, session, agent, conversation, number, subagent=subagent)
    return ""


SWITCH_TURNS = 3  # turnos depois da troca de agente em que a repetição conta como retrabalho


def _rework(state, current, commands):
    """Comandos da rodada do outro agente repetidos nos primeiros turnos depois do aviso de troca."""
    switch = state.get("troca")
    if not switch or switch.get("tarefa") != current:
        return None
    repeated = len(set(commands) & set(switch.get("comandos") or []))
    switch["turnos"] = switch.get("turnos", SWITCH_TURNS) - 1
    if switch["turnos"] <= 0:
        state.pop("troca", None)
    return repeated


def _read_turn(turn):
    """(contagens e modelo, leitura) do turno; sem contagens quando não houve uso ou o turno é de versão anterior."""
    if not turn.get("transcricao") or turn.get("inicio") is None:
        return None, {}  # sem o início, o transcript inteiro seria contado
    counts, trail = tokens.read(turn["transcricao"], turn["inicio"])
    return counts if counts["requisicoes"] else None, trail


def _record_tokens(store, tasks_cfg, session, turn, when=None, reply="", agent_id=None, counts=None, ident=None, automatic=None):
    """Tokens reais e modelo do turno em `tokens/AAAA-MM-<maquina>.jsonl`, atribuídos à tarefa e ao agente `$n`.

    Da resposta final grava só o número de caracteres, nunca o texto. Devolve as contagens gravadas.
    `automatic`: campos do gasto automático, que vai para o arquivo próprio dele."""
    try:
        counts = counts or _read_turn(turn)[0]
        if not counts:
            return
        when = when or datetime.datetime.now().astimezone()
        entry = dict(ts=when.isoformat(timespec="seconds"), desde=turn.get("desde"), sessao=session,
                     agente=turn.get("agente"), tarefa=turn.get("tarefa"),
                     resposta_chars=reply if isinstance(reply, int) else len(reply or ""), **counts)
        if agent_id is not None:
            entry["agente_id"] = agent_id
        entry.update(automatic or {})
        path = store.root / "tokens" / ("%s-%s%s.jsonl" % (when.strftime("%Y-%m"), events._machine(tasks_cfg.get("machine")),
                                                           "-automatico" if automatic else ""))
        path.parent.mkdir(parents=True, exist_ok=True)
        if ident:
            entry["rodada"] = ident
            if path.exists() and ('"rodada":"%s"}' % ident).encode() in path.read_bytes():  # com o fecho: a cortada não conta
                return counts
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(_unfinished(path) + json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n")
        return counts
    except (OSError, ValueError):
        pass  # medição nunca atrapalha o fim do turno


def _unfinished(path):
    """A quebra que falta quando a última linha do arquivo foi cortada, para ela não levar a seguinte."""
    with path.open("rb") as stream:
        if not stream.seek(0, os.SEEK_END):
            return ""
        stream.seek(-1, os.SEEK_END)
        return "" if stream.read(1) == b"\n" else "\n"


def _round_key(item):
    item = item or {}
    raw = "|".join(str(item.get(k) or "") for k in ("ts", "agente", "conversa", "resultado", "proxima_etapa"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _round_notice(store, state, task, agent, conversation):
    """Aviso único quando a última rodada da tarefa veio de outra conversa ou agente."""
    last = rounds.latest(store, task["id"])
    if not last or (last.get("agente") == agent and (last.get("conversa") or "") == (conversation or "")):
        return ""
    if not agent and not conversation:
        return ""
    key = _round_key(last)
    seen = state.setdefault("rodada_vista", {})
    if seen.get(task["id"]) == key:
        return ""
    seen[task["id"]] = key
    state["troca"] = dict(tarefa=task["id"], comandos=last.get("comandos") or [], turnos=SWITCH_TURNS)
    ref = "@%s" % task["numero"] if task.get("numero") else task["id"]
    when = last["ts"][8:10] + "/" + last["ts"][5:7] + " " + last["ts"][11:16]
    details = "; ".join(part for part in (last.get("resultado") and "resultado: " + last["resultado"],
                                          last.get("proxima_etapa") and "próxima etapa: " + last["proxima_etapa"]) if part)
    return ("YABook Tasks: %s teve rodada em outra conversa (%s, %s, %s)%s. Se precisar do contexto dessa conversa, "
            "rode task retomar %s." % (ref, last.get("agente"), last.get("maquina") or "?", when,
                                       (": " + details) if details else "", ref))


CHAT_REQUEST = re.compile(WORK_REQUEST.pattern + r"|\b(?:retom|continu|trabalh|planej|revis|analis|ajust|finaliz)\w*", re.I)


def cited_refs(text):
    """Referências a cards no texto, sem ler os cards: roda a cada mensagem."""
    return [match.groups() for match in FOCUS_REF.finditer(_plain(text))]


def cites(refs, task):
    """Se alguma referência de `cited_refs` aponta para o card."""
    issues = [identity(value) for value in task.get("issue", [])]
    for kind, code, number, issue in refs:
        if number:
            cited = str(task.get("numero")) == number
        elif issue:
            cited = identity(issue) in issues
        elif kind.lower() == "issue":
            cited = any(value.rsplit("#", 1)[-1] == code for value in issues)
        else:
            cited = str(task.get("projeto" if kind.lower() == "projeto" else "demanda")) == code
        if cited:
            return True
    return False


def _cited_tasks(store, text, request=True):
    """Tarefas abertas citadas num pedido de trabalho: a conversa é do Tasks antes mesmo do `task start` (#919).

    `request=False` aceita qualquer mensagem que cite o card, para a origem da escolha (#917)."""
    refs = cited_refs(text)
    if not refs or request and (administrative(text) or not CHAT_REQUEST.search(_plain(text))):
        return set()
    roles = {column["id"]: column["papel"] for column in store.columns()}
    found = set()
    for item in store.list():
        task = item["data"]
        if task.get("tipo") == "pergunta" or roles.get(task.get("coluna")) in ("concluido", "arquivado"):
            continue
        if cites(refs, task):
            found.add(task["id"])
    return found


def _front_notice(store, current, agent, conversation):
    """Sugestão única de nova frente quando a do agente desta conversa já foi concluída (#799)."""
    data = agents.find_chat(store, agent, conversation)
    front = data.get("frente") if data and data.get("estado") == "ativo" else None
    if not front or front == current or data.get("frente_avisada") == front or not store.exists(front):
        return ""
    roles = {column["id"]: column["papel"] for column in store.columns()}
    done, task = store.get(front)["data"], store.get(current)["data"]
    if roles.get(done.get("coluna")) not in ("concluido", "arquivado"):
        return ""
    if fronts and (own := fronts.of_agent(store, data)) and own["desenvolvedor"]:
        return ""  # com dois papéis, quem indica o próximo card é a fila
    data["frente_avisada"] = front
    try:
        agents.save(store, data)
    except OSError:
        return ""  # sem gravar o aviso, ele se repetiria a cada mensagem
    number = agents.reference(data).lstrip("$")
    target = "@%s" % task["numero"] if task.get("numero") else task["id"]
    return ("YABook Tasks: a frente do agente $%d (%s) já foi concluída. Sugira à pessoa trocar para %s e, se ela "
            "concordar, rode task agente frente %s --tarefa %s."
            % (data["numero"], _short(done), _short(task), number, target))


def _next_notice(store, tasks_cfg, session, state, agent, conversation):
    """As três primeiras da fila, uma vez, depois que a tarefa da conversa terminou (#917)."""
    from . import choice
    from .commands import Tasks
    chat = agents.find_chat(store, agent, conversation) if conversation else None
    if chat and fronts.of_agent(store, chat):
        return ""  # na frente, quem indica o próximo card é o plano dela
    found = Tasks(store, tasks_cfg).queue()["tarefas"]
    if not found:
        return ""
    state["fila_entregue"] = [item["id"] for item in found]
    return "YABook Tasks: a tarefa anterior terminou. Próximas da fila: %s. É sugestão: o pedido da pessoa vem antes." % "; ".join(
        _short(item) + (" (P%d, %s)" % (item["prioridade"], item["prioridade_motivo"]) if item.get("prioridade") else " (sem prioridade)")
        for item in found)


def _prompt(store, tasks_cfg, session, when, text, agent="", conversation="", own="", late=False, card=None):
    path = _session_file(store, session)
    state = _read(path, {})
    returned = _return_to_epic(store, session)
    if returned:
        state = _read(path, {})
    chosen = current = worked = state.get("ativa") or state.get("epico")
    lines = (state.get("avisos_atrasados") or []) + ([returned] if returned else [])
    if state.get("retroativo_para") and tasks_cfg.get("policy") != "manual":
        result = retroactive(store, tasks_cfg, session, apply=True, when=when)
        notice = _retroactive_notice(result)
        if notice:
            lines.append(notice)
        state = _read(path, {})
    admin = administrative(text)
    blocked = False
    if chosen:
        target, blocked = prompt_focus(store, text)
        chosen_at = state.get("escolha_em", 0)
        if late and chosen_at > when.timestamp():
            # A conversa já escolheu outro trabalho depois deste pedido: só a janela dele fica no card daquela hora.
            worked = target or (card if card and store.exists(card) else current)
        # Mesmo horário: o hook saiu entre a troca e o aviso dela.
        elif target and (target != current or late and chosen_at == when.timestamp()):
            set_active(store, session, target, tasks_cfg, when=when)
            current = chosen = worked = target
            state = _read(path, {})
            if state.get("epico") == target:
                lines.append("YABook Tasks: trabalho geral direcionado ao épico %s antes da captura." % target)
            else:
                lines.append("YABook Tasks: tarefa ativa da sessão alterada para %s antes da captura." % target)
        elif blocked:
            lines.append("YABook Tasks: pedido com referência ambígua, ausente ou encerrada; "
                         "não foi capturada janela. Resolva a tarefa e rode task start antes de trabalhar.")
    if refs := cited_refs(own):
        state["citadas"] = refs  # resolvidas só quando um card começa (`choice.source`)
    if (text or "").strip() and not admin:
        ended = state.pop("terminou", None)
        last = state.get("ativa")
        if last and store.exists(last) and state.get("fila_avisada") != last:
            columns = {c["id"]: c["papel"] for c in store.columns()}
            if columns.get(store.get(last)["data"].get("coluna")) == "concluido":
                ended = state["fila_avisada"] = last
        if ended and not blocked and not state.get("sem_tarefa") and not _cited_tasks(store, own, request=False):
            if notice := _next_notice(store, tasks_cfg, session, state, agent, conversation):
                lines.append(notice)
    eligible = bool((text or "").strip() and not admin and not blocked and not state.get("sem_tarefa"))
    state["turno_trabalho"] = when.isoformat() if eligible else ""
    if current and store.exists(current):
        task = store.get(current)["data"]
        roles = {c["id"]: c["papel"] for c in store.columns()}
        if roles.get(task.get("coluna")) in ("concluido", "arquivado"):
            current = None
        elif not blocked and not admin and tasks_cfg.get("capturar_horas") is not False:
            mark(store, tasks_cfg.get("machine"), worked, when)
    else:
        current = None
    # Sem escolha na sessão, a tarefa sugerida da máquina também avisa: é a candidata a retomar.
    target = current or (None if blocked or state.get("sem_tarefa") else active(store, session))
    if target and store.exists(target):
        notice = _round_notice(store, state, store.get(target)["data"], agent, conversation)
        if notice:
            lines.append(notice)
    if current and conversation and not state.get("sem_tarefa"):
        if notice := _front_notice(store, current, agent, conversation):
            lines.append(notice)
    # Lembretes de tarefa/épico, agente e conversa: uma vez por sessão, até a conclusão (#609).
    shown = state.get("lembretes_avisados") or []
    agent_id = state.get("agente_id")
    if not agent_id and conversation:
        found = agents.find_chat(store, agent, conversation)
        agent_id = found["numero"] if found else None
    fresh = reminders.deliver(store, tasks_cfg.get("machine"), task=target if target and store.exists(target) else None,
                              agent=agent, conversation=conversation, already=shown, agent_id=agent_id, now=when) if reminders else []
    if fresh:
        state["lembretes_avisados"] = shown + [item["id"] for item in fresh]
        lines.append("YABook Tasks: lembretes para este contexto: %s. %s" % (
            "; ".join(_clip(reminders.line(item, store), 200) for item in fresh[:5]), reminders.NOTICE))
    if not chosen and not state.get("sem_tarefa") and (text or "").strip() and not admin and tasks_cfg.get("retroativo", True) and tasks_cfg.get("capturar_horas") is not False:
        day, start = window(when)
        today, older = _split_pending(state, when)
        pending = older + sorted([item for item in today if item[1] != start] + [[day, start, WINDOW_MINUTES]])
        if pending != state.get("pendentes"):
            state["pendentes"] = pending
    # O aviso fica gravado com o registro: se o hook sair antes de entregá-lo, o próximo pedido o encontra.
    reply = "\n".join(lines)
    state.pop("avisos_atrasados", None)
    if late and reply:
        state["avisos_atrasados"] = [reply]
    state["pedido"] = dict(quando=when.timestamp(), aviso="" if late else reply)
    _write_session(path, state)
    return reply


def work(cfg, session, when=None, card=None, wait=None):
    """Registra edição ou teste do turno na tarefa que estava ativa durante a ação."""
    store, tasks_cfg = open_store(cfg)
    if not store or tasks_cfg.get("capturar_horas") is False:
        return False
    when = when or datetime.datetime.now().astimezone()
    with store.lock(wait):
        _catch_up(store, tasks_cfg, session)  # é o pedido adiado que abre o turno e escolhe o card
        state = _read(_session_file(store, session), {})
        target = card or state.get("ativa") or state.get("epico")
        started = state.get("turno_trabalho")
        if not target or state.get("sem_tarefa") and not card or not store.exists(target):
            return False
        if not card:  # o subagente em segundo plano trabalha depois do Stop, sem turno aberto
            if not started or not 0 <= (when - datetime.datetime.fromisoformat(started)).total_seconds() < 4 * 3600:
                return False
        data = store.get(target)["data"]
        closed = {c["id"] for c in store.columns() if c["papel"] in ("arquivado", "concluido")}
        if data["coluna"] in closed or data["tipo"] == "pergunta":
            return False
        return mark(store, tasks_cfg.get("machine"), target, when)


def waiting(cfg, provider, conversation, tool):
    """Pedido de permissão aberto (#995), em `tasks_runtime/waiting.py`."""
    from . import waiting as records
    store, _ = open_store(cfg)
    if store:
        records.halted(store, provider, conversation, tool)


def shown(cfg, session, agent, conversation, transcript, message, cwd, title="", wait=None):
    """O que a resposta mostrou à pessoa, para o painel Mapa (#1157), em `tasks_runtime/shown.py`."""
    from . import shown as records
    store, tasks_cfg = open_store(cfg)
    if store:
        records.record(store, dict(tasks_cfg, plano=cfg.get("plano") or {}), session, agent, conversation, transcript, message, cwd, title,
                       1 if wait is None else min(wait, 1))
    return ""


def unrecorded(cfg, conversation, message, since, wait=None):
    """A resposta preencheu "Você decide" sem gravar a decisão nesta rodada (#1079)."""
    from . import decisions, recorded
    store, tasks_cfg = open_store(cfg)
    text = decisions.filled(message, decisions.DECIDES)
    return bool(store and text and recorded.missing(store, tasks_cfg, conversation, text, since, wait))


def end_turn(cfg, session, wait=None):
    store, _ = open_store(cfg)
    if store:
        with store.lock(wait):
            path = _session_file(store, session)
            state = _read(path, {})
            if "turno_trabalho" in state:
                del state["turno_trabalho"]
                _write_session(path, state)


def window(when, minutes=WINDOW_MINUTES):
    minute = when.minute - when.minute % minutes
    return when.strftime("%Y-%m-%d"), "%02d:%02d" % (when.hour, minute)


def mark(store, machine, identifier, when, *, minutes=WINDOW_MINUTES):
    """Marca a janela uma vez por tarefa e duração."""
    day, start = window(when, minutes)
    cache = store.root / "local" / "janelas.json"
    with store.lock():
        seen = _read(cache, {})
        past = day < (seen.get("data") or "")  # dia anterior não descarta as marcas do dia corrente
        if past or seen.get("data") != day:
            seen = dict(data=day, marcas=[])
        legacy_key = start + " " + identifier
        key = f"{legacy_key} {minutes}"
        if key in seen["marcas"] or (minutes == LEGACY_WINDOW_MINUTES and legacy_key in seen["marcas"]):
            return False
        machine = events._machine(machine)
        path = store.root / "horas" / ("%s-%s.jsonl" % (day[:7], machine))
        path.parent.mkdir(exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(dict(tipo="janela", data=day, janela=start, minutos=minutes, tarefa=identifier),
                                    ensure_ascii=False, separators=(",", ":")) + "\n")
        if past:
            return True
        seen["marcas"].append(key)
        atomic_write(cache, json.dumps(seen, ensure_ascii=False) + "\n")
        return True


def stop(cfg, config_path=None, spawn=True, wait=None):
    store, tasks_cfg = open_store(cfg)
    if store is None:
        return dict(commit=None, push=False)
    commit = None
    # Com fila, só o processo separado grava no Git: o host pode encerrar o hook no meio do
    # commit e deixar um `index.lock` órfão.
    queued = bool(spawn and tasks_cfg.get("repository") and tasks_cfg.get("sync_automatico") is not False)
    if queued:
        return _queue_sync(store, cfg, config_path)
    with store.lock(wait):
        if _git(store.root, "rev-parse", "--is-inside-work-tree").returncode:
            return dict(commit=None, push=False)
        if config_path:  # resumo diário de métricas no mesmo commit; falha nunca atrasa o turno
            try:
                from . import metrics
                metrics.refresh(store.root, (cfg.get("tasks") or {}).get("machine"), metrics.stats_path(config_path),
                                memory_root=cfg.get("memory_root"))
            except Exception:
                pass
        if _git(store.root, "status", "--porcelain").stdout.strip():
            _git(store.root, "add", "-A")
            if _git(store.root, "diff", "--cached", "--quiet").returncode:
                result = _git(store.root, "commit", "-q", "-m", COMMIT_MESSAGE)
                if not result.returncode:
                    commit = _git(store.root, "rev-parse", "--short", "HEAD").stdout.strip()
    ahead = _git(store.root, "rev-list", "--count", "@{upstream}..HEAD").stdout.strip()
    due = bool(commit or ahead not in ("", "0"))
    if due and spawn:
        from .sync_worker import schedule
        due = schedule(cfg["tasks"], config_path)
    return dict(commit=commit, push=bool(due and spawn), espelho=_mirror(cfg, config_path, commit and spawn))


def _mirror(cfg, config_path, changed):
    """Status e Size no GitHub Project, sem o turno esperar a rede."""
    tasks = cfg.get("tasks") or {}
    if not changed or local_only(tasks) or tasks.get("espelho", {}) is False:
        return False
    script = Path(__file__).resolve().parents[1] / "yabook_tasks.py"
    command = [sys.executable, str(script)] + (["--config", str(config_path)] if config_path else []) + ["espelhar"]
    launch(command, env=_GIT_ENV)
    return True


def _queue_sync(store, cfg, config_path):
    """Fim de resposta com fila: uma consulta ao Git, sem a trava dos cards. O resumo de métricas relê dias de
    registro e fica com o processo da fila, que o envia no mesmo commit; no turno, ele parava todas as conversas."""
    status = _git(store.root, "status", "--porcelain=v2", "--branch")
    if status.returncode:
        return dict(commit=None, push=False)
    lines = status.stdout.splitlines()
    changed = any(not line.startswith("# ") for line in lines)
    ahead = any(line.startswith("# branch.ab +") and not line.startswith("# branch.ab +0 ") for line in lines)
    from . import metrics
    due = changed or ahead or bool(config_path and metrics.due(store.root))
    if due:
        from .sync_worker import schedule
        due = schedule(cfg["tasks"], config_path)
    return dict(commit=None, push=due, espelho=_mirror(cfg, config_path, changed))


def sync_notice(cfg):
    """Espera longa pela sincronização; consulte antes de session_start, que abre novo pedido."""
    store, tasks_cfg = open_store(cfg)
    if store is None or not tasks_cfg.get("repository") or tasks_cfg.get("sync_automatico") is False:
        return ""
    from .sync_worker import overdue
    return overdue(store)


def _start_sync(store, tasks_cfg, wait=None):
    """Com repositório configurado, o pull vai para a fila em segundo plano: o início da sessão
    não espera a rede e usa os dados locais. Sem ele, mantém o pull curto."""
    if tasks_cfg.get("repository") and tasks_cfg.get("sync_automatico") is not False:
        from .sync_worker import schedule
        if schedule(dict(tasks_cfg, root=str(store.root))):
            return True
    return _pull(store) if wait is None else _pull_apart(store)


PULL_WAIT = 6  # segundos que o início espera o pull; ele termina sozinho depois disso
_PULL = ("import sys; sys.path.insert(0, sys.argv[1]); from tasks_runtime import capture; "
         "from tasks_runtime.store import TaskStore; sys.exit(not capture._pull(TaskStore(sys.argv[2])))")


def _pull_apart(store):
    """O mesmo pull em processo próprio: o hook que sai no prazo não deixa um rebase pela metade."""
    try:
        if _git(store.root, "symbolic-ref", "-q", "HEAD", timeout=3).returncode == 1:
            return False
        if _git(store.root, "rev-parse", "--abbrev-ref", "@{upstream}", timeout=3).returncode:
            return True
        return run_apart([sys.executable, "-c", _PULL, Path(__file__).resolve().parents[1], store.root], PULL_WAIT) == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def _pull(store):
    """Pull curto; falha de rede ou conflito não bloqueia a sessão. False quando a base não recebeu o remoto."""
    try:
        with store.lock():
            if _git(store.root, "symbolic-ref", "-q", "HEAD", timeout=3).returncode == 1:
                return False  # fora de uma branch: há um rebase parado, à espera da pessoa
            if _git(store.root, "rev-parse", "--abbrev-ref", "@{upstream}", timeout=3).returncode:
                return True
            # Commit antes, e não autoStash: com conflito, ele deixa marcadores nos arquivos e o Git responde sucesso.
            _git(store.root, "add", "-A")
            if (_git(store.root, "diff", "--cached", "--quiet").returncode
                    and _git(store.root, "commit", "-q", "-m", COMMIT_MESSAGE).returncode):
                return False
            try:
                if not _git(store.root, "pull", "--rebase", "-q", timeout=4).returncode:
                    return True
            except subprocess.TimeoutExpired:
                pass  # o rebase pode ter ficado no meio
            _git(store.root, "rebase", "--abort", timeout=3)
            return False
    except (subprocess.TimeoutExpired, OSError):
        return False
