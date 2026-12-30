"""Validação da publicação e integração do que duas máquinas gravaram."""
import hashlib
import json
import re
from datetime import datetime
from functools import partial
from pathlib import Path

from . import flow, fmt, participations, precommit_hook
from .agents import RECENT_TASKS
from .store import TaskStore, atomic_write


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


def _lines(text):
    """Só `\\n` separa: `splitlines` também quebra em U+2028 e parecidos, que são parte do texto."""
    lines = (text or "").split("\n")
    return lines if lines[-1] else lines[:-1]


def _kept(base, ours, theirs):
    """Entradas da base, que os dois lados precisam manter. A ordem não conta: ao integrar vários commits
    seguidos, o lado já juntado tem entradas novas entre as antigas."""
    kept = set(base)
    if not kept.issubset(ours) or not kept.issubset(theirs):
        raise ValueError("Registro anterior alterado")
    return kept


def _merge_rows(base, ours, theirs):
    """Registros append-only: as linhas novas dos dois lados, sem repetir."""
    base, ours, theirs = map(_lines, (base, ours, theirs))
    kept = _kept(base, ours, theirs)
    appended = {}
    for line in [line for line in ours + theirs if line not in kept]:
        row = json.loads(line)
        if not isinstance(row, dict):
            raise ValueError("Registro inválido")
        identity = row.get("id") or tuple(row.get(key) for key in ("ts", "agente", "conversa", "maquina"))
        if not identity or (isinstance(identity, tuple) and not all(identity)):
            raise ValueError("Registro sem identificação")
        if appended.setdefault(identity, line) != line:
            raise ValueError("Registro divergente")
    present = set(ours)
    return "".join(line + "\n" for line in ours + [line for line in appended.values() if line not in present])


def _merge_participations(base, ours, theirs):
    """Uma linha por turno de ajudante: no que os dois lados gravaram, vale a leitura mais recente que deu certo."""
    rows = {}
    for line in _lines(ours) + _lines(theirs):
        row = json.loads(line)
        key = participations.identity(row)
        old = rows.setdefault(key, row)
        if old != row:
            if not all(participations.instant(side.get("fim")) for side in (old, row)):
                raise ValueError("Participação repetida sem horário válido")
            rows[key] = participations.joined(old, row)
    return "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows.values())


def _merge_flow(base, ours, theirs):
    merged = flow.merge(json.loads(ours), json.loads(theirs))
    return json.dumps(merged, ensure_ascii=False, indent=1) + "\n"


_LOG = re.compile(r"^## Registro[ \t]*$", re.M)
_ENTRY = re.compile(r"^- (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) — ")


def _split_log(body):
    """Texto antes do registro e as entradas dele; uma entrada pode ter mais de uma linha."""
    match = _LOG.search(body)
    if not match:
        return body.strip("\n"), []
    entries = []
    for line in _lines(body[match.end():].strip("\n")):
        if line.startswith("## "):
            raise ValueError("Seção depois do registro")
        if _ENTRY.match(line) or not entries:
            entries.append(line)
        else:
            entries[-1] += "\n" + line
    return body[:match.start()].strip("\n"), entries


def _pick(base, ours, theirs):
    if ours == theirs or theirs == base:
        return ours
    if ours == base:
        return theirs
    raise ValueError("Os dois lados mudaram o mesmo campo")


def _stamped(entries):
    """(data, entrada); a entrada sem data acompanha a anterior."""
    result, stamp = [], ""
    for entry in entries:
        match = _ENTRY.match(entry)
        stamp = match[1] if match else stamp
        result.append((stamp, entry))
    return result


def _merge_body(base, ours, theirs):
    (text, old), (our_text, our_log), (their_text, their_log) = map(_split_log, (base, ours, theirs))
    _kept(old, our_log, their_log)
    log, present = _stamped(our_log), set(our_log)
    for stamp, entry in _stamped(their_log):
        if entry in present:
            continue
        position = len(log)
        while position and log[position - 1][0] > stamp:
            position -= 1
        log.insert(position, (stamp, entry))
    log = [entry for _, entry in log]
    text = _pick(text, our_text, their_text)
    return "\n\n".join(part for part in (text, log and "## Registro\n\n" + "\n".join(log)) if part)


def _merge_conversations(ours, theirs):
    """Lista escrita sozinha a cada entrega: vale a referência mais nova de cada conversa, na ordem do tempo."""
    from .delivery import MAX_CONVERSATIONS
    when, found = lambda item: datetime.fromisoformat(item["em"]), {}
    for item in sorted([*(ours or []), *(theirs or [])], key=when):
        found.pop((item["provedor"], item["conversa"]), None)
        found[item["provedor"], item["conversa"]] = item
    return list(found.values())[-MAX_CONVERSATIONS:]


