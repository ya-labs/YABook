"""#693: agentes `$n` como frente de trabalho do chat, compartilhados entre Claude e Codex."""
import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
import yabook_tasks
from tasks_runtime import agents, capture, events, fronts, rounds
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV

TZ = datetime.timezone(datetime.timedelta(hours=-3))
WHEN = datetime.datetime(2026, 12, 10, 18, 40, tzinfo=TZ)
ANSWER = "Implementei o registro.\n\n**Próxima etapa:** rodar a suíte."


class AgentsTest(unittest.TestCase):
    def setUp(self):
        for name in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID"):  # o chat que roda o teste não é o autor
            if name in os.environ:
                self.addCleanup(os.environ.__setitem__, name, os.environ.pop(name))
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        env = patch.dict(os.environ, dict(GIT_ENV, YABOOK_CONFIG=str(self.base / "config.json")))
        env.start(); self.addCleanup(env.stop)
        self.root = self.base / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root)
        self.tasks = Tasks(self.store, dict(machine="casa"))
        self.epic = self.tasks.add("tarefa", "Épico de agentes", coluna="pronto")["id"]
        self.fix = self.tasks.add("tarefa", "Ajuste fora do épico", coluna="pronto")["id"]
        self.cfg = dict(tasks=dict(root=str(self.root), machine="casa"))
        self.config = self.base / "config.json"
        self.config.write_text(json.dumps(self.cfg), encoding="utf-8")
        for session in ("claude-s", "codex-s"):
            capture.set_active(self.store, session, self.epic)

    def cli(self, *argv):
        with patch("tasks_runtime.sync_worker.schedule"), patch("sys.stdout") as out:
            code = yabook_tasks.main(["--config", str(self.config), *argv])
        return code, json.loads("".join(call.args[0] for call in out.write.call_args_list))

    def app_record(self, name, **data):
        folder = self.base / "app" / "claude-code-sessions" / "conta" / "projeto"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ("local_%s.json" % name)).write_text(json.dumps(data), encoding="utf-8")
        records = patch.object(agents, "app_folders", create=True, return_value=[self.base / "app"])
        records.start(); self.addCleanup(records.stop)

    def test_chat_that_the_app_continued_under_a_new_id_keeps_the_number(self):
        owner = agents.create(self.store, "claude", "casa", "antiga", self.epic, WHEN)
        self.app_record("chat", cliSessionId="nova", priorCliSessionIds=["antiga"])
        again = agents.ensure(self.store, "claude", "casa", "nova", self.fix, WHEN)  # card da branch nova
        self.assertEqual(again["numero"], owner["numero"])
        self.assertEqual([chat["conversa"] for chat in again["chats"]], ["antiga", "nova"])
        self.assertEqual((again["frente"], again["tarefas"]), (self.epic, [self.epic, self.fix]))
        self.assertEqual(len(agents.all_agents(self.store)), 1)

    def test_continued_chat_keeps_the_number_in_the_title_before_it_has_a_task(self):
        agents.create(self.store, "claude", "casa", "antiga", self.epic, WHEN)
        self.app_record("chat", cliSessionId="nova", priorCliSessionIds=["antiga"], title="Nome", titleSource="tool")
        self.assertEqual(capture.app_number(self.cfg, "sessao-nova", "claude", "nova"), "$1")

    def test_fork_and_unknown_conversation_get_their_own_number(self):
        agents.create(self.store, "claude", "casa", "antiga", self.epic, WHEN)
        self.app_record("fork", cliSessionId="ramo", priorCliSessionIds=["antiga"], forkedFromSessionId="local_x")
        for conversation, number in (("ramo", 2), ("outra", 3)):
            self.assertEqual(agents.ensure(self.store, "claude", "casa", conversation, self.fix, WHEN)["numero"], number)

    def test_merging_a_duplicate_previews_first_and_keeps_its_record(self):
        agents.create(self.store, "claude", "casa", "antiga", self.epic, WHEN)
        agents.create(self.store, "claude", "casa", "nova", self.fix, WHEN)
        folder = self.root / "agentes"
        before = [path.read_bytes() for path in sorted(folder.glob("*.json"))]
        preview = self.cli("agente", "unir", "$2", "$1", "--previa")[1]
        self.assertEqual((preview["de"], preview["para"], preview["chats"], preview["tarefas"]), (2, 1, 1, [self.fix]))
        self.assertEqual([path.read_bytes() for path in sorted(folder.glob("*.json"))], before)
        for _ in range(2):  # repetir termina ou não muda nada
            self.assertEqual(self.cli("agente", "unir", "$2", "$1")[0], 0)
        self.assertEqual([item["numero"] for item in agents.listing(self.store)["agentes"]], [1])
        self.assertEqual(agents.find_chat(self.store, "claude", "nova")["numero"], 1)
        kept, gone = agents.get(self.store, 1), agents.get(self.store, 2)
        self.assertEqual((len(kept["chats"]), kept["tarefas"]), (2, [self.epic, self.fix]))
        self.assertEqual((gone["estado"], gone["mesclado_em"], len(gone["chats"]), gone["tarefas"]), ("mesclado", 1, 1, [self.fix]))

    def test_merging_refuses_the_owner_of_a_front_as_the_one_that_goes_away(self):
        from tasks_runtime import fronts
        agents.create(self.store, "claude", "casa", "antiga", self.epic, WHEN)
        agents.create(self.store, "claude", "casa", "nova", self.fix, WHEN)
        fronts.define(self.store, "+Tasks", agent="$1", machine="casa")
        for numbers in (("$1", "$2"), ("$2", "$2")):
            code, result = self.cli("agente", "unir", *numbers)
            self.assertNotEqual(code, 0)
        self.assertEqual([item["numero"] for item in agents.listing(self.store)["agentes"]], [1, 2])

    def number_after(self, conversation):
        return agents.ensure(self.store, "claude", "casa", conversation, self.fix, WHEN)["numero"]

    def test_earlier_id_that_is_another_chats_current_one_is_ignored(self):
        agents.create(self.store, "claude", "casa", "alheia", self.epic, WHEN)
        self.app_record("outro", sessionId="local_outro", cliSessionId="alheia")
        self.app_record("chat", sessionId="local_chat", cliSessionId="nova", priorCliSessionIds=["alheia"])
        self.assertEqual(self.number_after("nova"), 2)

    def test_imported_transcript_and_copy_of_the_same_chat_do_not_hide_the_earlier_id(self):
        agents.create(self.store, "claude", "casa", "antiga", self.epic, WHEN)
        self.app_record("indice", sessionId="local_antiga", cliSessionId="antiga", adoptedFromOtherSurface=True,
                        lastActivityAt=1000)
        self.app_record("copia", sessionId="local_chat", cliSessionId="antiga")
        self.app_record("chat", sessionId="local_chat", cliSessionId="nova", priorCliSessionIds=["antiga"],
                        priorCliSessionLeftAt=dict(antiga=2000))
        self.assertEqual(self.number_after("nova"), 1)

    def test_number_chosen_with_vincular_stays_after_the_next_continuation(self):
        agents.create(self.store, "claude", "casa", "primeira", self.epic, WHEN)
        agents.reserve(self.store, "casa")
        agents.ensure(self.store, "claude", "casa", "segunda", self.fix, WHEN)
        agents.bind(self.store, "$2", "claude", "casa", "segunda", WHEN)
        for order, left in ((["primeira", "segunda"], None), (["segunda", "primeira"], dict(primeira=1000, segunda=2000))):
            self.app_record("chat", cliSessionId="terceira", priorCliSessionIds=order, priorCliSessionLeftAt=left)
            self.assertEqual(agents._earlier_conversations("terceira")[0], "segunda")
        self.assertEqual(self.number_after("terceira"), 2)

    def test_unexpected_record_is_treated_as_missing(self):
        for name, data in (("lista", ["nova"]), ("numero", dict(cliSessionId="nova", priorCliSessionIds=5)),
                           ("objetos", dict(cliSessionId="nova", priorCliSessionIds=[{}, 3], priorCliSessionLeftAt=[1])),
                           ("outro", dict(cliSessionId=["nova"], sessionId=7))):
            folder = self.base / "app" / "claude-code-sessions" / "conta" / "projeto"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / ("local_%s.json" % name)).write_text(json.dumps(data), encoding="utf-8")
        with patch.object(agents, "app_folders", return_value=[self.base / "app"]):
            self.assertEqual(self.number_after("nova"), 1)

    def test_reminder_to_the_number_that_left_still_arrives_after_merging(self):
        from tasks_runtime import reminders
        agents.create(self.store, "claude", "casa", "antiga", self.epic, WHEN)
        agents.create(self.store, "claude", "casa", "nova", self.fix, WHEN)
        for target in ("agente:$2", "agente:$2@casa"):
            reminders.create(self.root, "casa", "recado para " + target, target, store=self.store)
        agents.merge(self.store, "$2", "$1")
        found = reminders.deliver(self.store, "casa", agent="claude", conversation="nova", agent_id=1)
        self.assertEqual(len(found), 2)
        self.assertEqual(len(agents.sheet(self.store, "$1")["lembretes"]), 2)

    def test_merging_while_one_still_works_needs_saying_so(self):
        agents.create(self.store, "claude", "casa", "antiga", self.epic, WHEN)
        agents.create(self.store, "claude", "casa", "nova", self.fix)  # usado agora
        preview = self.cli("agente", "unir", "$2", "$1", "--previa")[1]
        self.assertEqual(preview["trabalhando"], [2])
        self.assertIn("--mesmo-trabalhando", preview["aviso"])
        code, result = self.cli("agente", "unir", "$2", "$1")
        self.assertIn("--mesmo-trabalhando", result["error"])
        self.assertEqual(self.cli("agente", "unir", "$2", "$1", "--mesmo-trabalhando")[0], 0)
        self.assertEqual(self.cli("agente", "unir", "$2", "$1")[0], 0)  # repetir não muda nada

    def test_merging_into_a_concluded_agent_and_taking_a_merged_number_are_refused(self):
        agents.create(self.store, "claude", "casa", "antiga", self.epic, WHEN)
        agents.create(self.store, "claude", "casa", "nova", self.fix, WHEN)
        agents.update(self.store, "$1", conclude=True)
        with self.assertRaisesRegex(ValueError, "concluído"):
            agents.merge(self.store, "$2", "$1")
        agents.merge(self.store, "$1", "$2")
        with self.assertRaisesRegex(ValueError, r"use \$2"):
            agents.bind(self.store, "$1", "claude", "casa", "outra")
        self.assertEqual(agents.get(self.store, 1)["estado"], "mesclado")

    def test_imported_chat_that_the_person_used_again_keeps_its_own_number(self):
        agents.create(self.store, "claude", "casa", "antiga", self.epic, WHEN)
        self.app_record("indice", sessionId="local_antiga", cliSessionId="antiga", adoptedFromOtherSurface=True,
                        lastActivityAt=3000)
        self.app_record("chat", sessionId="local_chat", cliSessionId="nova", priorCliSessionIds=["antiga"],
                        priorCliSessionLeftAt=dict(antiga=2000))
        self.assertEqual(self.number_after("nova"), 2)

    def test_list_order_rules_when_some_leaving_time_is_missing_or_invalid(self):
        for moments in (dict(primeira=1000), dict(primeira=1000, segunda="ontem")):
            self.app_record("chat", cliSessionId="terceira", priorCliSessionIds=["primeira", "segunda"],
                            priorCliSessionLeftAt=moments)
            self.assertEqual(agents._earlier_conversations("terceira"), ["segunda", "primeira"])

    def test_owner_emptied_by_vincular_can_be_taken_again(self):
        agents.create(self.store, "claude", "casa", "antiga", self.epic, WHEN)
        agents.reserve(self.store, "casa")
        agents.bind(self.store, "$2", "claude", "casa", "antiga", WHEN)
        self.assertEqual(agents.get(self.store, 1)["estado"], "mesclado")
        agents.bind(self.store, "$1", "claude", "casa", "nova", WHEN)
        self.assertEqual((agents.get(self.store, 1)["estado"], agents.find_chat(self.store, "claude", "nova")["numero"]),
                         ("ativo", 1))

    def test_metrics_count_agent_deliveries_and_sheet_openings_without_text(self):
        from tasks_runtime import metrics, panel, reminders
        today = datetime.date.today().isoformat()
        agents.create(self.store, "claude", "casa", "chat-1", self.epic)
        item = reminders.create(self.root, "casa", "rever a janela secreta", "agente:$1", store=self.store)
        for _ in range(2):  # exibir de novo não conta outra entrega
            reminders.deliver(self.store, "casa", agent="claude", conversation="chat-1", agent_id=1)
        with patch.object(reminders, "_now", return_value=WHEN - datetime.timedelta(days=30)):
            reminders.create(self.root, "casa", "esquecido", "agente:$1", store=self.store)
        counts = reminders.counts(self.root, "casa", today)["agente"]
        self.assertEqual((counts["entregues"], counts["sem_entrega_7_dias"]), (1, 1))
        from tasks_runtime import events  # #738: ficha aberta
        events.record(self.root, "casa", "quadro", "agente_ficha", analisado=True, alvo=1)
        day = metrics._tasks(self.root, "casa", today)
        summary = panel.build([dict(dia=today, maquina="casa", tarefas=day)])
        self.assertEqual(summary["tarefas"]["agentes"]["fichas_abertas"], 1)
        self.assertEqual(summary["tarefas"]["lembretes"]["agente"]["entregues"], 1)
        text = json.dumps(day, ensure_ascii=False) + panel.render(summary)
        self.assertIn("ficha do agente aberta 1 vezes", text)
        self.assertNotIn("secret", text)
        self.assertEqual(item["destino"]["valor"], "$1@casa")

    def test_same_number_on_two_machines_keeps_chat_ownership(self):
        home = agents.create(self.store, "claude", "casa", "home", self.epic, WHEN)
        work = {**home, "_arquivo": "trabalho-1.json", "maquina": "trabalho",
                "chats": [dict(provedor="claude", conversa="work")]}
        agents.save(self.store, work)
        for machine, conversation in (("casa", "home"), ("trabalho", "work")):
            rounds.record(self.store, machine, self.epic, "claude", conversation, "", ANSWER, WHEN)
        chats = {item["conversa"]: item for item in rounds.chats(self.store, now=WHEN)}
        self.assertEqual(chats["home"]["agente_rotulo"], "$1@casa")
        self.assertEqual(chats["work"]["agente_rotulo"], "$1@trabalho")
        self.assertNotEqual(chats["home"]["agente_chave"], chats["work"]["agente_chave"])
        with self.assertRaisesRegex(ValueError, "ambíguo"):
            agents.get(self.store, "$1")
        self.assertEqual(agents.get(self.store, "$1@trabalho")["_arquivo"], "trabalho-1.json")

    def test_first_round_creates_the_agent_and_later_rounds_reuse_it(self):
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude", "", ANSWER, WHEN)
        capture.set_active(self.store, "claude-s", self.fix)  # ajuste pontual no mesmo chat
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude", "", "Corrigi o ajuste.", WHEN)
        found = agents.all_agents(self.store)
        self.assertEqual([item["numero"] for item in found], [1])
        self.assertEqual(found[0]["frente"], self.epic)
        self.assertEqual(found[0]["tarefas"], [self.epic, self.fix])
        self.assertEqual(rounds.history(self.store, self.fix)[0]["agente_id"], 1)

    def test_codex_takes_over_the_claude_agent_and_resumes_without_transcript(self):
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude", "", ANSWER, WHEN)
        capture.record_round(self.cfg, "codex-s", "codex", "chat-codex", "", "Comecei pelo Codex.", WHEN)
        self.assertEqual([item["numero"] for item in agents.all_agents(self.store)], [1, 2])
        capture.mark_call(self.cfg, "codex-s", "codex", "chat-codex")
        code, result = self.cli("agente", "vincular", "$1")
        self.assertEqual((code, result["agente"], result["frente"]), (0, 1, self.epic))
        self.assertEqual(agents.get(self.store, 2)["estado"], "mesclado")
        self.assertEqual([chat["provedor"] for chat in agents.get(self.store, 1)["chats"]], ["claude", "codex"])
        capture.record_round(self.cfg, "codex-s", "codex", "chat-codex", "", "Segui do Codex.", WHEN)
        self.assertEqual({item["agente_id"] for item in rounds.history(self.store, self.epic)}, {1, 2})
        self.assertEqual(rounds.history(self.store, self.epic)[-1]["agente_id"], 1)
        code, resumed = self.cli("retomar", "$1")
        self.assertEqual(resumed["frente"]["id"], self.epic)
        self.assertEqual(resumed["frente"]["rodadas"][-1]["agente"], "codex")
        _, listed = self.cli("agente", "lista")
        self.assertEqual([item["numero"] for item in listed["agentes"]], [1])

    def test_conversations_list_the_agent_of_each_chat(self):
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude", "", ANSWER, WHEN)
        capture.record_round(self.cfg, "codex-s", "codex", "chat-codex", "", "Comecei pelo Codex.", WHEN)
        capture.mark_call(self.cfg, "codex-s", "codex", "chat-codex")
        self.cli("agente", "vincular", "$1")
        chats = rounds.chats(self.store, now=WHEN + datetime.timedelta(hours=1))
        self.assertEqual({(chat["agente"], chat["agente_id"]) for chat in chats}, {("claude", 1), ("codex", 1)})

    def test_board_events_record_the_calling_agent_only_when_unambiguous(self):
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude", "", ANSWER, WHEN)
        capture.mark_call(self.cfg, "claude-s", "claude", "chat-claude")
        self.tasks.edit(self.fix, dict(proximo_passo="testar"))
        last = events.read_all(self.root)[-1]
        self.assertEqual((last["agente_id"], last["provedor"], last["conversa"]), (1, "claude", "chat-claude"))
        capture.mark_call(self.cfg, "codex-s", "codex", "chat-codex")
        self.tasks.edit(self.fix, dict(proximo_passo="validar"))
        self.assertNotIn("agente_id", events.read_all(self.root)[-1])

    def test_front_change_and_conclusion(self):
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude", "", ANSWER, WHEN)
        self.cli("agente", "frente", "$1", "--tarefa", "@2")
        self.assertEqual(agents.get(self.store, 1)["frente"], self.fix)
        self.cli("agente", "concluir", "$1")
        self.assertEqual(self.cli("agente", "lista")[1]["agentes"], [])
        code, error = self.cli("agente", "vincular", "$1")
        self.assertEqual(code, 1)
        self.assertIn("Conversa não identificada", error["error"])

    def test_agent_with_old_findings_still_opens_everywhere_without_showing_them(self):
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude", "", ANSWER, WHEN)
        legacy = agents.get(self.store, 1)
        legacy["achados"] = [dict(ts="2026-12-10T10:00:00-03:00", texto="achado antigo", tarefa=None)]
        agents.save(self.store, legacy)
        for argv in (("lista",), ("mostrar", "$1"), ("retomar", "$1")):
            self.assertEqual(self.cli("agente", *argv)[0], 0, argv)
        self.assertNotIn("achado antigo", json.dumps(agents.resume(self.store, 1), ensure_ascii=False))
        self.assertNotIn("achados_pendentes", agents.board_list(self.store)[0])
        self.assertEqual(agents.get(self.store, 1)["achados"][0]["texto"], "achado antigo")  # o dado fica

    def test_chat_title_is_applied_once_and_respects_a_name_given_by_the_person(self):
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude", "", ANSWER, WHEN)
        expected = "Épico de agentes"
        self.assertEqual(capture.chat_title(self.cfg, "claude-s", "claude", "chat-claude"), expected)
        self.assertEqual(capture.chat_title(self.cfg, "claude-s", "claude", "chat-claude", expected), "")
        capture.set_active(self.store, "claude-s", self.fix)  # a frente do agente continua na primeira tarefa
        self.assertEqual(capture.chat_title(self.cfg, "claude-s", "claude", "chat-claude", "Meu nome"), "")
        self.assertEqual(capture.chat_title(self.cfg, "claude-s", "claude", "chat-claude", expected),
                         "Ajuste fora do épico")
        # A renomeação anterior falhou e o chat ficou com um título automático mais antigo: ainda não é nome da pessoa.
        capture.set_active(self.store, "claude-s", self.epic)
        self.assertEqual(capture.chat_title(self.cfg, "claude-s", "claude", "chat-claude", expected), expected)
        self.assertEqual(capture.chat_title(self.cfg, "sem-agente", "claude", "outro"), "")

    def test_ticket_chat_keeps_its_title_while_other_tasks_become_active(self):
        ticket = self.tasks.add("demanda", "Comissão por produto", coluna="pronto", demanda="101")["id"]
        other = self.tasks.add("demanda", "Romaneio por placa", coluna="pronto", demanda="202")["id"]
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude", "", ANSWER, WHEN)
        title = lambda current="": capture.chat_title(self.cfg, "claude-s", "claude", "chat-claude", current)
        expected = "101 Comissão por produto"
        capture.set_active(self.store, "claude-s", ticket)
        self.assertEqual(title(), expected)
        for task in (self.fix, self.epic):  # issue criada no meio do chamado e volta ao épico depois do merge
            capture.set_active(self.store, "claude-s", task)
            self.assertEqual(title(expected), "")
        self.assertEqual(title("Meu nome"), expected)
        self.assertEqual(title(expected), "")
        capture.set_active(self.store, "claude-s", other)
        self.assertEqual(title(expected), "202 Romaneio por placa")

    def test_chat_already_on_a_ticket_starts_keeping_its_title_without_a_new_start(self):
        ticket = self.tasks.add("demanda", "Comissão por produto", coluna="pronto", demanda="101")["id"]
        capture.set_active(self.store, "claude-s", ticket)
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude", "", ANSWER, WHEN)
        path = capture._session_file(self.store, "claude-s")
        expected = "101 Comissão por produto"
        state = dict(capture._read(path, {}), titulo_aplicado=expected)
        state.pop("chamado")  # sessão aberta antes da #804, já com o título do chamado
        capture._write_session(path, state)
        self.assertEqual(capture.chat_title(self.cfg, "claude-s", "claude", "chat-claude", expected), "")
        capture.set_active(self.store, "claude-s", self.fix)
        self.assertEqual(capture.chat_title(self.cfg, "claude-s", "claude", "chat-claude", expected), "")

    def test_chat_title_is_the_inherited_code_and_the_current_task(self):
        self.tasks.edit(self.epic, dict(nivel="epico", projeto="1234"))
        self.tasks.edit(self.fix, dict(pai=self.epic))
        data = agents.create(self.store, "claude", "casa", "chat-claude", self.fix, WHEN)
        self.assertEqual(agents.title(self.store, data), "1234 Ajuste fora do épico")
        self.assertEqual(agents.title(self.store, data, self.epic), "1234 Épico de agentes")

    def test_closed_front_suggests_the_change_only_once(self):
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude", "", ANSWER, WHEN)
        capture.set_active(self.store, "claude-s", self.fix)
        ask = lambda: capture.prompt(self.cfg, "claude-s", WHEN, "siga", "claude", "chat-claude")
        self.assertNotIn("frente do agente", ask())  # frente ainda aberta
        self.tasks.edit(self.epic, dict(coluna=self.tasks.first_column("concluido")))
        first = ask()
        self.assertIn("a frente do agente $1 (@1 Épico de agentes) já foi concluída", first)
        self.assertIn("task agente frente 1@casa --tarefa @2", first)
        self.assertNotIn("frente do agente", ask())
        self.assertEqual(agents.get(self.store, 1)["frente"], self.epic)  # só sugere
        capture.set_active(self.store, "outra-sessao", self.fix)
        self.assertNotIn("frente do agente", capture.prompt(self.cfg, "outra-sessao", WHEN, "siga", "claude", "chat-claude"))
        self.assertEqual(self.cli("agente", "frente", "1@casa", "--tarefa", "@2")[1]["frente"], self.fix)

    def test_old_chat_title_is_updated_to_the_current_format(self):
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude", "", ANSWER, WHEN)
        for old in ("$1 @1 Épico de agentes", "$1@casa @1 Épico de agentes", "$1 · Épico de agentes (@1)"):
            path = capture._session_file(self.store, "claude-s")
            capture._write_session(path, dict(capture._read(path, {}), titulo_aplicado=old))
            self.assertEqual(capture.chat_title(self.cfg, "claude-s", "claude", "chat-claude", old), "Épico de agentes")
        capture.set_active(self.store, "claude-s", self.fix)
        self.assertEqual(capture.chat_title(self.cfg, "claude-s", "claude", "chat-claude", "$100 de desconto"), "")

    def test_hook_sets_the_claude_title_and_renames_codex_in_the_background(self):
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude", "", ANSWER, WHEN)
        capture.mark_call(self.cfg, "codex-s", "codex", "chat-codex")
        self.cli("agente", "vincular", "$1")
        with patch.object(hook, "config", return_value=self.cfg), patch.object(hook, "host", return_value="claude"):
            result = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": ""}}
            with patch.dict(os.environ, CLAUDE_CODE_ENTRYPOINT="claude-vscode"):
                hook.apply_chat_title(dict(session_id="chat-claude"), "claude-s", result)
        self.assertEqual(result["hookSpecificOutput"]["sessionTitle"], "$1 Épico de agentes")
        with patch.object(hook, "config", return_value=self.cfg), patch.object(hook, "host", return_value="codex"), \
                patch.object(hook, "codex_thread_name", return_value="Nome gerado"), \
                patch.object(hook.subprocess, "Popen") as spawn:
            result = {"hookSpecificOutput": {}}
            hook.apply_chat_title(dict(session_id="chat-codex"), "codex-s", result)
            self.assertNotIn("sessionTitle", result["hookSpecificOutput"])
            command = spawn.call_args.args[0]
            self.assertEqual((Path(command[1]).name, command[2:]), ("codex_title.py", ["chat-codex", "Épico de agentes"]))
            spawn.reset_mock()
            capture.set_active(self.store, "codex-s", self.fix)
            with patch.object(hook, "codex_thread_name", return_value="Renomeado pela pessoa"):
                hook.apply_chat_title(dict(session_id="chat-codex"), "codex-s", result)
            spawn.assert_not_called()

    def app_prompt(self, session, text, current="", entry="claude-desktop", source="tool", assumed=False, **record):
        """`current`: o nome no motor e, sem `title`, também no aplicativo. `source=None`: registro sem origem."""
        event = dict(session_id="chat-" + session, prompt=text, session_title=current)
        if entry == "claude-desktop" and (current or record):
            origin = dict(titleSource=source) if source else {}
            self.app_record(session, **{**dict(sessionId="local_" + session, cliSessionId="chat-" + session, title=current), **origin, **record})
        result = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "antes"}}
        with patch.object(hook, "config", return_value=self.cfg), patch.object(hook, "host", return_value="claude"), \
                patch.dict(os.environ, CLAUDE_CODE_ENTRYPOINT=entry):
            hook.apply_chat_title(event, session, result, *([True] if assumed else []))
        output = result["hookSpecificOutput"]
        return output.get("sessionTitle"), output["additionalContext"]

    def test_app_chat_opened_by_another_agent_gets_the_number_on_the_first_message(self):
        text = "<system-reminder>Linked sessions now</system-reminder>\nContexto.\nDesenvolva o card @2."
        title, notice = self.app_prompt("nova", text, "Nome dado pelo agente")
        self.assertIsNone(title)  # o motor mudaria e o aplicativo não (#1294)
        self.assertIn('renomeie a conversa para "$1 Nome dado pelo agente"', notice)
        self.assertTrue(notice.startswith("antes\n"))
        self.assertEqual(agents.get(self.store, 1)["frente"], self.fix)
        for current in ("$1 Nome dado pelo agente", "Nome dado pelo agente"):  # aceito, ou recusado: não insiste
            self.assertEqual(self.app_prompt("nova", "siga", current), (None, "antes"))
        self.assertIn('"$1 Outro nome"', self.app_prompt("nova", "siga", "Outro nome")[1])
        capture.set_active(self.store, "nova", self.epic)  # nome dado não acompanha a tarefa
        self.assertEqual(self.app_prompt("nova", "siga", "$1 Outro nome"), (None, "antes"))
        self.assertEqual(len(agents.all_agents(self.store)), 1)

    def test_app_automatic_title_follows_the_task_with_the_number(self):
        self.assertEqual(self.app_prompt("claude-s", "siga"), ("$1 Épico de agentes", "antes"))
        self.assertEqual(self.app_prompt("claude-s", "siga", "$1 Épico de agentes", source="auto"), (None, "antes"))
        capture.set_active(self.store, "claude-s", self.fix)
        self.assertEqual(self.app_prompt("claude-s", "siga", "$1 Épico de agentes", source="auto"), ("$1 Ajuste fora do épico", "antes"))

    def test_app_automatic_name_is_changed_by_the_hook_without_asking_the_agent(self):
        self.assertEqual(self.app_prompt("claude-s", "siga", "Nome automático", source="auto"), ("$1 Nome automático", "antes"))
        # Não pegou: sai de novo a cada mensagem, sem texto, até o aplicativo mostrar o nome.
        for _ in range(2):
            self.assertEqual(self.app_prompt("claude-s", "siga", "$1 Nome automático", source="auto", title="Nome automático"),
                             ("$1 Nome automático", "antes"))
        self.assertEqual(self.app_prompt("claude-s", "siga", "$1 Nome automático", source="auto"), (None, "antes"))

    def test_app_name_of_the_card_that_did_not_stick_is_sent_again_and_keeps_the_history(self):
        for engine in ("", "$1 Épico de agentes", "$1 Épico de agentes"):  # o motor aceitou, o aplicativo não
            self.assertEqual(self.app_prompt("claude-s", "siga", engine, source="auto", title="Nome automático"),
                             ("$1 Épico de agentes", "antes"))
        state = capture._read(capture._session_file(self.store, "claude-s"), {})
        self.assertEqual((state["titulo_aplicado"], state["titulos_anteriores"]), ("$1 Épico de agentes", []))
        self.assertNotIn("titulo_pedido", state)

    def test_app_name_that_already_has_the_number_stays_when_the_engine_has_none(self):
        self.app_prompt("claude-s", "siga")
        for shown in ("\U0001F535 %1 · +Tasks", "\U0001F9ED $1 · Orquestrador"):
            self.assertEqual(self.app_prompt("claude-s", "siga", source="auto", title=shown), (None, "antes"))

    def test_app_name_is_compared_the_way_the_app_writes_it(self):
        self.tasks.edit(self.epic, dict(titulo="Um título de card comprido o bastante para ser cortado"))
        sent = self.app_prompt("claude-s", "siga")[0]
        self.assertTrue(sent.endswith("…"), sent)
        shown = sent.replace("…", "...")  # o aplicativo normaliza o texto que vem do hook
        self.assertEqual(self.app_prompt("claude-s", "siga", sent, source="auto", title=shown), (None, "antes"))
        capture.set_active(self.store, "claude-s", self.fix)  # continua sendo o nome do YABook: acompanha o card
        self.assertEqual(self.app_prompt("claude-s", "siga", sent, source="auto", title=shown)[0], "$1 Ajuste fora do épico")

    def test_app_name_given_by_an_agent_is_read_from_the_app_and_not_from_the_engine(self):
        title, notice = self.app_prompt("claude-s", "siga", "$1 Do motor", title="Da tela")
        self.assertIsNone(title)
        self.assertIn('renomeie a conversa para "$1 Da tela"', notice)
        self.assertEqual(self.app_prompt("claude-s", "siga", "Do motor", title="$1 Da tela"), (None, "antes"))

    def test_app_name_of_the_person_or_of_unknown_origin_changes_only_with_a_role(self):
        cases = (dict(source="user"), dict(source="auto", titleTypedInEngine=True), dict(source="auto", titleRenamedRemotely=True),
                 dict(source=None), dict(source="formato novo"), dict(source=["auto"]))
        for position, case in enumerate(cases):
            with self.subTest(case):
                session = "nome-%d" % position
                capture.set_active(self.store, session, self.fix)
                self.assertEqual(self.app_prompt(session, "siga", "Meu nome", **case), (None, "antes"))
                title, notice = self.app_prompt(session, "yabook assume desenvolvedor", "Meu nome", assumed=True, **case)
                self.assertIsNone(title)  # só o pedido: com o `sessionTitle` o motor mudaria e a tela não
                self.assertRegex(notice, r'renomeie a conversa para "\$\d+ Meu nome"')
                self.assertEqual(self.app_prompt(session, "siga", "Meu nome", **case), (None, "antes"))

    def test_app_record_missing_or_unreadable_changes_nothing(self):
        self.app_record("outro", cliSessionId="chat-outro", title="Outro", titleSource="auto")
        event = dict(session_id="chat-claude-s", prompt="siga", session_title="Meu nome")
        folder = self.base / "app/claude-code-sessions/conta/projeto"
        for text in (None, '{"cliSessionId": "chat-claude-s", "title"', '["chat-claude-s"]'):
            if text:
                (folder / "local_claude-s.json").write_text(text, encoding="utf-8")
            for name in ("Meu nome", "") if text and text[0] == "{" else ("Meu nome",):
                result = {"hookSpecificOutput": {}}
                with self.subTest(text=text, name=name), patch.object(hook, "config", return_value=self.cfg), \
                        patch.object(hook, "host", return_value="claude"), patch.dict(os.environ, CLAUDE_CODE_ENTRYPOINT="claude-desktop"):
                    hook.apply_chat_title(dict(event, session_title=name), "claude-s", result)
                    self.assertEqual(result, {"hookSpecificOutput": {}})

    def test_app_index_of_the_transcript_does_not_stand_for_the_chat(self):
        self.app_record("chat", sessionId="local_x", cliSessionId="c", title="Do chat", titleSource="tool")
        self.app_record("indice", sessionId="local_c", cliSessionId="c", title="Do índice", adoptedFromOtherSurface=True)
        os.utime(self.base / "app/claude-code-sessions/conta/projeto/local_chat.json", (1, 1))  # o índice é o mais novo
        self.assertEqual(capture.app_name(self.cfg, "c"), ("tool", "Do chat"))
        self.app_record("chat", sessionId="local_x", cliSessionId="outra", priorCliSessionIds=["c"])
        self.assertEqual(capture.app_name(self.cfg, "c"), ("", "Do índice"))

    def test_app_asks_for_the_number_in_the_middle_of_the_answer_only_for_a_name_given_by_an_agent(self):
        for position, (source, expected) in enumerate((("auto", ""), ("user", ""), (None, ""), ("tool", "$4"))):
            session = "meio-%d" % position
            capture.set_active(self.store, session, self.fix)
            self.app_record(session, cliSessionId=session, title="Nome", **(dict(titleSource=source) if source else {}))
            self.assertEqual(capture.app_number(self.cfg, session, "claude", session), expected, source)
            self.assertEqual(agents.find_chat(self.store, "claude", session)["numero"], position + 1)  # o agente nasce igual

    def test_app_replaces_only_the_number_of_an_existing_agent(self):
        agents.create(self.store, "codex", "casa", "outra", self.fix)
        self.assertEqual(self.app_prompt("claude-s", "siga", "$1 Meu nome", source="auto")[0], "$2 Meu nome")
        self.assertEqual(self.app_prompt("claude-s", "siga", "$100 de desconto", source="auto")[0], "$2 $100 de desconto")

    def test_name_with_the_number_after_the_front_ball_is_kept(self):
        data = agents.create(self.store, "claude", "casa", "bolinha", self.fix)
        for name in ("🔵 %1 · +Tasks", "%1 · +Tasks", "🧭 $1 · Orquestrador", "⚫ $1"):
            self.assertEqual(agents.numbered(self.store, data, name), name)
        self.assertEqual(agents.numbered(self.store, data, "🔵 %12 · +Tasks"), "$1 🔵 %12 · +Tasks")

    def test_app_chat_unrelated_to_tasks_creates_no_agent(self):
        self.tasks.edit(self.fix, dict(coluna=self.tasks.first_column("concluido")))
        for text in ("Atualize meu currículo", "Desenvolva o @2", "Desenvolva o @999", "Como está o @1?", "task show @1"):
            self.assertEqual(self.app_prompt("solta", text, "Nome"), (None, "antes"), text)
        self.assertEqual(agents.all_agents(self.store), [])

    def test_app_chat_citing_several_tasks_takes_the_first_one_it_starts_as_front(self):
        self.assertEqual(self.app_prompt("nova", "Planeje o @1 e o @2", "Plano", source="auto")[0], "$1 Plano")
        self.assertIsNone(agents.get(self.store, 1)["frente"])
        capture.set_active(self.store, "nova", self.fix)
        capture.record_round(self.cfg, "nova", "claude", "chat-nova", "", ANSWER, WHEN)
        self.assertEqual(agents.get(self.store, 1)["frente"], self.fix)

    def test_chat_name_that_already_has_the_number_is_not_numbered_again(self):
        for number in range(1, 4):
            agents.create(self.store, "claude", "casa", "chat-%d" % number, self.epic)
        two = agents.get(self.store, 2)
        for name in ("$2 Tarefa", "%2 · +Design", ">2 · +Orquestrador", "\U0001F9E1 %2 · +Design", "\U0001F499>2 · Casa"):
            self.assertEqual(agents.numbered(self.store, two, name), name)
        self.assertEqual(agents.numbered(self.store, two, "\U0001F9E1 %1 · +Design"), "\U0001F9E1 %2 · +Design")
        self.assertEqual(agents.numbered(self.store, two, ">3 · +Orquestrador"), ">2 · +Orquestrador")
        for repeated in ("$2 \U0001F9E1 %2 · +Design", "$2 $2 \U0001F9E1 %2 · +Design", "$1 \U0001F9E1 %1 · +Design"):
            self.assertEqual(agents.numbered(self.store, two, repeated), "\U0001F9E1 %2 · +Design", repeated)
        self.assertEqual(agents.numbered(self.store, two, "$100 de desconto"), "$2 $100 de desconto")
        self.assertEqual(agents.numbered(self.store, two, "Última revisão"), "$2 Última revisão")

    def test_every_sign_reaches_the_same_agent_and_none_is_taken_for_a_front_name(self):
        from tasks_runtime import reminders
        agents.create(self.store, "claude", "casa", "chat-1", self.epic)
        for ref in ("$1", "%1", ">1", "1", "\U0001F9E1 %1", ">1@casa"):
            self.assertEqual(agents.get(self.store, ref)["numero"], 1, ref)
        self.assertEqual(self.cli("agente", "mostrar", ">1")[1]["numero"], 1)
        item = reminders.create(self.root, "casa", "rever", "agente:>1", store=self.store)
        self.assertEqual(item["destino"]["valor"], "$1@casa")
        self.assertTrue(agents.is_ref(">1") and agents.is_ref("%1@casa"))
        self.assertFalse(agents.is_ref("+Design") or agents.is_ref("1") or agents.is_ref("$100 de desconto"))

    def three(self):
        for number in range(1, 4):
            agents.create(self.store, "claude", "casa", "chat-%d" % number, self.epic)
        return agents.get(self.store, 2)

    def test_a_name_full_of_dashes_is_read_at_once(self):
        two = self.three()
        started = datetime.datetime.now()
        agents.numbered(self.store, two, "- " * 40 + "nota")
        agents.is_ref("-" * 60)
        self.assertLess((datetime.datetime.now() - started).total_seconds(), 1)

    def test_only_a_number_followed_by_the_role_or_nothing_changes_owner(self):
        two = self.three()
        self.assertEqual(agents.numbered(self.store, two, ">3 dias sem resposta"), "$2 >3 dias sem resposta")
        self.assertEqual(agents.numbered(self.store, two, "%3 · +Casa"), "%2 · +Casa")
        self.assertEqual(agents.numbered(self.store, two, ">3"), ">2")
        for name in ("%2@casa · X", "$2@casa X", ">2: X"):
            self.assertEqual(agents.numbered(self.store, two, name), name)

    def test_role_title_is_not_taken_for_the_old_automatic_one(self):
        for name in ("$2 · +Design", "$2@casa · +Design"):
            self.assertIsNone(agents.OLD_TITLE.match(name), name)
        for name in ("$2 @12 Ajuste", "$2 · Ajuste"):
            self.assertIsNotNone(agents.OLD_TITLE.match(name), name)

    def test_symbol_without_a_sign_is_not_an_agent(self):
        self.three()
        for ref in ("#2", "+2", "-2"):
            self.assertFalse(agents.is_ref(ref), ref)
            with self.assertRaises(ValueError):
                agents.parse(ref)
        code, result = self.cli("agente", "vincular", "#2")
        self.assertNotEqual(code, 0, result)

    def test_rename_notice_uses_the_number_and_not_the_symbol(self):
        event = dict(session_id="chat-nova", prompt="siga", session_title="Nome")
        result = dict(hookSpecificOutput=dict(additionalContext=""))
        with patch.object(hook, "config", return_value=self.cfg), patch.object(hook, "host", return_value="claude"), \
                patch.dict(os.environ, CLAUDE_CODE_ENTRYPOINT="claude-desktop"), \
                patch.object(hook, "tasks_capture", side_effect=[("tool", "Nome"), "\U0001F9E1 %2 · +Design"]):
            hook.apply_chat_title(event, "nova", result)
        self.assertIn("do agente %2.", result["hookSpecificOutput"]["additionalContext"])

    def test_the_conversation_in_the_environment_wins_over_the_window(self):
        self.three()
        for number in (1, 3):
            agents.mark_call(self.store, "s%d" % number, "claude", "chat-%d" % number, number)
        self.assertEqual(agents.caller(self.store), {})  # duas conversas na janela e sem ambiente
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID="chat-2"):
            self.assertEqual(agents.caller(self.store)["agente_id"], 2)
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID="chat-1", CODEX_THREAD_ID="chat-3"):
            self.assertEqual(agents.caller(self.store)["conversa"], "chat-3")

    def test_subagent_cannot_take_another_agent_for_the_main_chat(self):
        self.three()
        agents.mark_call(self.store, "s1", "claude", "chat-1", 1, subagent=True)
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID="chat-1"):
            code, result = self.cli("agente", "vincular", "3")
            self.assertNotEqual(code, 0)
            self.assertIn("Subagente", json.dumps(result, ensure_ascii=False))
            agents.mark_call(self.store, "s1", "claude", "chat-1", 1)  # o chat principal continua podendo
            self.assertEqual(self.cli("agente", "vincular", "3")[0], 0)

    def test_the_three_signs_work_on_resume_and_front_commands(self):
        from tasks_runtime import fronts, front_plan
        self.three()
        code, result = self.cli("frente", "definir", "+Casa", "--agente", "$1", "--desenvolvedor", "$2")
        self.assertEqual(code, 0, result)
        for ref in ("$1", "%1", ">1"):
            self.assertEqual(self.cli("retomar", ref)[0], 0, ref)
            self.assertEqual(fronts.find(self.store, ref)["nome"], "+Casa", ref)
            self.assertEqual(self.cli("frente", "pausar", ref)[0], 0, ref)
            self.assertEqual(self.cli("frente", "retomar", ref)[0], 0, ref)
        for ref in ("%9", ">9", "$9"):
            with self.assertRaises(KeyError, msg=ref):
                front_plan.write(self.store, ref, {})

    def many(self, last=73):
        for number in range(1, last + 1):
            agents.create(self.store, "claude", "casa", "chat-%d" % number, self.epic)
        return agents.get(self.store, last)

    def once(self, data, name):
        one = agents.numbered(self.store, data, name)
        self.assertEqual(agents.numbered(self.store, data, one), one, name)
        return one

    def test_d1_one_pass_removes_every_prefix_before_another_marked_number(self):
        data, heart = self.many(), "\U0001FA75"
        for other in (73, 40):
            self.assertEqual(self.once(data, "$12 %s %%%d · X" % (heart, other)), heart + " %73 · X")
        self.assertEqual(self.once(data, "$12 $73 %s %%40 · X" % heart), heart + " %73 · X")

    def test_d7_an_amount_after_the_number_is_kept(self):
        data = self.many()
        self.assertEqual(self.once(data, "$73 $5 de desconto"), "$73 $5 de desconto")
        self.assertEqual(self.once(data, "$73 $5 mil de verba"), "$73 $5 mil de verba")
        self.assertEqual(self.once(data, "$12 Meu nome"), "$73 Meu nome")  # prefixo que o próprio YABook pôs

    def test_d8_symbols_made_of_letters_or_digits_do_not_repeat_the_number(self):
        data = self.many()
        for symbol in ("\u2139\ufe0f", "1\ufe0f\u20e3", "\u24c2\ufe0f", "\u2764\ufe0f"):
            for sign in "$%>":
                name = "%s %s73 · +Rotinas" % (symbol, sign)
                self.assertEqual(self.once(data, name), name)
        started = datetime.datetime.now()
        agents.numbered(self.store, data, "\u2764\ufe0f" * 60 + " nota")
        self.assertLess((datetime.datetime.now() - started).total_seconds(), 1)

    def test_d2_two_conversations_in_the_environment_use_the_one_marked_last(self):
        from tasks_runtime import front_runner
        self.three()
        both = dict(CODEX_THREAD_ID="chat-3", CLAUDE_CODE_SESSION_ID="chat-1")
        agents.mark_call(self.store, "s1", "claude", "chat-1", 1)
        with patch.dict(os.environ, both):
            self.assertEqual(agents.caller(self.store)["conversa"], "chat-1")
            agents.mark_call(self.store, "s3", "codex", "chat-3", 3)
            self.assertEqual(agents.caller(self.store)["conversa"], "chat-3")
            with patch.object(front_runner.delivery, "_git", side_effect=ValueError):
                self.assertNotIn("CODEX_THREAD_ID", front_runner._environment(str(self.base)))

    def test_d9_after_binding_the_events_carry_the_new_number(self):
        self.three()
        agents.mark_call(self.store, "s1", "claude", "chat-1", 1)
        with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID="chat-1"):
            self.assertEqual(self.cli("agente", "vincular", "2")[0], 0)
            self.assertEqual(agents.event_fields(self.store)["agente_id"], 2)

    def test_app_number_is_asked_once_when_the_task_starts_in_the_middle_of_the_answer(self):
        self.app_record("nova", cliSessionId="chat-nova", title="Nome", titleSource="tool")
        self.assertEqual(capture.app_number(self.cfg, "nova", "claude", "chat-nova"), "")
        capture.set_active(self.store, "nova", self.fix)
        self.assertEqual(capture.app_number(self.cfg, "nova", "claude", "chat-nova"), "$1")
        self.assertEqual(capture.app_number(self.cfg, "nova", "claude", "chat-nova"), "")

    def test_ticket_chat_shows_the_ticket_code_and_a_role_keeps_the_number(self):
        ticket = self.tasks.add("demanda", "Comissão por produto", coluna="pronto", demanda="101")["id"]
        capture.set_active(self.store, "nova", ticket)
        agents.create(self.store, "claude", "casa", "chat-nova", ticket, WHEN)
        self.assertEqual(capture.app_number(self.cfg, "nova", "claude", "chat-nova"), "")
        path = capture._session_file(self.store, "nova")
        old, expected = "$1 101 Comissão por produto", "101 Comissão por produto"
        capture._write_session(path, dict(capture._read(path, {}), titulo_aplicado=old))  # nome posto antes da #1219
        for entry in ("claude-vscode", "claude-desktop"):
            capture._write_session(path, {key: value for key, value in capture._read(path, {}).items() if key != "titulo_pedido"})
            title, notice = self.app_prompt("nova", "siga", old, entry=entry)
            self.assertEqual(title, expected if entry == "claude-vscode" else None)
        self.assertIn("esta conversa é de um chamado.", notice)
        self.assertIn('"%s"' % expected, notice)
        self.assertEqual(self.app_prompt("nova", "siga", "Meu nome", entry="claude-vscode")[0], None)
        self.assertEqual(agents.sheet(self.store, "$1")["chamado"], "101")
        self.assertEqual(agents.get(self.store, "$1")["numero"], 1)  # citar o número continua valendo
        data = agents.get(self.store, 1)
        agents.save(self.store, dict(data, equipe=dict(cargo="desenvolvedor")))
        self.assertEqual(agents.tickets(self.store, agents.all_agents(self.store)), {})
        agents.save(self.store, data)
        fronts.define(self.store, "+Loja", agent="$1")
        self.assertEqual(agents.tickets(self.store, agents.all_agents(self.store)), {})
        self.assertEqual(self.app_prompt("nova", "siga", expected, entry="claude-vscode")[0], old)

    def test_vscode_and_terminal_titles_get_the_number_of_an_agent_that_already_exists(self):
        self.assertEqual(self.app_prompt("claude-s", "Desenvolva o @2", entry="claude-vscode"), (None, "antes"))
        self.assertEqual(agents.all_agents(self.store), [])
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude-s", "", ANSWER, WHEN)
        self.assertEqual(self.app_prompt("claude-s", "siga", entry="sdk-cli"), ("Épico de agentes", "antes"))  # `claude -p` não muda
        for entry in ("cli", "claude-vscode"):  # o nome sem número, já aplicado, ganha o número uma vez, sem pedir nada ao agente
            with self.subTest(entry):
                expected = "$1 Épico de agentes" if entry == "cli" else None
                self.assertEqual(self.app_prompt("claude-s", "siga", "Épico de agentes", entry=entry), (expected, "antes"))
        self.assertEqual(self.app_prompt("claude-s", "siga", "Meu nome", entry="claude-vscode"), ("$1 Meu nome", "antes"))
        for current in ("$1 Meu nome", "Meu nome"):  # aceito, ou a pessoa tirou o número: não insiste
            self.assertEqual(self.app_prompt("claude-s", "siga", current, entry="cli"), (None, "antes"))
        self.assertEqual(self.app_prompt("sem-agente", "Desenvolva o @2", "Outro", entry="cli"), (None, "antes"))
        self.assertEqual(len(agents.all_agents(self.store)), 1)

    def test_terminal_chat_with_a_ticket_keeps_the_name_of_the_person_without_the_number(self):
        self.tasks.edit(self.fix, dict(demanda="4321"))
        capture.set_active(self.store, "claude-s", self.fix)
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude-s", "", ANSWER, WHEN)
        title, _ = self.app_prompt("claude-s", "siga", entry="cli")
        self.assertTrue(title.startswith("4321 "), title)
        self.assertIsNone(self.app_prompt("claude-s", "siga", "Meu nome", entry="cli")[0])

    def test_reminder_to_an_agent_follows_it_across_providers_and_skips_other_agents(self):
        capture.set_active(self.store, "outro-s", self.fix)
        capture.record_round(self.cfg, "claude-s", "claude", "chat-claude", "", ANSWER, WHEN)
        capture.record_round(self.cfg, "outro-s", "claude", "chat-outro", "", "Outra frente.", WHEN)
        capture.mark_call(self.cfg, "outro-s", "claude", "chat-outro")
        code, created = self.cli("lembrete", "add", "--destino", "agente:$1", "--texto", "rever a janela de 15 s")
        self.assertEqual((code, created["destino"]), (0, dict(tipo="agente", valor="$1@casa")))
        self.assertEqual(created["autor"]["agente_id"], 2)
        self.assertEqual(self.cli("lembrete", "list")[1]["nao_entregues"], [created["id"]])
        self.assertNotIn("rever a janela", capture.prompt(self.cfg, "outro-s", WHEN, "seguir", "claude", "chat-outro"))
        self.assertIn("rever a janela", capture.prompt(self.cfg, "claude-s", WHEN, "seguir", "claude", "chat-claude"))
        _, listed = self.cli("lembrete", "list")
        self.assertEqual(listed["nao_entregues"], [])
        self.assertEqual(listed["lembretes"][0]["entregue_a"]["agente_id"], 1)
        capture.mark_call(self.cfg, "codex-s", "codex", "chat-codex")
        code, error = self.cli("agente", "vincular", "$1")
        self.assertEqual(code, 1)
        self.assertIn("Outra conversa chamou o Tasks agora", error["error"])
        (self.root / "local" / "chamadas.jsonl").unlink()  # passa a janela de 15 s
        capture.mark_call(self.cfg, "codex-s", "codex", "chat-codex")
        self.assertEqual(self.cli("agente", "vincular", "$1")[0], 0)
        self.assertIn("rever a janela", capture.prompt(self.cfg, "codex-s", WHEN, "seguir", "codex", "chat-codex"))
        self.cli("lembrete", "add", "--destino", "agente:claude", "--texto", "aviso legado do provedor")
        self.assertIn("aviso legado", capture.prompt(self.cfg, "outro-s", WHEN, "seguir", "claude", "chat-outro"))
        code, error = self.cli("lembrete", "add", "--destino", "agente:$9", "--texto", "ninguém")
        self.assertEqual(code, 1)
        self.assertIn("Agente inexistente", error["error"])

    def test_reminder_to_a_repeated_number_reaches_only_the_agent_of_that_machine(self):
        # #820: `$1` existe nas duas máquinas; com `@máquina` o lembrete chega só ao agente certo.
        from tasks_runtime import reminders
        agents.create(self.store, "claude", "casa", "chat-claude", self.epic, WHEN)
        with patch.object(agents, "all_agents", return_value=[]):  # criado sem o sync do outro
            agents.create(self.store, "claude", "trabalho", "chat-outro", self.fix, WHEN)
        code, error = self.cli("lembrete", "add", "--destino", "agente:$1", "--texto", "qual deles")
        self.assertEqual(code, 1)
        self.assertIn("$1@casa ou $1@trabalho", error["error"])
        code, created = self.cli("lembrete", "add", "--destino", "agente:$1@Casa", "--texto", "planejar os hooks")
        self.assertEqual((code, created["destino"]["valor"]), (0, "$1@casa"))
        waiting = {item["chave"]: item["lembretes_aguardando"] for item in agents.board_list(self.store)}
        self.assertEqual(waiting, {"casa-1.json": 1, "trabalho-1.json": 0})
        self.assertEqual(len(agents.sheet(self.store, "casa-1.json")["lembretes"]), 1)
        self.assertEqual(agents.sheet(self.store, "trabalho-1.json")["lembretes"], [])
        capture.set_active(self.store, "outro-s", self.fix)
        self.assertNotIn("planejar os hooks", capture.prompt(self.cfg, "outro-s", WHEN, "oi", "claude", "chat-outro"))
        self.assertIn("planejar os hooks", capture.prompt(self.cfg, "claude-s", WHEN, "oi", "claude", "chat-claude"))
        for target in ("agente:$1@escritorio", "agente:$9@casa", "agente:$1@", "agente:inventado"):
            code, error = self.cli("lembrete", "add", "--destino", target, "--texto", "ninguém")
            self.assertEqual(code, 1, target)
            self.assertIn("Agente inexistente", error["error"])
        self.assertEqual(len(reminders.pending(self.root)), 1)

    def test_hook_marks_the_conversation_before_a_tasks_command(self):
        with patch.object(hook, "tasks_capture") as capture_call:
            event = dict(hook_event_name="PreToolUse", session_id="sess", tool_name="Bash", cwd=str(self.base),
                         tool_input=dict(command="python yabook_tasks.py edit @1 --proximo-passo x"))
            try:
                hook.run(event)
            except Exception:
                pass
        names = [call.args[0] for call in capture_call.call_args_list]
        self.assertIn("mark_call", names)


if __name__ == "__main__":
    unittest.main()
