"""Cada conversa registra só no próprio card (#978)."""
import datetime
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path[:0] = [str(SCRIPTS), str(Path(__file__).resolve().parent)]

import yabook_hook as hook  # noqa: E402
from tasks_runtime import capture, events, rounds  # noqa: E402
import test_tasks_issueflow as base  # noqa: E402

ANSWER = "Feito.\n\n**Resultado:** entrega concluída.\n\n**Próxima etapa:** publicar."


class RightCardTest(unittest.TestCase):
    setUp = base.IssueFlowTest.setUp
    tearDown = base.IssueFlowTest.tearDown
    run_hook = base.IssueFlowTest.run_hook

    def hours(self):
        folder = self.root / "horas"
        return "".join(path.read_text(encoding="utf-8") for path in folder.glob("*.jsonl")) if folder.is_dir() else ""

    def test_npm_start_does_not_take_the_card_another_chat_started(self):
        session = self.run_hook("git status")
        card = self.tasks.add("tarefa", "Da outra conversa", coluna="pronto")["id"]
        before = hook.tasks_marks()
        hook.write_json(self.root / "local" / "ativa.json", dict(id=card, desde="2026-01-01", sessao="outra"))
        self.assertEqual(hook.tasks_bind("npm start", dict(tasks_marks=before), session), "")
        self.assertIsNone(capture.chosen(self.store, session))
        hook.write_json(self.root / "local" / "ativa.json", dict(id=card, desde="2026-01-02", sessao=session))
        self.assertTrue(hook.tasks_bind('"$T" start ' + card, dict(tasks_marks=before), session))
        self.assertEqual(capture.chosen(self.store, session), card)

    def test_used_memory_is_linked_only_to_the_chosen_card_and_as_the_agent(self):
        session = self.run_hook("git status")
        config = dict(tasks=self.cfg, memory_root=str(self.base / "memoria"))
        from tasks_runtime import memory_links
        with patch.object(hook, "config", return_value=config), patch.object(memory_links, "update") as update:
            hook.write_json(self.root / "local" / "ativa.json", dict(id="issue-agenda", desde="2026-01-01"))
            self.assertEqual(hook.link_used_memories({"kn-a": "citado"}, [dict(id="kn-a")], session), 0)
            capture.set_active(self.store, session, "issue-agenda", self.cfg)
            self.assertEqual(hook.link_used_memories({"kn-a": "citado"}, [dict(id="kn-a")], session), 1)
        update.assert_called_once()
        with patch.object(memory_links, "entries", return_value={"kn-a"}):
            memory_links.update(self.store, str(self.base), "issue-agenda", "kn-a", "vincular",
                                self.store.get("issue-agenda")["revision"], deliberate=False)
        found = [entry for entry in events.read_all(self.root) if entry.get("tarefa") == "issue-agenda"]
        self.assertEqual(found[-1].get("origem"), "agente")

    def test_delivery_cost_stays_on_the_card_concluded_in_the_turn(self):
        epic = self.tasks.add("issue", "Épico", nivel="epico")["id"]
        card = self.tasks.add("tarefa", "Entrega", pai=epic, coluna="andamento")["id"]
        session = self.run_hook("git status")
        config = dict(tasks=self.cfg)
        capture.set_active(self.store, session, epic, self.cfg)
        capture.set_active(self.store, session, card, self.cfg)
        capture.prompt(config, session, text="conclua", agent="claude", conversation="chat-a")
        self.tasks.edit(card, dict(coluna="concluido"))
        self.assertIn("de volta ao épico", capture.return_to_epic(config, session))
        self.assertEqual(capture._read(capture._turn_file(self.store, session), {})["tarefa"], card)
        capture.record_round(config, session, "claude", "chat-a", "", ANSWER)
        self.assertEqual((len(rounds.history(self.store, card)), len(rounds.history(self.store, epic))), (1, 0))

    def test_subagent_elsewhere_keeps_the_next_step_of_the_chat(self):
        session = self.run_hook("git status")
        hook.run(dict(session_id="sessao", cwd=str(self.repo), hook_event_name="Stop",
                      last_assistant_message="Pronto.\n\nPróxima etapa: rodar os testes."))
        other = self.base / "outra"
        other.mkdir()
        self.run_hook("git status", agent_id="a1", cwd=str(other))
        state = hook.read_json(hook.state_path(dict(session_id="sessao")))
        self.assertEqual(state.get("proxima_etapa"), "rodar os testes.")
        self.assertTrue(session)

    def test_background_subagent_hours_count_after_the_chat_stopped(self):
        session = self.run_hook("git status")
        self.assertTrue(capture.work(dict(tasks=self.cfg), session, card="issue-agenda"))
        self.assertIn("issue-agenda", self.hours())
        self.assertFalse(capture.work(dict(tasks=self.cfg), session))


if __name__ == "__main__":
    unittest.main()
