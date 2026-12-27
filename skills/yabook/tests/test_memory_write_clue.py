import json
import unittest
from unittest.mock import patch

from test_memory_action_clue import ContratoTest, EntregarTest, LoteError, hook
from memory_runtime import action_clue
from memory_runtime.core import read_json, write_json


class GravouTest(unittest.TestCase):
    def test_what_counts_as_writing_a_file(self):
        for command in ("echo x > docs/a.md", "cat > a.py <<'E'\nx\nE", "echo x | tee -a a.txt", "sed -i 's/a/b/' a.md",
                        "Set-Content -Path a.json -Value x", "python - <<'E'\nPath('a.md').write_text('x')\nE",
                        "python -c \"open('a.json', 'w').write('x')\"", "cd x && LANG=C sort a > b.csv",
                        "python3 - <<'E'\nopen(os.path.join(d, 'a.md'), 'w')\nE", "python -c \"Path(p).open('w')\"",
                        "py -c \"open(p, mode='w')\"", "sed -Ei 's/a/b/' a.md", "sed --in-place=.bak 's/a/b/' a.md"):
            self.assertTrue(action_clue.wrote(command, False), command)
        self.assertTrue(action_clue.wrote("", True))

    def test_what_does_not_count(self):
        for command in ("ls 2>&1", "git log > /dev/null", "dir > $null", "python x.py > saida.log 2>&1", "sed -n 1,5p a.md",
                        "cat a.md | head > \"$T\"", "python -c \"open('a.json').read()\"", "echo 'x > a.md'", "test 3 -gt 2",
                        "git commit -m \"a -> b.md\"",
                        "grep -n \"open(p, 'w')\" a.py", "grep -rn '.write_text(' src"):
            self.assertFalse(action_clue.wrote(command, False), command)

    def test_the_line_has_only_the_first_sentence(self):
        entry = dict(id="r", content="Cite com link: [Sobre](C:/pasta/sobre-mim.md). Nunca entre crases.")
        self.assertEqual(action_clue.reminder([entry]),
                         "Memória YABook, para a sua resposta: Cite com link: [Sobre](C:/pasta/sobre-mim.md). (id r)")
        self.assertLess(len(action_clue.reminder([dict(entry, content="palavra " * 200)])), 700)

    def test_the_sentence_does_not_end_at_an_abbreviation_a_number_or_inside_a_link(self):
        for first in ("Use link, ex. [a](C:/x.md), e não crases.", "Cite o arquivo, p. ex. Sobre mim.", "Siga o art. 5 do guia.",
                      "1. Cite com link.", "Use [Meu arquivo. Versão 2](C:/a b.md).", "**Cite com link.**"):
            line = action_clue.reminder([dict(id="r", content=first + " Outra frase.")])
            self.assertIn(": " + first + " (id r)", line)


class HookTest(EntregarTest):
    """Os testes herdados conferem que as outras ações continuam iguais."""

    def write(self, **event):
        return self.use(tool="Write", file_path=str(self.repo / "a.py"), content="x", **event)

    def prompt(self, session="s1"):
        hook.run(dict(hook_event_name="UserPromptSubmit", session_id=session, cwd=str(self.repo), prompt="ok"))

    def test_once_per_turn_and_again_in_the_next(self):
        self.record("r-link", actions=[], remind_on=["gravar-arquivo"])
        self.assertEqual(self.use(command="ls"), "")
        self.assertIn("(id r-link)", self.write())
        self.assertEqual((self.write(), self.use(command="echo x > b.md")), ("", ""))
        self.prompt()
        self.assertIn("(id r-link)", self.use(command="echo x > b.md"))
        self.assertEqual([(row["acoes"], row["ids"]) for row in self.rows()], [(["gravar-arquivo"], ["r-link"])] * 2)
        self.assertTrue(all(row["sessao"] and row["ts"] for row in self.rows()))
        self.assertNotIn("Texto", json.dumps(self.rows()))

    def test_comes_back_even_if_delivered_at_the_opening(self):
        self.record("r-link", actions=["escrever-readme"], remind_on=["gravar-arquivo"])
        text = self.use(tool="Write", file_path=str(self.repo / "README.md"), content="x")
        self.assertEqual(text.count("(id r-link)"), 2)  # a ação própria e a da resposta
        self.prompt()
        self.assertEqual(self.use(tool="Write", file_path=str(self.repo / "README.md"), content="x").count("(id r-link)"), 1)

    def test_comes_back_after_compaction_in_the_same_turn(self):
        self.record("r-link", actions=[], remind_on=["gravar-arquivo"])
        self.assertIn("(id r-link)", self.write())
        hook.run(dict(hook_event_name="SessionStart", session_id="s1", cwd=str(self.repo), source="compact"))
        self.assertIn("(id r-link)", self.write())

    def test_subagent_and_failed_tool_do_not_spend_it(self):
        self.record("r-link", actions=[], remind_on=["gravar-arquivo"])
        event = dict(hook_event_name="PostToolUse", session_id="s1", cwd=str(self.repo), tool_name="Write", agent_id="a1",
                     tool_input=dict(file_path=str(self.repo / "a.py"), content="x"), tool_response={})
        self.assertEqual(hook.run(event), {})
        self.assertEqual(self.write(response=dict(is_error=True)), "")
        self.assertIn("(id r-link)", self.write())

    def test_without_a_marked_record_nothing_changes_and_the_memory_is_read_once(self):
        self.record("r-pr")
        with patch.object(action_clue, "find", wraps=action_clue.find) as find:
            self.assertEqual((self.write(), self.write()), ("", ""))
        self.assertEqual(find.call_count, 1)
        self.assertEqual(self.rows(), [])


class ContratoNovoTest(ContratoTest):
    def lot_with(self, **fields):
        lot = self.lot(["abrir-pr"]); lot["changes"][0]["value"].update(fields)
        return lot["changes"], lot["assessment"], "teste"

    def test_the_moment_is_checked_when_written(self):
        self.assertTrue(self.vault.prepare(*self.lot_with(remind_on=["gravar-arquivo"]), dry_run=True)["id"])
        for value in (["outro"], "gravar-arquivo"):
            with self.assertRaises(LoteError):
                self.vault.prepare(*self.lot_with(remind_on=value))

    def test_value_of_a_newer_version_does_not_stop_the_memory(self):
        proposal = self.vault.prepare(*self.lot_with())
        self.vault.apply(proposal["id"], proposal["approval_hash"])
        path = self.vault.root / "records" / "kn-a.json"
        write_json(path, dict(read_json(path), actions=["acao-nova"], remind_on=["momento-novo"]))
        self.vault.validate(self.vault.snapshot())
        self.assertEqual(action_clue._declared(read_json(path)), [])
        changes = self.lot_with(actions=["acao-nova", "abrir-pr"], remind_on=["momento-novo"])  # edição que mantém o que não conhece
        self.assertTrue(self.vault.prepare(*changes, dry_run=True)["id"])


del ContratoTest, EntregarTest  # senão o unittest roda as classes importadas outra vez

if __name__ == "__main__":
    unittest.main()
