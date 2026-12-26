"""Agente falso no lugar do `claude`: anota como foi chamado, emite os eventos da sessão e mexe no card. Sem modelo.

`FALSO` é a pasta com `roteiro.json`: um passo por chamada, na ordem. Cada passo pode ter `uso` (0 a 1), `escrever`,
`devolver` [estado, texto], `erro`, `esperar` (segundos) e `mudo` (morre antes de responder).
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import delivery, front_queue, work_queue
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore


def emit(**event):
    print(json.dumps(event), flush=True)


def main():
    os.fsync = lambda _: None
    folder = Path(os.environ["FALSO"])
    prompt = sys.stdin.buffer.read().decode("utf-8")
    calls = folder / "chamadas.jsonl"
    number = len(calls.read_text(encoding="utf-8").splitlines()) if calls.exists() else 0
    flag = next(name for name in ("--session-id", "--resume") if name in sys.argv)
    with calls.open("a", encoding="utf-8") as log:
        log.write(json.dumps(dict(modo=flag, conversa=sys.argv[sys.argv.index(flag) + 1], pasta=os.getcwd(), texto=prompt,
                                  args=sys.argv[1:], pid=os.getpid())) + "\n")
    script = json.loads((folder / "roteiro.json").read_text(encoding="utf-8"))
    step = script["passos"][min(number, len(script["passos"]) - 1)]
    if step.get("mudo"):
        sys.exit(1)
    emit(type="system", subtype="init")
    emit(type="assistant", message={})
    if "uso" in step:
        emit(type="rate_limit_event", rate_limit_info=dict(status="allowed", unifiedWindows=dict(
            five_hour=dict(utilization=step["uso"], resetsAt=time.time() + 3600, status="allowed"))))
    if "escrever" in step:
        Path(step["escrever"]).write_text("x", encoding="utf-8")
    time.sleep(step.get("esperar", 0))
    if "devolver" in step:
        tasks = Tasks(TaskStore(script["dados"], []), dict(machine="casa"))
        # O programa troca este arquivo ao ver a sessão começar; no Windows, só a leitura dele aguenta a troca.
        state = work_queue._read(Path(script["dados"]) / "local/desenvolvedor/tasks.json")
        task = state["atual"]["tarefa"]
        if step.get("teste"):
            delivery.define(tasks, task, test=step["teste"], paths=["feito.txt"])
        front_queue.give_back(tasks, "+Tasks", task, *step["devolver"], folder=".")
    emit(type="result", is_error="erro" in step, num_turns=1, result=step.get("erro", "Fim"))


if __name__ == "__main__":
    main()
