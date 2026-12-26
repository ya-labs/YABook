"""Entrada dos hooks do plugin. O Python recompila o script principal a cada chamada; importado, o hook vem do cache."""
import sys

from yabook_hook import start

if __name__ == "__main__":
    sys.exit(start())
