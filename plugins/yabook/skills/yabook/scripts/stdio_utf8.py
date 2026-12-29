"""Entrada e saída das CLIs do YABook em UTF-8.

No Windows, o Python anterior ao 3.15 usa a página de código local (cp1252) quando
stdin ou stdout são pipes. O agente, os hooks do host e a extensão do VS Code
trocam texto em UTF-8, e acentos chegariam trocados.
"""
import os
import sys

# Nome do Python nos comandos sugeridos ao agente: há Linux e macOS só com `python3`.
PYTHON = "python" if os.name == "nt" else "python3"


def utf8_stdio():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "").replace("_", "")
        if hasattr(stream, "reconfigure") and encoding != "utf8":
            stream.reconfigure(encoding="utf-8", errors="replace")
