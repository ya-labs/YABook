"""Registro da memória entregue quando o agente abre ou edita o fonte dele (#905).

A busca do hook só olha a mensagem da pessoa; o fonte aparece depois, no trabalho do agente. Aqui vale o
casamento exato do nome do arquivo com o título, os gatilhos, as palavras-chave ou os apelidos do registro,
no mesmo modelo da pista por erro (#848). Nada de busca por semelhança. O hook roda a cada leitura: o índice
de nomes fica em cache local, validado pela contagem e pela data dos arquivos dos registros (cerca de 2 ms),
e só os registros do arquivo aberto são lidos.
"""
import json
import os
import re
from pathlib import Path

CLUES = 2
MIN_NAME = 6  # "a.js" casaria por acaso
INDEX = "fontes-indice.json"
FIELDS = ("title", "triggers", "keywords", "aliases")
# Nome que existe em quase todo projeto: o registro que o cita é do projeto, e não do arquivo.
COMMON = {"index", "main", "app", "utils", "util", "config", "test", "tests", "setup", "readme", "package",
          "settings", "style", "styles", "__init__", "init", "common", "helper", "helpers", "constants", "types",
          "agents", "claude", "license", "changelog", "makefile", "dockerfile", "tsconfig", "next"}
_NAME = re.compile(r"(?<![\w.-])([\w-]+\.[A-Za-z][A-Za-z0-9]{0,5})(?![\w-])")


def usable(name):
    """Nome de arquivo específico o bastante para identificar um registro."""
    name = name.casefold()
    return len(name) >= MIN_NAME and name.rsplit(".", 1)[0] not in COMMON


def names_in(entry):
    """Nomes de arquivo citados nos campos de busca do registro."""
    text = " ".join(" ".join(map(str, v)) if isinstance(v, list) else str(v or "") for v in (entry.get(f) for f in FIELDS))
    return {name.casefold() for name in _NAME.findall(text) if usable(name)}


def _signature(folder):
    count, newest = 0, 0
    with os.scandir(folder) as found:
        for item in found:
            if item.name.endswith(".json"):
                count += 1
                newest = max(newest, item.stat().st_mtime_ns)
    return [count, newest]


def _read(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _index(root, config_dir, name=INDEX, keys=names_in):
    """Chave (o nome do arquivo) para ids de registros; reconstruído só quando os registros mudam."""
    folder = Path(root) / "records"
    signature = _signature(folder)
    cache = Path(config_dir) / name
    stored = _read(cache)
    if stored.get("root") == str(folder) and stored.get("signature") == signature and isinstance(stored.get("index"), dict):
        return stored["index"]
    index = {}
    for path in sorted(folder.glob("*.json")):
        entry = _read(path)
        if entry.get("state", "confirmed") in ("archived", "superseded"):
            continue
        for value in keys(entry):
            index.setdefault(value, []).append(path.stem)
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        temporary = cache.with_name(cache.name + ".tmp")
        temporary.write_text(json.dumps(dict(root=str(folder), signature=signature, index=index), ensure_ascii=False),
                             encoding="utf-8")
        temporary.replace(cache)
    except OSError:
        pass
    return index


def source_file(event):
    """Arquivo que a ferramenta abre ou edita, ou None."""
    if event.get("tool_name") not in ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit"):
        return None
    args = event.get("tool_input")
    path = (args.get("file_path") or args.get("notebook_path")) if isinstance(args, dict) else None
    return path if isinstance(path, str) and path else None


def find(root, config_dir, path):
    """Registros vigentes que citam o nome do arquivo; quem já recebeu na sessão é filtrado pelo chamador."""
    name = re.split(r"[\\/]", path)[-1].casefold()
    if not usable(name):
        return []
    found = []
    for identifier in _index(root, config_dir).get(name, []):
        entry = _read(Path(root) / "records" / (identifier + ".json"))
        if not entry or entry.get("state", "confirmed") in ("archived", "superseded") or name not in names_in(entry):
            continue
        entry = dict(entry, id=identifier, collection="records", source="own")
        found.append(entry)
    return found


def notice(found, path):
    from .errors import excerpt
    name = re.split(r"[\\/]", path)[-1]
    lines = ["Memória YABook tem registro sobre %s (confirme as condições antes de aplicar):" % name]
    for entry in found:
        advice = entry.get("content") or entry.get("application") or ""
        lines.append("- %s: %s (id %s)" % (entry.get("title", ""), excerpt(advice, name), entry["id"]))
    return "\n".join(lines)
