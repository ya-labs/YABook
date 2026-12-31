"""#859: tela Conversas — lista com e sem tarefa, leitura das últimas mensagens e abertura sem subir outro VS Code."""
import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import conversations, events, metrics, panel, rounds, server
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_memory_focus import VOICE
from test_tasks_store import GIT_ENV

TASK_CHAT = "11111111-1111-4111-8111-111111111111"
FREE_CHAT = "22222222-2222-4222-8222-222222222222"
NOW = datetime.datetime.now().astimezone()
HUMAN = dict(kind="human")


def stamp(minutes=0):
    return (NOW - datetime.timedelta(minutes=minutes)).astimezone(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def person(text, minutes=5, **extra):
    return dict(dict(type="user", timestamp=stamp(minutes), origin=HUMAN, cwd="/tmp/minha pasta", entrypoint="claude-vscode",
                     message=dict(role="user", content=[dict(type="text", text=text)])), **extra)


def reply(text, minutes=4, stop="end_turn", **extra):
    return dict(dict(type="assistant", timestamp=stamp(minutes), entrypoint="claude-vscode",
                     message=dict(role="assistant", stop_reason=stop, content=[dict(type="text", text=text)])), **extra)


class ConversationsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.projects = self.home / ".claude" / "projects" / "pasta"
        self.projects.mkdir(parents=True)
        for patcher in (patch.dict(os.environ, dict(GIT_ENV, CLAUDE_CONFIG_DIR=str(self.home / ".claude"), CODEX_HOME=str(self.home / ".codex"))),
                        patch.object(Path, "home", return_value=self.home)):
            patcher.start()
            self.addCleanup(patcher.stop)
        conversations._cache.clear()
        self.root = self.home / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root)
        self.cfg = dict(machine="trabalho")
        self.task = Tasks(self.store, self.cfg).add("demanda", "Ajustar relatório", demanda="900101", coluna="andamento")["id"]

    def write(self, conversation, *rows):
        path = self.projects / (conversation + ".jsonl")
        path.write_text("".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows), encoding="utf-8")
        return path

    def test_lists_chats_with_and_without_a_task(self):
        self.write(TASK_CHAT, person("segue"), reply("Feito."))
        rounds.record(self.store, "trabalho", self.task, "claude", TASK_CHAT, "", "Feito.", NOW)
        self.write(FREE_CHAT, person("uma dúvida"), reply("Resposta.\n\nPróxima etapa: testar"), dict(type="ai-title", aiTitle="Dúvida solta"))
        self.write("33333333-3333-4333-8333-333333333333", person("velha", 60 * 20), reply("velha", 60 * 20))
        self.write("44444444-4444-4444-8444-444444444444", person("auto", entrypoint="sdk-cli"), reply("auto", entrypoint="sdk-cli"))
        chats = {chat["conversa"]: chat for chat in conversations.listing(self.store, "trabalho")}
        self.assertEqual(set(chats), {TASK_CHAT, FREE_CHAT})
        self.assertEqual((chats[TASK_CHAT]["tarefa"], chats[TASK_CHAT]["pessoal"], chats[TASK_CHAT]["onde"]), (self.task, False, "vscode"))
        free = chats[FREE_CHAT]
        self.assertEqual((free["tarefa"], free["pessoal"], free["titulo_chat"], free["estado"], free["proxima_etapa"]),
                         (None, True, "Dúvida solta", "terminou", "testar"))

    def test_reads_only_what_the_person_wrote_and_the_last_reply(self):
        self.write(FREE_CHAT, person("primeira"), reply("1"), person("segunda"), reply("2"),
                   person("<ide_opened_file>arquivo aberto</ide_opened_file>\nterceira"), reply("parcial", stop="tool_use"), reply("3"),
                   person("resumo automático", isCompactSummary=True), person("aviso", origin=dict(kind="task-notification")),
                   person("recado de outro agente", origin=dict(kind="peer")), person("contexto", isMeta=True),
                   reply("de subagente", isSidechain=True),
                   dict(type="attachment", timestamp=stamp(), attachment=dict(type="queued_command", commandMode="prompt", origin=HUMAN,
                                                                              prompt=[dict(type="text", text="enviada no meio do turno")])),
                   person("<command-name>/yabook</command-name><command-args>task show</command-args>"), reply("4"))
        data = conversations.messages("claude", FREE_CHAT)
        self.assertEqual([(turn["pessoa"], turn["resposta"]) for turn in data["turnos"]],
                         [("terceira", "3"), ("enviada no meio do turno", ""), ("/yabook task show", "4")])

    def test_automatic_notice_is_not_what_the_person_wrote(self):
        # #982: a mesma lista de avisos do hook vale para a leitura de conversas.
        notices = ["<%s>\naviso inventado\n</%s>" % (tag, tag) for tag in (
            "task-notification", "side-sessions-event", "ci-monitor-event", "agent-message", "cross-session-message")]
        notices.append("<system-reminder>\n[SYSTEM NOTIFICATION - NOT USER INPUT]\naviso inventado\n</system-reminder>")
        bare = "[SYSTEM NOTIFICATION - NOT USER INPUT]\naviso inventado"  # sem fechamento, vai até o fim
        with self.subTest(text=bare):
            self.assertIsNone(conversations._person(person(bare)))
        with self.subTest(text="texto e " + bare):
            self.assertEqual(conversations._person(person("ajuste a tela\n" + bare)), "ajuste a tela")
        for notice in notices:
            for text, expected in ((notice, None), (notice + "\najuste a tela", "ajuste a tela"), ("ajuste a tela\n" + notice, "ajuste a tela")):
                with self.subTest(text=text):
                    self.assertEqual(conversations._person(person(text)), expected)

    def test_voice_call_opening_is_not_what_the_person_wrote(self):
        self.assertEqual(conversations._person(person(VOICE + "ajuste a tela")), "ajuste a tela")
        self.assertIsNone(conversations._person(person(VOICE)))
        quoted = "por que aparece isto? " + VOICE.strip()
        self.assertEqual(conversations._person(person(quoted)), quoted)

    def test_notice_quoted_in_the_middle_of_a_line_is_kept(self):
        for quoted in ("por que apareceu <agent-message> na tela?", "o texto [SYSTEM NOTIFICATION some quando?"):
            with self.subTest(quoted=quoted):
                self.assertEqual(conversations._person(person(quoted)), quoted)

    def test_doubtful_notice_never_erases_what_the_person_wrote(self):
        # Na dúvida, a fala fica: colagem, seleção, argumentos e tag sem fechamento não apagam o que vem depois.
        opening, bare = "<agent-message>\naviso inventado", "[SYSTEM NOTIFICATION - NOT USER INPUT]\naviso inventado"
        notice, ask = opening + "\n</agent-message>", "por que isso apareceu?"
        fence = "```\n<agent-message>\n```\n" + ask
        command = "<command-name>/exemplo</command-name>\n<command-args>%s</command-args>"
        for name, text, expected in (
                ("tag aberta na colagem", "<pasted_content>\n" + opening + "\n</pasted_content>\n" + ask, opening + "\n\n" + ask),
                ("aviso fechado na colagem", "<pasted_content>\n" + notice + "\n</pasted_content>\n" + ask, notice + "\n\n" + ask),
                ("[SYSTEM na colagem", "<pasted_content>\n" + bare + "\n</pasted_content>\n" + ask, bare + "\n\n" + ask),
                ("comando na colagem", "<pasted_content>" + command % "x" + "</pasted_content>\n" + ask, command % "x" + "\n" + ask),
                ("bloco de código", fence, fence),
                ("[SYSTEM no bloco de código", "```\n" + bare + "\n```\n" + ask, "```\n" + bare + "\n```\n" + ask),
                ("[SYSTEM na colagem aberta", "<pasted_content>\n" + bare + "\n" + ask, bare + "\n" + ask),
                ("[SYSTEM antes do comando", bare + "\n" + command % "ajuste a tela", "/exemplo ajuste a tela"),
                ("bloco de código e aviso real depois", fence + "\n" + notice, fence),
                ("tag aberta na seleção", "<ide_selection>\n" + opening + "\n</ide_selection>\n" + ask, ask),
                ("[SYSTEM na seleção", "<ide_selection>\n" + bare + "\n</ide_selection>\n" + ask, ask),
                ("tag aberta no system-reminder", "antes\n<system-reminder>\nnota\n" + opening + "\n</system-reminder>\n" + ask, "antes\n\n" + ask),
                ("[SYSTEM no system-reminder", "antes\n<system-reminder>\nnota\n" + bare + "\n</system-reminder>\n" + ask, "antes\n\n" + ask),
                ("[SYSTEM nos argumentos", command % ("ajuste a tela\n" + bare), "/exemplo ajuste a tela\n" + bare),
                ("tag aberta nos argumentos", command % ("ajuste a tela\n" + opening), "/exemplo ajuste a tela\n" + opening),
                ("aviso fechado nos argumentos", command % ("ajuste a tela\n" + notice), "/exemplo ajuste a tela"),
                ("comando citado no aviso", "<agent-message>\n" + command % "x" + "\n</agent-message>\n" + ask, ask)):
            with self.subTest(name):
                self.assertEqual(conversations._person(person(text)), expected)
        for name, first, expected in (("tag aberta", opening, opening + "\n" + ask), ("[SYSTEM", bare, ask),
                                      ("task-notification aberta", "<task-notification>\naviso", ask)):
            with self.subTest("dois blocos: " + name):
                blocks = [dict(type="text", text=first), dict(type="text", text=ask)]
                self.assertEqual(conversations._person(person("", message=dict(role="user", content=blocks))), expected)

    def test_image_with_only_a_notice_counts_when_the_person_sent_it(self):
        notice = "<task-notification>\naviso inventado\n</task-notification>"
        for text, origin, expected in ((notice, HUMAN, "[imagem]"), (notice, None, None), ("", None, "[imagem]"),
                                       ("<ide_opened_file>arquivo aberto</ide_opened_file>", None, "[imagem]")):
            with self.subTest(text=text, origin=origin):
                blocks = [dict(type="text", text=text), dict(type="image")]
                row = person("", origin=origin, message=dict(role="user", content=blocks))
                self.assertEqual(conversations._person(row), expected)

    def test_pending_question_waits_for_the_person_until_answered(self):
        question = dict(type="assistant", timestamp=stamp(1), message=dict(role="assistant", stop_reason="tool_use", content=[
            dict(type="tool_use", id="t1", name="AskUserQuestion", input=dict(questions=[dict(question="Qual tela?")]))]))
        rows = [person("ajuste a tela"), question]
        self.write(FREE_CHAT, *rows)
        self.assertEqual(conversations.listing(self.store, "trabalho")[0]["estado"], "precisa de voce")
        self.assertEqual(conversations.messages("claude", FREE_CHAT)["turnos"][0]["resposta"], "Qual tela?")
        self.write(FREE_CHAT, *rows, dict(type="user", timestamp=stamp(), message=dict(role="user", content=[
            dict(type="tool_result", tool_use_id="t1", content="A primeira")])))
        self.assertEqual(conversations.listing(self.store, "trabalho")[0]["estado"], "trabalhando")

    def test_widens_the_read_when_tool_output_hides_the_messages(self):
        noise = dict(type="user", message=dict(role="user", content=[dict(type="tool_result", content="x" * 700_000)]))
        self.write(FREE_CHAT, person("um"), reply("1"), person("dois"), reply("2"), person("três"), noise, reply("3"))
        self.assertEqual([turn["pessoa"] for turn in conversations.messages("claude", FREE_CHAT)["turnos"]], ["um", "dois", "três"])

    def test_missing_history_is_explained_and_invalid_ids_are_refused(self):
        self.assertFalse(conversations.messages("claude", FREE_CHAT)["disponivel"])
        self.assertIn("não está nesta máquina", conversations.messages("claude", FREE_CHAT)["motivo"])
        for agent, conversation in (("claude", "../../segredo"), ("outro", FREE_CHAT), ("claude", None)):
            with self.assertRaises(ValueError):
                conversations.messages(agent, conversation)

    def test_open_uses_the_running_editor_and_never_starts_one(self):
        self.write(FREE_CHAT, person("oi"), reply("olá"))
        with patch.object(conversations.sys, "platform", "linux"), patch.object(conversations.subprocess, "Popen") as start:
            with patch.object(conversations, "_running_editor", return_value=None):
                self.assertEqual(conversations.open_chat("claude", FREE_CHAT)["modo"], "aviso")
            start.assert_not_called()
            with patch.object(conversations, "_running_editor", return_value="/apps/code/bin/code"):
                self.assertEqual(conversations.open_chat("claude", FREE_CHAT)["modo"], "editor")
            self.assertEqual(start.call_args.args[0],
                             ["/apps/code/bin/code", "--open-url", "vscode://anthropic.claude-code/open?session=" + FREE_CHAT])
        with patch.object(conversations.sys, "platform", "win32"), patch.object(conversations.subprocess, "Popen") as start:
            self.assertEqual(conversations.open_chat("claude", FREE_CHAT)["modo"], "link")
            start.assert_not_called()

    def test_the_yabook_extension_opens_the_chat_where_the_person_prefers(self):
        self.write(FREE_CHAT, person("oi"), reply("olá"))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = Path(folder.name)
        old, new = "vscode://anthropic.claude-code/open?session=" + FREE_CHAT, "vscode://yalabs.yabook/conversa?id=" + FREE_CHAT
        path = conversations._transcript("claude", FREE_CHAT)
        with patch.object(conversations.sys, "platform", "win32"), patch.object(conversations, "_transcript", return_value=path), \
                patch.object(conversations.Path, "home", return_value=home):
            for folder, link in ((None, old), ("yalabs.yabook-0.9.0", old), ("yalabs.yabook-0.23.1", old),
                                 ("yalabs.yabook-0.24.0", new)):
                if folder:
                    (home / ".vscode/extensions" / folder).mkdir(parents=True)
                self.assertEqual(conversations.open_chat("claude", FREE_CHAT), dict(modo="link", url=link), folder)

    def test_terminal_chat_returns_the_command_to_continue(self):
        self.write(FREE_CHAT, person("oi", entrypoint="cli"), reply("olá", entrypoint="cli"))
        with patch.object(conversations.subprocess, "Popen") as start:
            result = conversations.open_chat("claude", FREE_CHAT)
        start.assert_not_called()
        self.assertEqual(result["modo"], "comando")
        self.assertIn("minha pasta", result["texto"])
        self.assertTrue(result["texto"].endswith("claude --resume " + FREE_CHAT))

    def test_routes_need_the_token_and_usage_is_counted_without_content(self):
        self.write(FREE_CHAT, person("texto secreto"), reply("resposta secreta"))
        from tasks_runtime import editing
        site = server.make_server(self.store, self.cfg, port=0, writer=editing.handle)
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        server.start_background(site)
        import urllib.error
        import urllib.request
        base = "http://127.0.0.1:%d/api/conversas" % site.server_address[1]
        token = {"X-YABook-Token": site.RequestHandlerClass.token}
        messages = "/mensagens?agente=claude&conversa=" + FREE_CHAT
        for path in ("/lista", messages):
            with self.assertRaises(urllib.error.HTTPError) as refused:
                urllib.request.urlopen(base + path)
            self.assertEqual(refused.exception.code, 403)
            refused.exception.close()
        with urllib.request.urlopen(urllib.request.Request(base + messages, headers=token)) as response:
            self.assertEqual(json.load(response)["turnos"][0]["pessoa"], "texto secreto")
        for body in (dict(acao="abertura", recorte="pessoal"), dict(acao="lida")):
            with urllib.request.urlopen(urllib.request.Request(base, json.dumps(body).encode(), headers=token)) as response:
                self.assertEqual(json.load(response), dict(registrado=True))
        today = datetime.date.today().isoformat()
        day = metrics._tasks(self.root, "trabalho", today)
        summary = panel.build([dict(dia=today, maquina="trabalho", tarefas=day)])
        self.assertIn("tela aberta 1 vezes, 1 respostas lidas nela, botão Abrir usado 0 vezes", panel.render(summary))
        recorded = json.dumps(events.read_all(self.root), ensure_ascii=False)
        self.assertNotIn("secret", recorded)
        self.assertNotIn(FREE_CHAT, recorded)


if __name__ == "__main__":
    unittest.main()
