"""Renomeia uma conversa do Codex pelo método oficial `thread/name/set` do app-server (#695).

Uso: codex_title.py <threadId> <nome>. O hook roda em segundo plano: subir o app-server leva cerca de 1 s.
"""
import json
import shutil
import subprocess
import sys
import threading

TIMEOUT = 20


def rename(thread, name, executable=None):
    executable = executable or shutil.which("codex")
    if not executable:
        return False
    process = subprocess.Popen([executable, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    timer = threading.Timer(TIMEOUT, process.kill)
    timer.start()
    try:
        def send(message):
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()

        def wait(request_id):
            for line in process.stdout:
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict) and item.get("id") == request_id:
                    return item
            return {}

        send(dict(id=1, method="initialize", params=dict(clientInfo=dict(name="yabook", title="YABook", version="1"))))
        if "result" not in wait(1):
            return False
        send(dict(method="initialized"))
        send(dict(id=2, method="thread/name/set", params=dict(threadId=thread, name=name)))
        return "result" in wait(2)
    finally:
        timer.cancel()
        try:
            process.stdin.close()
        except OSError:
            pass
        process.kill()


if __name__ == "__main__":
    sys.exit(0 if len(sys.argv) == 3 and rename(sys.argv[1], sys.argv[2]) else 1)
