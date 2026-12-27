import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold


class HooksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, YABOOK_CONFIG=self.tmp.name + "/config.json", YABOOK_STATE=self.tmp.name + "/sessions",
                              YABOOK_QUEUE=self.tmp.name + "/queue")
        self.env.start(); self.addCleanup(self.env.stop)
        self.head = "c1"
        self.git = patch.object(hook, "git", side_effect=lambda cwd, *args: "main" if args == ("branch", "--show-current")
                                else self.head if args == ("rev-parse", "HEAD") else "")
        self.git.start(); self.addCleanup(self.git.stop)
        self.event = dict(session_id="session1", cwd=self.tmp.name)

    def test_correction_searches_the_prompt_without_asking_for_reflection(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        preference = dict(id="pref-yabook-erros-ajuste-skill", content="Investigue a causa e previna a repetição.")
        result = dict(knowledge=[], topics=[], already_delivered=0, strength=0)
        with patch.object(hook.Vault, "entries", return_value=[preference]), patch(
                "memory_runtime.retrieval.retrieve", return_value=result) as retrieve:
            response = hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="você errou"))
        self.assertEqual(retrieve.call_args.args[1], "você errou")
        context = response["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn(preference["content"], context)
        self.assertNotIn("Causa", context)

    def learn(self, stdout, command="python3 scripts/yabook_memory.py --root /m learn --input x.json", **response):
        with patch.object(hook, "apply_learning_queue") as queue:
            result = hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="Bash",
                                   tool_input={"command": command}, tool_response=dict(response, stdout=stdout)))
        return result.get("hookSpecificOutput", {}).get("additionalContext", ""), queue.called

    def test_pending_learn_reports_proposal_without_claiming_update(self):
        context, _ = self.learn(json.dumps(dict(status="pending_review", proposal="P-a12")))
        self.assertIn("proposta P-a12 pendente", context)

    def test_learn_warns_only_on_failure_pending_or_similar(self):
        updated = json.dumps(dict(status="memory_updated", changed=True), indent=2)
        self.assertEqual(self.learn(updated), ("", True))
        self.assertEqual(self.learn("Lote aplicado.\n" + updated + "\nfim"), ("", True))  # texto antes e depois
        self.assertEqual(self.learn("sem json na saída"), ("", True))
        self.assertIn("falhou", self.learn("", stderr=json.dumps(dict(error="Base mudou")))[0])
        similar = self.learn('{"aviso": 1}\n' + json.dumps(dict(status="similar_found", similar=["kn-a"])))[0]
        self.assertIn("learning.distinct", similar)

    def test_only_a_real_learn_call_is_read(self):
        failed = json.dumps(dict(error="x"))
        for command in ("python3 ferramenta.py  # roda o learn por dentro", "rg 'yabook_memory.py.*learn' scripts",
                        "cat references/memory.md | grep learn", "python3 yabook_memory.py --root /m retrieve learn"):
            self.assertEqual(self.learn(failed, command), ("", False), command)
        for command in ("cd /x && PYTHONUTF8=1 python3 -B scripts/yabook_memory.py --root /m learn --input y",
                        "rtk proxy python3 yabook_memory.py learn --input y"):
            self.assertIn("falhou", self.learn(failed, command)[0], command)

    def memory_and_tasks(self, tasks=True):
        """Configuração no formato real, gravada pelo mesmo leitor do `task init`: memory_root na raiz."""
        from memory_runtime.core import Vault
        import real_config
        memory_root = Path(self.tmp.name) / "vault"
        vault = Vault(memory_root)
        vault.bootstrap("teste")
        assessment = dict(verdict="add", reason="teste", utility="teste", application="teste",
                          evidence_status="teste")
        proposal = vault.prepare([dict(collection="records", id="kn-contexto", value=dict(
            id="kn-contexto", title="Contexto útil", content="Registro para teste", scope=["YA LABS"],
            kind="knowledge", state="confirmed", authority="explicit", activation="always",
            application="Aplicar no teste", evidence=[dict(type="test", level="automated", ref="teste")]))],
            assessment, "teste")
        vault.apply(proposal["id"], proposal["approval_hash"])
        data_root = Path(self.tmp.name) / "tasks" if tasks else None
        if tasks:
            scaffold(data_root)
        full = real_config.write(hook.config_path(), memory_root=memory_root, tasks_root=data_root,
                                 learning=dict(mode="automatic"))
        self.assertNotIn("memory_root", hook.config().get("tasks", {}))
        return TaskStore(full["tasks"]["root"]) if tasks else None

    def used_memory_turn(self):
        injected = dict(knowledge=[dict(id="kn-contexto", revision=1, title="Contexto útil",
                                        content="Registro para teste")], topics=[], already_delivered=0)
        with patch("memory_runtime.retrieval.retrieve", return_value=injected):
            hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="como ajustar o contexto útil?"))
        with patch.object(hook, "publish_automatic"), patch.object(hook, "apply_learning_queue"), \
                patch("tasks_runtime.sync_worker.schedule"):
            hook.run(dict(self.event, hook_event_name="Stop", last_assistant_message="Segui kn-contexto."))
        stats = (Path(self.tmp.name) / "hook-stats.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in stats if '"MemoriaUso"' in line or '"MemoriaVinculo"' in line]

    def test_used_memory_is_linked_to_the_session_task(self):
        store = self.memory_and_tasks()
        tasks = Tasks(store, dict(machine="casa"))
        chosen = tasks.add("tarefa", "Entrega desta conversa", coluna="pronto")["id"]
        other = tasks.add("tarefa", "Entrega de outra conversa", coluna="pronto")["id"]
        marker = store.root / "local" / "ativa.json"
        start = dict(self.event, hook_event_name="PostToolUse", tool_name="Bash",
                     tool_input={"command": "python3 yabook_tasks.py start " + chosen},
                     tool_response={"stdout": json.dumps(tasks.start(chosen, marker))})
        hook.run(start)
        tasks.start(other, marker)  # outra conversa da máquina iniciou depois
        rows = self.used_memory_turn()
        self.assertEqual(store.get(chosen)["data"].get("memorias"), ["kn-contexto"])
        self.assertFalse(store.get(other)["data"].get("memorias"))
        self.assertEqual([(row["event"], row.get("vinculados")) for row in rows], [("MemoriaUso", 1)])

    def test_memory_use_without_tasks_does_not_load_tasks_code(self):
        self.memory_and_tasks(tasks=False)
        blocked = {name: None for name in ("tasks_runtime", "tasks_runtime.capture", "tasks_runtime.memory_links")}
        with patch.dict(sys.modules, blocked):
            self.assertEqual(hook.link_used_memories({"kn-contexto": "citado"}, [dict(id="kn-contexto")], "s"), 0)
        rows = self.used_memory_turn()
        self.assertEqual([(row["event"], row.get("vinculados")) for row in rows], [("MemoriaUso", 0)])

    def test_start_resets_session_state(self):
        hook.run(dict(self.event, hook_event_name="Stop", stop_hook_active=False,
                      last_assistant_message="Pronto.\n\nPróxima etapa: rodar os testes."))
        result = hook.run(dict(self.event, hook_event_name="SessionStart", source="startup"))
        self.assertIn("YABook ativo", result["hookSpecificOutput"]["additionalContext"])
        self.assertNotIn("proxima_etapa", hook.read_json(hook.state_path(self.event)))

    def test_short_message_is_searched_without_the_previous_one(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        subject = "qual é o script para reservar fontes no Banco de Fontes?"
        short = "entra também, pode reservar os dois"
        def found(vault, query, *args, **kwargs):  # a memória só casa com o assunto da mensagem anterior
            known = [{"id": "reserva", "revision": 1}] if subject in query else []
            return {"knowledge": known, "topics": [], "already_delivered": 0, "strength": 9 if known else 0}
        with patch("memory_runtime.retrieval.retrieve", side_effect=found) as retrieve:
            hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt=subject))
            result = hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt=short))
        self.assertEqual([call.args[1] for call in retrieve.call_args_list], [subject, short])
        self.assertNotIn("reserva", result["hookSpecificOutput"]["additionalContext"])

    def test_stats_record_host_result_and_failure_reason(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        stats = Path(self.tmp.name) / "hook-stats.jsonl"
        with patch("memory_runtime.retrieval.retrieve", side_effect=ValueError("Transação interrompida")):
            hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="checklist do supervisor não chega"))
        rows = [json.loads(line) for line in stats.read_text(encoding="utf-8").splitlines()]
        failure = next(r for r in rows if r["event"] == "UserPromptSubmit")
        self.assertEqual((failure["result"], failure["error"]), ("erro", "ValueError: Transação interrompida"))
        self.assertIn(failure["host"], ("claude", "codex", "unknown"))
        self.assertNotIn("supervisor", stats.read_text(encoding="utf-8"))  # o texto do prompt não vai para o log

    def test_quoted_command_is_not_a_command(self):
        self.assertEqual(hook.yabook_commands('```\n$yabook mode: auto\n```'), [])
    def test_selected_skill_and_chain_register_auto_and_commit(self):
        selected = "[$yabook:yabook](/home/user/.codex/plugins/yabook/skills/yabook/SKILL.md)"
        self.assertEqual(hook.yabook_commands(selected + " mode: auto & do commit"), ["mode: auto", "do commit"])
    def test_chains_are_processed_in_order(self):
        self.assertEqual(hook.yabook_commands("$yabook mode: auto & mode: work & do commit"),
                         ["mode: auto", "mode: work", "do commit"])
        self.assertEqual(hook.yabook_commands("/yabook:yabook mode: auto & /yabook do commit"), ["mode: auto", "do commit"])
    def test_command_aliases_and_selected_skill_paths(self):
        for prefix in ("$yabook", "$yabook:yabook", "/yabook", "/yabook:yabook",
                       "[$yabook](/path/SKILL.md)", "[$yabook:yabook](</path with spaces/SKILL.md>)"):
            with self.subTest(prefix=prefix):
                self.assertEqual(hook.yabook_commands(prefix + " do commit"), ["do commit"])
    def test_commit_followed_by_mode_auto_without_colon(self):
        for mode in ("mode auto", "mode: auto", "mode:auto"):
            with self.subTest(mode=mode):
                commands = hook.yabook_commands("[$yabook:yabook](/path/SKILL.md) do commit & " + mode)
                self.assertEqual([hook.command_name(command) for command in commands], ["do commit", "mode auto"])
    def test_selected_skill_examples_and_open_fences_are_not_commands(self):
        selected="[$yabook:yabook](/path/SKILL.md) mode: auto & do commit"
        for text in ("> "+selected, "```text\n"+selected+"\n```", "~~~\n"+selected+"\n~~~",
                     "```\n"+selected, "    "+selected, "\t"+selected, "`"+selected+"`",
                     "Exemplo: "+selected, "[outra-skill](/path/SKILL.md) do commit", "$yabook:outra do commit"):
            with self.subTest(text=text):
                self.assertEqual(hook.yabook_commands(text), [])
    def test_ampersands_inside_goal_are_not_commands(self):
        for goal in ('"revisar & do push"', "'revisar & do push'", "`revisar & do push`", r"revisar \& do push"):
            self.assertEqual(hook.yabook_commands("$yabook mode: auto "+goal), ["mode: auto "+goal])
    def commit(self, head):
        call = dict(self.event, tool_name="Bash", tool_input={"command": "rtk git commit -m 'fix: x'"})
        hook.run(dict(call, hook_event_name="PreToolUse"))
        self.head = head
        hook.run(dict(call, hook_event_name="PostToolUse"))

    def test_tools_and_stop_return_no_text(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name, "learning": {"mode": "automatic", "checkpoint": "hook"}})
        hook.run(dict(self.event, hook_event_name="SessionStart", source="startup"))
        hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="Edit"))
        self.commit("c2")
        for name, tool in (("PreToolUse", "Bash"), ("PreToolUse", "Edit"), ("PostToolUse", "Bash")):
            self.assertEqual(hook.run(dict(self.event, hook_event_name=name, tool_name=tool,
                                           tool_input={"command": "ls"}, tool_response={"stdout": "a"})), {})
        stop = dict(self.event, hook_event_name="Stop", stop_hook_active=False,
                    last_assistant_message="Feito.\n\nPróxima etapa: fluxo concluído.")
        self.assertEqual(hook.run(stop), {})  # a curadoria por continuação saiu (#841)
        stats = (Path(self.tmp.name) / "hook-stats.jsonl").read_text(encoding="utf-8")
        self.assertNotIn('"Stop"', stats)

    def test_prompt_without_clues_injects_nothing(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        strong = dict(knowledge=[], topics=[], already_delivered=0, strength=9)
        with patch("memory_runtime.retrieval.retrieve", return_value=strong) as retrieve:
            self.assertEqual(hook.run(dict(self.event, hook_event_name="UserPromptSubmit",
                                           prompt="o checklist não chega no supervisor")), {})
            self.assertEqual(hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="1 - pode. 2 - pode")), {})
        self.assertEqual(retrieve.call_count, 1)  # confirmação não gera busca própria

    def test_clue_brings_only_what_the_agent_uses(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        found = dict(revision="f" * 64, query="o checklist não chega", degraded=False, already_delivered=0, strength=9,
                     truncated=False, knowledge=[{"id": "a1", "revision": 3, "title": "Checklist", "content": "Envie antes.",
                                                  "conditions": "Só no supervisor", "state": "inferred"}], topics=[])
        prompt = dict(self.event, hook_event_name="UserPromptSubmit", prompt="o checklist não chega no supervisor")
        with patch("memory_runtime.retrieval.retrieve", return_value=found):
            text = hook.run(prompt)["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(json.loads(text[text.index("{"):]), {"knowledge": [
            {"id": "a1", "title": "Checklist", "content": "Envie antes.", "conditions": "Só no supervisor", "state": "inferred"}]})
        state = hook.read_json(hook.state_path(self.event))
        self.assertIn("own:a1@3", state["delivered"])  # a revisão continua no estado: registro novo volta a ser entregue
        with patch("memory_runtime.retrieval.retrieve", return_value=dict(found, degraded=True, truncated=True)):
            text = hook.run(prompt)["hookSpecificOutput"]["additionalContext"]
        self.assertIn('"degraded": true, "truncated": true', text)  # aviso ligado chega

    def test_fixed_notices_come_once_until_compaction(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        titles = dict(knowledge=[], others=[{"id": "b1", "revision": 1, "title": "Outro"}], topics=[], already_delivered=0, strength=9)
        known = dict(knowledge=[], topics=[], already_delivered=2, strength=9)

        def ask(result):
            with patch("memory_runtime.retrieval.retrieve", return_value=result):
                output = hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="o checklist não chega no supervisor"))
            return output.get("hookSpecificOutput", {}).get("additionalContext", "")
        for _ in range(2):
            self.assertIn("abra com show", ask(titles))
            again = ask(titles)
            self.assertIn("b1", again)  # a pista chega; só a explicação não se repete
            self.assertNotIn("abra com show", again)
            self.assertIn("já entregues", ask(known))
            self.assertEqual(ask(known), "")
            hook.run(dict(self.event, hook_event_name="SessionStart", source="compact"))

    def opening(self, source, lines=None):
        path = Path(self.tmp.name) / "conversa.jsonl"
        if lines is not None:
            path.write_text("\n".join(json.dumps(line, ensure_ascii=False) for line in lines), encoding="utf-8")
        return hook.run(dict(self.event, hook_event_name="SessionStart", source=source,
                             transcript_path=str(path)))["hookSpecificOutput"]["additionalContext"]

    def test_resumed_conversation_does_not_repeat_the_opening(self):
        full = self.opening("startup")
        kept = dict(type="attachment", attachment=dict(type="hook_additional_context", hookEvent="SessionStart", content=[full]))
        quoted = dict(type="user", message=dict(content='"hook_additional_context" ' + full))
        cut = dict(type="system", subtype="compact_boundary")
        far = dict(cwd="C:/" + "pasta/" * 40, gitBranch="b" * 250, sessionId="x" * 200, **cut)  # marcador longe do começo da linha
        for case in ([], [quoted], [kept, cut], [kept, cut, quoted], [kept, far]):  # sem prova de que ela está na conversa, vai inteira
            self.assertIn(hook.METHOD, self.opening("resume", case), case)
        with patch.object(hook, "tasks_capture", side_effect=lambda name, *a: "YABook Tasks: ativa @7" if name == "session_start" else ""):
            short = self.opening("resume", [cut, kept, quoted, dict(type="user", message='"compact_boundary"')])  # citado não corta
        self.assertNotIn(hook.METHOD, short)
        self.assertIn("Continuam valendo", short)
        self.assertIn("YABook Tasks: ativa @7", short)  # tarefas e avisos mudam: sempre chegam
        self.assertLess(len(short), 200)
        self.assertIn(hook.METHOD, self.opening("compact"))

    def test_resumed_conversation_gets_what_changed(self):
        full = self.opening("startup")
        kept = [dict(type="attachment", attachment=dict(type="hook_additional_context", hookEvent="SessionStart", content=[full]))]
        with patch.object(hook, "METHOD", hook.METHOD + "Regra nova.\n"):
            self.assertIn("Regra nova.", self.opening("resume", kept))
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name + "/sem-base"})
        self.opening("startup")
        with patch("memory_runtime.views.session_sections", return_value=dict(
                scope=[], preferences=[dict(id="p", title="Limite novo")], profile=[], topics=[], conditional=[], index=[])):
            changed = self.opening("resume", kept)
        self.assertIn("Limite novo", changed)
        self.assertNotIn(hook.METHOD, changed)

    def test_prompt_asks_for_the_limit_and_explains_the_titles(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name, "memory_floor": 4})
        found = dict(knowledge=[{"id": "a1", "revision": 1}], others=[{"id": "b1", "revision": 1, "title": "Outro"}],
                     topics=[], already_delivered=0, strength=9)
        with patch("memory_runtime.retrieval.retrieve", return_value=found) as retrieve:
            context = hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="o checklist não chega no supervisor"))
        self.assertEqual((retrieve.call_args.kwargs["limit"], retrieve.call_args.kwargs["floor"]), (2, 4))
        text = context["hookSpecificOutput"]["additionalContext"]
        self.assertIn("abra com show", text)
        self.assertIn('{"knowledge": [{"id": "a1"}], "others": [{"id": "b1", "title": "Outro"}]}', text)  # sem campo interno
        row = json.loads((Path(self.tmp.name) / "hook-stats.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((row["ids"], row["titulos"]), (["a1"], 1))  # título não conta como registro entregue

    def test_weak_clues_are_decided_by_strength_not_count(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        three = [{"id": "a%d" % n, "revision": 1} for n in range(3)]
        weak = dict(knowledge=three, topics=[], already_delivered=0, strength=1)
        with patch("memory_runtime.retrieval.retrieve", return_value=weak):
            context = hook.run(dict(self.event, hook_event_name="UserPromptSubmit",
                                    prompt="o checklist não chega no supervisor depois da sincronização"))
        context = context["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Pistas fracas", context)
        self.assertNotIn("strength", context)

    def test_short_continuation_skips_memory_lookup(self):
        self.assertFalse(hook.needs_memory("pode implementar"))
        self.assertFalse(hook.needs_memory("certo, prossiga"))
        self.assertFalse(hook.needs_memory("1 - pode. 2 - pode"))
        self.assertTrue(hook.needs_memory("o checklist não chega no supervisor"))

    def test_internal_error_never_blocks(self):
        import io
        with patch.object(hook, "run", side_effect=FileNotFoundError("x")), patch("sys.stderr", io.StringIO()):
            for name in ("UserPromptSubmit", "SessionStart", "Stop", "PreToolUse"):
                event = io.StringIO(json.dumps(dict(self.event, hook_event_name=name)))
                self.assertEqual(hook.main([], event), 0, name)
            self.assertEqual(hook.main([], io.StringIO("não é json")), 0)
    def test_commands_are_read_by_intent_not_spelling(self):
        def names(text):
            return [hook.command_name(command) for command in hook.yabook_commands(text)]
        for text in ("yabook mode auto.", "yabook mode auto;", "yabook mode autop", "/yabook:yabook Modo automático",
                     "$yabook auto, implemente", "ok, $yabook mode auto e segue"):
            self.assertEqual(names(text), ["mode auto"], text)
        self.assertEqual(names("yabook mode auto & dev"), ["mode auto", "dev"])
        self.assertEqual(hook.intended_mode("mode: auto - faça x"), ("auto", "faça x"))
        for text in ("veja: yabook mode auto", "use `/yabook:yabook mode auto` depois", "veja em a/yabook mode auto"):
            self.assertEqual(names(text), [], text)
    def test_start_delivers_memory_whole_even_with_long_rules_and_tasks(self):
        # Antes um corte único em 6.500 caracteres levava a memória, que vem por último (#903).
        from memory_runtime.core import Vault
        vault = Vault(Path(self.tmp.name) / "memoria"); vault.bootstrap("demo")
        changes = [dict(collection="records", id="pref-regra-%02d" % n, value=dict(
            title="Regra permanente %02d" % n, kind="preference", scope=["Pessoa"], authority="explicit",
            activation="always", state="confirmed", content=("Regra %02d: " % n) + "texto longo " * 20,
            application="Sempre", evidence=[dict(type="conversation", ref="teste", level="statement")])) for n in range(13)]
        changes += [dict(collection="records", id="perfil-%d" % n, value=dict(changes[0]["value"], kind="profile",
                         title="Perfil %d" % n, content="trabalha com lojas " * 30)) for n in range(2)]
        proposal = vault.prepare(changes, dict(verdict="add", reason="t", utility="t", application="t",
                                               evidence_status="t"), "test")
        vault.apply(proposal["id"], proposal["approval_hash"])
        hook.write_json(hook.config_path(), {"memory_root": str(vault.root)})
        with patch.object(hook, "tasks_capture", side_effect=lambda kind, *a: "t" * 5000 if kind == "session_start" else ""):
            text = hook.run(dict(self.event, hook_event_name="SessionStart", source="startup"))["hookSpecificOutput"]["additionalContext"]
        lines = text.splitlines()
        # Com id e revisão no texto, cabiam 10 das 13 preferências e nenhum perfil.
        self.assertEqual(sum(l.startswith("- Regra permanente ") for l in lines), 13)
        self.assertEqual(sum(l.startswith("- Perfil ") for l in lines), 2)
        for internal in ("revision", "pref-regra-", "perfil-"):
            self.assertNotIn(internal, text)
        state = json.loads(hook.state_path(self.event).read_text(encoding="utf-8"))
        self.assertEqual(len(state["delivered"]), 15)  # o controle do que já foi entregue continua com id e revisão
        self.assertTrue(text.rstrip().endswith("experiências/evidências só quando necessárias."))
        self.assertLessEqual(len(text), hook.CONTEXT_OTHER_LIMIT + 4200 + 300)

    def test_memory_failure_degrades(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        import sqlite3
        with patch("memory_runtime.retrieval.retrieve", side_effect=sqlite3.OperationalError("locked")), \
             patch("memory_runtime.views.session_sections", side_effect=sqlite3.OperationalError("locked")):
            result = hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="checklist do supervisor"))
            self.assertIn("indisponível", result["hookSpecificOutput"]["additionalContext"])
            result = hook.run(dict(self.event, hook_event_name="SessionStart", source="startup"))
            self.assertIn("indisponível", result["hookSpecificOutput"]["additionalContext"])


if __name__ == "__main__": unittest.main()
