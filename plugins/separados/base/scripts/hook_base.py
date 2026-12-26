"""Eventos da base: cards, fila e o `$n` da conversa."""
import json
import re

import partes

CLI = re.compile(r"\byabook(?:\.py\W+cards|_tasks\.py)\b")
LAUNCHER = 'python3 "%s"' % (partes.SCRIPTS / "yabook.py").as_posix()
QUEUE = 3


def _store(cfg):
    from tasks_runtime import capture
    store, tasks = capture.open_store(cfg)
    return capture, store, tasks


def _own(text):
    """Os textos comuns falam em YABook Tasks; sem essa parte, o nome não aparece."""
    return text if "tasks" in partes.installed() else (text or "").replace("YABook Tasks", "YABook")


def inicio(event, cfg):
    names = ", ".join(partes.installed()) or "nenhuma"
    lines = ["YABook (base). Partes instaladas: %s. Comandos: %s cards|memoria|docs|worktree|diff ... "
             "Onde uma instrução citar scripts/yabook_tasks.py ou yabook_memory.py, use `cards` ou `memoria`." % (names, LAUNCHER)]
    capture, store, tasks = _store(cfg)
    if store is None:
        return "\n".join(lines + ["Cards sem pasta nesta máquina: comece com `cards init-plan`."])
    if "tasks" not in partes.installed():  # com o Tasks, o resumo dele já traz a fila e o card ativo
        from tasks_runtime.commands import Tasks
        current = capture.suggest(store, event["sessao"])
        if current:
            lines.append("Card sugerido: %s. Assuma com `cards start`." % capture._short(current))
        following = [item for item in Tasks(store, tasks).queue(QUEUE + 1)["tarefas"] if not current or item["id"] != current["id"]]
        if following:
            lines.append("Próximos da fila: %s." % "; ".join(capture._short(item) for item in following[:QUEUE]))
    return "\n".join(lines)


def _shell(event):
    value = (event.get("tool_input") or {}).get("command")
    return value if isinstance(value, str) else ""


def pedido(event, cfg):
    from tasks_runtime import capture
    return _own(capture.prompt(cfg, event["sessao"], None, event.get("prompt") or "", "claude",
                               event.get("session_id") or "", event.get("transcript_path") or ""))


def antes(event, cfg):
    """Diz à CLI qual conversa chamou, para a autoria e o `$n`."""
    if CLI.search(_shell(event)):
        from tasks_runtime import capture
        capture.mark_call(cfg, event["sessao"], "claude", event.get("session_id") or "", bool(event.get("agent_id")))


def depois(event, cfg):
    """Liga a conversa ao card que o `start` acabou de assumir."""
    # O `start` de um subagente não muda o card da conversa principal (#978).
    if event.get("agent_id") or not (CLI.search(_shell(event)) and re.search(r"\bstart\b", _shell(event))):
        return ""
    response = event.get("tool_response")
    output = response.get("stdout", "") if isinstance(response, dict) else response
    try:
        result = json.loads(output or "")
    except ValueError:
        return ""
    if not isinstance(result, dict) or "movida_para" not in result:
        return ""
    capture, store, tasks = _store(cfg)
    if store is None:
        return ""
    return _own(capture.set_active(store, event["sessao"], result["id"], tasks)) or "YABook: card ativo da conversa: %s." % result["id"]


def fim(event, cfg):
    from tasks_runtime import capture
    from yabook_hook import config_path
    capture.record_round(cfg, event["sessao"], "claude", event.get("session_id") or "", event.get("transcript_path") or "",
                         event.get("last_assistant_message") or "")
    capture.end_turn(cfg, event["sessao"])
    capture.stop(cfg, config_path())
