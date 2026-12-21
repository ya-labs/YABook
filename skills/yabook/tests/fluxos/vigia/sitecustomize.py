"""Carregado por todo processo Python dos fluxos: registra o que sai da casa temporária e troca o `gh` pelo simulado.

Vale também para o segundo plano que o hook inicia. Só a lista do que é permitido é conhecida: assim nenhum fluxo
precisa ler a configuração real para saber onde ela fica."""
import atexit
import json
import os
import subprocess
import sys
import uuid

_LOG = os.environ.get("FLUXO_VIGIA")
if _LOG:
    _ALLOWED = tuple(os.path.normcase(os.path.abspath(p)) for p in os.environ["FLUXO_PERMITIDO"].split(os.pathsep) if p)
    _STREAM = os.open(_LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    _FORBIDDEN = {"claude", "codex", "tea", "kilo", "powershell", "pwsh", "notify-send", "curl", "ssh"}
    _PATHS = {"open": 1, "os.listdir": 1, "os.scandir": 1, "os.mkdir": 1, "os.remove": 1, "os.rmdir": 1, "os.rename": 2,
              "os.link": 2, "os.symlink": 2, "os.truncate": 1, "os.utime": 1, "os.chmod": 1, "sqlite3.connect": 1}

    def _write(kind, **details):
        os.write(_STREAM, (json.dumps(dict(details, tipo=kind, pid=os.getpid())) + "\n").encode())

    def _outside(value):
        if isinstance(value, bytes):
            value = os.fsdecode(value)
        if not isinstance(value, (str, os.PathLike)):
            return None
        path = os.path.normcase(os.path.abspath(os.fspath(value)))
        if path.startswith("\\\\.\\") or path == os.path.normcase(os.path.abspath(os.devnull)):
            return None
        return None if any(path == base or path.startswith(base.rstrip(os.sep) + os.sep) for base in _ALLOWED) else path

    def _audit(event, args):
        if event in _PATHS:
            for value in args[:_PATHS[event]]:
                found = _outside(value) if value is not None else None
                if found:
                    _write("fora", evento=event, caminho=found)
        elif event == "socket.connect":
            _write("rede", destino=str(args[1])[:80])
            raise OSError("rede desligada nos fluxos")

    _popen = subprocess.Popen.__init__

    def _start(self, args, *rest, **options):
        command = [args] if isinstance(args, (str, bytes, os.PathLike)) else list(args)
        names = {os.path.basename(os.fsdecode(part)).lower().removesuffix(".exe") for part in command[:1]}
        relay = "-I" in command[:3] and "-c" in command[:5]  # intermediário do segundo plano no Windows
        if relay:
            names |= {os.path.basename(str(part)).lower().removesuffix(".exe") for part in command[5:6]}
        if names & _FORBIDDEN:
            _write("programa", nome=sorted(names & _FORBIDDEN)[0])
            raise FileNotFoundError("programa desligado nos fluxos: " + str(command[0]))
        if "gh" in names:
            args = [sys.executable, os.environ["FLUXO_GH"], *map(str, command[1:])]
        if relay or options.get("start_new_session"):
            token = uuid.uuid4().hex
            _write("lancado", token=token)
            options["env"] = dict(options.get("env") or os.environ, FLUXO_TOKEN=token)
        return _popen(self, args, *rest, **options)

    subprocess.Popen.__init__ = _start
    _token = os.environ.pop("FLUXO_TOKEN", None)
    if _token:
        atexit.register(_write, "terminado", token=_token)
    sys.addaudithook(_audit)
