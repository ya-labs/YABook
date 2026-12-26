"""Bloqueio de arquivos entre processos em Windows e Unix."""
import contextlib
import os
import time

# Espera máxima pela trava dos dados de quem não pede um prazo; None: sem limite. O hook define, para não prender a conversa.
default_wait = None


@contextlib.contextmanager
def file_lock(stream, shared=False, *, blocking=True, timeout=None):
    """timeout: segundos de espera; esgotado, levanta BlockingIOError como o modo sem espera."""
    deadline = None if timeout is None else time.monotonic() + max(0, timeout)
    if os.name == "nt":
        import msvcrt
        stream.seek(0)
        while True:
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError as error:
                if error.errno not in (13, 36):
                    raise
                if not blocking or deadline is not None and time.monotonic() >= deadline:
                    raise BlockingIOError(error.errno, str(error)) from error
                time.sleep(0.05 if deadline is None else 0.01)
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        if deadline is None:
            fcntl.flock(stream, mode if blocking else mode | fcntl.LOCK_NB)
        else:
            while True:
                try:
                    fcntl.flock(stream, mode | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if not blocking or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.01)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)
