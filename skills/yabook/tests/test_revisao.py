"""Desfecho dos apontamentos de revisão e nota do Revisor (#1049)."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_revisao as revisao

AGORA = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)


class RevisaoTest(unittest.TestCase):
    def setUp(self):
        self.pasta = tempfile.TemporaryDirectory()
        self.addCleanup(self.pasta.cleanup)
        self.log = Path(self.pasta.name) / "revisao.jsonl"

    def anotar(self, pr, item, gravidade, desfecho, prova=None, dias_atras=0):
        revisao.anotar(self.log, pr, item, gravidade, desfecho, prova, agora=AGORA - timedelta(days=dias_atras))

    def test_log_fica_ao_lado_do_config_e_aceita_arquivo(self):
        with patch.dict(os.environ, {"YABOOK_CONFIG": str(Path(self.pasta.name) / "config.json")}):
            os.environ.pop("YABOOK_REVISAO", None)
            self.assertEqual(revisao.log_path(), Path(self.pasta.name) / "revisao.jsonl")
            self.assertEqual(revisao.log_path("x.jsonl"), Path("x.jsonl"))
        with patch.dict(os.environ, {"YABOOK_REVISAO": str(self.log)}):
            self.assertEqual(revisao.log_path(), self.log)

    def test_grava_so_os_campos(self):
        revisao.anotar(self.log, 7, 1, "grave", "confirmado", "teste", "abc123", agora=AGORA)
        revisao.anotar(self.log, 7, 2, "menor", "falso", agora=AGORA)
        linhas = [json.loads(raw) for raw in self.log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(linhas[0], {"data": "2026-12-27T12:00:00+00:00", "pr": 7, "item": 1, "gravidade": "grave",
                                     "desfecho": "confirmado", "prova": "teste", "sha": "abc123"})
        self.assertEqual(set(linhas[1]), {"data", "pr", "item", "gravidade", "desfecho"})

    def test_formula(self):
        self.anotar(1, 1, "grave", "confirmado", "teste")
        self.anotar(1, 2, "menor", "confirmado", "conserto")
        self.anotar(1, 3, "estilo", "confirmado")
        self.anotar(1, 4, "menor", "falso")
        self.anotar(1, 5, "grave", "confirmado", "depois")
        self.anotar(1, 6, "grave", "sem-prova")
        total = revisao.somar(revisao.ler(self.log, agora=AGORA))
        self.assertEqual(total["nota"], round(4 + 0.5 - 0.3 - 5, 2))
        self.assertEqual((total["grave"], total["menor"], total["estilo"], total["falso"], total["passou"],
                          total["sem-prova"]), (1, 1, 1, 1, 1, 1))

    def test_nota_por_pr_janela_e_reanotacao(self):
        self.anotar(10, 1, "grave", "confirmado", "teste")
        self.anotar(10, 2, "menor", "sem-prova")
        self.anotar(11, 1, "menor", "confirmado")
        self.anotar(11, 1, "menor", "falso")  # a última anotação do item vale
        self.anotar(12, 1, "grave", "confirmado", dias_atras=40)
        saida = revisao.nota(self.log, 30, agora=AGORA)
        self.assertIn("PR #10: nota 4 ·", saida)
        self.assertIn("PR #11: nota -0,3 ·", saida)
        self.assertNotIn("PR #12", saida)
        self.assertIn("Total (2 PRs, 30 dias): nota 3,7 ·", saida)
        self.assertIn("1 apontamento(s) sem prova não entram na nota.", saida)
        self.assertNotIn("PR #10", revisao.nota(self.log, 30, pr=11, agora=AGORA))
        self.assertIn("PR #12", revisao.nota(self.log, 60, agora=AGORA))
        self.assertEqual(revisao.nota(self.log.with_name("vazio.jsonl")), "Nenhum apontamento anotado no período.")

    def test_cli(self):
        with redirect_stdout(io.StringIO()) as out:
            revisao.main(["--arquivo", str(self.log), "anotar", "--pr", "3", "--item", "1", "--gravidade", "grave",
                          "--desfecho", "confirmado", "--prova", "conserto", "--sha", "f00"])
            revisao.main(["--arquivo", str(self.log), "nota", "--pr", "3"])
        self.assertIn("PR #3: nota 4", out.getvalue())
        with redirect_stdout(io.StringIO()), patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            revisao.main(["--arquivo", str(self.log), "anotar", "--pr", "3", "--item", "2", "--gravidade", "menor",
                          "--desfecho", "confirmado", "--prova", "depois"])


if __name__ == "__main__":
    unittest.main()
