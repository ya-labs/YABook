"""Adaptador Kilo: instala o plugin local que traduz eventos para a ponte genérica."""
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from memory_runtime.core import read_json, write_json

PLUGIN_FILE = "yabook.js"
MARKER = ".yabook-kilo.json"
MANAGER = "yabook-kilo-v1"
BACKUP_PREFIX = ".yabook-sync-"


def kilo_plugin_dir(home):
    return Path(home).expanduser().resolve() / ".config" / "kilo" / "plugin"


def marker_path(plugin_dir):
    return Path(plugin_dir) / MARKER


def _package(source):
    root = Path(source).expanduser().resolve()
    required = (root / "skills/yabook/SKILL.md", root / "kilo/plugin.js",
                root / "skills/yabook/scripts/yabook_hook.py")
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise ValueError("Origem não é um pacote YABook completo: " + ", ".join(missing))
    return root


def _python():
    return shutil.which("python3") or shutil.which("python")


def _desired(package):
    template = (package / "kilo/plugin.js").read_text(encoding="utf-8")
    hook = package / "skills/yabook/scripts/yabook_hook.py"
    python = _python()
    if not python:
        raise ValueError("Python não encontrado para executar o hook do YABook")
    content = template.replace("{{YABOOK_HOOK}}", json.dumps(str(hook)))
    content = content.replace("{{YABOOK_PYTHON}}", json.dumps(python))
    if "{{YABOOK_HOOK}}" in content or "{{YABOOK_PYTHON}}" in content:
        raise ValueError("Template do plugin Kilo com placeholder não substituído")
    return content


def _marker(package, plugin_dir):
    from yabook_plugin import fingerprint

    return {
        "manager": MANAGER,
        "package": str(package),
        "fingerprint": fingerprint(package),
        "hook": str(package / "skills/yabook/scripts/yabook_hook.py"),
        "plugin": str(Path(plugin_dir) / PLUGIN_FILE),
        "installed_at": datetime.now(timezone.utc).isoformat(),
    }


def _read_marker(plugin_dir):
    path = marker_path(plugin_dir)
    if not path.exists():
        return None
    data = read_json(path)
    if data.get("manager") != MANAGER:
        raise ValueError("Diretório de plugins do Kilo não gerenciado pelo YABook")
    return data


def _backup_root(plugin_dir):
    return Path(tempfile.mkdtemp(prefix=BACKUP_PREFIX, dir=Path(plugin_dir).parent))


def _restore(previous, plugin_dir):
    target = Path(plugin_dir) / PLUGIN_FILE
    marker = marker_path(plugin_dir)
    if target.exists():
        target.unlink()
    if (previous / PLUGIN_FILE).exists():
        shutil.copy2(previous / PLUGIN_FILE, target)
    if (previous / MARKER).exists():
        shutil.copy2(previous / MARKER, marker)
    elif marker.exists():
        marker.unlink()


def sync_kilo(source, installed, home, apply=False):
    source = _package(source)
    package = source
    plugin_dir = Path(installed).expanduser().resolve() if installed else kilo_plugin_dir(home)
    marker = _read_marker(plugin_dir)
    desired = _desired(source)
    target = plugin_dir / PLUGIN_FILE
    current = target.read_text(encoding="utf-8") if target.exists() else None
    if not apply:
        if marker is None and target.exists():
            return {"status": "foreign", "adapter": "kilo", "path": str(plugin_dir), "package": str(package)}
        if current == desired and marker is not None:
            return {"status": "synchronized", "adapter": "kilo", "path": str(plugin_dir),
                    "package": str(package), "restart_required": False}
        return {"status": "outdated" if marker or target.exists() else "not_installed",
                "adapter": "kilo", "path": str(plugin_dir), "package": str(package),
                "restart_required": False}
    if marker is None and target.exists():
        raise ValueError("Diretório de plugins do Kilo contém arquivo independente; não substituir")
    if current == desired and marker is not None:
        return {"status": "synchronized", "adapter": "kilo", "path": str(plugin_dir),
                "package": str(package), "restart_required": False}

    plugin_dir.mkdir(parents=True, exist_ok=True)
    backup = _backup_root(plugin_dir)
    previous = backup / "previous"
    candidate = backup / "candidate"
    previous.mkdir(parents=True)
    try:
        if target.exists():
            shutil.copy2(target, previous / PLUGIN_FILE)
        if marker_path(plugin_dir).exists():
            shutil.copy2(marker_path(plugin_dir), previous / MARKER)
        candidate.mkdir(parents=True)
        (candidate / PLUGIN_FILE).write_text(desired, encoding="utf-8")
        write_json(candidate / MARKER, _marker(package, plugin_dir))
        os.replace(candidate / PLUGIN_FILE, target)
        os.replace(candidate / MARKER, marker_path(plugin_dir))
    except Exception:
        _restore(previous, plugin_dir)
        shutil.rmtree(backup, ignore_errors=True)
        raise
    for old in plugin_dir.parent.glob(BACKUP_PREFIX + "*"):
        if old != backup:
            shutil.rmtree(old, ignore_errors=True)
    return {"status": "updated", "adapter": "kilo", "path": str(plugin_dir),
            "package": str(package), "previous": str(previous), "restart_required": True}
