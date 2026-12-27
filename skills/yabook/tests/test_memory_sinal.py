import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import yabook_hook as hook
from memory_runtime import action_clue, sinal
from test_memory_action_clue import EntregarTest


class SinalTest(unittest.TestCase):
    """Histórico de entrega e de sinal por registro, que o giro do log do hook não apaga."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def test_case_is_a_record_in_a_conversation(self):
        for conversation in ("c1", "c1", "c2"):
            sinal.record(self.folder, "claude", conversation, "chegou", "pedido", ["a", "b"])
        sinal.record(self.folder, "claude", "c1", "sinal", "citado", ["a"])
        sinal.record(self.folder, "claude", "c1", "sinal", "refez", ["a"])
        found = sinal.summary(self.folder)
        self.assertEqual((found["chegou"], found["casos_com_sinal"], found["faltam"]), (4, 1, sinal.CASES - 1))
        self.assertEqual(found["registros"][0], dict(id="a", chegou=2, com_sinal=1, sinais=dict(citado=1, refez=1), marca=None))

    def test_months_add_up_and_cut_line_is_skipped(self):
        row = dict(dia="2026-11-30", host="claude", conversa="c0", chegou="pedido", ids=["a"])
        (self.folder / "memoria-sinal-2026-11.jsonl").write_text(json.dumps(row) + '\n{"dia": "2026', encoding="utf-8")
        sinal.record(self.folder, "claude", "c1", "chegou", "pedido", ["a"])
        found = sinal.summary(self.folder)
        self.assertEqual((found["dias"], found["desde"], found["chegou"]), (2, "2026-11-30", 2))

    def test_bad_mark_is_shown_and_is_not_help(self):
        sinal.record(self.folder, "claude", "c1", "chegou", "pedido", ["a"])
        found = sinal.summary(self.folder, marks=dict(a=dict(marca="errado")))
        self.assertEqual((found["casos_com_sinal"], found["registros"][0]["marca"]), (0, "errado"))

    def test_processes_at_the_same_time_lose_no_line(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from memory_runtime import sinal; sinal.WAIT = 30\n"
                "for n in range(60): sinal.record(sys.argv[2], 'claude', 'c', 'chegou', 'pedido', [str(n)])")
        running = [subprocess.Popen([sys.executable, "-c", code, str(SCRIPTS), str(self.folder)])
                   for _ in range(3)]
        self.assertEqual([process.wait(60) for process in running], [0, 0, 0])
        self.assertEqual(len(list(sinal.rows(self.folder))), 180)

    def test_empty_or_missing_folder(self):
        sinal.record(self.folder / "nao-existe", "claude", "c", "chegou", "pedido", ["a"])
        self.assertEqual(sinal.summary(self.folder)["desde"], None)


class RefezTest(unittest.TestCase):
    def test_only_the_same_document_or_the_edit_of_what_was_created(self):
        doc = action_clue.targets_of("", ["README.md"], "C:/repo")[0]
        waiting = [[*doc, ["d"]], ["abrir-pr", "", ["p"]], ["criar-issue", "", ["i"]], ["criar-card", "", ["c"]]]
        redone = lambda command="", files=(): [item[2][0] for item in action_clue.redone(waiting, command, files, "C:/repo")]
        self.assertEqual(redone(files=["C:/repo/README.md"]), ["d"])
        self.assertEqual(redone("echo x > README.md"), ["d"])
        self.assertEqual(redone(files=["C:/outro/README.md"]), [])
        self.assertEqual(redone("gh pr edit 3 --title x"), ["p"])
        self.assertEqual(redone("gh issue edit 3 --title x"), ["i"])
        self.assertEqual(redone("python yabook_tasks.py edit @3 --titulo x"), ["c"])
        self.assertEqual(redone("gh pr create --fill; gh pr view 3; python yabook_tasks.py show @3"), [])


class HookTest(EntregarTest):
    """Reusa a montagem do hook; os testes herdados conferem que a entrega continua igual."""

    def kinds(self):
        return [(kind, ids) for _, _, _, kind, ids in sinal.rows(self.config)]

    def test_delivery_and_return_are_recorded_once_without_text(self):
        self.record("r-pr")
        self.use(); self.use(command="gh pr edit 3 --title x"); self.use(command="gh pr edit 3 --title y")
        self.assertEqual(self.kinds(), [("acao", ["r-pr"]), ("refez", ["r-pr"])])
        written = "".join(path.read_text(encoding="utf-8") for path in self.config.glob("memoria-sinal-*"))
        self.assertNotIn("Texto", written); self.assertNotIn("Regra", written)

    def test_return_in_another_turn_does_not_count(self):
        self.record("r-pr")
        self.use()
        hook.run(dict(hook_event_name="Stop", session_id="s1", cwd=str(self.repo), last_assistant_message="fim"))
        self.use(command="gh pr edit 3 --title x")
        self.assertEqual(self.kinds(), [("acao", ["r-pr"])])

    def test_interrupted_turn_does_not_leak_to_the_next(self):
        self.record("r-pr")
        self.use()
        hook.run(dict(hook_event_name="UserPromptSubmit", session_id="s1", cwd=str(self.repo), prompt="ok"))
        self.use(command="gh pr edit 3 --title x")
        self.assertEqual(self.kinds(), [("acao", ["r-pr"])])

    def test_action_signal_is_not_a_delivery_by_action(self):
        state = dict(memory_injected=[dict(id="r-a", title="", terms=["a.py", "b.py"])], turno_acoes=["a.py", "b.py"])
        session = type("Sessao", (), dict(path=Path("s1.json"), save=lambda self, state: None))()
        hook.record_stats("MemoriaAcao", 0, ids=["r-b"])
        hook.mark_memory_use(state, session, dict(last_assistant_message="fim"))
        found = sinal.summary(self.config)
        self.assertEqual((found["por_caminho"], found["por_sinal"]), (dict(acao=1), dict(acao=1)))

    def test_solution_of_an_error_counts_in_each_conversation(self):
        with patch("memory_runtime.errors.on_failure", return_value=("solução", dict(ids=["r-erro"]))):
            for session in ("s1", "s2"):
                hook.SESSION["id"] = ""  # cada hook é um processo novo
                hook.run(dict(hook_event_name="PostToolUseFailure", session_id=session, cwd=str(self.repo)))
        found = sinal.summary(self.config)
        self.assertEqual((found["chegou"], found["por_caminho"]), (2, dict(erro=2)))

    def test_signal_of_the_answer_and_log_rotation(self):
        state = dict(memory_injected=[dict(id="r-a", title="", terms=[]), dict(id="r-b", title="", terms=[])])
        session = type("Sessao", (), dict(path=Path("s1.json"), save=lambda self, state: None))()
        hook.record_stats("UserPromptSubmit", 0, ids=["r-a", "r-b"])
        hook.mark_memory_use(state, session, dict(last_assistant_message="segui r-a"))
        for name in ("hook-stats.jsonl", "hook-stats.jsonl.1"):
            (self.config / name).unlink(missing_ok=True)
        self.assertEqual(self.kinds(), [("pedido", ["r-a", "r-b"]), ("citado", ["r-a"])])


del EntregarTest  # senão o unittest roda a classe importada outra vez

if __name__ == "__main__":
    unittest.main()
