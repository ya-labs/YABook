#!/usr/bin/env python3
"""Hook do plugin yabook-memoria: aviso curto no início da sessão (#843), envio da memória em segundo plano
e pista da base quando uma ferramenta falha (#848).

Nunca barra, altera nem repete nada e sai sempre com código 0. Com o plugin yabook ligado, início e fim
ficam em silêncio e não gravam nada, porque ele já faz o mesmo; a pista na falha só existe aqui.
"""
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
BUDGET = 1600  # caracteres do aviso inicial, cerca de 400 tokens
CLUES = 2  # pistas por falha
CLUE_MIN = 6  # força mínima da pista na falha, calibrada com falhas reais (#848)
CLUE_CHARS = 220
ERROR_LINE = re.compile(r"error|erro|fail|falh|exception|not found|não |nao |denied|negad|refused|recus|cannot|"
                        r"can't|unable|invalid|inválid|fatal|abort|missing|ausente|timed? ?out", re.I)
SESSIONS = "memoria-sessoes"  # estado local da pista na falha; o do plugin yabook fica em `sessions`
SESSION_DAYS = 7
QUIET = ("SessionStart", "Stop")  # com o plugin yabook ligado, só a pista na falha continua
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


def failure_query(tool, tool_input, error):
    """Consulta da falha: nomes técnicos do comando (o script com defeito registrado) e as últimas linhas
    que parecem erro; sem elas, a última linha da saída."""
    from memory_runtime.search import identifiers
    lines = [line.strip() for line in str(error or "").splitlines()
             if line.strip() and not re.fullmatch(r"Exit code \d+", line.strip())]
    picked = ([line for line in lines if ERROR_LINE.search(line)] or lines)[-2:]
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    names = identifiers(command)[:3] if isinstance(command, str) else [tool] if tool.startswith("mcp__") else []
    return " ".join(names + [line[:160] for line in picked]).strip()


def session_file(session):
    folder = config_path().parent / SESSIONS
    path = folder / (hashlib.sha256(str(session).encode("utf-8")).hexdigest()[:24] + ".json")
    if not path.exists() and folder.is_dir():  # sessão nova limpa as antigas
        for old in folder.glob("*.json"):
            try:
                if time.time() - old.stat().st_mtime > SESSION_DAYS * 86400:
                    old.unlink()
            except OSError:
                pass
    return path


def clues(cfg, project, query, delivered=None):
    """Busca da falha com as opções da pista; devolve o resultado do `retrieve` com a força."""
    from memory_runtime.core import Vault, project_scope
    from memory_runtime.retrieval import retrieve
    scope = project_scope(cfg, str(repository_root(project))) or []
    return retrieve(Vault(Path(cfg["memory_root"]).expanduser()), query, [["Pessoa"]] + ([scope] if scope else []),
                    budget=2500, excerpt=CLUE_CHARS, other=2, floor=3, delivered=delivered)


def failure(event, cfg, project):
    """Até duas pistas fortes sobre a falha, uma vez por sessão; nunca o texto do erro na métrica."""
    if event.get("is_interrupt") or not cfg.get("memory_root"):
        return None
    query = failure_query(str(event.get("tool_name") or ""), event.get("tool_input"), event.get("error"))
    if not query:
        return None
    from memory_runtime.retrieval import delivered_levels
    path = session_file(event.get("session_id"))
    state = read(path)
    result = clues(cfg, project, query, state.get("delivered"))
    items = result["knowledge"][:CLUES] if result["strength"] >= CLUE_MIN else []
    details = dict(forca=result["strength"], ids=[item["id"] for item in items])
    if not items:
        return None, details
    delivered = state.get("delivered") or {}
    for identifier, levels in delivered_levels(dict(knowledge=items)).items():
        delivered[identifier] = sorted(set(delivered.get(identifier, [])) | levels)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(delivered=delivered)), encoding="utf-8")
    except OSError:
        pass
    lines = ["Memória YABook sobre esta falha (confirme as condições antes de aplicar):"]
    for item in items:
        advice = item.get("application") or item.get("content") or ""
        lines.append("- %s: %s (id %s)" % (item.get("title", ""), advice, item["id"]))
    return "\n".join(lines), details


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
    if name not in HANDLERS or name in QUIET and yabook_active(project):
        return
    try:
        result = HANDLERS[name](event, read(config_path()), project)
    except Exception as error:  # memória indisponível não atrapalha a sessão
        record(name, 0, started, result="erro", error=type(error).__name__)
        return
    text, details = result if isinstance(result, tuple) else (result, {})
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
