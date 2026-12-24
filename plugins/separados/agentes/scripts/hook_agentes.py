"""Eventos da parte Agentes: caixa do coordenador e o código do card que ainda não saiu do computador."""
import partes


def inicio(event, cfg):
    if event.get("source") == "compact" or "tasks" in partes.installed():
        return ""  # com o Tasks, o resumo do início já traz a caixa
    from tasks_runtime import capture, front_queue
    store, _ = capture.open_store(cfg)
    if store is None:
        return ""
    state = capture._read(capture._session_file(store, event["sessao"]), {})
    return "\n".join(front_queue.session_notice(store, state)[0])


def fim(event, cfg):
    from tasks_runtime import capture
    capture.front_checkpoint(cfg, event["sessao"], event.get("cwd") or "")
