"""Limite único de processos de teste no PC, dividido entre todos os agentes e worktrees (#1288).

Cada vaga, espera na fila ou teste que mede tempo é um arquivo travado pelo sistema operacional. Se o dono morre, a trava
se solta sozinha e o arquivo é apagado por quem olhar depois. Só se conta e se cria arquivo com a trava geral na mão.
"""
import ctypes
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl

FOLDER = Path.home() / ".local/share/yabook/testes-do-pc"  # fixa: a mesma para qualquer worktree
TOTAL, MEMORY_PER_JOB = 6, 500 * 2 ** 20
FRESH = 10  # segundos em que um processo ainda não ocupou a memória que vai usar
WAIT, STEP = 45, 0.5  # teto da fila, menor que os 120 s de um comando do agente; intervalo entre as tentativas
MUTEX_WAIT = 5
_job = None


def free_memory():
    """Memória livre em bytes, ou None quando o sistema não informa."""
    try:
        if os.name == "nt":
            class Status(ctypes.Structure):
                _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (name, ctypes.c_ulonglong) for name in ("total", "free", "a", "b", "c", "d", "e")]
            status = Status(size=ctypes.sizeof(Status))
            return status.free if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
        return int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text()).group(1)) * 1024
    except (OSError, AttributeError):
        return None


def lock(stream):
    """Trava sem esperar; OSError se outro processo já a tem."""
    if os.name == "nt":
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def mutex():
    """A trava geral. OSError quando a pasta não serve ou alguém a segura além do normal."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    limit = time.monotonic() + MUTEX_WAIT
    with (FOLDER / "trava").open("a") as stream:
        while True:
            try:
                lock(stream)
                break
            except OSError:
                if time.monotonic() > limit:
                    raise
                time.sleep(0.02)
        yield


class Mark:
    """Arquivo travado enquanto este processo viver ou até `release`."""

    def __init__(self, kind):
        self.path = FOLDER / ("%s-%020d-%d" % (kind, time.time_ns(), os.getpid()))
        self.stream = self.path.open("a")
        lock(self.stream)

    def release(self):
        self.stream.close()
        try:
            self.path.unlink(missing_ok=True)
        except OSError:  # outro processo está olhando o arquivo e o apaga
            pass


def alive(kind):
    """Arquivos com dono vivo, do mais antigo ao mais novo; apaga os que sobraram."""
    found = []
    for path in sorted(FOLDER.glob(kind + "-*")):
        try:
            with path.open("r+") as stream:
                lock(stream)
        except FileNotFoundError:
            continue
        except OSError:
            found.append(path)
        else:
            try:
                path.unlink(missing_ok=True)
            except OSError:  # sem dono e sem trava: não conta, e sai na próxima
                pass
    return found


def room():
    """(processos em uso, total permitido agora), pelos núcleos e pela memória livre."""
    used, now = alive("vaga"), time.time()
    fresh = sum(now - int(path.name.split("-")[1]) / 1e9 < FRESH for path in used)
    fits = max(0, (free_memory() or 0) // MEMORY_PER_JOB - fresh)
    return len(used), max(1, min(TOTAL, (os.cpu_count() or 1) // 2, len(used) + fits))


def enter(say, wait=None):
    """A primeira vaga de uma rodada. Espera na fila até o teto; depois dele, entra mesmo com o PC cheio."""
    limit, told, ticket = time.monotonic() + (WAIT if wait is None else wait), None, None
    try:
        while True:
            with mutex():
                if ticket is None:
                    ticket = Mark("fila")
                position = alive("fila").index(ticket.path) + 1
                used, total = room()
                timing = alive("sozinho")
                late = time.monotonic() >= limit
                if late or position == 1 and used < total and not timing:
                    return Mark("vaga")
            if told != position:
                told = position
                say("Fila de testes do PC: posição %d; %d processo(s) em uso, limite de %d%s. Começo em até %.0f s."
                    % (position, used, total, ", um teste que mede tempo rodando" if timing else "",
                       max(0, limit - time.monotonic())))
            time.sleep(max(0, min(STEP, limit - time.monotonic())))
    finally:
        if ticket:
            ticket.release()


def extra():
    """Mais uma vaga para quem já roda, ou None. Quem está na fila passa na frente, e um terço fica para quem chegar."""
    with mutex():
        used, total = room()
        if alive("fila") or alive("sozinho") or used >= total - total // 3:
            return None
        return Mark("vaga")


def alone():
    """Enquanto esta marca viver, ninguém abre vaga nova no PC."""
    with mutex():
        return Mark("sozinho")


def tie(process):
    """No Windows, o processo e os filhos dele morrem junto com este, mesmo encerrado à força: vaga solta é PC livre."""
    global _job
    if os.name != "nt":
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    if _job is None:
        class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
            _fields_ = [("times", ctypes.c_int64 * 2), ("flags", ctypes.c_uint32), ("sizes", ctypes.c_size_t * 2),
                        ("active", ctypes.c_uint32), ("affinity", ctypes.c_size_t), ("classes", ctypes.c_uint32 * 2),
                        ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]
        kernel.CreateJobObjectW.restype = ctypes.c_void_p
        limits = Limits(flags=0x2000 | 0x800)  # encerra ao fechar; quem pede para sair do grupo pode
        _job = kernel.CreateJobObjectW(None, None)
        kernel.SetInformationJobObject(ctypes.c_void_p(_job), 9, ctypes.byref(limits), ctypes.sizeof(limits))
    kernel.AssignProcessToJobObject(ctypes.c_void_p(_job), ctypes.c_void_p(int(process._handle)))
