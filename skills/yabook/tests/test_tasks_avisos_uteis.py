"""Avisos que ajudam e erro que já traz o comando certo (#991)."""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "scripts"), str(Path(__file__).resolve().parent)]

import yabook_hook as hook  # noqa: E402
import yabook_tasks as cli  # noqa: E402
from tasks_runtime import events, memory_links  # noqa: E402
import test_tasks_issueflow as base  # noqa: E402


class UsefulNoticeTest(unittest.TestCase):
    setUp = base.IssueFlowTest.setUp
    tearDown = base.IssueFlowTest.tearDown

    def test_a_memory_link_is_not_an_action_of_the_person(self):
        with patch.object(memory_links, "entries", return_value={"kn-a"}):
            memory_links.update(self.store, str(self.base), "issue-agenda", "kn-a", "vincular",
                                self.store.get("issue-agenda")["revision"], deliberate=False)
        self.assertEqual(events.pending(self.root), [])

    def test_only_the_link_made_on_the_board_is_an_action_of_the_person(self):
        def link(memory, **origin):
            with patch.object(memory_links, "entries", return_value={memory}):
                current = self.store.get("issue-agenda")
                memory_links.update(self.store, str(self.base), "issue-agenda", memory, "vincular", current["revision"], **origin)
            return len(events.pending(self.root))

        self.assertEqual((link("kn-a", origem="agente"), link("kn-b")), (0, 1))

    def test_a_bare_number_suggests_the_card(self):
        number = self.store.get("issue-agenda")["data"]["numero"]
        with self.assertRaisesRegex(KeyError, "Repita com @%d" % number):
            self.store.resolve(str(number))

    def test_a_number_that_is_also_another_cards_issue_asks_which_one(self):
        card = self.tasks.add("tarefa", "Outro assunto")["id"]
        number = self.store.get(card)["data"]["numero"]
        other = self.tasks.add("issue", "O pedido", issue=["Org/App#%d" % number])["id"]
        config = self.base / "start.json"
        config.write_text(json.dumps(dict(tasks=self.cfg)), encoding="utf-8")

        def start(identifier):
            return cli.run(cli.parse(["--config", str(config), "start", identifier]))

        with self.assertRaises(ValueError) as refused:
            start(str(number))
        for text in ("Outro assunto", "O pedido", "start @%d" % number, other):
            self.assertIn(text, str(refused.exception))
        self.assertEqual(start("@%d" % number)["id"], card)  # com arroba é o card, sem pergunta

    def test_a_leftover_argument_shows_that_command_and_the_right_form(self):
        with contextlib.redirect_stderr(io.StringIO()) as shown, self.assertRaises(SystemExit):
            cli.parse(["add", "--tipo", "tarefa", "--titulo", "x", "Meu título"])
        self.assertIn('--titulo "Meu título"', shown.getvalue())
        self.assertNotIn("init-plan", shown.getvalue())

    def test_only_a_command_that_runs_start_is_checked(self):
        real = '"C:/p/python.exe" "C:/s/yabook_tasks.py" --config "C:/c/config.json" start @1'
        self.assertTrue(hook.RUNS_START.search(real))
        self.assertIsNone(hook.RUNS_START.search("grep -n start notas.md; cat scripts/yabook_tasks.py"))
        self.assertIsNone(hook.RUNS_START.search("python medir.py --alvo yabook_tasks.py # conta os start"))


if __name__ == "__main__":
    unittest.main()
