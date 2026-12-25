"""Simulador de conversas: `fluxos/simular.py` e `fluxos/conversas.json`, com o hook no mesmo processo para ser rápido."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / "fluxos"), str(HERE.parent / "scripts")]
import simular
import yabook_hook as hook
from ambiente import SCOPE, Falha, Resposta
from memory_runtime import file_clue
from memory_runtime.core import Vault


class FakeChat:
    """A conversa do simulador sem processo por evento: chama o hook aqui, com a mesma forma de resposta."""

    def __init__(self, env):
        self.env, self.id = env, "conversa-de-teste"

    def evento(self, name, **fields):
        return Resposta(hook.run(dict(fields, hook_event_name=name, session_id=self.id, cwd=str(self.env.repo))), self.env.records)

    def abre(self):
        return self.evento("SessionStart", source="startup")

    def diz(self, prompt):
        return self.evento("UserPromptSubmit", prompt=prompt)


class SimulatorTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.root / "config.json"), YABOOK_STATE=str(self.root / "sessions"),
                         YABOOK_QUEUE=str(self.root / "queue"))
        env.start()
        self.addCleanup(env.stop)

    def environment(self, records):
        vault = Vault(self.root / "memoria")
        vault.bootstrap("demo")
        changes = [dict(collection="records", id=r["id"], value={k: v for k, v in r.items() if k != "id"}) for r in records]
        proposal = vault.prepare(changes, dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t"), "t")
        vault.apply(proposal["id"], proposal["approval_hash"])
        hook.write_json(hook.config_path(), dict(memory_root=str(vault.root), projects={str(self.root): SCOPE}))
        stats = self.root / "hook-stats.jsonl"
        return SimpleNamespace(repo=self.root, records=records, ids={}, passo=lambda name: None,
                               stats=lambda: [json.loads(line) for line in stats.read_text(encoding="utf-8").splitlines()])

    def play(self, *steps):
        data = simular.load(HERE / "fluxos/conversas.json")
        env = self.environment(data["registros"])
        with patch.object(simular, "Simulada", FakeChat), patch.object(hook, "project", return_value=str(self.root)), \
                patch.object(hook, "publish_automatic", return_value=None):
            return simular.play(env, dict(id="t", nome="t", passos=list(steps)))

    def test_shows_size_origin_and_relation_of_each_message(self):
        chat = self.play({"pessoa": "o relatório de comissão diverge do valor esperado", "esperado": ["REG-COMISSAO", "REG-LOGIN"]},
                         {"pessoa": "obrigado, ficou bom", "esperado": []},
                         {"pessoa": "o relatório de comissão diverge de novo", "esperado": ["REG-COMISSAO"]},
                         {"le": "emissor_nota.py"})
        self.assertIsNone(chat["falha"])
        opening, first, thanks, again, opened = chat["passos"]
        self.assertGreater(opening["origem"]["regras"], 0)
        self.assertEqual({row["relacao"] for row in opening["registros"]}, {"início"})
        self.assertEqual(first["tokens"], simular.tokens(first["texto"]))
        self.assertGreater(first["origem"]["memoria"], 0)
        rows = {row["id"]: row for row in first["registros"]}
        self.assertEqual((rows["REG-COMISSAO"]["nivel"], rows["REG-COMISSAO"]["relacao"]), ("completo", "sim"))
        self.assertEqual({row["relacao"] for name, row in rows.items() if name != "REG-COMISSAO"} - {"não"}, set())
        self.assertEqual(first["esperados"], {"REG-COMISSAO": "completo", "REG-LOGIN": simular.TITLE_BEFORE})
        self.assertEqual(thanks["registros"], [])
        self.assertEqual(again["esperados"], {"REG-COMISSAO": simular.BEFORE})
        self.assertEqual([(row["id"], row["relacao"]) for row in opened["registros"]], [("REG-NOTA", "incerta")])

        total = simular.summary([chat])
        self.assertEqual((total["esperados"], total["esperados_completos"], total["esperados_so_titulo"]), (3, 2, 1))
        self.assertEqual((total["tokens_sem_precisar"], total["sem_gabarito"]), (thanks["tokens"], 1))
        self.assertEqual(total["tokens_conversa"], sum(step["tokens"] for step in (first, thanks, again, opened)))
        text = simular.render(dict(conversas=[chat], resumo=total, incerto=simular.LIMITS, falha=None))
        self.assertIn("REG-LOGIN, esperado: só o título, antes", text)
        self.assertIn("1 passo(s) sem gabarito", text)

    def test_judge_separates_related_unrelated_title_and_missing(self):
        before = {}
        delivered = {"A": dict(id="A", title="a", secao="knowledge"), "B": dict(id="B", title="b", secao="others")}
        rows, wanted = simular.judge(delivered, ["B", "C"], before)
        self.assertEqual([(r["id"], r["nivel"], r["relacao"]) for r in rows], [("A", "completo", "não"), ("B", "título", "sim")])
        self.assertEqual(wanted, {"B": "título", "C": simular.MISSING})
        self.assertEqual(simular.judge({}, ["A", "B"], before)[1], {"A": simular.BEFORE, "B": simular.TITLE_BEFORE})

    def test_id_that_is_the_start_of_another_is_not_delivered(self):
        records = [dict(id=name, title="t", content="c") for name in ("REG-A", "REG-A-B")]
        answer = Resposta(dict(hookSpecificOutput=dict(additionalContext=file_clue.notice([records[1]], "a.py"))))
        self.assertEqual(list(simular.clues(answer, records)), ["REG-A-B"])

    def test_id_cited_by_the_person_is_not_delivered(self):
        chat = self.play({"pessoa": "o registro REG-FRETE ainda explica o estoque negativo?", "esperado": ["REG-ESTOQUE", "REG-FRETE"]})
        step = chat["passos"][1]
        self.assertNotIn("REG-FRETE", step["texto"])  # a mensagem da pessoa não volta no texto
        self.assertEqual([row["id"] for row in step["registros"]], ["REG-ESTOQUE"])
        self.assertEqual(step["esperados"]["REG-FRETE"], simular.TITLE_BEFORE)

    def test_only_memory_counts_as_not_needed(self):
        step = dict(tipo="pessoa", tokens=73, gabarito=True, registros=[], esperados={})
        chat = dict(passos=[dict(step, origem=dict(regras=26, memoria=47)), dict(step, tokens=26, origem=dict(regras=26))])
        total = simular.summary([chat])
        self.assertEqual((total["tokens_sem_precisar"], total["passos_sem_precisar"]), (47, 1))

    def test_conversation_that_takes_a_task_does_not_share_the_house_with_the_next(self):
        chats = [dict(id=name, passos=[step]) for name, step in (
            ("a", {"pessoa": "oi"}), ("b", {"assume": "x"}), ("c", {"pessoa": "oi"}), ("d", {"pessoa": "oi"}))]
        self.assertEqual([[chat["id"] for chat in group] for group in simular.houses(chats)], [["a", "b"], ["c", "d"]])
        self.assertEqual(len(simular.houses(chats[:2])), 1)

    def test_continuous_hook_answers_each_event_and_reports_when_it_stops(self):
        scripts = self.root / "plugin/skills/yabook/scripts"
        scripts.mkdir(parents=True)
        (scripts / "yabook_hook.py").write_text(
            "import json, sys\ndef main(argv, stream):\n    event = json.load(stream)\n"
            "    if event['n'] == 3: raise SystemExit('fim inesperado')\n"
            "    print('ação', event['texto'])\n    print('aviso', file=sys.stderr) if event['n'] == 2 else None\n", encoding="utf-8")
        call = simular.Hook(SimpleNamespace(plugin=self.root / "plugin", repo=self.root, env=dict(os.environ)))
        self.addCleanup(call.close)
        self.assertEqual(call(dict(n=1, texto="é\nç")), dict(saida="ação é\nç\n", erro=""))
        self.assertEqual(call(dict(n=2, texto="b")), dict(saida="ação b\n", erro="aviso\n"))
        for _ in range(2):
            self.assertIn("fim inesperado", call(dict(n=3, texto=""))["erro"])

    def test_label_belongs_to_the_simulated_folder(self):
        self.assertEqual(simular.label(self.root), "sem Git")
        for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "t"]):
            subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)
        revision = simular.label(self.root)
        self.assertRegex(revision, r"^[0-9a-f]+$")
        self.assertNotEqual(revision, simular.label("HEAD"))
        (self.root / "hooks").mkdir()
        (self.root / "hooks/hooks.json").write_text("{}", encoding="utf-8")
        self.assertEqual(simular.label(self.root), revision + " com alterações")

    def test_unknown_revision_is_refused(self):
        with patch("sys.stderr", io.StringIO()) as shown, self.assertRaises(SystemExit) as stop:
            simular.main(["--codigo", "nao-existe"])
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("nem pasta nem revisão do Git: nao-existe", shown.getvalue())

    def test_hook_failure_ends_the_conversation_and_is_reported(self):
        env = SimpleNamespace(records=[], ids={}, repo=self.root, passo=lambda name: None)
        with patch.object(simular, "Simulada", side_effect=Falha("abrir", "resposta", "erro do hook")):
            chat = simular.play(env, dict(id="t", nome="t", passos=[]))
        text = simular.render(dict(conversas=[chat], resumo=simular.summary([chat]), incerto=[], falha=None))
        self.assertIn("erro do hook", text)

    def test_invalid_conversation_file_is_refused(self):
        for step, error in (({"pessoa": "oi", "esperado": ["X"]}, "registro inexistente: X"), ({"fala": "oi"}, "use um entre"),
                            ({"agente": "oi", "esperado": []}, "não recebe texto"),
                            ({"assume": "z"}, "tarefa inexistente: z")):
            path = self.root / "conversas.json"
            path.write_text(json.dumps(dict(conversas=[dict(id="c", nome="c", passos=[step])])), encoding="utf-8")
            with self.subTest(step=step), self.assertRaisesRegex(ValueError, error):
                simular.load(path)


if __name__ == "__main__":
    unittest.main()
