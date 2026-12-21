"""Monta e lê o quadro e a memória falsos com o código da versão testada, num processo vigiado."""
import json
import subprocess
import sys
from pathlib import Path

CONFIG = Path.home() / ".config/yabook/config.json"


def create(spec):
    from memory_runtime.core import Vault
    from tasks_runtime.commands import Tasks
    from tasks_runtime.store import TaskStore, scaffold
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    root = Path(config["tasks"]["root"])
    scaffold(root)
    subprocess.run(["git", "-C", str(root), "init", "-q", "-b", "main"], check=True)
    tasks, ids = Tasks(TaskStore(root), config["tasks"]), {}
    for item in spec["tarefas"]:
        fields = {k: v for k, v in item.items() if k not in ("chave", "tipo", "titulo")}
        if "pai" in fields:
            fields["pai"] = ids[fields["pai"]]
        ids[item["chave"]] = tasks.add(item["tipo"], item["titulo"], **fields)["id"]
    for command in (["add", "-A"], ["commit", "-q", "-m", "base"]):
        subprocess.run(["git", "-C", str(root), *command], check=True, capture_output=True)
    vault = Vault(config["memory_root"])
    vault.bootstrap("demo")
    changes = [dict(collection="records", id=item.pop("id"), value=item) for item in spec["registros"]]
    if not changes:
        return ids
    proposal = vault.prepare(changes, {k: "add" if k == "verdict" else "fluxo" for k in (
        "verdict", "reason", "utility", "application", "evidence_status")}, "fluxo")
    vault.apply(proposal["id"], proposal["approval_hash"])
    return ids


def read(_):
    from tasks_runtime import events, rounds
    from tasks_runtime.store import TaskStore
    root = Path(json.loads(CONFIG.read_text(encoding="utf-8"))["tasks"]["root"])
    store = TaskStore(root)
    columns = {column["id"]: column["papel"] for column in store.columns()}
    hours = [json.loads(line) for path in (root / "horas").glob("*.jsonl")
             for line in path.read_text(encoding="utf-8").splitlines() if line]
    cards = {}
    for task in store.list():
        data = task["data"]
        cards[data["id"]] = dict(data, papel=columns[data["coluna"]], texto=task["body"],
                                 rodada=rounds.latest(store, data["id"]),
                                 janelas=sum(1 for item in hours if item.get("tarefa") == data["id"]))
    moves = [dict(tarefa=e.get("tarefa"), de=columns.get(e.get("de")), para=columns.get(e.get("para")))
             for e in events.read_all(root) if e.get("acao") == "mover"]
    return dict(cards=cards, movimentos=moves)


if __name__ == "__main__":
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(dict(criar=create, ler=read)[sys.argv[1]](json.load(sys.stdin)), ensure_ascii=False))
