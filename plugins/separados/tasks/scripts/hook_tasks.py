"""Eventos da parte Tasks: resumo do quadro, prazos e lembretes no início da conversa."""


def inicio(event, cfg):
    from tasks_runtime import capture
    return capture.session_start(cfg, event["sessao"], event.get("source") or "startup")
