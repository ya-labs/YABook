import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime.batch import Capture
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV


class PersonalCascadeTest(unittest.TestCase):
    """#577: mudar `pessoal` numa tarefa leva o mesmo valor a filhos, netos e demais descendentes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, GIT_ENV); self.env.start(); self.addCleanup(self.env.stop)
        root = Path(self.tmp.name) / "dados"
        scaffold(root)
        self.cfg = dict(root=str(root), machine="trabalho")
        self.store = TaskStore(root)
        self.tasks = Tasks(self.store, self.cfg)
        self.epic = self.tasks.add("issue", "Épico", nivel="epico", issue=["org/app#1"])["id"]
        self.story = self.tasks.add("issue", "História", nivel="historia", pai=self.epic)["id"]
        self.task = self.tasks.add("tarefa", "Tarefa", nivel="tarefa", pai=self.story)["id"]
        self.other = self.tasks.add("tarefa", "Fora da árvore")["id"]

    def marks(self):
        return [self.store.get(i)["data"].get("pessoal") for i in (self.epic, self.story, self.task, self.other)]

    def test_marking_reaches_children_and_grandchildren(self):
        result = self.tasks.edit(self.epic, dict(pessoal=False))
        self.assertEqual(self.marks(), [False, False, False, None])
        self.assertEqual(result["pessoal_descendentes"], [self.story, self.task])
        self.assertIn("Pessoal: não, herdado de", self.store.get(self.task)["body"])

    def test_unset_returns_descendants_to_calculation(self):
        self.tasks.edit(self.epic, dict(pessoal=True))
        self.tasks.edit(self.epic, unset=["pessoal"])
        self.assertEqual(self.marks(), [None, None, None, None])
        self.assertIn("Pessoal volta ao cálculo", self.store.get(self.story)["body"])

    def test_descendants_with_the_same_value_are_not_rewritten(self):
        self.tasks.edit(self.task, dict(pessoal=True))
        before = self.store.get(self.task)["revision"]
        result = self.tasks.edit(self.epic, dict(pessoal=True))
        self.assertEqual(result["pessoal_descendentes"], [self.story])
        self.assertEqual(self.store.get(self.task)["revision"], before)

    def test_editing_a_middle_node_leaves_the_ancestor(self):
        self.tasks.edit(self.story, dict(pessoal=False))
        self.assertEqual(self.marks(), [None, False, False, None])

    def test_capture_change_also_propagates(self):
        capture = Capture(self.store, self.cfg)
        result = capture.apply(dict(itens=[dict(tipo="issue", titulo="Épico", issue="org/app#1", pessoal=False)]))
        self.assertEqual(self.marks(), [False, False, False, None])
        self.assertEqual(result["atualizadas"], [self.epic, self.story, self.task])


if __name__ == "__main__":
    unittest.main()
