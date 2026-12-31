"""Sinais de atrito registrados pelo hook para a `plan retro` (#597)."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import friction
import yabook_hook as hook
from tasks_runtime import capture, metrics, panel, rounds
from test_memory_focus import VOICE
from test_tasks_rounds import ANSWER, WHEN, RoundsTest


class PromptSignalsTest(unittest.TestCase):
    def test_corrections_and_confusion_from_the_person_text_only(self):
        self.assertEqual(friction.from_prompt("não era isso, volta o filtro", {}), ["correcao"])
        self.assertEqual(friction.from_prompt("aqui? n entendi", {}), ["confusao"])
        self.assertEqual(friction.from_prompt("corrija o erro 500 do relatório", {}), [])
        pasted = "<pasted_content id=1>o teste está errado e não funcionou</pasted_content> analise o log"
        self.assertEqual(friction.from_prompt(pasted, {}), [])
        skill = ("<command-message>yabook</command-message><command-name>/yabook</command-name>"
                 "Ao detectar erro ou receber correção, na verdade...<command-args>do dev ship</command-args>")
        self.assertEqual(friction.from_prompt(skill, {}), [])

    def test_repeated_question_compares_hashes_only(self):
        state = {}
        question = "como configuro a calibração do size para incluir a máquina de casa?"
        self.assertEqual(friction.from_prompt(question, state), [])
        self.assertEqual(friction.from_prompt("como configuro a calibração do size para incluir a máquina de casa", state),
                         ["pergunta_repetida"])
        self.assertNotIn("calibra", json.dumps(state))
        self.assertEqual(friction.from_prompt("prossiga", state), [])  # curta demais para comparar

    def test_correction_phrasing_and_self_correction(self):
        for text in ("isso foi mais um erro", "você tá errando de novo", "ter faltado isso é um erro também?"):
            with self.subTest(text=text):
                self.assertEqual(friction.from_prompt(text, {}), ["correcao"])
        self.assertEqual(friction.self_correction("Errei: tratei PRs como issues.", {}), ["autocorrecao"])
        self.assertEqual(friction.self_correction("Errei, você tem razão.", {"turno_correcao": True}), [])
        self.assertEqual(friction.self_correction("Corrigi o erro 500 do relatório.", {}), [])

    def test_real_corrections_and_question_about_measurement(self):
        examples = (
            "voce errou",
            "era pra voce ter conferido essa pref yabook erros ajustes skill, por que nao conferiu?",
            "1 - deixa como ta. 2 - ta errado, go e proxima etapa sempre devem valer, é o contrario. 3 - integre o #31",
            "a task @269 ja deveria ter sido fechada, nao? ai abrimos uma task para cada reuniao",
            "pq vc nao colocou o link e o documento anexado nessa task",
        )
        for example in examples:
            self.assertIn("correcao", friction.from_prompt(example, {}), example)
        self.assertNotIn("correcao", friction.from_prompt("medir se a sua noção de que errou está funcionando", {}))

    def test_loose_expressions_are_not_a_correction(self):
        for text in ("Gostei do dois. Na verdade, pode ser o três.", "você está acertando nas cores, como eu já falei",
                     "já disse o que achei das três telas", "eu já falei que era azul"):
            with self.subTest(text=text):
                self.assertEqual(friction.from_prompt(text, {}), [])
        self.assertEqual(friction.from_prompt("na verdade não era isso, volta o filtro", {}), ["correcao"])

    def test_voice_call_opening_is_not_the_person_text(self):
        import tempfile
        from datetime import date
        self.assertEqual(friction.own_text(VOICE + "não era isso"), "não era isso")
        self.assertEqual(friction.own_text("<system-reminder>\naviso inventado\n</system-reminder>\n" + VOICE + "não era isso").strip(), "não era isso")
        state = {}
        for text in ("Pode abrir.", "Agora feche."):
            self.assertEqual(friction.from_prompt(VOICE + text, state), [])
        question = VOICE + "como configuro a calibração do size para incluir a máquina de casa?"
        self.assertEqual([friction.from_prompt(question, state) for _ in range(2)], [[], ["pergunta_repetida"]])
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "correcoes.jsonl"
            for text in ("não era isso, volta o filtro", "faltou o botão azul"):
                self.assertEqual(friction.from_correction(VOICE + text, log, date(2026, 12, 1)), [])

    def test_recurrence_compares_corrections_across_days_by_hashed_terms(self):
        import tempfile
        from datetime import date
        log = Path(tempfile.mkdtemp()) / "correcoes.jsonl"
        first = "errou de novo: o relatório de comissão ignora devolução parcial"
        self.assertEqual(friction.from_correction(first, log, date(2026, 12, 1)), [])
        self.assertEqual(friction.from_correction("errado, relatório de comissão ignora devolução", log, date(2026, 12, 10)),
                         ["reincidencia"])
        self.assertEqual(friction.from_correction("errou de novo, falei isso", log, date(2026, 12, 10)), [])
        self.assertEqual(friction.from_correction("o relatório de comissão ignora devolução parcial", log, date(2027, 1, 20)), [])
        self.assertNotIn("comiss", log.read_text(encoding="utf-8"))

    def test_truncated_line_does_not_erase_the_correction_history(self):
        import tempfile
        from datetime import date
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "correcoes.jsonl"
            first = "errou de novo: o relatório de comissão ignora devolução parcial"
            friction.from_correction(first, log, date(2026, 12, 1))
            with log.open("a", encoding="utf-8") as stream:
                stream.write('{"dia": "2026-12-02", "ter')
            self.assertEqual(friction.from_correction(first, log, date(2026, 12, 3)), ["reincidencia"])
            self.assertIn("2026-12-01", log.read_text(encoding="utf-8"))


class HookSignalsTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"),
                         YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue"))
        env.start(); self.addCleanup(env.stop)

    def kinds(self):
        path = self.home / "hook-stats.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        return [row["tipo"] for row in rows if row["event"] == "Atrito"]

    def test_stop_measures_correction_once_and_keeps_spontaneous_admission_separate(self):
        event = dict(session_id="reflection", cwd=str(self.home))
        prompt = dict(event, hook_event_name="UserPromptSubmit")
        stop = dict(event, hook_event_name="Stop")
        hook.run(dict(prompt, prompt="pq vc nao colocou o documento?"))
        response = dict(stop, last_assistant_message="Errei.\n**Causa:** Ignorei a regra do checklist.\n"
                        "**Ajuste:** Adicionei a verificação de anexos no hook.")
        hook.run(response)
        hook.run(response)
        hook.run(dict(prompt, prompt="cadê o link?"))
        hook.run(dict(stop, last_assistant_message="Errei, ficou faltando."))
        hook.run(dict(prompt, prompt="continue"))
        hook.run(dict(stop, last_assistant_message="Errei ao contar os arquivos."))
        self.assertEqual(self.kinds(), ["correcao", "reflexao_feita", "correcao", "reflexao_ausente", "autocorrecao"])

    def test_restated_request_counts_only_when_the_answer_admits_the_error(self):
        event = dict(session_id="reafirma", cwd=str(self.home))
        for prompt, answer in (("eu já falei que era azul", "Certo, troquei."), ("na verdade era para usar a outra tela", "Errei, usei a tela antiga.")):
            hook.run(dict(event, hook_event_name="UserPromptSubmit", prompt=prompt))
            hook.run(dict(event, hook_event_name="Stop", last_assistant_message=answer))
        self.assertEqual(self.kinds(), ["correcao", "reflexao_ausente"])

    def test_immediate_retry(self):
        state = {}
        tests = dict(tool_name="Bash", tool_input=dict(command="python -m unittest"))
        hook.track_call(tests, state)
        hook.track_call(dict(tool_name="Edit", tool_input=dict(file_path="a.py")), state)
        hook.track_call(tests, state)
        self.assertEqual(self.kinds(), [])  # edição entre as duas execuções: não é retentativa
        hook.track_call(tests, state)
        self.assertEqual(self.kinds(), ["comando_refeito"])

    def test_turn_keeps_only_action_command_hashes(self):
        state = {}
        hook.track_turn_command("cd repo && git status --short", state)
        hook.track_turn_command("python -m unittest discover", state)
        self.assertEqual(state["turno_comandos"], [friction.short_hash("python -m unittest discover")])

    def test_daily_summary_and_panel_count_types(self):
        stats = [dict(ts="2026-12-12T10:00:00", event="Atrito", tipo="correcao"),
                 dict(ts="2026-12-12T10:01:00", event="Atrito", tipo="correcao"),
                 dict(ts="2026-12-12T10:02:00", event="Atrito", tipo="retrabalho_pos_troca"),
                 dict(ts="2026-12-12T10:03:00", event="Atrito", tipo="reincidencia")]
        stats += [dict(ts="2026-12-12T10:04:00", event="Atrito", tipo=kind)
                  for kind in ("reflexao_feita", "reflexao_ausente")]
        stats += [dict(ts="2026-12-12T10:00:00", event="UserPromptSubmit")] * 40
        summary = metrics.summarize(self.home / "dados", "casa", "2026-12-12", stats)
        self.assertEqual(summary["hook"]["atritos"], {"correcao": 2, "reincidencia": 1, "retrabalho_pos_troca": 1,
                         "reflexao_feita": 1, "reflexao_ausente": 1})
        built = panel.build([summary])
        self.assertEqual(built["plugin"]["atritos"][0], dict(nome="correção", total=2))
        self.assertIn("Atritos: correção (2), retrabalho após troca de agente (1).", panel.render(built))
        fixes = built["plugin"]["correcoes"]
        self.assertEqual((fixes["reincidencias"], fixes["reincidencia_pct"], fixes["por_100_mensagens"]), (1, 0.5, 5.0))
        self.assertEqual(fixes["reflexao_pct"], 0.5)
        self.assertIn("5.0 por 100 mensagens; 1 reincidências (50%)", panel.render(built))


class SwitchReworkTest(unittest.TestCase):
    setUp = RoundsTest.setUp

    def test_commands_of_the_other_agent_repeated_after_switch(self):
        build, deploy = friction.short_hash("npm run build"), friction.short_hash("npm run deploy")
        capture.record_round(self.cfg, "codex-sessao", "codex", "conversa-codex", "", ANSWER, WHEN, [build, deploy])
        self.assertEqual(rounds.latest(self.store, self.task)["comandos"], [build, deploy])
        # Sem troca, repetir o próprio comando não conta.
        capture.prompt(self.cfg, "codex-sessao", WHEN, "siga", "codex", "conversa-codex")
        self.assertEqual(capture.record_round(self.cfg, "codex-sessao", "codex", "conversa-codex", "",
                                              "Build de novo.", WHEN, [build]), "")
        capture.prompt(self.cfg, "claude-sessao", WHEN, "continue", "claude", "conversa-claude")
        self.assertEqual(capture.record_round(self.cfg, "claude-sessao", "claude", "conversa-claude", "",
                                              "Rodei o build de novo.", WHEN, [build]), 1)

    def test_concluded_task_receives_no_more_rounds(self):
        self.tasks.move(self.task, "concluido")
        capture.record_round(self.cfg, "s1", "claude", "conversa-1", "", ANSWER, WHEN)
        self.assertEqual(rounds.history(self.store, self.task), [])


if __name__ == "__main__":
    unittest.main()
