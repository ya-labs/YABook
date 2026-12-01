"""Bloqueio de arquivos entre processos em Windows e Unix."""
import contextlib
import os
import time


@contextlib.contextmanager
def file_lock(stream, shared=False, *, blocking=True):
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
                if not blocking:
                    raise BlockingIOError(error.errno, str(error)) from error
                time.sleep(0.05)
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        fcntl.flock(stream, mode if blocking else mode | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)
