"""Programa com prazo que vale: no fim dele, sai o processo e tudo o que ele abriu.

`subprocess.run` encerra só o primeiro processo. No Windows, o neto do `git.exe` segura a saída, e a chamada continua presa."""
import os
import signal
import subprocess
import tempfile


def kill_tree(pid):
    """Encerra o processo e os que ele abriu."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def run(command, *, timeout, cwd=None, env=None, text=None, creationflags=0):
    """Como `subprocess.run` com a saída em texto. A saída vai para arquivo, e não pipe: um neto vivo prenderia a leitura."""
    with tempfile.TemporaryFile() as given, tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        given.write((text or "").encode("utf-8"))
        given.seek(0)
        process = subprocess.Popen(command, cwd=cwd, env=env, stdin=given, stdout=output, stderr=errors,
                                   creationflags=creationflags, start_new_session=os.name != "nt")
        try:
            code = process.wait(timeout)
        except BaseException:
            kill_tree(process.pid)
            process.wait()
            raise

        def read(stream):
            stream.seek(0)
            return stream.read().decode("utf-8", "replace").replace("\r\n", "\n")
        return subprocess.CompletedProcess(command, code, read(output), read(errors))
