"""Retirar um card do plano: o plano e o card mudam juntos ou nada muda."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import fronts, subjects
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold


class WithdrawTest(unittest.TestCase):
    def test_refused_card_stays_in_the_plan(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        scaffold(Path(tmp.name) / "dados")
        store = TaskStore(Path(tmp.name) / "dados")
        tasks = Tasks(store, dict(machine="casa"))
        subjects.define(store, "Tasks")
        card = tasks.add("issue", "Antiga", issue=["dono/repo#1"], coluna="andamento")["id"]
        fronts.define(store, "+Tasks", plan=dict(frente="+Tasks", assunto="tasks", cards=[store.get(card)["data"]["numero"]]))
        path = store.path(card)  # card antigo com duas issues: gravar é recusado
        path.write_text(path.read_text(encoding="utf-8").replace("dono/repo#1", "dono/repo#1, dono/repo#2"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Uma issue por tarefa"):
            fronts.withdraw(tasks, "+Tasks", card)
        self.assertEqual([item["tarefa"] for item in fronts.find(store, "+Tasks")["cards"]], [card])


if __name__ == "__main__":
    unittest.main()
