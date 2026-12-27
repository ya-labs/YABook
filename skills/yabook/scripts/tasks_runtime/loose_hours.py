"""Horas sem tarefa por conversa (#878): lista para o painel Agora, atribuição e descarte pela pessoa.

O hook guarda em `local/sessoes/` as janelas do chat sem tarefa. A escolha pelo agente lança só as do dia;
as anteriores ficam aqui até a pessoa decidir, porque o chat pode ter mudado de assunto.
"""

import datetime
import hashlib
import json

from . import capture, conversations, rounds
from .commands import CLOSED


def _transcripts():
    """Identificador da sessão do hook → (agente, conversa, histórico)."""
    found = {}
    for agent, files in (("claude", conversations._files()), ("codex", rounds._codex_transcripts())):
        for conversation, path in files.items():
            for identity in (conversation, agent + "\0" + conversation):
                found[hashlib.sha256(identity.encode()).hexdigest()] = (agent, conversation, path)
    return found


def listing(store, cfg, now=None):
    """Conversas da pessoa nesta máquina com horas sem tarefa nos últimos dias, da mais recente para a mais antiga."""
    if cfg.get("retroativo", True) is False:
        return []
    now = now or datetime.datetime.now().astimezone()
    waiting = {}
    for path in (store.root / "local" / "sessoes").glob("*.json"):
        state = capture._read(path, {})
        windows = [] if state.get("sem_tarefa") else capture.pending_windows(state, now)
        if windows:
            waiting[path.stem] = (state, windows)
    if not waiting:
        return []
    transcripts, codex_titles, result = _transcripts(), None, []
    for session, (state, windows) in waiting.items():
        agent, conversation, path = transcripts.get(session, (None, None, None))
        detail = conversations.read(path, agent) if path else None
        # Sem histórico ou sem mensagem da pessoa, e execução automática (`claude -p`), não há o que perguntar.
        if not detail or not detail["turnos"] or str(detail["entrada"] or "").startswith("sdk"):
            continue
        if agent == "claude":
            from chat_title import chat_titles, plain_title
            titles = chat_titles(path)
            title = plain_title(titles.get("custom") or titles.get("ai"))
        else:
            codex_titles = rounds._codex_titles() if codex_titles is None else codex_titles
            title = codex_titles.get(conversation)
        day, start, _ = windows[-1]
        moment = rounds._moment(detail["ts"]) if detail["ts"] else None
        moment = moment or datetime.datetime.fromisoformat(day + "T" + start).astimezone()
        result.append(dict(sessao=session, agente=agent, conversa=conversation, titulo_chat=title,
                           ts=moment.astimezone().isoformat(timespec="seconds"),
                           minutos=sum(item[2] for item in windows), dias=sorted({item[0] for item in windows}),
                           tarefa=state.get("ativa") or state.get("epico")))
    return sorted(result, key=lambda item: rounds._moment(item["ts"]), reverse=True)


def resolve(store, cfg, session, target=None, *, discard=False, apply=False, approval_hash=None, when=None):
    """Prévia, atribuição a `target` ou descarte de todas as janelas guardadas do chat."""
    if bool(target) == discard:
        raise ValueError("Informe a tarefa ou --descartar")
    path = capture._session_file(store, session)
    when = when or datetime.datetime.now().astimezone()
    with store.lock():
        state = capture._read(path, {})
        windows = capture.pending_windows(state, when) if cfg.get("retroativo", True) else []
        roles = {column["id"]: column["papel"] for column in store.columns()}
        if target:
            target = store.resolve(target)
            task = store.get(target)["data"]
            if task.get("tipo") == "pergunta":
                raise ValueError("Pergunta não recebe horas; escolha a tarefa")
        plan = dict(sessao=session, tarefa=target, descartar=discard, janelas=windows, minutos=sum(item[2] for item in windows))
        expected = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
        if not apply:
            return dict(plan, approval_hash=expected)
        if approval_hash is None and cfg.get("policy") == "manual":
            raise ValueError("Política manual: apresente a prévia e aplique com --approval-hash após do task retroativo")
        if approval_hash is not None and approval_hash != expected:
            raise ValueError("As horas deste chat mudaram. Escolha de novo.")
        chosen = state.get("ativa") or state.get("epico")
        attributed = [] if discard else capture.attribute(store, cfg, target, windows)
        state = capture._read(path, {})
        for key in ("pendentes", "retroativo_para"):
            state.pop(key, None)
        capture._write_session(path, state)
        if not chosen:
            if discard:
                capture.set_without_task(store, session)
            elif roles.get(task.get("coluna")) not in CLOSED:
                capture.set_active(store, session, target, cfg, when=when)
        return dict(plan, atribuidas=attributed)
