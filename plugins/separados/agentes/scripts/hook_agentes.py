"""Eventos da parte Agentes: ficha do papel, caixa do coordenador e o código do card que ainda não saiu do computador."""
import partes


def inicio(event, cfg):
    from tasks_runtime import capture, front_queue, role_sheet
    store, tasks_cfg = capture.open_store(cfg)
    if store is None:
        return ""
    lines = []
    if not event.get("agent_id"):  # a ficha do papel sai em toda abertura, também depois da compactação (#1103)
        try:
            lines.append(role_sheet.text(store, tasks_cfg.get("machine"), event["sessao"], "claude", event.get("session_id", ""),
                                         role_sheet.chat_title(event), role_sheet.local_path())[0])
        except Exception:  # a ficha falhou: a caixa do coordenador sai mesmo assim
            pass
    if event.get("source") != "compact" and "tasks" not in partes.installed():  # com o Tasks, o resumo do início já traz a caixa
        state = capture._read(capture._session_file(store, event["sessao"]), {})
        lines += front_queue.session_notice(store, state)[0]
    return "\n".join(lines)


def fim(event, cfg):
    from tasks_runtime import capture
    capture.front_checkpoint(cfg, event["sessao"], event.get("cwd") or "")
