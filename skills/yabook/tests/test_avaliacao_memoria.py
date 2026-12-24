import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / ".github" / "scripts"), str(ROOT / "skills/yabook/scripts")]
import avaliacao_memoria
from memory_runtime import ranking, usage

SOURCES = {"search.py": "a = 1\n", "retrieval.py": "b = 1\n", "authority.py": "", "importance.py": "",
           "usage.py": "FLOOR = 3  # piso\nLIMIT = 2\nDIAS = 7\n"}


def signature(**changes):
    return ranking.signature({**SOURCES, **{name + ".py": text for name, text in changes.items()}}.get)


def evaluation(code, position):
    return dict(casos=1, acerto_1=1.0 if position == 1 else 0.0, por_tipo={}, tokens_medios=100,
                detalhe=[dict(prompt="pergunta privada", esperados=["K-privado"], recebidos=["K-privado"],
                              posicao=position, proibidos_recebidos=[])],
                identidade=dict(casos="c1", base="b1", ranking=code))


def body(*reports):
    blocks = "\n".join("```json\n%s\n```" % json.dumps(report, indent=1) for report in reports)
    return "## O que mudou\n\n- x\n\n## Avaliação da memória\n\n%s\n\n## Observações\n\n- y\n" % blocks


class AvaliacaoMemoriaTest(unittest.TestCase):
    def test_signature_follows_the_ranking_and_ignores_the_measurement(self):
        self.assertEqual(signature(), signature(usage="FLOOR = 3\nLIMIT = 2\nDIAS = 30\n"))
        for change in (dict(search="a = 2\n"), dict(usage="FLOOR = 4\nLIMIT = 2\n"), dict(usage="FLOOR = 3\nLIMIT = 1\n")):
            self.assertNotEqual(signature(), signature(**change), change)

    def test_real_sources_exist_and_define_the_constants(self):
        folder = Path(ranking.__file__).parent
        self.assertTrue(all((folder / name).is_file() for name in ranking.FILES))
        real = {name: (folder / name).read_text(encoding="utf-8") for name in (*ranking.FILES, "usage.py")}
        for name in ranking.CONSTANTS[1]:
            changed = dict(real, **{"usage.py": real["usage.py"].replace("\n%s = " % name, "\n%s = 9" % name, 1)})
            self.assertNotEqual(ranking.signature(changed.get), ranking.signature(), name)

    def test_summary_carries_only_numbers(self):
        result = ranking.summary(evaluation("old", 2), evaluation("new", 1))
        self.assertNotIn("privad", json.dumps(result))
        self.assertEqual((result["melhoraram"], result["pioraram"], result["casos"]), (1, 0, 1))
        self.assertIsNone(avaliacao_memoria.check(body(result), "new", ("old",)))

    def test_comparison_must_be_present_and_match_the_pr(self):
        good = ranking.summary(evaluation("old", 2), evaluation("new", 1))
        self.assertIsNone(avaliacao_memoria.check(body(good, good).replace("\n", "\r\n"), "new", ("old",)))
        legacy = ranking.summary(evaluation(None, 2), evaluation("new", 1))  # main anterior ao check
        self.assertIsNone(avaliacao_memoria.check(body(legacy), "new", ("old", None)))
        cases = {
            "sem corpo": None,
            "sem seção": "## Prova real\n\n- feito\n",
            "só texto": "## Avaliação da memória\n\n- comparei e melhorou\n",
            "outro JSON": body(dict(ok=True)),
            "código antigo": body(dict(good, ranking=dict(antes="old", depois="outro"))),
            "mesmo código": body(dict(good, ranking=dict(antes="new", depois="new"))),
            "antes que não é a main": body(dict(good, ranking=dict(antes="commit do PR", depois="new"))),
            "main que informa a assinatura": body(legacy),
            "opções diferentes": body(ranking.summary(dict(evaluation("old", 2), autoridade=1.0), evaluation("new", 1))),
            "outros casos": body(dict(good, mesmos_casos=False)),
            "outra base": body(dict(good, mesma_base=False)),
            "nenhum caso": body(dict(good, casos=0)),
            "segundo conjunto inválido": body(good, dict(good, casos=0)),
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.assertIsNotNone(avaliacao_memoria.check(text, "new", ("old",)))

    def test_only_a_pr_that_changes_the_ranking_is_blocked(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime, event = Path(folder) / avaliacao_memoria.RUNTIME, Path(folder) / "evento.json"
            runtime.mkdir(parents=True)

            def commit(**files):
                for name, text in files.items():
                    (runtime / (name + ".py")).write_text(text, encoding="utf-8", newline="\n")
                for args in (["add", "skills"], ["-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-qm", "x"]):
                    subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=folder, check=True, capture_output=True)

            def run(text):
                event.write_text(json.dumps(dict(pull_request=dict(body=text))), encoding="utf-8")
                output = io.StringIO()
                with mock.patch.dict(os.environ, GITHUB_EVENT_PATH=str(event)), contextlib.redirect_stdout(output):
                    return avaliacao_memoria.main(folder), output.getvalue()

            subprocess.run(["git", "init", "-q"], cwd=folder, check=True, capture_output=True)
            commit(**{name[:-3]: text for name, text in SOURCES.items()})
            commit(usage=SOURCES["usage.py"] + "NOVO = 1\n", views="c = 1\n")
            self.assertEqual(run("")[0], 0)
            commit(search="a = 2\n")
            code, output = run("")
            self.assertEqual(code, 1)
            self.assertIn("::error title=Avaliação da memória::", output)
            worse = ranking.summary(evaluation(signature(), 1), evaluation(signature(search="a = 2\n"), 2))
            code, output = run(body(worse))
            self.assertEqual(code, 0, output)
            self.assertIn("::warning", output)
            legacy = ranking.summary(evaluation(None, 2), evaluation(signature(search="a = 2\n"), 1))
            self.assertEqual(run(body(legacy))[0], 0)  # a main ainda não tem ranking.py
            commit(ranking="d = 1\n")
            commit(search="a = 3\n")
            legacy = ranking.summary(evaluation(None, 2), evaluation(signature(search="a = 3\n"), 1))
            self.assertEqual(run(body(legacy))[0], 1)

    def test_evaluation_with_other_options_has_no_signature(self):
        vault = mock.Mock(snapshot=lambda read_only=False: {})
        self.assertEqual(usage.evaluate(vault, [])["identidade"]["ranking"], ranking.signature())
        for options in (dict(floor=usage.FLOOR + 1), dict(limit=0)):
            self.assertIsNone(usage.evaluate(vault, [], **options)["identidade"]["ranking"], options)

    def test_workflow_runs_the_check_in_the_required_job(self):
        workflow = (ROOT / ".github/workflows/testes.yml").read_text(encoding="utf-8")
        required = workflow.split("\n  rapidas:")[1].split("\n  plugin:")[0]
        self.assertIn("- if: env.SCRIPTS == 'true'\n        name: Avaliação do ranking da memória\n"
                      "        run: python3 .github/scripts/avaliacao_memoria.py", required)


if __name__ == "__main__":
    unittest.main()
