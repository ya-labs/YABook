"""Modo Direto: ajuste por projeto e máquina, entrega única por conversa e medição por entrega."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_direto as direto
import yabook_hook as hook
from tasks_runtime import capture
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

MARK = "Modo Direto ligado"


class DiretoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.app, self.other = self.home / "app", self.home / "outro"
        self.app.mkdir()
        self.other.mkdir()
        self.transcript = self.home / "conversa.jsonl"
        self.transcript.write_text("", encoding="utf-8")
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "cfg/config.json"),
                         YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue"))
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CLAUDE_EFFORT", None)
        # A conferência de merges segue viva depois do hook, como deve, e seguraria a trava dos dados na limpeza da pasta.
        background = patch.object(hook, "spawn_background")
        background.start()
        self.addCleanup(background.stop)

    def cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(direto.main([str(arg) for arg in args]), 0)
        return out.getvalue()

    def hook(self, name, cwd=None, session="s1", **fields):
        output, after = hook.respond(dict(hook_event_name=name, session_id=session, cwd=str(cwd or self.app),
                                          transcript_path=str(self.transcript), **fields), None)
        for action in after:
            action()
        return output.get("hookSpecificOutput", {}).get("additionalContext", "")

    def start(self, source="startup", **fields):
        return self.hook("SessionStart", source=source, **fields)

    def ask(self, prompt="implemente a issue #1", **fields):
        return self.hook("UserPromptSubmit", prompt=prompt, **fields)

    def answer(self, number, saida=10):
        message = dict(id="m%d" % number, model="claude-x", usage=dict(input_tokens=5, output_tokens=saida))
        with self.transcript.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(type="assistant", message=message)) + "\n")

    def reply(self, number, prompt="ajuste a tela", saida=10, **fields):
        self.hook("UserPromptSubmit", prompt=prompt, **{key: fields[key] for key in ("session", "cwd") if key in fields})
        self.answer(number, saida)
        self.hook("Stop", last_assistant_message="Pronto.", **fields)

    def usage(self):
        path = self.home / "cfg/direto-uso.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def test_on_by_default_and_one_command_turns_it_off(self):
        self.assertIn("ligado (padrão)", self.cli("ver", "--projeto", self.app))
        self.start()
        self.assertIn(MARK, self.ask())
        self.reply(1)
        self.assertEqual([row["direto"] for row in self.usage()], [True])
        self.assertNotIn("effort", self.cli("desligar", "--maquina") + self.cli("ver"))
        self.assertNotIn(MARK, self.start(session="s2") + self.ask(session="s2"))

    def test_turning_one_project_off_keeps_the_others_on(self):
        self.cli("desligar", "--projeto", self.app)
        self.assertEqual([direto.choice(path)[0] for path in (self.app, self.other)], [False, True])

    def test_on_delivers_once_and_again_only_after_compaction(self):
        self.cli("ligar", "--projeto", self.app)
        self.assertNotIn(MARK, self.start())
        self.assertNotIn(MARK, self.hook("UserPromptSubmit", prompt="<task-notification>fim</task-notification>"))
        self.assertEqual(self.ask().count(MARK), 1)
        self.assertNotIn(MARK, self.ask())
        self.assertNotIn(MARK, self.start("resume"))
        self.assertNotIn(MARK, self.ask())
        self.assertIn(MARK, self.start("compact"))
        self.assertNotIn(MARK, self.ask())

    def test_conversation_closed_before_the_first_message_still_gets_the_rules(self):
        self.cli("ligar", "--maquina")
        self.start()
        self.assertNotIn(MARK, self.start("resume"))
        self.assertIn(MARK, self.ask(cwd=self.other))

    def event(self, name, session, **fields):
        return dict(hook_event_name=name, session_id=session, cwd=str(self.app), transcript_path=str(self.transcript), **fields)

    def lose(self, event):
        """O hook roda, mas o aplicativo o cancela antes de receber a saída."""
        with contextlib.suppress(TimeoutError):
            hook.respond(event, None)

    def test_cancelled_opening_delivers_with_the_first_message(self):
        self.cli("ligar", "--maquina")
        for name, broken in (("antes-de-tudo", None), ("depois-da-escolha", contextlib.nullcontext()),
                             ("estado-sem-gravar", patch.object(hook.SessionState, "save", return_value=False)),
                             ("sem-sinal", patch.object(hook, "hold_direto", side_effect=TimeoutError))):
            with self.subTest(name):
                if broken:
                    with broken:
                        self.lose(self.event("SessionStart", name, source="startup"))
                    self.lose(self.event("UserPromptSubmit", name, prompt="primeira, cancelada"))
                self.assertEqual([self.ask(session=name).count(MARK) for _ in range(3)], [1, 0, 0])

    def test_late_or_unsaved_prompt_delivers_once(self):
        self.cli("ligar", "--maquina")
        for name, broken in (("prazo", patch.object(hook, "within", lambda deadline, work, ready, **more: dict(ready))),
                             ("sem-gravar", patch.object(hook.SessionState, "save", return_value=False))):
            with self.subTest(name):
                self.start(session=name)
                with broken:
                    self.assertEqual(self.ask(session=name).count(MARK), 1)
                if name == "prazo":  # a thread que passou do prazo termina depois da saída
                    event = self.event("UserPromptSubmit", name, prompt="implemente")
                    hook.run(dict(event, direto_guardado="regras"), {})
                    self.answer(1)
                    self.hook("Stop", session=name, last_assistant_message="Pronto.")
                    self.assertEqual([row["regras"] for row in self.usage()], ["pedido"])
                self.assertNotIn(MARK, self.ask(session=name))

    def test_compaction_never_doubles_or_delays_the_rules(self):
        self.cli("ligar", "--maquina")
        self.start()
        self.assertNotIn(MARK, self.start("compact"))  # antes da primeira mensagem, saem com ela
        self.assertEqual(self.ask().count(MARK), 1)
        with patch.object(hook.SessionState, "save", return_value=False):
            self.assertIn(MARK, self.start("compact"))
        self.start(session="s2")
        self.lose(self.event("SessionStart", "s2", source="compact"))
        self.assertEqual([self.ask(session="s2").count(MARK) for _ in range(2)], [1, 0])

    def test_choice_not_saved_still_survives_the_compaction(self):
        self.cli("ligar", "--maquina")
        with patch.object(hook.SessionState, "save", side_effect=TimeoutError):
            self.lose(self.event("SessionStart", "s1", source="startup"))
        self.assertEqual([self.ask().count(MARK), self.ask().count(MARK), self.start("compact").count(MARK)], [1, 0, 1])

    def test_notice_after_a_cancelled_opening_does_not_double_the_rules(self):
        self.cli("ligar", "--maquina")
        self.lose(self.event("SessionStart", "s1", source="startup"))
        hook.write_mark(hook.opening_mark(dict(session_id="s1")), "startup", (), False)
        texts = [self.ask("<task-notification>fim</task-notification>"), self.ask(), self.ask()]
        self.assertEqual([text.count(MARK) for text in texts], [0, 1, 0])

    def test_first_message_with_only_an_image_brings_the_rules(self):
        self.cli("ligar", "--maquina")
        self.start()
        self.assertIn(MARK, self.ask(""))
        self.assertNotIn(MARK, self.ask())

    def test_interrupted_reply_does_not_pass_its_rules_on(self):
        self.start()
        self.ask()  # interrompida: sem Stop
        self.reply(1)
        self.ask()  # interrompida, e a pessoa compacta em seguida
        self.start("compact")
        self.reply(2)
        self.assertEqual([row["regras"] for row in self.usage()], [None, "abertura"])

    def test_file_from_when_the_mode_came_off(self):
        path = self.home / "cfg/direto.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(dict(maquina=False, projetos={direto.project_key(self.app): False})), encoding="utf-8")
        self.assertEqual([direto.choice(folder)[0] for folder in (self.app, self.other)], [False, True])
        path.write_text(json.dumps(dict(maquina=False, projetos={})), encoding="utf-8")  # desligado de propósito
        self.assertFalse(direto.choice(self.other)[0])
        self.cli("ligar", "--projeto", self.app)
        self.assertEqual([direto.choice(folder)[0] for folder in (self.app, self.other)], [True, False])

    def test_measure_says_when_the_rules_came(self):
        self.cli("ligar", "--maquina")
        self.start()
        self.reply(1)
        self.reply(2)
        self.start("compact")
        self.reply(3)
        self.lose(self.event("SessionStart", "s2", source="startup"))
        hook.direto_mark(dict(session_id="s2")).unlink()  # abertura cancelada antes de guardar as regras
        hook.write_mark(hook.opening_mark(dict(session_id="s2")), "startup", (), False)
        self.reply(4, session="s2")
        self.assertEqual([row["regras"] for row in self.usage()], ["pedido", None, "abertura", "pedido"])

    def test_subagent_does_not_take_the_turn_of_the_conversation(self):
        self.cli("ligar", "--maquina")
        self.start()
        self.assertNotIn(MARK, self.ask(agent_id="a1"))
        self.assertIn(MARK, self.ask())

    def test_new_conversation_with_the_mode_off_clears_the_waiting_rules(self):
        self.cli("ligar", "--maquina")
        self.start()
        self.cli("desligar", "--maquina")
        self.start("clear")
        self.assertNotIn(MARK, self.ask())

    def test_rules_survive_the_limit_of_the_start_text(self):
        self.cli("ligar", "--maquina")
        self.start()
        self.assertIn("4. Resumo final", self.ask())
        with patch.object(hook, "CONTEXT_OTHER_LIMIT", 10):
            self.assertIn("4. Resumo final", self.start("compact"))

    def test_open_conversation_keeps_its_choice(self):
        self.cli("desligar", "--maquina")
        self.start()
        self.cli("ligar", "--projeto", self.app)
        self.assertNotIn(MARK, self.ask() + self.start("compact"))
        self.start(session="s2")
        self.assertIn(MARK, self.ask(session="s2"))
        self.cli("desligar", "--projeto", self.app)
        self.assertIn(MARK, self.start("compact", session="s2"))
        self.assertNotIn(MARK, self.start(session="s3") + self.ask(session="s3"))

    def test_project_wins_over_machine_and_machine_command_clears_it(self):
        self.cli("ligar", "--maquina")
        self.cli("desligar", "--projeto", self.app)
        inside = self.app / "sub"
        inside.mkdir()
        self.assertEqual([direto.choice(path)[0] for path in (self.app, inside, self.other)], [False, False, True])
        self.cli("desligar", "--maquina")
        self.cli("ligar", "--projeto", self.app)
        self.assertEqual([direto.choice(path)[0] for path in (self.app, inside, self.other)], [True, True, False])
        self.cli("desligar", "--maquina")
        self.assertFalse(direto.choice(self.app)[0])

    def test_worktree_follows_the_main_checkout_and_the_conversation(self):
        git = lambda *args: subprocess.run(["git", "-C", str(self.app), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                                           check=True, capture_output=True)
        git("init", "-q")
        git("commit", "-q", "--allow-empty", "-m", "x")
        tree = self.home / "wt"
        git("worktree", "add", "-q", str(tree))
        self.cli("ligar", "--projeto", self.app)
        self.assertTrue(direto.choice(tree)[0])
        self.start()
        self.reply(1, cwd=tree)
        self.assertTrue(self.usage()[0]["direto"])

    def test_correction_survives_a_folder_change_in_the_middle_of_the_reply(self):
        self.cli("ligar", "--maquina")
        self.start()
        self.hook("UserPromptSubmit", prompt="não era isso, está errado")
        self.answer(1)
        self.hook("Stop", cwd=self.other, last_assistant_message="Pronto.")
        self.assertEqual([row["correcao"] for row in self.usage()], [True])

    def test_broken_setting_keeps_the_default_and_failure_is_recorded(self):
        self.cli("desligar", "--maquina")
        path = self.home / "cfg/direto.json"
        path.write_text("{", encoding="utf-8")
        self.start()
        self.assertIn(MARK, self.ask())
        with patch.object(direto, "choice", side_effect=OSError("x")):
            self.assertIn("YABook ativo", self.start())
        self.assertEqual(direto.measure()["falhas"], 1)

    def test_measures_each_delivery_with_and_without(self):
        data = self.home / "dados"
        scaffold(data)
        (self.home / "cfg").mkdir()
        hook.write_json(hook.config_path(), dict(tasks=dict(root=str(data), machine="casa")))
        self.cli("desligar", "--maquina")
        self.cli("ligar", "--projeto", self.app)
        self.start()
        with patch.object(hook, "direto_task", return_value="card-1"):
            self.reply(1, effort=dict(level="low"))
            self.reply(2, prompt="não era isso, está errado", saida=30, effort=dict(level="high"))
        self.hook("Stop", last_assistant_message="Pronto.")  # repetido: não conta
        self.start(session="s2", cwd=self.other)
        self.reply(3, session="s2", cwd=self.other)
        found = {item["modo"]: item for item in direto.measure()["entregas"]}
        self.assertEqual(set(found), {"ligado", "desligado"})
        self.assertEqual(found["ligado"]["entrega"], "card-1")
        self.assertEqual(found["ligado"]["uso"]["total"]["saida"], 40)
        self.assertEqual(found["ligado"]["uso"]["total"]["turnos"], 2)
        self.assertEqual(found["ligado"]["correcoes"], 1)
        self.assertEqual(found["ligado"]["esforcos"], ["high", "low"])
        text = self.cli("medir")
        self.assertIn(direto.QUESTION, text)
        self.assertNotIn("não era isso", (self.home / "cfg/direto-uso.jsonl").read_text(encoding="utf-8"))

    def test_task_comes_from_the_conversation(self):
        data = self.home / "dados"
        scaffold(data)
        (self.home / "cfg").mkdir()
        hook.write_json(hook.config_path(), dict(tasks=dict(root=str(data), machine="casa")))
        path = data / "local/sessoes/abc.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(ativa="card-1")), encoding="utf-8")
        self.assertEqual(hook.direto_task("abc"), "card-1")
        path.write_text(json.dumps(dict(ativa="card-1", sem_tarefa=True)), encoding="utf-8")
        self.assertIsNone(hook.direto_task("abc"))

    def test_task_finished_in_the_reply_is_the_delivery_not_its_epic(self):
        data = self.home / "dados"
        scaffold(data)
        (self.home / "cfg").mkdir()
        cfg = dict(tasks=dict(root=str(data), machine="casa"))
        hook.write_json(hook.config_path(), cfg)
        tasks = Tasks(TaskStore(data), cfg["tasks"])
        epic = tasks.add("tarefa", "Frente", nivel="epico", coluna="andamento")["id"]
        card = tasks.add("tarefa", "Entrega", pai=epic, coluna="andamento")["id"]
        self.cli("ligar", "--maquina")
        self.start()
        capture.set_active(tasks.store, hook.state_path(dict(session_id="s1")).stem, card)
        self.hook("UserPromptSubmit", prompt="conclua a entrega")
        tasks.edit(card, dict(coluna=tasks.first_column("concluido")))
        self.hook("PostToolUse", tool_name="Read", tool_input={}, tool_response="")
        self.answer(1)
        self.hook("Stop", last_assistant_message="Pronto.")
        self.assertEqual([row["tarefa"] for row in self.usage()], [card])

    # #1042: as regras chegam ao subagente pelo SubagentStart, decidido só pelo papel e só com o Direto ligado.
    def spawn(self, agent="agent-a1", kind="general-purpose", cwd=None):
        event = dict(hook_event_name="SubagentStart", session_id="s1", cwd=str(cwd or self.app),
                     transcript_path=str(self.transcript), agent_id=agent, agent_type=kind)
        out = io.StringIO()
        self.assertEqual(direto.subagent_hook(io.StringIO(json.dumps(event)), out), 0)
        return json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"] if out.getvalue() else ""

    def logged(self):
        path = self.home / "cfg" / direto.SUBAGENTES
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def helpers_on(self):
        self.cli("ligar", "--subagentes", "--maquina")

    def test_subagent_delivery_comes_off_by_default(self):
        self.assertEqual(self.spawn(), "")
        self.assertFalse((self.home / "cfg" / direto.SUBAGENTES).exists())
        self.assertIn("Entrega aos subagentes: desligada (padrão)", direto.render(direto.measure(cwd=self.app)))
        self.helpers_on()
        self.assertIn(MARK, self.spawn())
        self.assertIn("Entrega aos subagentes: ligada (máquina)", direto.render(direto.measure(cwd=self.app)))
        self.cli("desligar", "--subagentes", "--projeto", self.app)
        self.assertEqual(self.spawn("agent-a2"), "")
        self.assertIn(MARK, self.spawn("agent-a3", cwd=self.other))
        self.cli("ligar", "--maquina")  # a escolha do Direto não apaga a dos subagentes
        self.assertEqual(self.spawn("agent-a4"), "")
        self.assertIn(MARK, self.spawn("agent-a5", cwd=self.other))

    def test_every_role_but_the_reading_ones_gets_the_rules(self):
        self.helpers_on()
        for number, kind in enumerate(("general-purpose", "claude", "fork", "yabook:leve")):
            self.assertIn(MARK, self.spawn("agent-a%d" % number, kind))
        for kind in direto.PAPEIS_LEITURA:
            self.assertEqual(self.spawn("agent-r", kind), "")
        self.assertEqual([(row["agente"], row["papel"]) for row in self.logged()],
                         [("agent-a0", "general-purpose"), ("agent-a1", "claude"), ("agent-a2", "fork"),
                          ("agent-a3", "yabook:leve")])
        self.assertEqual(set(self.logged()[0]), {"ts", "sessao", "agente", "papel", "regras"})
        self.assertIn("Subagentes com as regras: 4, claude 1", direto.render(direto.measure()))

    def test_subagent_summary_rule_spares_review_and_research(self):
        self.helpers_on()
        text = self.spawn()
        self.assertIn("4. Ao terminar uma implementação, resumo final com até 8 linhas; relatório de revisão ou de "
                      "pesquisa vai inteiro.", text)
        self.assertIn("4. Resumo final com até 8 linhas.", direto.RULES)

    def test_corrupt_log_line_does_not_stop_the_log(self):
        self.helpers_on()
        path = self.home / "cfg" / direto.SUBAGENTES
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"agente": "agent-a0"\n[1]\n', encoding="utf-8")
        self.assertIn(MARK, self.spawn("agent-a1"))
        self.assertIn(MARK, self.spawn("agent-a1"))
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(line)["agente"] for line in lines[2:]], ["agent-a1"])
        self.assertIn("Subagentes com as regras: 1", direto.render(direto.measure()))

    def test_delivers_every_time_but_logs_once(self):
        self.helpers_on()
        self.assertIn(MARK, self.spawn("agent-a1"))
        self.assertIn(MARK, self.spawn("agent-a1"))
        self.assertEqual(len(self.logged()), 1)

    def test_mode_off_gives_nobody_the_rules(self):
        self.helpers_on()
        self.cli("desligar", "--projeto", self.app)
        self.assertEqual(self.spawn(), "")
        self.assertIn(MARK, self.spawn("agent-a2", cwd=self.other))
        self.cli("desligar", "--maquina")
        self.assertEqual(self.spawn("agent-a3", cwd=self.other), "")
        self.assertEqual([row["agente"] for row in self.logged()], ["agent-a2"])

    def test_failure_gives_empty_output_and_exit_zero(self):
        with patch.object(direto, "choice", side_effect=RuntimeError):
            self.assertEqual(self.spawn(), "")

    def test_log_failure_still_delivers(self):
        self.helpers_on()
        with patch.object(direto, "_log_subagent", side_effect=OSError):
            self.assertIn(MARK, self.spawn())

    def test_verdict_line_is_asked_only_to_the_reviewer_and_only_when_on(self):
        path = self.home / "cfg/config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        config = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        for value, asked in ((None, False), ("sim", False), (False, False), (True, True)):
            path.write_text(json.dumps(dict(config, pedir_veredito=value)), encoding="utf-8")
            self.assertEqual("VEREDITO:" in self.spawn(kind=direto.REVISOR), asked)
        for kind in ("general-purpose", "yabook:desenvolvedor", "Explore"):
            self.assertEqual(self.spawn(kind=kind), "")
        self.helpers_on()
        both = self.spawn(kind=direto.REVISOR)
        self.assertTrue(MARK in both and "VEREDITO:" in both)
        path.write_text("{", encoding="utf-8")  # configuração ilegível não leva as regras junto
        self.assertIn(MARK, self.spawn(kind=direto.REVISOR))

    def test_registered_for_subagent_start(self):
        groups = json.loads((Path(direto.__file__).resolve().parents[3] / "hooks/claude.json").read_text(
            encoding="utf-8"))["hooks"]["SubagentStart"]
        self.assertEqual(groups[0]["hooks"][0]["args"][1:], ["subagente"])


if __name__ == "__main__":
    unittest.main()
