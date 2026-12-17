"""Validação da publicação e integração de registros append-only."""
import hashlib
import json
from pathlib import Path

from . import precommit_hook
from .store import atomic_write


def protect_rounds(root, git, confidential, terms):
    changed = git("diff", "--name-only", "-z", "HEAD", "--", "rodadas", check=False).stdout
    untracked = git("ls-files", "--others", "--exclude-standard", "-z", "--", "rodadas").stdout
    held = []
    for name in sorted(set((changed + untracked).split("\0")) - {""}):
        path = Path(root) / name
        if path.suffix != ".jsonl" or not path.is_file() or path.is_symlink():
            continue
        original = path.read_text(encoding="utf-8")
        if not precommit_hook.find_terms(original, terms):
            continue
        base = Path(confidential).expanduser().resolve() if confidential else None
        if base is None or not base.is_dir() or base.is_relative_to(Path(root).resolve()):
            held.append(name)
            continue
        lines = []
        for line in original.splitlines(keepends=True):
            if not precommit_hook.find_terms(line, terms):
                lines.append(line)
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                break
            if not isinstance(entry, dict):
                break
            values = {field: entry[field] for field in ("resultado", "proxima_etapa")
                      if isinstance(entry.get(field), str) and precommit_hook.find_terms(entry[field], terms)}
            if not values:
                break
            identifier = hashlib.sha256(line.encode()).hexdigest()
            for field in values:
                entry[field] = f"confidencial:rodada-{identifier}"
            sanitized = json.dumps(entry, ensure_ascii=False) + "\n"
            if precommit_hook.find_terms(sanitized, terms):
                break
            local = base / "tarefas" / "rodadas" / (identifier + ".json")
            atomic_write(local, json.dumps(dict(tarefa=path.parent.name, ts=entry.get("ts"), **values),
                                           ensure_ascii=False, indent=2) + "\n")
            lines.append(sanitized)
        else:
            atomic_write(path, "".join(lines))
            continue
        held.append(name)
    return held


def merge_appends(root, git):
    paths = git("diff", "--name-only", "--diff-filter=U", "-z").stdout.strip("\0").split("\0")
    merged = {}
    for name in paths:
        if not (name.startswith(("rodadas/", "eventos/")) and name.endswith(".jsonl")):
            return False
        versions = [git("show", f":{stage}:{name}", check=False) for stage in (1, 2, 3)]
        if not all(v.returncode == 0 for v in versions[1:]):
            return False
        base = versions[0].stdout.splitlines() if versions[0].returncode == 0 else []
        ours, theirs = (v.stdout.splitlines() for v in versions[1:])
        if ours[:len(base)] != base or theirs[:len(base)] != base:
            return False
        appended = {}
        for line in ours[len(base):] + theirs[len(base):]:
            try:
                row = json.loads(line)
            except ValueError:
                return False
            if not isinstance(row, dict):
                return False
            identity = row.get("id") or tuple(row.get(key) for key in ("ts", "agente", "conversa", "maquina"))
            if not identity or (isinstance(identity, tuple) and not all(identity)):
                return False
            if identity in appended and appended[identity] != line:
                return False
            appended[identity] = line
        merged[name] = "".join(line + "\n" for line in base + list(appended.values()))
    for name, content in merged.items():
        atomic_write(Path(root) / name, content)
    git("add", "--", *merged)
    return True
