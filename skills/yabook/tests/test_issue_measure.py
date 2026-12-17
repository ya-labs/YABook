import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import issueflow, metrics, panel


class IssueMeasureTest(unittest.TestCase):
    """Issues com e sem ## Como medir entram nas contagens."""

    def test_measure_is_read_from_the_create_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = "## Resumo rápido\n\n- Tarefa: x\n\n## Escopo\n\n- y\n\n## Critérios de aceite\n\n- z\n"
            Path(tmp, "sem.md").write_text(base, encoding="utf-8")
            Path(tmp, "com.md").write_text(base + "\n## Como medir\n\n% de lembretes concluídos.\n", encoding="utf-8")
            Path(tmp, "vazio.md").write_text(base + "\n## Como medir\n\n", encoding="utf-8")
            measure = issueflow.issue_create_measure
            self.assertEqual(measure(["gh", "issue", "create", "--title", "T", "--body-file", "com.md", "--label", "feature"], tmp),
                             dict(correcao=False, medir=True))
            self.assertEqual(measure(["gh", "issue", "create", "-t", "T", "-F", "vazio.md"], tmp),
                             dict(correcao=False, medir=False))
            self.assertEqual(measure(["gh", "issue", "create", "--body-file", "sem.md", "--label=bug,backend"], tmp),
                             dict(correcao=True, medir=False))
            self.assertIsNone(measure(["gh", "issue", "create", "--title", "T", "--body-file", "inexistente.md"], tmp))
            self.assertIsNone(measure(["gh", "issue", "create", "--title", "T"], tmp))
            self.assertEqual(measure(["gh", "issue", "create", "--body", base, "-l", "Bug"], tmp),
                             dict(correcao=True, medir=False))

    def test_created_issue_measurement_presence_is_counted_in_the_summary_and_panel(self):
        records = [dict(event="IssueCriada", medir=True, correcao=False), dict(event="IssueCriada", medir=False, correcao=False),
                   dict(event="IssueCriada", medir=False, correcao=True), dict(event="IssueCriada", medir=True, correcao=False)]
        hook, _, _ = metrics._hook(records)
        self.assertEqual(hook["issues"], {"com_medir": 2, "sem_medir": 1, "correcao": 1})
        data = panel.build([dict(dia="2026-12-12", maquina="casa", hook=hook)])
        self.assertEqual(data["plugin"]["issues"], dict(com_medir=2, sem_medir=1, correcao=1, taxa_medir=0.67))
        self.assertIn("2 com Como medir, 1 sem, 1 correções", panel.render(data))


if __name__ == "__main__":
    unittest.main()
