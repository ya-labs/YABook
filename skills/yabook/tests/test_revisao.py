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

    def anotar(self, pr, item, gravidade, desfecho, prova=None, dias_atras=0, substituir=False):
        revisao.anotar(self.log, pr, item, gravidade, desfecho, prova, substituir=substituir,
                       agora=AGORA - timedelta(days=dias_atras))

    def cli(self, *args):
        with redirect_stdout(io.StringIO()) as out, patch("sys.stderr", io.StringIO()):
            revisao.main(["--arquivo", str(self.log), *args])
        return out.getvalue()

    def test_log_fica_ao_lado_do_config_e_aceita_arquivo(self):
        with patch.dict(os.environ, {"YABOOK_CONFIG": str(Path(self.pasta.name) / "config.json")}):
            os.environ.pop("YABOOK_REVISAO", None)
            self.assertEqual(revisao.log_path(), Path(self.pasta.name) / "revisao.jsonl")
            self.assertEqual(revisao.log_path("x.jsonl"), Path("x.jsonl"))
        with patch.dict(os.environ, {"YABOOK_REVISAO": str(self.log)}):
            self.assertEqual(revisao.log_path(), self.log)
            self.assertEqual(revisao.log_path("outro.jsonl"), Path("outro.jsonl"))  # --arquivo vence a variável

    def test_grava_so_os_campos(self):
        revisao.anotar(self.log, 7, 1, "grave", "confirmado", "teste", "abc1234", agora=AGORA)
        revisao.anotar(self.log, 7, 2, "menor", "falso", agora=AGORA)
        linhas = [json.loads(raw) for raw in self.log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(linhas[0], {"data": "2026-12-27T12:00:00+00:00", "pr": 7, "item": 1, "gravidade": "grave",
                                     "desfecho": "confirmado", "prova": "teste", "sha": "abc1234"})
        self.assertEqual(set(linhas[1]), {"data", "pr", "item", "gravidade", "desfecho"})

    def test_formula(self):
        self.anotar(1, 1, "grave", "confirmado", "teste")
        self.anotar(1, 2, "menor", "confirmado", "conserto")
        self.anotar(1, 3, "estilo", "confirmado")
        self.anotar(1, 4, "menor", "falso")
        self.anotar(1, 5, "grave", "passou", "depois")
        self.anotar(1, 6, "grave", "sem-prova")
        total = revisao.somar(revisao.ler(self.log, agora=AGORA))
        self.assertEqual(total["nota"], round(4 + 0.5 - 0.3 - 5, 2))
        self.assertEqual((total["grave"], total["menor"], total["estilo"], total["falso"], total["passou"],
                          total["sem-prova"]), (1, 1, 1, 1, 1, 1))

    def test_nota_por_pr_janela_e_reanotacao(self):
        self.anotar(10, 1, "grave", "confirmado", "teste")
        self.anotar(10, 2, "menor", "sem-prova")
        self.anotar(11, 1, "menor", "confirmado")
        self.anotar(11, 1, "menor", "falso", substituir=True)  # a última anotação do item vale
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
        self.cli("anotar", "--pr", "3", "--item", "1", "--gravidade", "grave", "--desfecho", "confirmado",
                 "--prova", "conserto", "--sha", "f00ba12")
        self.assertIn("PR #3: nota 4", self.cli("nota", "--pr", "3"))
        self.assertIn("Total (1 PRs, tudo)", self.cli("nota", "--tudo"))
        for dias in ("0", "-1", "x"):
            with self.subTest(dias=dias), self.assertRaises(SystemExit):
                self.cli("nota", "--dias", dias)

    def test_cli_recusado_nao_grava(self):
        recusados = (["--pr", "0", "--item", "1", "--gravidade", "grave", "--desfecho", "confirmado"],
                     ["--pr", "1", "--item", "0", "--gravidade", "grave", "--desfecho", "confirmado"],
                     ["--pr", "1", "--item", "1", "--gravidade", "grave", "--desfecho", "confirmado", "--sha", "xyz1234"],
                     ["--pr", "1", "--item", "1", "--gravidade", "grave", "--desfecho", "confirmado", "--sha", "abc"],
                     ["--pr", "1", "--item", "1", "--gravidade", "menor", "--desfecho", "falso", "--prova", "teste"],
                     ["--pr", "1", "--item", "1", "--gravidade", "menor", "--desfecho", "sem-prova", "--prova", "depois"],
                     ["--pr", "1", "--item", "1", "--gravidade", "menor", "--desfecho", "passou"])
        for args in recusados:
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.cli("anotar", *args)
        self.assertFalse(self.log.exists())
        with self.assertRaises(ValueError):
            revisao.anotar(self.log, "1", 1, "grave", "confirmado")
        self.assertFalse(self.log.exists())

    def test_reanotar_com_outro_desfecho_exige_substituir(self):
        self.anotar(5, 1, "grave", "confirmado", dias_atras=2)
        self.anotar(5, 1, "grave", "confirmado", "teste", dias_atras=1)  # mesmo desfecho, outro horário
        antes = self.log.read_text(encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.cli("anotar", "--pr", "5", "--item", "1", "--gravidade", "grave", "--desfecho", "falso")
        self.assertEqual(self.log.read_text(encoding="utf-8"), antes)
        self.cli("anotar", "--pr", "5", "--item", "1", "--gravidade", "grave", "--desfecho", "falso", "--substituir")
        self.assertEqual([linha["desfecho"] for linha in revisao.ler(self.log)], ["falso"])

    def test_reanotar_com_outra_gravidade_exige_substituir(self):
        self.anotar(4, 1, "menor", "confirmado")
        with self.assertRaises(ValueError):
            self.anotar(4, 1, "grave", "confirmado")
        self.assertEqual(len(self.log.read_text(encoding="utf-8").splitlines()), 1)
        self.anotar(4, 1, "grave", "confirmado", substituir=True)
        self.assertEqual([linha["gravidade"] for linha in revisao.ler(self.log)], ["grave"])

    def test_prova_depois_so_com_passou(self):
        for gravidade, desfecho in (("grave", "confirmado"), ("menor", "confirmado"), ("estilo", "confirmado")):
            with self.subTest(desfecho=desfecho, gravidade=gravidade), self.assertRaises(ValueError):
                revisao.validar(1, 1, gravidade, desfecho, "depois")
        with self.assertRaises(SystemExit):
            self.cli("anotar", "--pr", "1", "--item", "1", "--gravidade", "grave", "--desfecho", "confirmado",
                     "--prova", "depois")
        self.assertFalse(self.log.exists())
        revisao.validar(1, 1, "grave", "passou", "depois")

    def test_substituicao_antes_da_janela(self):
        self.anotar(6, 1, "grave", "confirmado", dias_atras=1)
        self.anotar(6, 1, "grave", "falso", dias_atras=0, substituir=True)
        self.anotar(7, 1, "grave", "confirmado", dias_atras=40)
        self.anotar(7, 1, "grave", "falso", dias_atras=1, substituir=True)  # a antiga, fora da janela, não volta
        self.anotar(8, 1, "menor", "confirmado", dias_atras=1)
        self.anotar(8, 1, "menor", "falso", dias_atras=40, substituir=True)  # a última sai da janela e leva o item
        self.assertEqual(sorted((l["pr"], l["desfecho"]) for l in revisao.ler(self.log, 30, agora=AGORA)),
                         [(6, "falso"), (7, "falso")])

    def test_passou_so_para_grave(self):
        self.anotar(9, 1, "grave", "passou")
        self.assertEqual(revisao.somar(revisao.ler(self.log, agora=AGORA))["nota"], -5)
        with self.assertRaises(ValueError):
            self.anotar(9, 2, "menor", "passou")

    def test_veredito_a_mao_nao_muda_a_nota(self):
        self.anotar(1, 1, "grave", "confirmado")
        antes, sha = revisao.nota(self.log, agora=AGORA), "a1" * 20
        base = ("veredito", "--pr", "1", "--sha", sha.upper(), "--resultado")
        self.cli(*base, "passou", "--barram", "0")
        self.cli(*base, "passou", "--barram", "0")  # o mesmo valor pode
        for errado in (("barrou", "--barram", "2"), ("passou", "--barram", "1", "--substituir"), ("barrou", "--barram", "0", "--substituir")):
            with self.subTest(errado), self.assertRaises(SystemExit):
                self.cli(*base, *errado)
        with self.assertRaises(SystemExit):
            self.cli("veredito", "--pr", "1", "--sha", "a1b2c3d", "--resultado", "passou", "--barram", "0")
        self.cli(*base, "barrou", "--barram", "2", "--substituir")
        linhas = [json.loads(raw) for raw in self.log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual({key: linhas[-1][key] for key in linhas[-1] if key != "data"},
                         {"pr": 1, "sha": sha, "resultado": "barrou", "barram": 2, "origem": "mao"})
        self.assertEqual(len(linhas), 4)
        self.assertEqual(revisao.nota(self.log, agora=AGORA), antes)

    def test_linha_cortada_e_linhas_invalidas(self):
        self.log.write_text('{"data": "2026-12-27T10:00:00+00:00", "pr": 1, "item": 1, "gravidade": "gr'
                            .replace("\n", ""), encoding="utf-8")
        self.anotar(1, 2, "grave", "confirmado")
        with self.log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"data": "2026-12-27T10:00:00", "pr": 2, "item": 1, "gravidade": "grave",
                                     "desfecho": "confirmado"}) + "\n")  # sem fuso
            handle.write(json.dumps({"data": "2026-12-27T10:00:00+00:00", "pr": "3", "item": 1, "gravidade": "grave",
                                     "desfecho": "confirmado"}) + "\n")  # pr em texto
        self.assertEqual(self.log.read_text(encoding="utf-8").splitlines()[1][:9], '{"data": ')
        saida = revisao.nota(self.log, agora=AGORA)
        self.assertIn("Total (1 PRs, 30 dias): nota 4 ·", saida)
        self.assertNotIn("PR #2", saida)
        self.assertNotIn("PR #3", saida)


if __name__ == "__main__":
    unittest.main()
