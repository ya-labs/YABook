"""Cargo do chat (#1103): "YABook assume <cargo>" e `agente cargo`, com a ficha na resposta e depois de cada resumo."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import chat_title
import yabook_hook as hook
import yabook_tasks as cli
from tasks_runtime import agents, agents_screen, capture, decisions, fronts, role_sheet, team
from tasks_runtime.commands import Tasks
from tasks_runtime.description import description_model
from tasks_runtime.store import TaskStore, scaffold


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        env = patch.dict(os.environ, dict(HOME=str(self.home), USERPROFILE=str(self.home), PYTHONIOENCODING="utf-8",
                                          YABOOK_CONFIG=str(self.home / "config.json"),
                                          YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue")))
        env.start(); self.addCleanup(env.stop)
        for name in ("CLAUDECODE", "CLAUDE_PLUGIN_ROOT", "CODEX_HOME"):
            os.environ.pop(name, None)
        provider = patch.object(hook, "host", lambda event=None: "claude"); provider.start(); self.addCleanup(provider.stop)
        self.repo = self.home / "repo"; (self.repo / ".git").mkdir(parents=True)
        for name in ("HEAD", "config"):
            (self.repo / ".git" / name).write_text("", encoding="utf-8")
        scaffold(self.home / "dados")
        self.store = TaskStore(self.home / "dados")
        hook.write_json(hook.config_path(), dict(tasks=dict(root=str(self.store.root), machine="casa")))
        for name, value in (("spawn_background", None), ("OPENING_LIMIT", 60.0), ("PROMPT_TIME", 60.0)):
            item = patch.object(hook, name, value) if value else patch.object(hook, name)
            item.start(); self.addCleanup(item.stop)
        self.owner = agents.create(self.store, "claude", "casa", "c-dono", None)
        self.card = Tasks(self.store, dict(machine="casa")).add("tarefa", "Tela de pedidos", descricao=description_model(), size=1)
        fronts.define(self.store, "+Vendas", agent=agents.reference(self.owner), cares="pedidos")
        fronts.include(self.store, "+Vendas", self.card["id"])
        self.worker = agents.create(self.store, "claude", "casa", "c-dev", self.card["id"])

    def hook_text(self, name, conversation, **fields):
        event = dict(session_id=conversation, cwd=str(self.repo), hook_event_name=name, **fields)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(hook.main([], io.StringIO(json.dumps(event))), 0)
        return json.loads(output.getvalue() or "{}").get("hookSpecificOutput", {}).get("additionalContext", "")

    def say(self, conversation, prompt):
        return self.hook_text("UserPromptSubmit", conversation, prompt=prompt)

    def saved(self, data):
        return agents.get(self.store, agents.reference(data))


class CommandTest(Base):
    def test_only_the_token_at_the_start_counts(self):
        self.assertEqual(team.command("YABook assume desenhista de telas"), "desenhista de telas")
        self.assertEqual(team.command("  $yabook ASSUMA Desenvolvedor\nmais texto"), "Desenvolvedor")
        self.assertEqual(team.command("yabook assumé"), "")
        for text in ("por favor YABook assume desenhista", "YABook assumes desenhista", "assume o desenhista"):
            self.assertIsNone(team.command(text), text)

    def test_every_typed_form_is_read_the_same_by_the_hook_and_by_the_tasks(self):
        """`hook.asks_role` é cópia de `team.command`: cada frase precisa ter a mesma resposta nas duas."""
        opened = ("<ide_opened_file>The user opened the file c:\\repo\\a.py in the IDE. This may or may not be related to the "
                  "current task.</ide_opened_file>")
        selected = ("<ide_selection>The user selected the lines 1 to 2 from c:\\repo\\a.py:\nyabook assume desenhista\nfim\n\n"
                    "This may or may not be related to the current task.</ide_selection>")
        forms = ("yabook", "$yabook", "/yabook", "YABook", "yabook:yabook", "$yabook:yabook", "/yabook:yabook",
                 "/anthropic-skills:yabook")
        asked = [(before + form + " " + verb + after, cargo)
                 for form in forms for verb in ("assume", "assuma", "ASSUME", "assumé")
                 for before in ("", "  ", opened + "\n", opened, selected + "\n")
                 for after, cargo in (("", ""), (" +Métricas", "+Métricas"), ("  desenhista de telas\nmais texto", "desenhista de telas"),
                                      (" coordenador do +Comitê", "coordenador do +Comitê"), ("\tdesenvolvedor", "desenvolvedor"))]
        common = ("", "assume +Métricas", "assuma a frente +Métricas", "/assume +Métricas", "quem assume a +Métricas?",
                  "o yabook assume que o arquivo existe", "por favor /yabook assume +Métricas", "quando o YABook assumir a frente",
                  "YABook assumes desenhista", "yabook assumiu +Métricas", "yabook: assume +Métricas", "yabook, assume +Métricas",
                  "yabook assume: desenhista", "/yabook", "/yabook continue", "/yabook:outra assume +Métricas",
                  "/outra:yabook assume +Métricas", "anthropic-skills:yabook assume +Métricas", "//yabook assume +Métricas",
                  "$/yabook assume +Métricas", "/ yabook assume +Métricas", "a/yabook assume +Métricas", "yabook\nassume +Métricas",
                  "veja `/yabook assume +Métricas`", opened, opened + "\nassume +Métricas", selected, selected + "\nexplica isso",
                  "<ide_selection>sem fechamento\nyabook assume +Métricas")
        for text, cargo in [*asked, *((text, None) for text in common)]:
            self.assertEqual(team.command(text), cargo, text)
            self.assertIs(hook.asks_role(text), cargo is not None, text)

    def test_the_front_alone_asks_for_its_coordinator(self):
        names = ["+Fluxo", "+Fluxo Git", ("docs-web", "+Docs Web")]
        for text, front in (("+Fluxo", "+Fluxo"), (" +fluxo git. ", "+Fluxo Git"), ("+Docs-Web", "+Docs Web"), ("+Nova", "+Nova")):
            self.assertEqual(team.role(text, names), ("coordenador", front), text)
        for text in ("+Fluxo desenvolvedor", "+Fluxo, como desenhista", "+Fluxo não funciona", "que a +Fluxo parou", "a +Fluxo", "+2",
                     "+2 dias", "fluxo", "+"):
            self.assertEqual(team.role(text, names)[0], None, text)
        with self.assertRaisesRegex(ValueError, "cita 2 frentes"):
            team.role("+Fluxo +Docs Web", names)

    def test_roles(self):
        self.assertEqual(team.role("Desenhista de Telas"), ("desenhista", None))
        self.assertEqual(team.role("desenvolvedor"), ("desenvolvedor", None))
        self.assertEqual(team.role("coordenador do +Vendas"), ("coordenador", "+Vendas"))
        self.assertEqual(team.role("coordenador do +Vendas, depois revise"), ("coordenador", "+Vendas"))
        self.assertEqual(team.role("Desenvolvedor do +Vendas."), ("desenvolvedor", "+Vendas"))
        self.assertEqual(team.role("desenhista de telas da +Vendas"), ("desenhista", "+Vendas"))
        self.assertEqual(team.role("gerente"), (None, None))
        self.assertEqual(team.role("coordenador"), (None, None))
        names = ["+Fluxo", "+Fluxo Git", "+Comitê"]
        self.assertEqual(team.role("coordenador do +fluxo git, depois revise", names), ("coordenador", "+Fluxo Git"))
        self.assertEqual(team.role("coordenador do +Fluxo.", names), ("coordenador", "+Fluxo"))
        self.assertEqual(team.role("desenvolvedor do +COMITE!", names), ("desenvolvedor", "+Comitê"))
        self.assertEqual(team.role("coordenador do +Novo, já", names), ("coordenador", "+Novo"))
        with self.assertRaisesRegex(ValueError, "cita 2 frentes; diga uma só"):
            team.role("coordenador do +Vendas e +Compras", names)


class ChatNameTest(Base):
    """O nome montado do zero (#1294): emoji, número e frente do dono; número e cargo dos demais."""

    def name(self, data, title=""):
        return role_sheet.chat_name(self.store, self.saved(data), title)

    def test_owner_has_the_percent_sign_and_the_front_whatever_the_name_was(self):
        number = self.owner["numero"]
        plain = "%%%d · +Vendas" % number
        self.assertEqual(self.name(self.owner), plain)
        fronts.define(self.store, "+Vendas", emoji="\U0001F4CA")
        for title in ("", "$%d Tela" % number, "$%d \U0001F9E1 %%%d · +Vendas" % (number, number), "$99 X", "\U0001F4CA %7 · +Outra", "Meu nome"):
            found = self.name(self.owner, title)
            self.assertEqual(found, "\U0001F4CA " + plain, title)
            self.assertNotIn("$", found)
        self.assertEqual(agents.numbered(self.store, self.owner, found), found)  # a regra atual não estraga o nome novo
        self.assertFalse(agents.OLD_TITLE.match(found))
        fronts.rename(self.store, "+Vendas", "+Loja")
        self.assertEqual(self.name(self.owner), "\U0001F4CA %%%d · +Loja" % number)

    def test_the_others_have_the_number_and_the_role_without_an_icon(self):
        fronts.define(self.store, "+Vendas", emoji="\U0001F4CA")
        loose = agents.create(self.store, "claude", "casa", "c-solto", None)
        self.assertEqual(self.name(loose), "$%d Agente" % loose["numero"])
        self.assertEqual(self.name(self.worker), "$%d Desenvolvedor" % self.worker["numero"])  # trabalha num card da frente
        self.say("c-dev", "/yabook assume desenhista de telas")
        self.assertEqual(self.name(self.worker), "$%d Desenhista de telas" % self.worker["numero"])
        self.say("c-solto", "/yabook assume desenvolvedor")
        self.assertEqual(self.name(loose), "$%d Desenvolvedor" % loose["numero"])
        fronts.define(self.store, "+Compras")
        self.say("c-solto", "/yabook assume +Compras")
        self.assertEqual(self.name(loose), "%%%d · +Compras" % loose["numero"])  # mesmo número, outro sinal
        for data in (loose, self.worker):
            self.assertEqual(agents.numbered(self.store, self.saved(data), self.name(data)), self.name(data))

    def test_orchestrator_and_ticket_keep_the_name(self):
        title = "\U0001F9ED >%d · Orquestrador" % self.owner["numero"]
        for kept in (title, "\U0001F9ED Orquestrador"):
            self.assertEqual(self.name(self.owner, kept), kept)
        ticket = Tasks(self.store, dict(machine="casa")).add("demanda", "Comissão por produto", demanda="101")
        chat = agents.create(self.store, "claude", "casa", "c-chamado", ticket["id"])
        self.assertEqual(self.name(chat, "101 Comissão por produto"), "101 Comissão por produto")
        self.assertEqual(self.name(chat), "101 Comissão por produto")
        self.say("c-chamado", "/yabook assume desenvolvedor")
        self.assertEqual(self.name(chat), "$%d Desenvolvedor" % chat["numero"])  # com cargo, o número volta, como nas telas


class NameOnAssumeTest(Base):
    """O nome que o hook manda ao VS Code e ao terminal quando o chat assume um cargo (#1294)."""
    def title(self, prompt, current="", conversation="c-novo", entry="claude-vscode", **fields):
        event = dict(session_id=conversation, cwd=str(self.repo), hook_event_name="UserPromptSubmit", prompt=prompt,
                     **(dict(session_title=current) if current else {}), **fields)
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch.dict(os.environ, CLAUDE_CODE_ENTRYPOINT=entry):
            self.assertEqual(hook.main([], io.StringIO(json.dumps(event))), 0)
        self.context = json.loads(output.getvalue() or "{}").get("hookSpecificOutput", {})
        return self.context.get("sessionTitle")

    def front(self, name="+Loja", emoji=None):
        fronts.define(self.store, name, **(dict(emoji=emoji) if emoji else {}))

    def start(self, conversation="c-novo", card=None):
        capture.set_active(self.store, hook.state_path(dict(session_id=conversation)).stem, card or self.card["id"])

    def test_the_name_comes_in_the_same_message(self):
        self.front(emoji="📊")
        self.front("+Site")
        for number, (entry, prompt, expected) in enumerate((
                ("claude-vscode", "yabook assume coordenador +Loja", "📊 %3 · +Loja"),
                ("cli", "/yabook assume +Site", "%4 · +Site"),
                ("claude-vscode", "yabook assume desenvolvedor +Loja", "$5 Desenvolvedor"),
                ("cli", "yabook assume desenhista de telas", "$6 Desenhista de telas"))):
            with self.subTest(prompt):
                chat = "c-%d" % number
                self.assertEqual(self.title(prompt, conversation=chat, entry=entry), expected)
                self.assertNotIn("set_session_title", self.context["additionalContext"])
                self.assertIsNone(self.title(prompt, expected, chat, entry))  # repetir não muda
                self.assertEqual(chat_title.plain_title(expected), expected.replace("📊 ", ""))

    def test_the_open_file_or_the_selection_of_vscode_does_not_hide_the_command(self):
        self.front()
        for number, before in enumerate((
                "<ide_opened_file>The user opened the file c:\\a.py in the IDE. This may or may not be related to the current task."
                "</ide_opened_file>",
                "<ide_selection>The user selected the lines 1 to 2 from c:\\a.py:\nx = 1\n\nThis may or may not be related to the "
                "current task.</ide_selection>")):
            self.assertEqual(self.title(before + "\nyabook assume desenvolvedor +Loja", conversation="c-%d" % number),
                             "$%d Desenvolvedor" % (number + 3))

    def test_the_card_does_not_replace_the_name_of_the_role(self):
        self.front()
        name = self.title("yabook assume coordenador +Loja")
        self.start()
        self.assertIsNone(self.title("siga", name))
        dev = self.title("yabook assume desenvolvedor", conversation="c-dev")
        self.start("c-dev")
        self.assertEqual(dev, "$2 Desenvolvedor")
        self.assertIsNone(self.title("siga", dev, "c-dev"))

    def ticket(self):
        tasks = Tasks(self.store, dict(machine="casa"))
        parent = tasks.add("demanda", "Comissão", coluna="pronto", demanda="101", nivel="epico")["id"]
        return tasks, parent, tasks.add("tarefa", "Ajuste do cálculo", coluna="pronto", pai=parent, nivel="historia")["id"]

    def test_the_ticket_name_wins_while_the_chat_is_in_it(self):
        self.front(emoji="📊")
        tasks, parent, child = self.ticket()
        for chat, prompt, role, name in (("c-a", "yabook assume coordenador +Loja", "📊 %3 · +Loja", "%3 101 Comissão"),
                                         ("c-b", "yabook assume desenvolvedor", "$4 Desenvolvedor", "$4 101 Comissão")):
            with self.subTest(chat):
                self.assertEqual(self.title(prompt, conversation=chat), role)
                self.start(chat, parent)
                self.assertEqual(self.title("siga", role, chat), name)
                self.start(chat, child)  # card dentro do chamado
                self.assertIsNone(self.title("siga", name, chat))
                self.assertIsNone(self.title("siga", "Meu nome", chat))
                self.start(chat)  # saiu do chamado
                self.assertEqual(self.title("siga", name, chat), role)
        self.start("c-a", parent)
        self.assertEqual(self.title("siga", "📊 %3 · +Loja", "c-a"), "%3 101 Comissão")
        tasks.move(parent, "concluido")
        self.assertEqual(self.title("siga", "%3 101 Comissão", "c-a"), "📊 %3 · +Loja")

    def test_assuming_inside_a_ticket_shows_the_ticket(self):
        self.front()
        _, parent, _ = self.ticket()
        for number, (prompt, name) in enumerate((("yabook assume coordenador +Loja", "%3 101 Comissão"),
                                                 ("yabook assume desenvolvedor", "$4 101 Comissão"))):
            chat = "c-%d" % number
            self.title("oi", conversation=chat)
            self.start(chat, parent)
            self.assertEqual(self.title(prompt, "Meu nome", chat), name)

    def test_the_typed_name_with_the_own_number_stays(self):
        for typed in ("$1 minha análise", "$1", "$1 · minha análise", "$1 · minha · +Vendas", "$500 · desconto"):
            self.assertIsNone(self.title("oi", typed, "c-dono"), typed)
        path = capture._session_file(self.store, hook.state_path(dict(session_id="c-dono")).stem)
        capture._write_session(path, dict(capture._read(path, {}), titulo_pedido="$1 Meu nome"))
        for _ in range(2):  # o `$1` que o YABook pôs no nome dela vira `%1`, também se o envio se perder
            self.assertEqual(self.title("oi", "$1 Meu nome", "c-dono"), "%1 Meu nome")
        self.assertIsNone(self.title("oi", "%1 Meu nome", "c-dono"))

    def test_who_loses_the_front_loses_its_name(self):
        self.front(emoji="📊")
        lost = "📊 %3 · +Loja"
        self.assertEqual(self.title("yabook assume coordenador +Loja"), lost)
        self.assertEqual(self.title("oi", "$2 Tela de pedidos", "c-dev"), None)
        path = capture._session_file(self.store, hook.state_path(dict(session_id="c-dev")).stem)
        self.start("c-dev")
        self.assertEqual(self.title("oi", conversation="c-dev"), "$2 Tela de pedidos")
        self.assertEqual(capture._read(path, {})["titulo_pedido"], "$2 Tela de pedidos")
        fronts.define(self.store, "+Loja", agent=agents.reference(self.worker))
        self.assertEqual(self.title("oi", "$2 Tela de pedidos", "c-dev"), "📊 %2 · +Loja")
        self.assertEqual(self.title("oi", lost), "$3 Agente")
        self.assertIsNone(self.title("oi", "$3 Agente"))
        fronts.define(self.store, "+Loja", agent=agents.reference(agents.create(self.store, "claude", "casa", "c-outro", None)))
        self.assertEqual(self.title("oi", "📊 %2 · +Loja", "c-dev"), "$2 Tela de pedidos")
        self.assertIsNone(self.title("oi", "$2 Tela de pedidos", "c-dev"))
        self.start()  # sem cargo, volta a seguir o card
        self.assertEqual(self.title("oi", "$3 Agente"), "$3 Tela de pedidos")
        self.assertIsNone(self.title("oi", "Meu nome"))

    def test_the_sign_comes_from_the_role_and_not_from_the_text(self):
        tasks = Tasks(self.store, dict(machine="casa"))
        card = tasks.add("demanda", "Ajuste de 10% no frete", coluna="pronto", demanda="101")["id"]
        self.title("yabook assume desenvolvedor", conversation="c-dev")
        self.start("c-dev", card)
        name = "$2 101 Ajuste de 10% no frete"
        path = capture._session_file(self.store, hook.state_path(dict(session_id="c-dev")).stem)
        capture._write_session(path, dict(capture._read(path, {}), titulo_pedido="$2 Meu nome"))
        self.assertIsNone(self.title("oi", "$2 Meu nome", "c-dev"))
        self.assertIsNone(self.title("oi", "$ no frete", "c-dev"))
        self.assertEqual(self.title("oi", "$2 Desenvolvedor", "c-dev"), name)

    def test_the_owner_who_asks_for_the_front_again_gets_its_name(self):
        self.assertIsNone(self.title("oi", "Meu nome", "c-dono"))
        self.assertEqual(self.title("yabook assume +Vendas", "Meu nome", "c-dono"), "%1 · +Vendas")
        self.assertIsNone(self.title("oi", "Outro nome", "c-dono"))

    def test_without_the_name_in_the_event_the_recorded_one_counts(self):
        self.front()
        path = self.home / "conversa.jsonl"
        def record(name):
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(dict(type="custom-title", customTitle=name)) + "\n")
        name = "%3 · +Loja"
        self.assertEqual(self.title("yabook assume coordenador +Loja", transcript_path=str(path)), name)
        for _ in range(2):  # sem evento nem gravação: não repete
            self.assertIsNone(self.title("oi", transcript_path=str(path)))
        record(name)
        self.assertIsNone(self.title("oi", transcript_path=str(path)))
        record("Meu nome")
        self.assertIsNone(self.title("oi", transcript_path=str(path)))
        fronts.define(self.store, "+Loja", emoji="📊")
        self.assertIsNone(self.title("oi", transcript_path=str(path)))
        record(name)
        self.assertEqual(self.title("oi", transcript_path=str(path)), "📊 " + name)
        self.assertEqual(self.title("yabook assume desenvolvedor", conversation="c-dev"), "$2 Desenvolvedor")
        self.assertIsNone(self.title("oi", conversation="c-dev"))
        self.assertEqual(self.title("yabook assume desenhista", conversation="c-dev"), "$2 Desenhista de telas")

    def test_a_refused_name_is_sent_only_twice(self):
        path = capture._session_file(self.store, hook.state_path(dict(session_id="c-dono")).stem)
        capture._write_session(path, dict(titulo_aplicado="$1 Tela"))
        self.assertEqual([self.title("oi", "$1 Tela", "c-dono") for _ in range(4)], ["%1 · +Vendas"] * 2 + [None] * 2)
        self.assertEqual([self.title(text, "Meu nome", "c-dono") for text in ("yabook assume +Vendas", "oi", "oi", "oi")],
                         ["%1 · +Vendas"] * 2 + [None] * 2)

    def test_the_owner_never_keeps_the_dollar_sign_nor_two_signs(self):
        path = capture._session_file(self.store, hook.state_path(dict(session_id="c-dono")).stem)
        capture._write_session(path, dict(titulo_aplicado="$1 Tela de pedidos"))
        for current in ("$1 Tela de pedidos", "$1 %1 · +Vendas", "$1 · +Vendas"):
            with self.subTest(current):
                self.assertEqual(self.title("oi", current, "c-dono"), "%1 · +Vendas")
        fronts.define(self.store, "+Vendas", emoji="📊")
        self.assertEqual(self.title("oi", "%1 · +Vendas", "c-dono"), "📊 %1 · +Vendas")  # nome posto aqui segue o cadastro
        for typed in ("$10 de desconto", "Meu nome", "🧭 >1 · Orquestrador"):
            self.assertIsNone(self.title("oi", typed, "c-dono"), typed)

    def test_the_typed_name_changes_only_when_the_person_assumes_another_role(self):
        self.front()
        self.assertEqual(self.title("yabook assume desenvolvedor", "Meu nome"), "$3 Desenvolvedor")
        for prompt in ("oi", "yabook assume desenvolvedor"):
            self.assertIsNone(self.title(prompt, "Outro nome"))
        self.assertIsNone(self.title("oi", "Meu nome"))  # voltou ao de antes: também é escolha dela
        self.assertEqual(self.title("yabook assume coordenador +Loja", "Outro nome"), "%3 · +Loja")
        self.assertIsNone(self.title("yabook assume desenvolvedor", "Mais um"))  # recusado: é dono de frente

    def test_the_name_lost_by_the_deadline_comes_in_the_next_message(self):
        self.front()
        with patch.object(hook, "apply_chat_title"):  # o prazo acabou antes do nome
            self.assertIsNone(self.title("yabook assume coordenador +Loja", "Meu nome"))
        for _ in range(2):  # a primeira resposta também se perdeu
            self.assertEqual(self.title("oi", "Meu nome"), "%3 · +Loja")
            self.assertNotIn("%3", self.context.get("additionalContext", ""))
        self.assertIsNone(self.title("oi", "%3 · +Loja"))
        self.assertIsNone(self.title("oi", "Meu nome"))

    def test_other_hosts_and_chats_without_a_role_stay_as_they_were(self):
        self.front()
        for number, entry in enumerate(("claude-desktop", "sdk-cli")):
            self.assertIsNone(self.title("yabook assume coordenador +Loja" if number else "yabook assume desenvolvedor",
                                         conversation="c-%d" % number, entry=entry))
        self.assertNotIn("cargo_sem_nome", "".join(path.read_text(encoding="utf-8")
                                                       for path in (self.store.root / "local/sessoes").glob("*.json")))
        self.assertNotIn("+Vendas", self.title("oi", "Meu nome", "c-dono", "claude-desktop") or "")
        self.assertIsNone(self.title("oi"))
        with patch.object(hook, "host", lambda event=None: "codex"), patch.object(hook.subprocess, "Popen") as spawn:
            self.assertIsNone(self.title("yabook assume desenvolvedor", conversation="c-codex"))
        self.assertNotIn("codex_title.py", str([call.args[0] for call in spawn.call_args_list if call.args]))


