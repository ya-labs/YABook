"""Entrada dos hooks do plugin. O Python recompila o script principal a cada chamada; importado, o hook vem do cache."""
import sys

# O app do Claude liga PYTHONDONTWRITEBYTECODE, e cada hook recompilaria tudo. Vale só para este processo e a pasta do plugin.
sys.dont_write_bytecode = False
from yabook_hook import start  # noqa: E402

if __name__ == "__main__":
    sys.exit(start())
