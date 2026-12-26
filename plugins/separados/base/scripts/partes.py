"""Partes do YABook instaladas ao lado da base, e onde está o código de cada uma.

A base é a única com hook e com `__init__` nos pacotes Python. Cada parte só acrescenta módulos: a base junta as
pastas no `sys.path` e no `__path__` dos pacotes, então `from tasks_runtime import fronts` funciona com a parte
Agentes instalada e levanta ImportError sem ela.
"""
import json
import os
import re
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
PREFIX = "yabook-"
BASE = PREFIX + "base"
COMPLETE = "yabook"  # o plugin de hoje, com tudo junto


def _read(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _project():
    """Projeto da conversa. Fora do hook, a pasta acima mais próxima com configuração; a da pessoa não é projeto."""
    if os.environ.get("CLAUDE_PROJECT_DIR"):
        return Path(os.environ["CLAUDE_PROJECT_DIR"])
    current = Path.cwd()
    for folder in (current, *current.parents):
        if folder == Path.home():
            break
        if any((folder / ".claude" / name).is_file() for name in ("settings.json", "settings.local.json")):
            return folder
    return current


def enabled():
    """`enabledPlugins` do Claude Code; projeto local vence projeto, que vence usuário."""
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    project = _project()
    found = {}
    for path in (home / "settings.json", project / ".claude/settings.json", project / ".claude/settings.local.json"):
        plugins = _read(path).get("enabledPlugins")
        if isinstance(plugins, dict):
            found.update(plugins)
    return found


def complete_active():
    """Com o plugin completo ligado, a base fica quieta: ele já faz tudo."""
    return any(value is True and name.split("@")[0] == COMPLETE for name, value in enabled().items())


def _installed():
    """{plugin: pasta} das partes, pelo registro do Claude Code. O plugin roda do cache ou da pasta do marketplace local.

    Fora de uma instalação (montagem recém-criada, teste), valem as pastas vizinhas."""
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    cached = ROOT.parent.name == BASE  # cache/<marketplace>/<plugin>/<versão>
    market = ROOT.parent.parent.name if cached else _read(ROOT.parents[1] / ".claude-plugin/marketplace.json").get("name")
    registry = _read(home / "plugins/installed_plugins.json").get("plugins") or {}
    if "%s@%s" % (BASE, market) not in registry:
        return {path.name: path for path in ROOT.parent.glob(PREFIX + "*")}
    active, found = enabled(), {}
    for key, entries in registry.items():
        name, _, origin = key.rpartition("@")
        if origin == market and active.get(key) is True and entries:
            found[name] = Path(entries[-1]["installPath"]) if cached else ROOT.parent / name
    return found


def installed():
    """{parte: pasta de scripts}, sem a base, em ordem fixa."""
    return {name[len(PREFIX):]: path / "scripts" for name, path in sorted(_installed().items())
            if name.startswith(PREFIX) and name != BASE and (path / "scripts").is_dir()}


def package_path(name):
    """`__path__` de um pacote dividido entre a base e as partes."""
    return [str(folder / name) for folder in (SCRIPTS, *installed().values()) if (folder / name).is_dir()]


def connect():
    """Põe as partes no caminho deste processo e dos que ele abrir."""
    folders = [str(folder) for folder in (SCRIPTS, *installed().values())]
    sys.path[:] = [*sys.path, *(folder for folder in folders if folder not in sys.path)]
    inherited = [item for item in os.environ.get("PYTHONPATH", "").split(os.pathsep) if item and item not in folders]
    os.environ["PYTHONPATH"] = os.pathsep.join(folders + inherited)


def missing_part(error):
    """Parte que tem o módulo que faltou, pelo mapa gravado na montagem; None quando a falha é outra."""
    owners = _read(SCRIPTS / "modulos.json")
    # até o Python 3.13, o `runpy` não preenche `name` quando o comando inteiro falta
    name = getattr(error, "name", None) or (re.findall(r"No module named '?([\w.]+)", str(error)) or [""])[0]
    imported = getattr(error, "name_from", None) or (re.findall(r"cannot import name '(\w+)'", str(error)) or [None])[0]
    for module in (name + "." + imported if imported else name, name):
        if module in owners and owners[module] not in ("base", *installed()):
            return owners[module]
    return None


connect()