class AssumeTest(Base):
    def test_designer_keeps_number_and_front_and_gets_the_sheet_now_and_after_compact(self):
        text = self.say("c-dev", "YABook assume desenhista de telas")
        self.assertIn("o chat $%d assumiu o cargo de desenhista de telas" % self.worker["numero"], text)
        self.assertIn("Papel deste chat: Desenhista de telas da frente +Vendas.", text)
        self.assertIn(str(role_sheet.GUIDE), text)
        data = self.saved(self.worker)
        self.assertEqual((data["numero"], data["frente"]), (self.worker["numero"], self.card["id"]))
        self.assertEqual({key: data["equipe"][key] for key in ("frente", "cargo", "origem")},
                         dict(frente="vendas", cargo="desenhista", origem="assumiu"))
        self.assertEqual(data["historico_equipe"][-1]["ate"], None)
        compact = self.hook_text("SessionStart", "c-dev", source="compact")
        self.assertIn("Papel deste chat: Desenhista de telas da frente +Vendas.", compact)
        self.say("c-dev", "$yabook assuma desenvolvedor")
        data = self.saved(self.worker)
        self.assertEqual([line["cargo"] for line in data["historico_equipe"]], ["desenhista", "desenvolvedor"])
        self.assertTrue(data["historico_equipe"][0]["ate"])
        self.assertIn("- Tela nova ou refeita: é do desenhista, que a programa inteira; você faz a parte pesada que ele pedir e o ajuste pequeno.",
                      self.hook_text("SessionStart", "c-dev", source="compact"))

    def test_slash_command_with_an_open_file_and_only_the_front_makes_the_coordinator(self):
        fronts.define(self.store, "+Compras", cares="compras")
        text = self.say("c-dev", "<ide_opened_file>The user opened the file a.py in the IDE.</ide_opened_file>\n/yabook:yabook assume +Compras")
        self.assertIn("o chat $%d assumiu o cargo de coordenador da frente +Compras" % self.worker["numero"], text)
        self.assertEqual(fronts.find(self.store, "+Compras")["agente"], agents.reference(self.worker))
        self.assertIn("A frente +Vendas já tem coordenador", self.say("c-novo", "/yabook assume +Vendas"))

    def test_unknown_role_lists_the_ones_that_exist(self):
        self.assertIn("Cargos: desenhista de telas, desenvolvedor, coordenador do +X (", self.say("c-dev", "YABook assume gerente"))
        self.assertNotIn("equipe", self.saved(self.worker))

    def test_same_role_twice_writes_nothing(self):
        self.say("c-dev", "YABook assume desenhista de telas")
        before = self.saved(self.worker)
        again = self.say("c-dev", "YABook assume desenhista")
        self.assertIn("já tem o cargo de desenhista de telas; nada mudou", again)
        self.assertIn("Papel deste chat: Desenhista de telas", again)
        after = self.saved(self.worker)
        self.assertEqual((after["historico_equipe"], after["equipe"]), (before["historico_equipe"], before["equipe"]))

    def test_front_said_wins_and_must_exist(self):
        fronts.define(self.store, "+Compras")
        text = self.say("c-dev", "YABook assume desenvolvedor do +Compras, por favor")
        self.assertIn("Papel deste chat: Desenvolvedor da frente +Compras.", text)
        self.assertEqual(self.saved(self.worker)["equipe"]["frente"], "compras")
        self.assertIn("A frente +Nada não existe", self.say("c-dev", "YABook assume desenhista de telas do +Nada"))

    def test_team_front_wins_over_the_card_of_the_moment(self):
        fronts.define(self.store, "+Compras")
        self.say("c-dev", "YABook assume desenvolvedor do +Compras")  # o card dele continua sendo da +Vendas
        self.say("c-dev", "YABook assume desenhista")
        self.assertEqual(self.saved(self.worker)["equipe"], dict(self.saved(self.worker)["equipe"], frente="compras", cargo="desenhista"))
        self.assertIn("Desenhista de telas da frente +Compras.", self.hook_text("SessionStart", "c-dev", source="compact"))

    def test_orchestrator_is_refused_in_every_role(self):
        self.say("c-orq", "oi")
        fronts.define(self.store, "+Compras")
        for asked in ("desenhista", "coordenador do +Compras"):
            text = team.assume(self.store, "casa", hook.state_path(dict(session_id="c-orq")).stem, "claude", "c-orq",
                               asked, agents.ORCHESTRATOR_MARK + " Orquestrador")
            self.assertIn("é o Orquestrador", text, asked)
        self.assertIsNone(fronts.find(self.store, "+Compras")["agente"])

    def test_front_with_space_and_two_fronts(self):
        fronts.define(self.store, "+Painel Web")
        fronts.define(self.store, "+Painel")
        text = self.say("c-dev", "YABook assume coordenador do +painel web, depois revise")
        self.assertIn("Papel deste chat: Coordenador da frente +Painel Web.", text)
        self.assertIn("diga uma só", self.say("c-novo", "YABook assume desenvolvedor do +Vendas e +Compras"))

    def test_hyphen_old_name_and_file_id_find_the_front(self):
        fronts.define(self.store, "+Docs")
        names = [("+Docs", "+Docs")]
        self.assertEqual(team.role("coordenador do +Docs-Web", names), ("coordenador", "+Docs-Web"))
        fronts.define(self.store, "+Docs Web")
        names = team.front_names(self.store)
        self.assertEqual(team.role("coordenador do +Docs-Web", names), ("coordenador", "+Docs Web"))
        self.assertEqual(team.role("coordenador do +docs-web.", names), ("coordenador", "+Docs Web"))
        fronts.rename(self.store, "+Vendas", "+Comercial")
        names = team.front_names(self.store)
        self.assertEqual(team.role("desenvolvedor do +Vendas", names), ("desenvolvedor", "+Comercial"))
        self.assertIn("Papel deste chat: Desenvolvedor da frente +Comercial.", self.say("c-dev", "YABook assume desenvolvedor do +Vendas"))

    def test_only_different_fronts_count(self):
        names = team.front_names(self.store)
        self.assertEqual(team.role("desenvolvedor do +Vendas, prazo +2 dias", names), ("desenvolvedor", "+Vendas"))
        self.assertEqual(team.role("desenvolvedor do +Vendas e +vendas", names), ("desenvolvedor", "+Vendas"))
        with self.assertRaisesRegex(ValueError, "cita 2 frentes"):
            team.role("desenvolvedor do +Vendas e +Compras", names)

    def test_owner_repeating_coordinator_clears_the_pending_sheet(self):
        self.owner[team.PENDING] = True
        agents.save(self.store, self.owner)
        text = self.say("c-dono", "YABook assume coordenador do +Vendas")
        self.assertIn("nada mudou", text)
        self.assertNotIn(team.PENDING, self.saved(self.owner))
        self.assertEqual(fronts.find(self.store, "+Vendas")["agente"], agents.reference(self.owner))

    def test_chat_title_reads_only_this_machine(self):
        folder = self.home / ".claude" / "projects" / "proj"
        folder.mkdir(parents=True)
        for conversation, title in (("c-casa", agents.ORCHESTRATOR_MARK + " Orquestrador"), ("c-longe", "Outro chat")):
            (folder / (conversation + ".jsonl")).write_text(json.dumps(dict(type="custom-title", customTitle=title)) + "\n",
                                                            encoding="utf-8")
        data = dict(numero=9, chats=[dict(provedor="claude", maquina="casa", conversa="c-casa", ultimo="2026-12-28T10:00:00-03:00"),
                                     dict(provedor="claude", maquina="trabalho", conversa="c-longe", ultimo="2026-12-28T11:00:00-03:00")])
        with patch.object(Path, "home", return_value=self.home):
            self.assertTrue(agents.orchestrates(team.chat_title(data, "casa")))
            self.assertEqual(team.chat_title(data, "trabalho"), "Outro chat")
            self.assertEqual(team.chat_title(dict(data, chats=data["chats"][1:]), "casa"), "")

    def test_owner_is_refused_and_coordinator_of_an_existing_front(self):
        self.assertIn("é dono da frente +Vendas", self.say("c-dono", "YABook assume desenhista"))
        taken = self.say("c-dev", "YABook assume coordenador do +Vendas")
        self.assertIn("A frente +Vendas já tem coordenador, %s. Para trocar, quem decide roda: task frente definir +Vendas --agente"
                      % agents.reference(self.owner), taken)
        self.assertEqual(fronts.find(self.store, "+Vendas")["agente"], agents.reference(self.owner))
        missing = self.say("c-dev", "YABook assume coordenador do +Compras")
        self.assertIn("A frente +Compras não existe. Para criar: task frente definir +Compras --agente", missing)
        other = agents.create(self.store, "claude", "casa", "c-novo", None)
        fronts.define(self.store, "+Compras")
        text = self.say("c-novo", "YABook assume coordenador do +Compras")
        self.assertIn("Papel deste chat: Coordenador da frente +Compras.", text)
        self.assertEqual(fronts.find(self.store, "+Compras")["agente"], agents.reference(other))
        self.assertEqual(self.saved(other)["historico_equipe"][-1]["cargo"], "coordenador")

    def test_missing_guide_is_said(self):
        with patch.object(role_sheet, "GUIDE", self.home / "nada" / "design.md"):
            self.assertIn("Guia de design não encontrado em", self.say("c-dev", "YABook assume desenhista"))

    def test_plain_message_changes_nothing(self):
        self.assertNotIn("assumiu", self.say("c-dev", "o desenhista pode assumir amanhã"))
        self.assertNotIn("equipe", self.saved(self.worker))