def _merge_card(store, base, ours, theirs):
    """Junta o card campo a campo. O mesmo campo com valores diferentes nos dois lados fica para a pessoa."""
    (old, old_body), (our, our_body), (their, their_body) = (
        fmt.split_frontmatter(text) if text else ({}, "") for text in (base, ours, theirs))
    our_time, their_time = (datetime.fromisoformat(side["atualizada"]) for side in (our, their))
    newer = our if our_time >= their_time else their
    same_move = our.get("coluna") == their.get("coluna") != old.get("coluna")
    data = {}
    for key in dict.fromkeys([*our, *their]):
        # A posição é calculada ao mudar de coluna: cada máquina chega a um número para o mesmo movimento.
        # A dona sai do agente ou da prévia dos cards antigos: diferença entre as máquinas não pede escolha da pessoa.
        if key == "atualizada" or (key == "ordem" and same_move) or (key == "frente_dona" and our.get(key) and their.get(key)
                                                                     and old.get(key) not in (our[key], their[key])):
            data[key] = newer.get(key)
        elif key == "conversas":
            data[key] = _merge_conversations(our.get(key), their.get(key))
        else:
            data[key] = _pick(old.get(key), our.get(key), their.get(key))
    data = store.normalize(data)
    store.validate(data)
    return store.render(data, _merge_body(old_body, our_body, their_body))


def _merge_size_rules(base, ours, theirs):
    """Regras calculadas das horas: valem as do cálculo mais recente, com o histórico dos dois lados."""
    entries = {json.dumps(item, sort_keys=True): item
               for side in (ours, theirs) for item in json.loads(side)["historico"]}
    history = sorted(entries.values(), key=lambda item: datetime.fromisoformat(item["em"]))
    return json.dumps(dict(regras=history[-1]["regras"], historico=history), ensure_ascii=False, indent=2) + "\n"


def _merge_agent(base, ours, theirs):
    """Agente usado nas duas máquinas: junta chats, tarefas e achados; o resto segue a regra dos cards."""
    old, our, their = (json.loads(text) if text else {} for text in (base, ours, theirs))
    when = datetime.fromisoformat
    older, newer = sorted((our, their), key=lambda side: when(side["atualizado"]))

    def by(key, side, name):
        return {key(item): item for item in side.get(name, [])}

    def joined(key, name, both):
        known, left, right = (by(key, side, name) for side in (old, our, their))
        result = []
        for identity in dict.fromkeys([*left, *right]):
            if identity in left and identity in right:
                result.append(both(known.get(identity), left[identity], right[identity]))
            elif identity not in known:  # estava na base e falta num lado: foi retirado lá
                result.append(left.get(identity) or right[identity])
        return result

    def chat(_, left, right):
        return dict(left, desde=min(left["desde"], right["desde"], key=when), ultimo=max(left["ultimo"], right["ultimo"], key=when))

    special = dict(
        atualizado=newer["atualizado"],
        chats=joined(lambda item: (item["provedor"], item["conversa"]), "chats", chat),
        achados=joined(lambda item: item["id"], "achados", _pick),
        tarefas=([task for task in older.get("tarefas", []) if task not in newer.get("tarefas", [])]
                 + newer.get("tarefas", []))[-RECENT_TASKS:])
    data = {key: special[key] if key in special else _pick(old.get(key), our.get(key), their.get(key))
            for key in dict.fromkeys([*our, *their])}
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def merge_conflicts(root, git):
    """Resolve os conflitos que não se contradizem. Devolve (resolveu, arquivos que precisam de revisão)."""
    store = TaskStore(root)
    merged, held = {}, []
    for name in filter(None, git("diff", "--name-only", "--diff-filter=U", "-z").stdout.split("\0")):
        if name.startswith(("rodadas/", "eventos/")) and name.endswith(".jsonl"):
            merge = _merge_rows
        elif name.startswith("participacoes/") and name.endswith(".jsonl"):
            merge = _merge_participations
        elif name == "metricas/fluxo.json":
            merge = _merge_flow
        elif name == "calibracao/por-size/regras.json":
            merge = _merge_size_rules
        elif name.startswith("agentes/") and name.endswith(".json"):
            merge = _merge_agent
        elif name.startswith("tarefas/") and name.endswith(".md"):
            merge = partial(_merge_card, store)
        else:
            held.append(name)
            continue
        versions = [git("show", f":{stage}:{name}", check=False) for stage in (1, 2, 3)]
        try:
            if any(version.returncode for version in versions[1:]):
                raise ValueError("Arquivo removido em um dos lados")
            merged[name] = merge(*(None if version.returncode else version.stdout for version in versions))
        except (ValueError, KeyError, TypeError, AttributeError):  # formato inesperado também é da pessoa
            held.append(name)
    if held or not merged:
        return False, held
    for name, content in merged.items():
        atomic_write(Path(root) / name, content)
    git("add", "--", *merged)
    return True, []
