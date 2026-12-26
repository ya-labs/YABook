"""Squash com assunto e histórico montados pelo comando, sem o agente montar à mão (#983)."""
import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
import yabook_squash as squash

VIEW = {"number": 12, "title": " Acompanhar perguntas por destinatário ", "baseRefName": "main",
        "commits": [{"oid": "a1b2c3d4e5f6", "messageHeadline": "feat: agrupar perguntas"},
                    {"oid": "0f9e8d7c6b5a", "messageHeadline": "docs: explicar o agrupamento"}]}


class Squash(unittest.TestCase):
    def run_main(self, *argv):
        seen, captured = {}, {}

        def view(target, repo):
            seen.update(target=target, repo=repo)
            return VIEW

        def run(command):
            captured["command"] = command
            if "--body-file" in command:
                captured["body"] = Path(command[command.index("--body-file") + 1]).read_text(encoding="utf-8")
            return 0

        self.assertEqual(squash.main(list(argv), view=view, run=run), 0)
        return seen, captured

    def test_monta_assunto_e_historico(self):
        seen, captured = self.run_main("gh", "pr", "merge", "12", "--squash", "--auto", "-R", "org/app")
        self.assertEqual(seen, {"target": "12", "repo": "org/app"})
        command = captured["command"]
        self.assertEqual(command[:7], ["gh", "pr", "merge", "12", "--squash", "--auto", "-R"])
        self.assertEqual(command[command.index("--subject") + 1], "Acompanhar perguntas por destinatário (#12)")
        self.assertEqual(captured["body"], "Histórico da branch contra main:\n"
                                           "- feat: agrupar perguntas (a1b2c3d)\n"
                                           "- docs: explicar o agrupamento (0f9e8d7)\n")
        self.assertFalse(Path(command[command.index("--body-file") + 1]).exists())  # arquivo temporário apagado

    def test_sem_squash_ou_com_mensagem_propria_repassa(self):
        for argv in (("gh", "pr", "merge", "12", "--merge"), ("gh", "pr", "merge", "12", "--squash", "-t", "X")):
            seen, captured = self.run_main(*argv)
            self.assertEqual(seen, {})
            self.assertEqual(captured["command"], list(argv))

    def test_simular_nao_integra(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = squash.main(["gh", "pr", "merge", "--squash", "--simular"], view=lambda target, repo: VIEW,
                               run=lambda command: self.fail("simulação integrou"))
        self.assertEqual(code, 0)
        self.assertIn("--subject", output.getvalue())
        self.assertIn("- feat: agrupar perguntas (a1b2c3d)", output.getvalue())

    def test_recusa_outro_comando(self):
        self.assertEqual(squash.main(["gh", "pr", "view", "12"], view=None, run=None), 2)

    def test_hook_reconhece_o_merge_na_linha(self):
        # O card avança pelo `gh pr merge` da linha: se o padrão do hook mudar, o uso documentado quebra.
        line = "python skills/yabook/scripts/yabook_squash.py gh pr merge 12 --squash --auto"
        found = hook.PR_MERGE.search(line)
        self.assertEqual(found.group(1), "12")
        self.assertRegex(line[found.start():], r"[^;&|\n]*\s--auto\b")


if __name__ == "__main__":
    unittest.main()
