"""No Windows, `python3` costuma cair no atalho da Loja, que atrasa cada hook. A instalação troca, na própria cópia, pelo
executável do gerenciador do Python: o endereço dele não muda quando a versão do Python muda."""
import os
import re
import shutil
import subprocess
from pathlib import Path

FIXED = re.compile(rb'"command": "([^"]*/Python/bin/python3\.exe)"')
PORTABLE = b'"command": "python3"'


def portable(data):
    """O mesmo registro de hooks, como está na origem: a troca não conta como instalação diferente."""
    return FIXED.sub(PORTABLE, data)


def _opens(command):
    try:
        result = subprocess.run([command, "-I", "-c", "import sys; print(sys.executable)"], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=20, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return os.path.normcase(result.stdout.strip()) if not result.returncode else None


def find():
    """Executável direto, só quando `python3` passa pela Loja e os dois abrem o mesmo Python; None mantém `python3`."""
    if os.name != "nt" or not os.environ.get("LOCALAPPDATA"):
        return None
    current = shutil.which("python3")
    direct = Path(os.environ["LOCALAPPDATA"]) / "Python/bin/python3.exe"
    if not current or "windowsapps" not in current.casefold() or not direct.is_file():
        return None
    opened = _opens(str(direct))
    return direct.as_posix() if opened and opened == _opens(current) else None


def _files(root):
    return sorted((Path(root) / "hooks").glob("*.json"))


def apply(root):
    """Confere e grava o executável nos hooks com `args`, abertos sem shell; sem um seguro, volta a `python3`."""
    found = find()
    for path in _files(root):
        data = path.read_bytes()
        changed = portable(data)
        if found:
            changed = changed.replace(PORTABLE + b', "args"', b'"command": "%s", "args"' % found.encode("utf-8"))
        if changed != data:
            temporary = path.with_name(path.name + ".novo")
            temporary.write_bytes(changed)
            os.replace(temporary, path)
    return found or "python3"


def warning(root):
    """Aviso quando o executável gravado sumiu: os hooks não abrem, então quem avisa é o comando que o agente roda."""
    for path in _files(root):
        for name in FIXED.findall(path.read_bytes()):
            if not Path(name.decode("utf-8")).is_file():
                return ("YABook: os hooks não estão rodando, porque o Python gravado na instalação não existe mais (%s). "
                        "Avise a pessoa e proponha sincronizar o plugin." % name.decode("utf-8"))
    return ""
