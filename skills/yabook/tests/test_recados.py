import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import recados
import yabook_hook as hook


def peer(body, name="CEO"):
    """Como o Claude Code entrega a mensagem de outra sessão ao UserPromptSubmit."""
    return ('Another Claude session sent a message:\n<cross-session-message from="local_abc" from-name="%s">\n%s\n'
            '</cross-session-message>\n\nThis came from another Claude session.' % (name, body))


class RecadosTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.config = Path(self.tmp.name, "config.json")
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.config), YABOOK_STATE=self.tmp.name + "/sessions")
        env.start(); self.addCleanup(env.stop)
        quiet = patch.object(hook, "answer_prompt", side_effect=lambda event, deadline: ({}, []))  # o resto do pedido não interessa aqui
        quiet.start(); self.addCleanup(quiet.stop)

    def submit(self, prompt, session="s1"):
        output, after = hook.respond(dict(hook_event_name="UserPromptSubmit", session_id=session, prompt=prompt,
                                          cwd=self.tmp.name), None)
        for action in after:
            action()
        return output

    def stats(self):
        path = self.config.parent / "hook-stats.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        return [item for item in map(json.loads, lines) if item["event"] == "Recados"]

    def test_only_the_host_mark_followed_by_the_exact_token_counts(self):
        self.assertEqual(recados.tipo(peer("[recado] PR aberto")), "recado")
        self.assertEqual(recados.tipo(peer("[junta] revise quando der")), "junta")
        self.assertIsNone(recados.tipo(peer("Bloqueado: preciso da senha")))  # sem token passa na hora
        self.assertIsNone(recados.tipo(peer("Veja o [junta] no texto")))
        self.assertIsNone(recados.tipo(peer("[JUNTA] fora da lista")))
        self.assertIsNone(recados.tipo("[recado] escrito pela pessoa"))  # a pessoa nunca é segurada
        self.assertIsNone(recados.tipo("<task-notification>[junta]</task-notification>"))

    def test_held_message_blocks_the_turn_and_rides_the_next_one(self):
        held = self.submit(peer("[recado] PR #12 aberto, nada a fazer"))
        self.assertEqual(held["decision"], "block")
        self.assertTrue(held["hookSpecificOutput"]["suppressOriginalPrompt"])
        self.assertIn("CEO", held["reason"])
        self.assertNotIn("PR #12", held["reason"])
        self.submit(peer("[junta] rebase quando puder"))
        delivered = self.submit("oi, como está?")["hookSpecificOutput"]["additionalContext"]
        self.assertLess(delivered.index("PR #12"), delivered.index("rebase quando"))
        self.assertIn("cross-session-message", delivered)  # a origem continua dizendo que não veio da pessoa
        self.assertEqual(self.submit("de novo"), {})  # entregue uma vez só
        got = self.stats()
        self.assertEqual([item["result"] for item in got], ["segurado", "segurado", "entregue"])
        self.assertEqual((got[2]["entregues"], got[2]["juntadas"], got[2]["recados"], got[2]["juntas"]), (2, 2, 1, 1))
        self.assertIn("atraso_max_s", got[2])
        log = (self.config.parent / "hook-stats.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("PR #12", log)
        self.assertNotIn("rebase", log)

    def test_untagged_peer_message_passes_and_brings_what_was_kept(self):
        self.submit(peer("[recado] anotado"))
        output = self.submit(peer("Decisão: pode fazer o merge"))
        self.assertNotIn("decision", output)
        self.assertIn("anotado", output["hookSpecificOutput"]["additionalContext"])

    def test_config_turns_it_off_without_losing_what_was_kept(self):
        self.submit(peer("[junta] antes de desligar"))
        self.config.write_text(json.dumps({"juntar_recados": False}), encoding="utf-8")
        output = self.submit(peer("[junta] depois de desligar"))
        self.assertNotIn("decision", output)
        self.assertIn("antes de desligar", output["hookSpecificOutput"]["additionalContext"])

    def test_sessions_do_not_share_the_queue(self):
        self.submit(peer("[recado] só para s1"), session="s1")
        self.assertEqual(self.submit("oi", session="s2"), {})

    def test_delivery_keeps_within_budget_and_leaves_the_rest(self):
        with patch.object(recados, "ORCAMENTO", 400):
            for number in range(3):
                self.submit(peer("[junta] tarefa %d" % number))
            first = self.submit("oi")["hookSpecificOutput"]["additionalContext"]
            second = self.submit("oi")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("tarefa 1", first)
        self.assertNotIn("tarefa 2", first)
        self.assertIn("tarefa 2", second)

    def event(self, body, session="s1"):
        return dict(hook_event_name="UserPromptSubmit", session_id=session, prompt=peer(body))

    def test_wake_delivers_once_when_no_turn_came(self):
        self.submit(peer("[junta] revise o PR"))
        slept = []
        code, text = recados.acordar(self.event("[junta] revise o PR"), espera=5, dormir=slept.append)
        self.assertEqual((code, slept), (2, [5]))
        self.assertIn("revise o PR", text)
        self.assertEqual(self.submit("oi"), {})
        self.assertEqual(self.stats()[-1]["via"], "acordar")

    def test_wake_is_quiet_after_a_turn_delivered(self):
        self.submit(peer("[junta] revise o PR"))
        self.submit("oi")
        self.assertEqual(recados.acordar(self.event("[junta] revise o PR"), espera=0, dormir=lambda s: None), (0, ""))

    def test_only_one_waits_per_conversation(self):
        self.submit(peer("[junta] um"))
        inner = []

        def second_arrives(seconds):
            inner.append(recados.acordar(self.event("[junta] dois"), espera=5, dormir=lambda s: None))
        code, _ = recados.acordar(self.event("[junta] um"), espera=5, dormir=second_arrives)
        self.assertEqual((code, inner), (2, [(0, "")]))

    def test_notes_alone_and_person_prompts_never_wake(self):
        self.submit(peer("[recado] só registro"))
        self.assertEqual(recados.acordar(self.event("[recado] só registro"), espera=0, dormir=lambda s: None), (0, ""))
        self.assertEqual(recados.acordar(dict(hook_event_name="UserPromptSubmit", session_id="s1", prompt="[junta] x"),
                                         espera=0, dormir=lambda s: None), (0, ""))
        self.assertIn("só registro", self.submit("oi")["hookSpecificOutput"]["additionalContext"])

    def test_wake_hook_is_registered_in_background(self):
        root = Path(__file__).resolve().parents[3]
        groups = json.loads((root / "hooks/claude.json").read_text(encoding="utf-8"))["hooks"]["UserPromptSubmit"]
        entry = groups[0]["hooks"][0]
        self.assertTrue(entry["asyncRewake"])
        self.assertGreater(entry["timeout"], recados.ESPERA)
        self.assertIn("--acordar", entry["args"])


if __name__ == "__main__":
    unittest.main()