class CoordinatorCommandTest(Base):
    def run_cli(self, *args):
        output = io.StringIO()
        with patch("tasks_runtime.sync_worker.schedule"), redirect(output):
            code = cli.main(["--config", str(hook.config_path()), *args])
        return code, json.loads(output.getvalue())

    def test_coordinator_gives_the_role_and_the_chat_gets_it_once(self):
        self.say("c-dev", "oi")  # a conversa grava o número do agente, como em uso
        code, result = self.run_cli("agente", "cargo", agents.reference(self.worker), "desenhista", "de", "telas")
        self.assertEqual((code, result["equipe"]["origem"], result["equipe"]["cargo"]), (0, "coordenador", "desenhista"))
        data = self.saved(self.worker)
        self.assertEqual((data["numero"], data["frente"]), (self.worker["numero"], self.card["id"]))
        self.assertTrue(data[team.PENDING])
        first = self.say("c-dev", "continua")
        self.assertIn("o coordenador mudou o cargo deste chat", first)
        self.assertIn("Papel deste chat: Desenhista de telas da frente +Vendas.", first)
        self.assertNotIn(team.PENDING, self.saved(self.worker))
        self.assertNotIn("Desenhista", self.say("c-dev", "e agora?"))
        self.assertIn("Desenhista de telas", self.hook_text("SessionStart", "c-dev", source="compact"))
        code, again = self.run_cli("agente", "cargo", agents.reference(self.worker), "desenhista")
        self.assertEqual((code, again["ficha_pendente"]), (0, False))
        self.assertIn("nada mudou", again["aviso"])
        self.assertEqual(len(self.saved(self.worker)["historico_equipe"]), 1)

    def test_repeated_role_by_the_coordinator_keeps_the_pending_sheet(self):
        self.say("c-dev", "oi")
        self.run_cli("agente", "cargo", agents.reference(self.worker), "desenhista")
        code, again = self.run_cli("agente", "cargo", agents.reference(self.worker), "desenhista")
        self.assertEqual((code, again["ficha_pendente"]), (0, True))
        self.assertEqual(len(self.saved(self.worker)["historico_equipe"]), 1)
        self.assertIn("o coordenador mudou o cargo", self.say("c-dev", "continua"))
        self.assertNotIn("o coordenador mudou o cargo", self.say("c-dev", "e agora?"))

    def test_same_role_assumed_by_the_chat_clears_the_pending_sheet(self):
        self.say("c-dev", "oi")
        self.run_cli("agente", "cargo", agents.reference(self.worker), "desenhista")
        text = self.say("c-dev", "YABook assume desenhista de telas")
        self.assertIn("nada mudou", text)
        self.assertIn("Papel deste chat: Desenhista de telas", text)
        self.assertNotIn(team.PENDING, self.saved(self.worker))
        self.assertNotIn("o coordenador mudou o cargo", self.say("c-dev", "continua"))

    def test_refuses_the_orchestrator_by_the_chat_name(self):
        boss = agents.create(self.store, "claude", "casa", "c-bussola", None)
        with patch.object(team, "chat_title", return_value=agents.ORCHESTRATOR_MARK + " >%d · Orquestrador" % boss["numero"]):
            code, result = self.run_cli("agente", "cargo", agents.reference(boss), "desenvolvedor")
        self.assertEqual(code, 1)
        self.assertIn("é o Orquestrador", result["error"])

    def test_refuses_owner_and_unknown_role(self):
        code, result = self.run_cli("agente", "cargo", agents.reference(self.owner), "desenhista")
        self.assertEqual(code, 1)
        self.assertIn("é dono da frente +Vendas", result["error"])
        code, result = self.run_cli("agente", "cargo", agents.reference(self.worker), "gerente")
        self.assertIn("Cargos: desenhista de telas", result["error"])


