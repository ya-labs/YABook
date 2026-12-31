"""Fila dos ajudantes (@1369): os eventos do Claude Code levam o card do pedido, sem ninguém mover à mão.

As entradas têm o formato da documentação dos hooks; a base, a conversa e o GitHub são inventados."""
import contextlib
import datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "skills/yabook/scripts"))
import modelo_sombra
import yabook_hook as hook
from tasks_runtime import agents_screen, helper_card, helper_queue, helper_request, issueflow, sync_worker
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

SESSION = "11111111-2222-4333-8444-555555555555"
PR = "https://github.com/org/app/pull/%d"


class Bytes(io.BytesIO):
    pass


class FilaTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.pulls, self.offline = {}, False
        for item in (patch.dict(os.environ, dict(YABOOK_CONFIG=str(self.base / "config.json"), YABOOK_STATE=str(self.base / "sessions"),
                                                 YABOOK_QUEUE=str(self.base / "queue"))),
                     patch.object(sync_worker, "schedule"), patch.object(issueflow, "_gh_json", self.gh),
                     patch.object(issueflow.time, "sleep"), patch.object(hook, "spawn_background")):
            item.start()
            self.addCleanup(item.stop)
        scaffold(self.base / "dados")
        self.cfg = dict(root=str(self.base / "dados"), machine="casa")
        (self.base / "config.json").write_text(json.dumps(dict(tasks=self.cfg)), encoding="utf-8")
        self.store = TaskStore(self.base / "dados")
        self.tasks = Tasks(self.store, self.cfg)
        self.transcript = self.base / "projects/p" / (SESSION + ".jsonl")
        (self.transcript.with_suffix("") / "subagents").mkdir(parents=True)
        self.a, self.b, self.c = (self.tasks.add("tarefa", title)["id"] for title in ("Pintar a sala", "Trocar o piso", "Lixar a porta"))

    # GitHub inventado: `pulls` guarda {número: dict(state, body, headRefName)}
    def gh(self, args, timeout=6, partial=False):
        if self.offline:
            return None
        if args[:2] == ["pr", "view"]:
            number = int(args[2].rpartition("/")[2])
            found = self.pulls.get(number)
            return None if found is None else dict(dict(state="OPEN", headRefName="x", baseRefName="dev", url=PR % number, number=number, title="PR",
                                       body="", author=dict(login="eu")), **found)
        if args == ["api", "user"]:
            return dict(login="eu")
        if any("closingIssuesReferences" in part for part in args):
            return dict(data=dict(repository=dict(defaultBranchRef=dict(name="main"), pullRequest=dict(baseRefName="dev"))))
        return None

    def view(self, *args, **kwargs):
        """`gh pr view` do merge, que não passa por `_gh_json`."""
        found = self.gh(["pr", "view", args[0][3]]) if args[0][0] == "gh" else None
        return subprocess.CompletedProcess(args[0], 0 if found else 1, json.dumps(found), "")

    def event(self, name, **extra):
        return dict(session_id=SESSION, transcript_path=str(self.transcript), cwd=str(self.base), permission_mode="default",
                    hook_event_name=name, **extra)

    def send(self, option, event):
        stream = io.TextIOWrapper(Bytes(json.dumps(event).encode()), encoding="utf-8")
        with patch.object(sys, "stdin", stream), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(modelo_sombra.main([option]), 0)
        return json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"] if out.getvalue() else ""

    def ask(self, key, prompt, kind=None):
        args = dict(description="Trabalho " + key, prompt=prompt, **(dict(subagent_type=kind) if kind else {}))
        return self.send("--hook", self.event("PreToolUse", tool_name="Agent", tool_input=args, tool_use_id="toolu_" + key))

    def rows(self, key, prompt="Faça.", prs=(), end=True):
        """Gravação do ajudante, como o Claude escreve, e a ficha dela."""
        stamp = lambda: datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        rows = [dict(type="user", timestamp=stamp(), cwd=str(self.base), message=dict(role="user", content=prompt))]
        for number in prs:
            rows += [dict(type="assistant", timestamp=stamp(), message=dict(id="m%d" % number, role="assistant", stop_reason="tool_use", content=[
                         dict(type="tool_use", id="t%d" % number, name="Bash", input=dict(command="gh pr create --base dev --title X"))])),
                     dict(type="user", timestamp=stamp(), message=dict(role="user", content=[
                         dict(type="tool_result", tool_use_id="t%d" % number, content=PR % number)]))]
        if end:
            rows.append(dict(type="assistant", timestamp=stamp(), message=dict(id="fim", role="assistant", stop_reason="end_turn",
                                                                               content=[dict(type="text", text="Pronto.")])))
        path = helper_queue.transcript(self.event("x"), key)
        path.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows), encoding="utf-8")
        path.with_suffix(".meta.json").write_text(json.dumps(dict(toolUseId="toolu_" + key, agentType="general-purpose",
                                                                  description="Trabalho " + key)), encoding="utf-8")
        return path

    def start(self, key, kind="general-purpose"):
        self.send("--andamento", self.event("SubagentStart", agent_id=key, agent_type=kind))

    def launched(self, key):
        self.send("--andamento", self.event("PostToolUse", tool_name="Agent", tool_input=dict(prompt="x"), tool_use_id="toolu_" + key,
                                            tool_response=dict(status="async_launched", agentId=key, description="x", prompt="x", outputFile="x")))

    def stop(self, key, prs=(), kind="general-purpose"):
        path = self.rows(key, prs=prs)
        self.send("--fim", self.event("SubagentStop", stop_hook_active=False, agent_id=key, agent_type=kind, agent_transcript_path=str(path),
                                      last_assistant_message="Pronto.", background_tasks=[], session_crons=[]))

    def run_helper(self, key, card, kind=None):
        self.ask(key, "Faça.\nCard: @%d\nObrigado." % self.data(card)["numero"], kind)
        self.start(key, kind or "general-purpose")

    def data(self, card):
        return self.store.get(card)["data"]

    def stages(self, *cards):
        return [self.data(card)["coluna"] for card in cards]

    def snapshot(self):
        return {path.name: path.read_text(encoding="utf-8") for path in (self.store.root / "tarefas").glob("*.md")}

    # Campo -----------------------------------------------------------
    def test_only_the_line_of_its_own_names_the_card(self):
        for text, expected in (("Card: @12", [12]), ("a\r\n  cards: @12, @13\r\nb", [12, 13]), ("Cards: @12, @12", [12]),
                               ("Card: @12\n\nCard: @12", [12]), ("Card: @12\nCard: @13", "diferentes"), ("Faça o card 12, @13", "sem card"),
                               ("use a linha `Card: @12`", "sem card"), ("Card: 12", "formato"), ("Cards: @12 e @13", "formato"),
                               ("Card: @12 depois", "formato"), (None, "sem card"), ("> Card: @12", "sem card"), ("    Card: @12", "sem card"),
                               ("```\nCard: @13\n```\nO seu:\nCard: @12", [12]), ("~~~\nCard: @13\n~~~", "sem card"),
                               ("<pre>\nCard: @13\n</pre>\nCard: @12", [12]), ("<!--\nCard: @13\n-->", "sem card")):
            with self.subTest(text=text):
                numbers, wrong = helper_request.declared(text)
                self.assertEqual((numbers, wrong), (expected, None)) if isinstance(expected, list) else self.assertIn(expected, wrong)
                self.assertEqual(bool(numbers), not wrong)
        number = self.data(self.a)["numero"]
        decided = helper_card.decide(self.store, dict(titulo="Card @%d" % self.data(self.b)["numero"], pedido="x " * 400 + "\nCard: @%d" % number))
        self.assertEqual((decided["tarefa"], decided["origem_card"]), (self.a, "pedido"))  # o gasto vai para o mesmo card

    def test_two_lines_with_different_cards_move_none(self):  # p04 e p05 da revisão
        a, b = self.data(self.a)["numero"], self.data(self.b)["numero"]
        self.assertIn("cards diferentes", self.ask("um", "Card: @%d\ntexto\nCard: @%d" % (a, b)))
        self.start("um")
        self.assertEqual(self.stages(self.a, self.b), ["backlog", "backlog"])
        self.assertEqual(self.ask("dois", "Siga este exemplo:\n```\nCard: @%d\n```\nAgora o seu trabalho:\nCard: @%d\n" % (b, a)), "")
        self.launched("dois")
        self.assertEqual(self.stages(self.a, self.b), ["andamento", "backlog"])

    def test_a_closed_card_is_warned_and_stays_closed(self):
        for stage in ("concluido", "arquivado"):
            self.tasks.edit(self.a, dict(coluna=stage))
            line = "Card: @%d" % self.data(self.a)["numero"]
            self.assertIn("já concluído ou arquivado (@%d)" % self.data(self.a)["numero"], self.ask("k" + stage, line))
            self.assertEqual(self.ask("r" + stage, line, "yabook:revisor-as-cegas"), "")
            self.launched("k" + stage)
            self.assertEqual(self.stages(self.a), [stage])

    def test_an_old_helper_without_record_does_not_take_a_pending_request(self):  # p08
        self.rows("velho", end=False)
        self.ask("novo", "Card: @%d" % self.data(self.a)["numero"])
        self.start("velho")
        self.assertEqual((self.stages(self.a), helper_queue.load(self.store, "toolu_novo")["agente"]), (["backlog"], None))

    def test_without_the_list_ready_the_request_waits_for_the_background(self):
        with patch.object(helper_request, "STALE", 2):
            self.assertEqual(self.ask("um", "Card: @%d" % self.data(self.a)["numero"]), "")
        self.assertEqual(helper_queue.load(self.store, "toolu_um")["cards"], [])
        self.start("um")
        self.assertEqual((helper_queue.load(self.store, "toolu_um")["cards"], self.stages(self.a)), ([self.a], ["andamento"]))
        helper_queue.sweep(self.store, self.cfg)
        with patch.object(helper_request, "STALE", 0):  # com a lista pronta, não há o que ler
            self.assertIn("não existe (@999)", self.ask("dois", "Card: @999"))

    def test_the_number_is_found_without_reading_every_card_again(self):
        numbers = {card: self.data(card)["numero"] for card in (self.a, self.b, self.c)}
        self.assertEqual(helper_request.cards_of(self.store, [numbers[self.a]]), ([self.a], None))
        novo = self.tasks.add("tarefa", "Regar a horta")["id"]
        real, read = helper_request._number, []
        with patch.object(helper_request, "_number", side_effect=lambda store, card: read.append(card) or real(store, card)):
            self.assertEqual(helper_request.cards_of(self.store, [self.data(novo)["numero"]]), ([novo], None))
            self.assertIn("não existe (@999)", helper_request.cards_of(self.store, [999])[1])
        self.assertEqual(read, [novo])  # nem o número que não existe relê os outros
        path = self.store.root / "tarefas" / (self.a + ".md")  # a sincronização trocou o número do card
        path.write_text(path.read_text(encoding="utf-8").replace("numero: %d\n" % numbers[self.a], "numero: 77\n"), encoding="utf-8")
        self.assertEqual(helper_request.cards_of(self.store, [77]), ([self.a], None))
        self.assertEqual(helper_request.cards_of(self.store, [numbers[self.a]])[0], [])

    # Início ----------------------------------------------------------
    def test_start_moves_every_card_of_the_request_and_repeating_changes_nothing(self):
        numbers = [self.data(card)["numero"] for card in (self.a, self.b)]
        self.assertEqual(self.ask("um", "Faça.\nCards: @%d, @%d" % tuple(numbers)), "")
        self.assertEqual(self.stages(self.a, self.b), ["backlog", "backlog"])  # o pedido ainda pode ser recusado
        self.start("um")
        self.assertEqual(self.stages(self.a, self.b, self.c), ["andamento", "andamento", "backlog"])
        before = self.snapshot()
        self.start("um")
        self.launched("um")
        self.assertEqual(self.snapshot(), before)
        self.tasks.edit(self.a, dict(coluna="backlog"))  # a pessoa mudou de ideia: o evento repetido não teima
        self.start("um")
        self.assertEqual(self.stages(self.a), ["backlog"])

    def test_three_helpers_at_once_wait_for_the_sure_link(self):
        for key, card in zip(("um", "dois", "tres"), (self.a, self.b, self.c)):
            self.ask(key, "Card: @%d" % self.data(card)["numero"])
        self.start("dois")  # sem a ficha, três pedidos servem: não adivinha
        self.assertEqual(self.stages(self.a, self.b, self.c), ["backlog"] * 3)
        self.launched("dois")
        self.assertEqual(self.stages(self.a, self.b, self.c), ["backlog", "andamento", "backlog"])
        self.rows("tres", end=False)  # com a ficha, o próprio começo já diz
        self.start("tres")
        self.launched("um")
        self.assertEqual(self.stages(self.a, self.b, self.c), ["andamento"] * 3)
        self.assertEqual({record["agente"]: record["cards"] for record in helper_queue.records(self.store)},
                         dict(um=[self.a], dois=[self.b], tres=[self.c]))

    def test_the_start_never_takes_a_card_back_nor_reopens_it(self):
        for stage in ("testes", "concluido", "arquivado"):
            with self.subTest(stage):
                self.tasks.edit(self.a, dict(coluna=stage))
                before = self.snapshot()
                self.run_helper("k" + stage, self.a)
                self.stop("k" + stage)
                self.assertEqual(self.snapshot(), before)

    def test_other_roles_are_linked_without_moving_the_card(self):
        number = self.data(self.a)["numero"]
        for key, kind, text in (("rev", "yabook:revisor-as-cegas", ""), ("pes", "yabook:pesquisador", ""), ("cri", "yabook:critico", ""),
                                ("gen", None, "tipo_tarefa: revisar\n"), ("out", "outro-papel", ""), ("tok", "yabook:revisor-as-cegas", "tipo_tarefa: programar\n")):
            with self.subTest(key):
                self.assertEqual(self.ask(key, text + "Card: @%d" % number, kind), "")
                self.start(key, kind or "general-purpose")
                self.stop(key, kind=kind or "general-purpose")
                self.assertEqual((self.data(self.a)["coluna"], self.data(self.a).get("interrompido")), ("backlog", None))
                self.assertEqual(helper_queue.load(self.store, "toolu_" + key)["cards"], [self.a])

    def test_the_kind_of_work_counts_before_or_after_the_card_line(self):
        first, second = (self.data(card)["numero"] for card in (self.a, self.b))
        for n, line in enumerate(("Card: @%d" % first, "Cards: @%d, @%d" % (first, second))):
            for m, text in enumerate((line + "\ntipo_tarefa: ler\nLeia.", "tipo_tarefa: ler\n%s\nLeia." % line, line + "\n\nTipo_tarefa: Ler.\nLeia.")):
                with self.subTest(text):
                    self.assertEqual(self.ask("l%d%d" % (n, m), text), "")
                    self.start("l%d%d" % (n, m))
                    self.assertEqual(self.stages(self.a, self.b), ["backlog"] * 2)
        self.ask("meio", "Card: @%d\nTroque o exemplo.\ntipo_tarefa: ler" % first)  # no meio do texto não conta
        self.start("meio")
        self.assertEqual(self.stages(self.a, self.b), ["andamento", "backlog"])

    # Sem card --------------------------------------------------------
    def test_development_without_a_card_warns_at_once_and_the_message_fixes_it(self):
        self.assertIn("sem card", self.ask("um", "Faça a tela do card 1."))
        self.assertIn("fora do formato", self.ask("dois", "Card: 1"))
        self.launched("dois")
        self.send("--andamento", self.event("PostToolUse", tool_name="SendMessage", tool_use_id="toolu_msg", tool_response={},
                                            tool_input=dict(to="pintor", summary="card", message="Card: @%d" % self.data(self.b)["numero"])))
        self.assertEqual(self.stages(self.b), ["backlog"])  # ninguém com esse nome
        self.assertIn("não existe (@999)", self.ask("tres", "Cards: @1, @999"))
        self.assertEqual(self.ask("rev", "Leia.", "yabook:revisor-as-cegas") + self.ask("exp", "Leia.", "Explore")
                         + self.ask("lei", "tipo_tarefa: ler"), "")
        self.launched("um")
        self.send("--andamento", self.event("PostToolUse", tool_name="SendMessage", tool_use_id="toolu_msg", tool_response={},
                                            tool_input=dict(to="um", summary="card", message="Card: @%d" % self.data(self.a)["numero"])))
        self.assertEqual(self.stages(self.a), ["andamento"])

    def test_without_tasks_nothing_is_said_or_written(self):
        (self.base / "config.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.ask("um", "Faça."), "")
        self.start("um")
        self.assertFalse((self.store.root / "local/ajudantes").exists())

    def test_the_message_finds_the_helper_by_name(self):
        self.send("--hook", self.event("PreToolUse", tool_name="Agent", tool_use_id="toolu_um", tool_input=dict(description="x", prompt="Pinte.", name="pintor")))
        self.launched("um")
        self.send("--andamento", self.event("PostToolUse", tool_name="SendMessage", tool_use_id="toolu_msg", tool_response={},
                                            tool_input=dict(to="pintor", summary="card", message="Card: @%d" % self.data(self.a)["numero"])))
        self.assertEqual(self.stages(self.a), ["andamento"])

    # Retomada ---------------------------------------------------------
    def message(self, to, text, summary=None):
        self.send("--andamento", self.event("PostToolUse", tool_name="SendMessage", tool_use_id="toolu_msg", tool_response={},
                                            tool_input=dict(to=to, message=text, **(dict(summary=summary) if summary else {}))))

    def on_screen(self, key):
        found = agents_screen._Board(self.store, self.cfg).helper(dict(transcricao=str(self.transcript)), dict(id=key, tipo="general-purpose", descricao="Trabalho " + key))
        return found["descricao"], found["cargo"], [card["titulo"] for card in found["cards"]], bool(found.get("retomado"))

    def test_a_resumed_helper_shows_the_new_work_and_card_and_never_the_old_ones(self):
        a, b = (self.data(card)["numero"] for card in (self.a, self.b))
        self.ask("um", "tipo_tarefa: programar\nCard: @%d\nFaça." % a)
        self.start("um")
        self.message("um", "Use a tinta azul.", "cor da tinta")  # no meio do trabalho, é o mesmo
        self.assertEqual(self.on_screen("um"), ("Trabalho um", "Desenvolvedor", ["Pintar a sala"], False))
        for text, summary, expected in (("tipo_tarefa: revisar\nCard: @%d" % b, "Revisar o piso", ("Revisar o piso", "Revisor", ["Trocar o piso"], False)),
                                        ("Corrija o rodapé do card @%d." % b, "Corrigir o rodapé", ("Corrigir o rodapé", "Revisor", ["Trocar o piso"], False)),
                                        ("Agora veja a porta.", "Ver a porta", ("Ver a porta", "", [], True)), ("Siga.", None, ("", "", [], True))):
            with self.subTest(text):
                self.stop("um")
                self.message("um", text, summary)
                self.start("um")
                self.assertEqual(self.on_screen("um"), expected)
        self.message("um", "Card: @%d" % self.data(self.c)["numero"], "card")  # disse depois
        self.assertEqual(self.on_screen("um")[2:], (["Lixar a porta"], False))

    def test_the_resume_counts_even_when_the_start_arrives_before_the_message(self):
        self.run_helper("um", self.a)
        self.stop("um")
        self.start("um")
        self.message("um", "Card: @%d" % self.data(self.b)["numero"], "Trocar o piso")
        self.assertEqual(self.on_screen("um")[::2], ("Trocar o piso", ["Trocar o piso"]))

    def test_the_resume_counts_even_when_the_stop_is_written_after_the_message(self):
        base = datetime.datetime.now().astimezone()
        at = lambda seconds: (base + datetime.timedelta(seconds=seconds)).isoformat(timespec="milliseconds")
        note = lambda text, moment: helper_queue.told(self.store, helper_queue.load(self.store, "toolu_um"), dict(message="Veja.", summary=text), at(moment))
        self.run_helper("um", self.a)
        note("Corredor", 5), helper_queue.stopped(self.store, self.cfg, "toolu_um", at(4)), helper_queue.working(self.store, self.cfg, "toolu_um", "um", at(6))
        self.assertEqual(self.on_screen("um"), ("Corredor", "", [], True))  # a primeira parada dele
        stop, start = (lambda moment: helper_queue.stopped(self.store, self.cfg, "toolu_um", at(moment))), (lambda moment: helper_queue.working(self.store, self.cfg, "toolu_um", "um", at(moment)))
        note("Cor da tinta", 100)  # chegou no meio do turno, que só terminou bem depois
        stop(200)
        self.assertEqual(self.on_screen("um")[0], "Corredor")
        for moment, order in ((300, (note, stop, start)), (400, (note, start, stop)), (500, (start, note, stop))):
            with self.subTest(moment):
                steps = {note: lambda: note("Porta %d" % moment, moment), stop: lambda: stop(moment - 1), start: lambda: start(moment + 1)}
                for step in order:
                    steps[step]()
                self.assertEqual(self.on_screen("um"), ("Porta %d" % moment, "", [], True))
        stop(600), start(601), note("Janela", 602), note("Mais tinta", 700)
        self.assertEqual(self.on_screen("um")[0], "Janela")
        note("Telhado", 800), stop(801), start(802)  # do meio do turno, mesmo com o recomeço logo depois
        self.assertEqual(self.on_screen("um")[0], "Janela")
        note("Calha", 900), stop(900), start(901)  # na mesma hora da parada, ele retoma
        self.assertEqual(self.on_screen("um")[0], "Calha")

    def test_a_record_from_the_previous_version_still_shows(self):
        self.run_helper("um", self.a)
        path = self.store.root / "local/ajudantes/toolu_um.json"
        old = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({key: value for key, value in old.items() if key not in ("acao", "agora")}), encoding="utf-8")
        self.assertEqual(self.on_screen("um"), ("Trabalho um", "", ["Pintar a sala"], False))
        self.stop("um")
        self.message("um", "Siga.", "Outro")
        self.assertEqual(self.on_screen("um"), ("Outro", "", [], True))

    # Parada ----------------------------------------------------------
    def kill(self, key):
        self.send("--andamento", self.event("PostToolUse", tool_name="TaskStop", tool_use_id="toolu_s", tool_response={}, tool_input=dict(task_id=key)))

    def test_stopping_alone_never_marks_nor_writes_in_the_card(self):  # p02 e p21
        self.run_helper("um", self.a)
        before = self.snapshot()
        for _ in range(3):  # cada espera por um teste em segundo plano termina com um SubagentStop
            self.stop("um")
        self.assertFalse(helper_queue.sweep(self.store, self.cfg))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(helper_queue.load(self.store, "toolu_um")["estado"], "parou")
        self.pulls[7] = {}  # acorda sem SubagentStart e entrega
        self.stop("um", prs=[7])
        self.assertEqual(self.stages(self.a), ["testes"])
        before = self.snapshot()
        self.stop("um", prs=[7])
        self.assertEqual(self.snapshot(), before)

    def test_the_stop_that_was_asked_marks_the_card_and_resuming_clears_it(self):
        self.run_helper("um", self.a)
        self.rows("um", end=False)
        self.kill("um")
        self.assertEqual(self.stages(self.a), ["andamento"])
        self.assertTrue(self.data(self.a)["interrompido"])
        self.assertTrue(self.tasks.brief(self.store.get(self.a))["interrompido"])
        before = self.snapshot()
        self.kill("um")
        self.stop("um")
        self.assertEqual(self.snapshot(), before)
        time.sleep(0.01)
        self.start("um")  # retomado com nova mensagem
        self.assertNotIn("interrompido", self.data(self.a))
        self.assertEqual(helper_queue.load(self.store, "toolu_um")["estado"], "trabalhando")

    def test_moving_or_starting_the_card_clears_the_mark(self):
        for change in (lambda: self.tasks.edit(self.a, dict(coluna="testes")), lambda: self.tasks.start(self.a, self.base / "ativa.json")):
            self.tasks.edit(self.a, dict(coluna="andamento"))
            self.tasks.edit(self.a, dict(interrompido="2026-12-30T10:00:00"))
            change()
            self.assertNotIn("interrompido", self.data(self.a))

    def test_a_late_event_does_not_undo_the_newer_one(self):
        self.run_helper("um", self.a)
        record = helper_queue.load(self.store, "toolu_um")
        old = "2026-01-01T00:00:00.000+00:00"
        self.assertFalse(helper_queue.stopped(self.store, self.cfg, "toolu_um", old, proof=True))  # a parada de antes da retomada
        self.assertEqual(helper_queue.load(self.store, "toolu_um"), record)
        self.stop("um")
        self.assertFalse(helper_queue.working(self.store, self.cfg, "toolu_um", "um", old))
        self.assertEqual(helper_queue.load(self.store, "toolu_um")["estado"], "parou")

    def test_the_card_of_another_helper_at_work_is_not_marked(self):
        self.run_helper("um", self.a)
        self.launched("um")
        self.run_helper("dois", self.a)
        self.kill("um")
        self.assertNotIn("interrompido", self.data(self.a))

    def long_ago(self, key, seconds):
        """O ajudante começou em 1º de dezembro e gravou pela última vez há tantos segundos."""
        helper_queue._save(self.store, dict(helper_queue.load(self.store, "toolu_" + key), inicio="2026-12-01T00:00:00.000+00:00"))
        path = helper_queue.transcript(self.event("x"), key)
        os.utime(path, (time.time() - seconds,) * 2)

    def test_silence_is_no_proof_and_what_comes_later_counts(self):  # p03
        self.run_helper("um", self.a)
        self.rows("um", end=False)
        self.long_ago("um", 1200)
        before = self.snapshot()
        self.assertFalse(helper_queue.sweep(self.store, self.cfg))  # permissão esperando, ajudante dele ou comando longo
        self.assertEqual(self.snapshot(), before)
        self.kill("um")
        self.assertIn("interrompido", self.data(self.a))
        path = self.rows("um", end=False)  # voltou a gravar sem nenhum evento
        os.utime(path, (time.time() + 120,) * 2)
        self.assertTrue(helper_queue.sweep(self.store, self.cfg))
        self.assertNotIn("interrompido", self.data(self.a))
        self.pulls[7] = {}
        self.stop("um", prs=[7])
        self.assertEqual((self.stages(self.a), helper_queue.load(self.store, "toolu_um")["prs"]), (["testes"], [PR % 7]))
        before = self.snapshot()
        helper_queue.sweep(self.store, self.cfg)
        self.assertEqual(self.snapshot(), before)

    def test_the_end_that_no_event_told_still_delivers(self):
        self.run_helper("um", self.a)
        self.pulls[7] = {}
        path = self.rows("um", prs=[7])
        os.utime(path, (time.time() + 5,) * 2)
        self.assertTrue(helper_queue.sweep(self.store, self.cfg))
        self.assertEqual(self.stages(self.a), ["testes"])

    def test_the_notice_that_claude_ended_it_is_a_proof(self):
        def notice(agent, status, kind="task-notification"):
            stamp = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
            text = ("<task-notification>\n<task-id>%s</task-id>\n<status>%s</status>\n<summary>Background agent \"x\" didn't finish before "
                    "the previous session ended</summary>\n</task-notification>" % (agent, status))
            row = dict(type="user", timestamp=stamp, origin=dict(kind=kind), message=dict(role="user", content=text))
            self.transcript.write_text(json.dumps(row) + "\n", encoding="utf-8")
        self.run_helper("um", self.a)
        self.rows("um", end=False)
        for wrong in (("outro", "stopped"), ("um", "completed"), ("um", "stopped", "human")):
            notice(*wrong)
            helper_queue.sweep(self.store, self.cfg)
            self.assertNotIn("interrompido", self.data(self.a))
        notice("um", "stopped")
        self.assertTrue(helper_queue.sweep(self.store, self.cfg))
        self.assertIn("interrompido", self.data(self.a))
        before = self.snapshot()
        self.assertFalse(helper_queue.sweep(self.store, self.cfg))
        self.assertEqual(self.snapshot(), before)

    # PR --------------------------------------------------------------
    def test_the_pull_request_takes_the_card_to_validation_and_the_merge_concludes_it(self):
        self.run_helper("um", self.a)
        self.pulls[7] = dict(body="Texto.\n\nConclui o card %d: Pintar a sala\n" % self.data(self.a)["numero"])
        self.stop("um", prs=[7])
        self.assertEqual((self.stages(self.a), self.data(self.a).get("interrompido")), (["testes"], None))
        before = self.snapshot()
        self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))  # ainda aberto
        self.assertEqual(self.snapshot(), before)
        self.pulls[7]["state"] = "MERGED"  # juntado por outro caminho, sem comando que o hook veja
        with patch.object(issueflow.subprocess, "run", self.view):
            self.assertTrue(issueflow.reconcile_merges(self.store, self.cfg))
            self.assertEqual(self.stages(self.a), ["concluido"])
            before = self.snapshot()
            self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))
        self.assertEqual(self.snapshot(), before)

    def test_the_line_moves_the_cards_when_the_pull_request_opens_from_any_folder(self):
        numbers = [self.data(card)["numero"] for card in (self.a, self.b)]
        self.pulls[8] = dict(body="Conclui o card %d\nConclui o card %d" % tuple(numbers))
        self.assertEqual(sorted(issueflow.opened_pr(self.store, self.cfg, PR % 8)), sorted([self.a, self.b]))
        self.assertEqual(self.stages(self.a, self.b, self.c), ["testes", "testes", "backlog"])
        self.pulls[9] = dict(body="Conclui o card %d" % self.data(self.c)["numero"], author=dict(login="outra"))
        self.assertEqual(issueflow.opened_pr(self.store, self.cfg, PR % 9), [])  # o número é do quadro de quem escreveu

    def test_the_branch_of_the_pull_request_finds_the_card_of_the_issue(self):
        self.tasks.edit(self.a, dict(issue=["org/app#12"]))
        self.pulls[8] = dict(headRefName="12-pintar-a-sala")
        self.assertEqual(issueflow.opened_pr(self.store, self.cfg, PR % 8), [self.a])

    def test_a_pull_request_without_the_line_is_of_the_only_card(self):
        self.run_helper("um", self.a)
        self.pulls[7] = {}
        self.stop("um", prs=[7])
        self.assertEqual(self.stages(self.a), ["testes"])

    def test_with_two_cards_only_the_undelivered_one_is_marked(self):
        numbers = [self.data(card)["numero"] for card in (self.a, self.b)]
        self.ask("um", "Cards: @%d, @%d" % tuple(numbers))
        self.start("um")
        self.pulls[7] = dict(body="Conclui o card %d" % numbers[0])
        self.stop("um", prs=[7])
        self.assertNotIn("interrompido", self.data(self.b))
        self.kill("um")
        self.assertEqual(self.stages(self.a, self.b), ["testes", "andamento"])
        self.assertIn("interrompido", self.data(self.b))

    def test_without_network_the_failure_is_kept_and_tried_again(self):
        self.ask("um", "Cards: @%d, @%d" % tuple(self.data(card)["numero"] for card in (self.a, self.b)))
        self.start("um")
        self.offline = True
        self.stop("um", prs=[7])
        self.assertEqual(helper_queue.load(self.store, "toolu_um")["falha"], "ConnectionError")
        self.assertNotIn("interrompido", self.data(self.a))
        self.offline, self.pulls[7] = False, dict(body="Conclui o card %d" % self.data(self.a)["numero"])
        helper_queue.sweep(self.store, self.cfg)
        self.assertEqual((self.stages(self.a, self.b), helper_queue.load(self.store, "toolu_um")["falha"]), (["testes", "andamento"], None))
        before = self.snapshot()
        helper_queue.sweep(self.store, self.cfg)
        self.assertEqual(self.snapshot(), before)

    def test_the_card_that_does_not_change_is_not_a_change(self):  # p13
        self.run_helper("um", self.a)
        self.pulls[7] = dict(body="Conclui o card %d" % self.data(self.a)["numero"])
        self.stop("um", prs=[7])
        self.pulls[7]["state"] = "MERGED"
        task = self.store.get(self.a)
        self.store.save(dict(task["data"], responsavel="Outra pessoa"), task["body"], task["revision"])
        with patch.object(issueflow.subprocess, "run", self.view):
            self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))

    def test_a_busy_board_does_not_stop_the_helper(self):
        with patch.object(issueflow, "_advance_task", side_effect=BlockingIOError("em uso")):
            self.run_helper("um", self.a)
        self.assertEqual((self.stages(self.a), helper_queue.load(self.store, "toolu_um")["falha"]), (["backlog"], "BlockingIOError"))
        self.assertTrue(helper_queue.sweep(self.store, self.cfg))
        self.assertEqual(self.stages(self.a), ["andamento"])

    # Issue criada pelo ajudante --------------------------------------
    def create_issue(self, number, agent=None, body="Corpo."):
        event = self.event("PostToolUse", tool_name="Bash", tool_input=dict(command="gh issue create --title X --body Y"), tool_use_id="toolu_i",
                           tool_response=dict(stdout="https://github.com/org/app/issues/%d\n" % number, stderr="", interrupted=False),
                           **(dict(agent_id=agent, agent_type="general-purpose") if agent else {}))
        info = dict(id="I%d" % number, url="https://github.com/org/app/issues/%d" % number, title="Outro título %d" % number, body=body, labels=[])
        with patch.object(issueflow, "_issue_info", return_value=info):
            return hook.tasks_issue_flow(event, "sessao")

    def test_the_issue_that_cites_the_card_goes_to_it(self):
        self.run_helper("um", self.a)
        number, total = self.data(self.a)["numero"], len(self.store.list())
        for _ in range(2):  # repetido, não duplica
            self.assertIn("vinculada à tarefa @%d" % number, self.create_issue(40, "um", "Parte do card @%d." % number))
            self.assertEqual((self.data(self.a)["issue"], len(self.store.list())), (["org/app#40"], total))
        self.assertEqual(hook.spawn_background.call_args.args[0][-4:], ["--tasks-created", "org/app#40", "--tasks-source", "hook_issue_create"])

    def test_the_issue_that_does_not_point_to_one_free_card_waits_for_a_choice(self):  # p10
        a, b = self.data(self.a)["numero"], self.data(self.b)["numero"]
        self.ask("um", "Cards: @%d, @%d" % (a, b))
        self.start("um")
        total = len(self.store.list())
        self.assertIn("não cita o card", self.create_issue(40, "um"))
        self.assertIn("mais de um card", self.create_issue(41, "um", "Cards @%d e @%d." % (a, b)))
        self.assertIn("vinculada à tarefa @%d" % b, self.create_issue(42, "um", "Do card @%d." % b))
        hook.spawn_background.reset_mock()
        self.assertIn("já tem a issue org/app#42", self.create_issue(43, "um", "Do card @%d." % b))
        hook.spawn_background.assert_not_called()
        self.assertEqual((self.data(self.a).get("issue"), self.data(self.b)["issue"], len(self.store.list())), (None, ["org/app#42"], total))
        self.assertEqual(helper_queue.loose_issues(self.store), {"org/app#40", "org/app#41", "org/app#43"})

    def test_the_number_of_the_branch_is_not_an_issue_by_itself(self):  # p09
        repo = self.base / "repo"
        repo.mkdir()
        git = lambda *args: subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@x", *args], cwd=repo, capture_output=True, check=True)
        for args in (("init", "-b", "dev"), ("remote", "add", "origin", "https://github.com/org/app.git"), ("commit", "--allow-empty", "-m", "x"),
                     ("switch", "-c", "2026-relatorio")):
            git(*args)
        self.run_helper("um", self.a)
        event = dict(self.event("PostToolUse", tool_name="Bash", tool_input=dict(command="git switch -c 2026-relatorio"),
                                tool_response=dict(stdout="", stderr=""), agent_id="um", agent_type="general-purpose"), cwd=str(repo))
        total = len(self.store.list())
        with patch.object(issueflow, "_issue_info", side_effect=AssertionError("consultou a rede")):
            self.assertFalse(hook.tasks_issue_flow(event, "sessao"))
            self.assertEqual((self.data(self.a).get("issue"), len(self.store.list())), (None, total))
            self.tasks.edit(self.b, dict(issue=["org/app#2026"]))  # a que o Tasks já conhece vale
            hook.tasks_issue_flow(event, "sessao")
        self.assertEqual(self.stages(self.b), ["andamento"])

    def test_without_a_declared_card_the_issue_still_opens_one(self):
        self.ask("um", "Faça.")
        self.start("um")
        self.run_helper("rev", self.a, "yabook:revisor-as-cegas")
        self.rows("rev", end=False)
        for number, agent in ((40, "um"), (41, "rev"), (42, None)):
            with self.subTest(agent=agent):
                total = len(self.store.list())
                self.create_issue(number, agent)
                self.create_issue(number, agent)
                self.assertEqual(len(self.store.list()), total + 1)

    # Tela e hook de verdade ------------------------------------------
    def test_the_screen_shows_card_stage_and_who_has_none(self):
        self.run_helper("um", self.a)
        self.ask("dois", "Faça.")
        self.launched("dois")
        board = agents_screen._Board.__new__(agents_screen._Board)
        columns = self.store.columns()
        board.store, board.index = self.store, {task["data"]["id"]: task["data"] for task in self.store.list()}
        board.roles = {column["id"]: column["papel"] for column in columns}
        board.company = agents_screen._Company(board.index, None, "trabalho")
        turn = dict(transcricao=str(self.transcript))
        first = board.helper(turn, dict(id="um"))
        self.assertEqual([(card["id"], card["etapa"], card["fazendo"]) for card in first["cards"]], [(self.a, "Em andamento", True)])
        self.assertEqual((first["sem_card"], first["falha"]), (False, False))
        board.index[self.a]["interrompido"] = "2026-12-30T10:00:00"
        [card] = board.helper(turn, dict(id="um"))["cards"]
        self.assertEqual((card["fazendo"], card["interrompido"]), (False, True))  # quem parou não está fazendo
        self.assertEqual(board.helper(turn, dict(id="dois")), dict(tipo="", descricao="", cargo="", cards=[], sem_card=True, falha=False))
        self.assertEqual(board.helper(turn, dict(id="antigo")), dict(tipo="", descricao="", cargo=""))

    def test_the_installed_hooks_run_as_processes(self):
        hooks = json.loads((ROOT / "hooks/claude.json").read_text(encoding="utf-8"))["hooks"]
        started = next(item for group in hooks["SubagentStart"] for item in group["hooks"] if item["args"][-1] == "--andamento")
        [answered] = hooks["PostToolUse"]
        self.assertEqual((started["async"], answered["hooks"][0]["async"], answered["matcher"]), (True, True, "Agent|Task|TaskStop|SendMessage"))
        number = self.data(self.a)["numero"]
        for option, event in (("--hook", self.event("PreToolUse", tool_name="Agent", tool_use_id="toolu_um",
                                                    tool_input=dict(description="Ação", prompt="Ação.\nCard: @%d" % number))),
                              ("--andamento", self.event("SubagentStart", agent_id="um", agent_type="general-purpose"))):
            done = subprocess.run([sys.executable, str(ROOT / "skills/yabook/scripts/modelo_sombra.py"), option],
                                  input=json.dumps(event).encode(), capture_output=True, timeout=30)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))
        self.assertEqual(self.stages(self.a), ["andamento"])


if __name__ == "__main__":
    unittest.main()
