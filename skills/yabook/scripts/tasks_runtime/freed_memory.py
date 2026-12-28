"""Devolve ao Linux a memória que o servidor do quadro já liberou (#1091).

A glibc cria uma área de memória por thread, e o servidor abre uma thread por pedido e por releitura: o que fica livre
nessas áreas continua contado no processo. Medido com 12 pedidos simultâneos: sem limite, passou de 900 MB em três
rodadas; com duas áreas e a devolução, volta a cerca de 110 MB. Fora da glibc, nada muda.
"""
import ctypes
import sys
import time

ARENA_MAX = -8  # M_ARENA_MAX do malloc.h
ARENAS = 2
EVERY = 10.0  # segundos entre devoluções


def library():
    """A glibc, ou None em outro sistema."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        found = ctypes.CDLL("libc.so.6")
        found.mallopt.argtypes, found.malloc_trim.argtypes = (ctypes.c_int, ctypes.c_int), (ctypes.c_size_t,)
        return found
    except (OSError, AttributeError):  # Linux com outra biblioteca de memória
        return None


def limit(libc):
    """Vale para as threads abertas depois: chame antes de atender pedidos."""
    if libc:
        libc.mallopt(ARENA_MAX, ARENAS)


def run(libc, server, every=EVERY, release=lambda: None):
    """Devolve de tempos em tempos até o servidor parar. `release` solta antes o que o servidor guarda sem precisar."""
    while libc and not getattr(server, "stopping", False):
        time.sleep(every)
        release()
        libc.malloc_trim(0)