class ScreenTest(Base):
    """O cargo assumido na tela Agentes, com o plano da frente dizendo "telas" para o mesmo agente."""

    run_cli = CoordinatorCommandTest.run_cli

    def setUp(self):
        super().setUp()
        app = patch.object(decisions, "_app_folders", return_value=[self.home / "app"]); app.start(); self.addCleanup(app.stop)
        fronts.create_plan(self.store, "+Vendas", "$%d: telas" % self.worker["numero"])
        fronts.define(self.store, "+Compras", agent=agents.reference(agents.create(self.store, "claude", "casa", "c-outro", None)), cares="notas")

    def shown(self):
        agents_screen._lists.clear()
        found = agents_screen.cards(self.store, dict(machine="casa"))["coordenadores"]
        front = next(item for item in found if item["frente"] == "+Vendas")
        person, = front["desenvolvedores"]
        face = fronts.identities(self.store)[0][agents.reference(self.worker)]
        self.assertEqual((face["papel"], face.get("cargo")), ("desenvolvedor", person["cargo"]))  # a etiqueta da frente diz o mesmo
        self.assertEqual((front["agente"]["numero"], person["numero"], person["area"]), (self.owner["numero"], self.worker["numero"], "telas"))
        self.assertNotIn("cargo", fronts.identities(self.store)[0][agents.reference(self.owner)])
        return person["cargo"]

    def test_the_role_given_by_the_coordinator_and_by_the_message_reaches_the_screen(self):
        self.assertIsNone(self.shown())
        self.run_cli("agente", "cargo", "$%d" % self.worker["numero"], "desenhista", "de", "telas")
        self.assertEqual(self.shown(), team.NAMES["desenhista"])
        self.say("c-dev", "YABook assume desenvolvedor")
        self.assertEqual(self.shown(), team.NAMES["desenvolvedor"])
        self.say("c-dev", "YABook assume desenhista de telas")
        self.assertEqual(self.shown(), team.NAMES["desenhista"])

    def test_only_a_known_role_of_this_front_or_of_none_counts(self):
        for given, expected in ((dict(cargo="desenhista", frente="vendas"), team.NAMES["desenhista"]), (dict(cargo="desenhista", frente=None), team.NAMES["desenhista"]),
                                (dict(cargo="desenhista"), team.NAMES["desenhista"]), (dict(cargo="desenhista", frente="compras"), None),
                                (dict(cargo="coordenador", frente="vendas"), None), (dict(cargo="gerente", frente="vendas"), None)):
            agents.save(self.store, dict(self.saved(self.worker), equipe=given))
            self.assertEqual(self.shown(), expected, given)


redirect = contextlib.redirect_stdout

if __name__ == "__main__":
    unittest.main()
