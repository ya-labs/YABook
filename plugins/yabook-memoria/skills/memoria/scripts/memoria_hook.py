#!/usr/bin/env python3
"""Hook do plugin yabook-memoria (#843): aviso curto no início da sessão e envio da memória em segundo plano.

Nunca barra nada e sai sempre com código 0. Com o plugin yabook ligado fica em silêncio e não grava
nada, porque ele já faz o mesmo. Cada evento tem seu tratador em HANDLERS; na falha de ferramenta entrega
a solução gravada para o mesmo erro (#848).
"""
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
BUDGET = 1600  # caracteres do aviso inicial, cerca de 400 tokens
KINDS = dict(knowledge="conhecimento", procedure="procedimentos", preference="preferências", profile="perfil")


def config_path():
    return Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser()


def read(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def yabook_active(project):
    """Plugin yabook ligado nas configurações do Claude Code. Projeto local vence projeto, que vence usuário,
    chave a chave, como no host; vale qualquer marketplace (`yabook@ya-labs`, `yabook@yabook-local`)."""
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    enabled = {}
    for path in (home / "settings.json", project / ".claude/settings.json", project / ".claude/settings.local.json"):
        plugins = read(path).get("enabledPlugins")
        if isinstance(plugins, dict):
            enabled.update(plugins)
    return any(value is True and name.split("@")[0] == "yabook" for name, value in enabled.items())


def repository_root(folder):
    """Raiz Git sem abrir processo: é a chave dos projetos na configuração."""
    for candidate in (folder, *folder.parents):
        if (candidate / ".git").exists():
            return candidate
    return folder


def overview(cfg, project):
    """O que a base tem para este projeto e como buscar, dentro do orçamento."""
    from memory_runtime.core import Vault, project_scope
    from memory_runtime.sources import all_entries
    from memory_runtime.views import kind, on_this_machine, ordered
    root = Path(cfg["memory_root"]).expanduser()
    scope = project_scope(cfg, str(repository_root(project))) or []
    entries = [e for e in all_entries(Vault(root), [["Pessoa"]] + ([scope] if scope else [])) if on_this_machine(e)]
    own = lambda e: bool(scope) and e["scope"][:len(scope)] == scope
    records = [e for e in entries if e["collection"] == "records"]
    counts = Counter(kind(e) for e in records if own(e) or not scope)
    label = " / ".join(scope) if scope else "Pessoa (projeto sem escopo em `projects` da configuração)"
    detail = ", ".join("%d de %s" % (n, KINDS.get(k, k)) for k, n in counts.most_common())
    total = sum(counts.values())
    lines = ["Memória YABook, escopo %s: %d registro%s%s." % (label, total, "" if total == 1 else "s",
                                                              " (" + detail + ")" if detail else "")]
    if scope:
        lines[0] += " Pessoais: %d." % sum(1 for e in records if not own(e))
    command = 'python3 "%s" --root "%s"' % (HERE / "yabook_memory.py", root)
    scopes = (' --scope "%s"' % "/".join(scope)) if scope else ""
    lines.append("Antes de investigar ou editar, busque com termos técnicos (tabela, tela, fonte, erro): "
                 + command + ' retrieve "<termos>"' + scopes + ". Preferências e perfil da pessoa: `context`."
                 " Gravar, revisar e sincronizar: skill `memoria`.")
    topics = [e["title"] for e in ordered(e for e in entries if e["collection"] == "groups" and (own(e) or not scope))]
    room = BUDGET - len("\n".join(lines)) - 20
    shown = []
    for title in topics:
        if len("; ".join(shown + [title])) > room:
            break
        shown.append(title)
    if shown:
        lines.insert(1, "Assuntos: " + "; ".join(shown) + ("; …" if len(shown) < len(topics) else "") + ".")
    return "\n".join(lines)


def send(cfg):
    """Agenda o envio do que estiver pendente; devolve a falha anterior, se houver."""
    from memory_runtime import publish_worker
    status = publish_worker.schedule(Path(cfg["memory_root"]).expanduser(), config_path())
    return None if status in (None, "agendado") else status


def start(event, cfg, project):
    if not cfg.get("memory_root") or not Path(cfg["memory_root"]).expanduser().is_dir():
        return "Memória YABook sem base nesta máquina: para começar, peça para iniciar a memória (skill `memoria`)."
    text = overview(cfg, project)
    failure = send(cfg)
    if failure:
        text += "\nEnvio da memória pendente (%s): rode `publish` pela skill `memoria` e informe a falha." % failure
    return text


def stop(event, cfg, project):
    if cfg.get("memory_root") and not event.get("stop_hook_active"):
        send(cfg)


def failure(event, cfg, project):
    """Solução gravada para o mesmo erro; o módulo é o mesmo do plugin yabook."""
    from memory_runtime.errors import on_failure
    return on_failure(cfg, config_path().parent, dict(event, cwd=event.get("cwd") or str(project)))


HANDLERS = dict(SessionStart=start, Stop=stop, PostToolUseFailure=failure)


def record(name, characters, started, **details):
    """Custo e tempo por evento, no mesmo log local do plugin yabook; nunca conteúdo da memória."""
    path = config_path().parent / "hook-stats.jsonl"
    try:
        if path.exists() and path.stat().st_size > 2_000_000:
            path.replace(path.with_suffix(".jsonl.1"))
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(ts=time.strftime("%Y-%m-%dT%H:%M:%S"), event=name, chars=characters,
                                         host="claude", plugin="yabook-memoria",
                                         ms=round((time.perf_counter() - started) * 1000, 1), **details)) + "\n")
    except OSError:  # sem pasta de configuração não há onde medir
        pass


def main():
    started = time.perf_counter()
    try:
        event = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    name = event.get("hook_event_name")
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or os.getcwd())
    if name not in HANDLERS or yabook_active(project):
        return
    try:
        result = HANDLERS[name](event, read(config_path()), project)
    except Exception as error:  # memória indisponível não atrapalha a sessão
        record(name, 0, started, result="erro", error=type(error).__name__ + ": " + str(error)[:160])
        return
    text, details = result if isinstance(result, tuple) else (result, {})  # detalhes nunca levam o texto do erro
    if text:
        print(json.dumps(dict(hookSpecificOutput=dict(hookEventName=name, additionalContext=text)), ensure_ascii=False))
    record(name, len(text or ""), started, **details)


if __name__ == "__main__":
    try:
        from stdio_utf8 import utf8_stdio
        utf8_stdio()
        main()
    except Exception:  # falha do hook nunca impede nada
        pass
    sys.exit(0)
