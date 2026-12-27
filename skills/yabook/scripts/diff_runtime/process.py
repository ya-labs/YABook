"""Roda um comando com prazo e, no estouro, encerra também os processos que ele abriu.

No Windows, `Git\\cmd\\git.exe` só abre o Git de verdade: matar o que o hook iniciou deixaria o outro trabalhando."""
from __future__ import annotations

import os
import signal
import subprocess

SUSPENDED, NO_WINDOW = 0x4, 0x08000000
EXTENDED_LIMITS, KILL_ON_CLOSE = 9, 0x2000


class Job:
    """Grupo do Windows: quem nasce nele morre junto, inclusive se o próprio hook for encerrado."""

    def __init__(self, process):
        import ctypes
        self.api = ctypes.WinDLL("kernel32")
        self.api.CreateJobObjectW.restype = ctypes.c_void_p
        self.handle = ctypes.c_void_p(self.api.CreateJobObjectW(None, None))
        self.limits = ctypes.create_string_buffer(144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112)
        self.on_close(KILL_ON_CLOSE)
        target = ctypes.c_void_p(int(process._handle))
        self.api.AssignProcessToJobObject(self.handle, target)
        ctypes.WinDLL("ntdll").NtResumeProcess(target)  # nasce parado para não abrir filhos fora do grupo

    def on_close(self, flags):
        self.limits[16:20] = flags.to_bytes(4, "little")
        self.api.SetInformationJobObject(self.handle, EXTENDED_LIMITS, self.limits, len(self.limits))

    def kill(self):
        self.api.TerminateJobObject(self.handle, 1)

    def close(self):
        self.api.CloseHandle(self.handle)


def run(args, *, stdin, stdout, timeout, env=None):
    """Código de saída; subprocess.TimeoutExpired depois de encerrar a árvore inteira."""
    windows = os.name == "nt"
    options = dict(creationflags=SUSPENDED | NO_WINDOW) if windows else dict(start_new_session=True)
    process = subprocess.Popen(args, stdin=stdin, stdout=stdout, stderr=subprocess.DEVNULL, env=env, **options)
    job = Job(process) if windows else None
    try:
        code = process.wait(timeout)
        if job:
            job.on_close(0)  # o que o Git deixa de propósito, como o fsmonitor, continua
        return code
    except BaseException:
        if job:
            job.kill()
        else:
            os.killpg(process.pid, signal.SIGKILL)
        process.kill()
        process.wait()
        raise
    finally:
        if job:
            job.close()
