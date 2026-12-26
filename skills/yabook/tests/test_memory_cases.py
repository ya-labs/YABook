"""Casos do avaliador da memória colhidos do uso real (#604)."""
import json
import os
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from memory_runtime import cases
from memory_runtime.core import write_json
from memory_runtime.learning import learn_triggers
import test_memory_learning as base


class CasesTest(unittest.TestCase):
    setUp = base.LearningTest.setUp
    run_learning = base.LearningTest.run_learning

    def test_learn_triggers_phrase_becomes_candidate_and_approval_feeds_eval(self):
        self.run_learning()
        result = learn_triggers(self.vault, "R-sync", ["checklist não chega no supervisor"], "test", self.cfg, self.root)
        self.assertEqual(len(result["candidatos_avaliador"]), 1)
        listing = cases.listing(self.vault.root)
        self.assertEqual([(c["prompt"], c["esperados"], c["origem"]) for c in listing["candidatos"]],
                         [("checklist não chega no supervisor", ["R-sync"], "learn-triggers")])
        # A mesma frase, com outra caixa e pontuação, não repete o candidato.
        self.assertIsNone(cases.add_candidate(self.vault.root, "Checklist não chega no supervisor!", "R-sync", "retrieve"))
        published = []
        approved = cases.approve(self.vault, [listing["candidatos"][0]["id"]],
                                 publish=lambda vault, paths, message: published.append(paths) or {"status": "ok"})
        self.assertEqual((approved["casos"], published), (1, [["avaliacao/casos.json"]]))
        self.assertEqual(cases.listing(self.vault.root)["candidatos"], [])
        self.assertIsNone(cases.add_candidate(self.vault.root, "checklist não chega no supervisor", "R-sync", "retrieve"))
        from memory_runtime import usage
        usage.evaluate(self.vault, cases.cases(self.vault.root))  # o conjunto aprovado tem o formato do eval

    def test_retrieve_outside_delivered_hints_and_discard(self):
        result = dict(knowledge=[dict(id="R-entregue"), dict(id="R-novo")])
        self.assertIsNone(cases.from_retrieve(self.vault.root, "pergunta", dict(knowledge=[dict(id="R-entregue")]), ["R-entregue"]))
        key = cases.from_retrieve(self.vault.root, "por que o relatório diverge?", result, ["R-entregue"])
        self.assertEqual(cases.listing(self.vault.root)["candidatos"][0]["esperados"], ["R-novo"])
        with self.assertRaisesRegex(ValueError, "inexistente"):
            cases.discard(self.vault.root, ["C-x"])
        self.assertEqual(cases.discard(self.vault.root, [key])["descartados"], [key])
        with self.assertRaisesRegex(ValueError, "não existe mais"):
            cases.add_candidate(self.vault.root, "outra", "R-sumiu", "retrieve")
            cases.approve(self.vault, [cases.listing(self.vault.root)["candidatos"][0]["id"]], publish=lambda *a: {})

    def test_damaged_case_set_is_not_replaced(self):
        self.run_learning()
        path = self.vault.root / cases.CASES
        path.parent.mkdir(parents=True)
        path.write_text('[{"prompt": "antigo", "esperados": ["R-sync"]}', encoding="utf-8")  # gravação interrompida
        key = cases.add_candidate(self.vault.root, "pergunta nova", "R-sync", "retrieve")
        with self.assertRaises(ValueError):
            cases.approve(self.vault, [key], publish=lambda *a: {})
        self.assertIn("antigo", path.read_text(encoding="utf-8"))
        self.assertEqual([row["id"] for row in cases.listing(self.vault.root)["candidatos"]], [key])

    def test_hook_harvests_retrieve(self):
        sessions = self.root / "sessions"
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.cfg), YABOOK_STATE=str(sessions), YABOOK_QUEUE=str(self.root / "q"))
        env.start(); self.addCleanup(env.stop)
        with patch.object(hook, "git", return_value=""):
            event = dict(session_id="s1", cwd=str(self.root))
            path = hook.state_path(event)
            path.parent.mkdir(parents=True, exist_ok=True)
            write_json(path, dict(project=hook.project(str(self.root)), memoria_pergunta="relatório de comissão diverge", memory_injected=[dict(id="R-a")]))
            command = "python yabook_memory.py --root %s retrieve \"comissão\"" % shlex.quote(str(self.vault.root))
            hook.run(dict(event, hook_event_name="PostToolUse", tool_name="Bash", tool_input={"command": command},
                          tool_response={"stdout": json.dumps(dict(knowledge=[dict(id="R-a"), dict(id="R-b")]))}))
            found = cases.listing(self.vault.root)["candidatos"]
            self.assertEqual([(c["prompt"], c["esperados"]) for c in found], [("relatório de comissão diverge", ["R-b"])])


if __name__ == "__main__":
    unittest.main()
