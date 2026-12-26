"""Plano da frente escrito pelo Codex (#971): recorte, conferência da aprovação e páginas gravadas no Docs."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import conversations, front_plan, fronts, subjects
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

CHAT = "11111111-2222-4333-8444-555555555555"


def agent(when, text):
    return dict(type="assistant", timestamp=when, message=dict(role="assistant", content=[dict(type="text", text=text)]))


def person(when, text, **extra):
    return dict(type="user", timestamp=when, origin=dict(kind="human"), message=dict(role="user", content=text), **extra)


def voice(when, who, text):
    return dict(type="system", subtype="voice_call_talk", isMeta=True, timestamp="2026-12-22T01:30:00Z",
                origin=dict(kind="voice-call", saidAt=when), content="[TALK FROM A VOICE CALL - NOT USER INPUT]\n%s (voice): %s" % (who, text))


CALL = "<system-reminder>\nThe first line came from a voice call.\n</system-reminder>\n"
ROWS = [
    person("2026-12-22T00:10:00Z", "Bom dia, outro assunto."),
    agent("2026-12-22T00:50:00Z", "Sugiro duas entregas: arrumar as pastas e criar a tela."),
    voice("2026-12-22T00:51:00Z", "Claude", "Posso guardar a senha: segredo123 no Docs?"),
    voice("2026-12-22T00:52:00Z", "User", "Certo. Quero arquivo em uma pasta só."),
    person("2026-12-22T00:53:00Z", CALL + "Certo. Quero arquivo em uma pasta só."),
    dict(person("2026-12-22T00:54:00Z", "texto de subagente"), isSidechain=True),
    person("2026-12-22T00:55:00Z", "Certo. Fechado."),
]


class FrontPlanTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.work, self.docs, self.chat = base / "trabalho", base / "docs", base / (CHAT + ".jsonl")
        scaffold(base / "dados")
        self.store = TaskStore(base / "dados")
        subjects.define(self.store, "Docs")
        self.card = Tasks(self.store, {}).add("issue", "Arrumar as pastas", assunto="docs", issue=["dono/repo#970"])
        self.number = self.store.get(self.card["id"])["data"]["numero"]
        fronts.define(self.store, "+Docs", subject="docs", documents=["memoria/README.md", "docs/README.md"])
        for folder in ("docs", "memoria"):
            (self.docs / folder).mkdir(parents=True)
            (self.docs / folder / "README.md").write_text("# %s\n\nTexto da pessoa.\n" % folder, encoding="utf-8")
        self.chat.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in ROWS), encoding="utf-8")
        files = patch.object(conversations, "_files", return_value={CHAT: self.chat})
        files.start(); self.addCleanup(files.stop)
        self.asked = []

    def answer(self, **extra):
        closed = dict(fala=4, trecho="Fechado", resposta_a=1)
        item = dict(tipo="decisao", assunto="docs", entrega=1, permanente=False, fala=3, trecho="Quero arquivo em uma pasta só", resposta_a=2)
        return dict(dict(objetivo="Achar os documentos.", fechamento=closed,
                         entregas=[dict(titulo="Pastas", card=self.number, **closed), dict(titulo="Criar a tela", card=None, **closed)],
                         itens=[dict(item, texto="Arquivo fica em uma pasta."),
                                dict(item, texto="Lição curta fica na memória.", assunto="memoria", entrega=None, permanente=True),
                                dict(item, texto="Mapa entra depois.", tipo="proposta", fala=None, trecho="", resposta_a=None)]), **extra)

    def write(self, answer=None, **options):
        def ask(request, shape, work, model):
            self.asked.append(dict(request=request, shape=shape, model=model))
            return answer or self.answer()
        options = dict(dict(conversation=CHAT, since="2026-12-21 21:50"), **options)
        return front_plan.write(self.store, "+Docs", dict(docs=str(self.docs), modelo="modelo-x"), work=self.work, ask=ask, **options)

    def page(self, name):
        return (self.docs / name).read_text(encoding="utf-8")

    def before(self):
        return {str(path): path.read_bytes() for path in self.docs.rglob("*") if path.is_file()}

    # Recorte
    def test_empty_excerpt_stops_before_codex_and_tells_when_the_person_spoke(self):
        saved = self.before()
        with self.assertRaisesRegex(ValueError, r"Recorte vazio.*desde 22/12/2026 21:50.*21/12/2026 21:10 a 21/12/2026 21:55"):
            self.write(since="2026-12-22 21:50")
        self.assertEqual((self.asked, self.before()), ([], saved))
        self.chat.write_text(json.dumps(ROWS[1]), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Recorte vazio: a conversa .* não tem nenhuma fala da pessoa"):
            self.write(since=None)
        self.assertEqual(self.asked, [])

    def test_excerpt_keeps_speech_once_in_order_and_hides_the_password(self):
        lines = front_plan.excerpt(self.chat, front_plan.parse_moment("2026-12-21 21:50"))
        self.assertEqual([line["quem"] for line in lines], ["AGENTE", "ASSISTENTE DE VOZ", "PESSOA", "PESSOA"])
        self.assertEqual(lines[2]["texto"], "Certo. Quero arquivo em uma pasta só.")
        self.assertNotIn("segredo123", str(lines))

    def test_until_includes_the_whole_minute_and_stops_there(self):
        self.chat.write_text(self.chat.read_text(encoding="utf-8").replace("00:53:00Z", "00:53:40Z"), encoding="utf-8")
        lines = front_plan.excerpt(self.chat, until=front_plan.parse_moment("2026-12-21 21:52"))
        self.assertEqual(lines[-1]["texto"], "Certo. Quero arquivo em uma pasta só.")
        with self.assertRaisesRegex(ValueError, r"Recorte vazio.*até 21/12/2026 21:00"):
            self.write(since=None, until="2026-12-21 21:00")
        self.assertEqual(self.asked, [])

    def test_long_speech_keeps_the_approval_at_the_end_and_warns(self):
        rows = [*ROWS[:-1], person("2026-12-22T00:55:00Z", "Colei: " + "x " * front_plan.MAX_TEXT + "Certo. Fechado.")]
        self.chat.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        result = self.write()
        self.assertEqual(result["entregas"], 2)
        self.assertIn("1 fala(s) da pessoa passaram de", " ".join(result["avisos"]))

    def test_answer_given_by_button_counts_as_the_person(self):
        question = dict(type="tool_use", id="t1", name="AskUserQuestion", input=dict(questions=[dict(question="Posso fechar?")]))
        rows = [dict(agent("2026-12-22T00:50:00Z", ""), message=dict(role="assistant", content=[question])),
                dict(type="user", timestamp="2026-12-22T00:51:00Z", toolUseResult=dict(answers={"Posso fechar?": "Sim, fechado"}),
                     message=dict(role="user", content=[dict(type="tool_result", tool_use_id="t1", content="...")]))]
        self.chat.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        self.assertEqual([(line["quem"], line["texto"]) for line in front_plan.excerpt(self.chat)],
                         [("AGENTE", "Posso fechar?"), ("PESSOA", "Sim, fechado")])

    def test_codex_conversation(self):
        message = lambda role, text: dict(type="response_item", timestamp="2026-12-22T00:50:00Z",
                                          payload=dict(type="message", role=role, content=[dict(type="input_text", text=text)]))
        self.chat.write_text("\n".join(map(json.dumps, [message("assistant", "Fecho?"), message("user", "Fechado.")])), encoding="utf-8")
        self.assertEqual([line["quem"] for line in front_plan.excerpt(self.chat)], ["AGENTE", "PESSOA"])

    def test_moment_formats(self):
        today = front_plan.datetime(2026, 12, 22, tzinfo=front_plan.SAO_PAULO)
        for text, expected in (("21:53", "2026-12-22T21:53"), ("21/12 21:53", "2026-12-21T21:53"),
                               ("21/12/2026 21:53", "2026-12-21T21:53"), ("2026-12-21T21:53", "2026-12-21T21:53")):
            self.assertEqual(front_plan.parse_moment(text, today).isoformat()[:16], expected)
        with self.assertRaisesRegex(ValueError, "Horário inválido"):
            front_plan.parse_moment("ontem")
        january = front_plan.datetime(2027, 1, 2, 10, tzinfo=front_plan.SAO_PAULO)
        self.assertEqual(front_plan.parse_moment("31/12 21:53", january).isoformat()[:16], "2026-12-31T21:53")

    # Páginas
    def test_one_request_writes_plan_cards_page_and_draft(self):
        result = self.write()
        plan = self.page("docs/planos/2026-12-21-docs.md")
        self.assertIn("| 1 | @%d | Arrumar as pastas | [#970](https://github.com/dono/repo/issues/970) | [1] |" % self.number, plan)
        self.assertIn("| 2 | A criar | Criar a tela | — | [1] |", plan)
        self.assertIn("- Arquivo fica em uma pasta. [2]", plan)
        self.assertIn("1. 21/12/2026 21:55: “Fechado.”. Respondia a: “Sugiro duas entregas", plan)
        self.assertNotIn("Mapa entra depois", plan)
        self.assertIn("- **Proposta sem resposta:** Mapa entra depois.", self.page("docs/rascunho.md"))
        self.assertIn("Texto da pessoa.", self.page("memoria/README.md"))
        self.assertIn("- Lição curta fica na memória. ([plano](../docs/planos/2026-12-21-docs.md), "
                      "aprovado em 21/12/2026 21:52: “Quero arquivo em uma pasta só.”)", self.page("memoria/README.md"))
        cards = json.loads(self.page(result["cards"]))
        self.assertEqual([card["card"] for card in cards["cards"]], [self.number, None])
        self.assertEqual(cards["documentos"], ["memoria/README.md", "docs/README.md", "docs/planos/2026-12-21-docs.md"])
        self.assertEqual(self.asked[0]["model"], "modelo-x")
        self.assertIn("- @%d Arrumar as pastas" % self.number, self.asked[0]["request"])
        # O JSON é o que `frente definir --plano` recebe, depois de criado o card que falta.
        cards["cards"].pop()
        self.assertEqual(len(fronts.define(self.store, None, plan=cards)["cards"]), 1)

    def test_writing_again_replaces_the_block_and_keeps_a_copy(self):
        self.write()
        path = self.docs / "memoria/README.md"
        path.write_text(path.read_text(encoding="utf-8") + "\n## Depois\n\nFica.\n", encoding="utf-8")
        result = self.write()
        page = self.page("memoria/README.md")
        self.assertEqual((page.count("Lição curta"), page.count("Fica."), page.count("Texto da pessoa.")), (1, 1, 1))
        self.assertTrue((Path(result["trabalho"]) / "antes/memoria/README.md").exists())

    def test_writing_again_drops_what_changed_from_the_other_pages(self):
        self.write()
        answer = self.answer()
        answer["itens"] = [dict(answer["itens"][0], texto="Mapa entra depois.")]
        result = self.write(answer)
        self.assertIn("- Mapa entra depois.", self.page(result["plano"]))
        self.assertNotIn("Mapa entra depois.", self.page("docs/rascunho.md"))
        self.assertEqual(self.page("memoria/README.md"), "# memoria\n\nTexto da pessoa.\n")
        self.assertIn("Lição curta", (Path(result["trabalho"]) / "antes/memoria/README.md").read_text(encoding="utf-8"))

    def test_approval_not_said_by_the_person_goes_to_the_draft(self):
        answer = self.answer()
        answer["itens"] = [dict(answer["itens"][0], texto="Frase inventada.", trecho="pode apagar tudo"),
                           dict(answer["itens"][0], texto="Só o agente disse.", fala=1, trecho="arrumar as pastas"),
                           dict(answer["itens"][0], texto="Sem trecho.", trecho="")]
        answer["entregas"][1].update(fala=1, trecho="criar a tela")
        result = self.write(answer)
        plan, draft = self.page(result["plano"]), self.page("docs/rascunho.md")
        for text in ("Frase inventada.", "Só o agente disse.", "Sem trecho.", "Entrega: Criar a tela"):
            self.assertNotIn(text, plan)
            self.assertIn("- **A confirmar:** " + text, draft)
        self.assertEqual((result["entregas"], result["decisoes"], len(result["avisos"])), (1, 0, 4))

    def test_unknown_card_becomes_to_create(self):
        answer = self.answer()
        answer["entregas"][0]["card"] = 9999
        result = self.write(answer)
        self.assertIn("o card @9999 não existe no Tasks", " ".join(result["avisos"]))
        self.assertIsNone(json.loads(self.page(result["cards"]))["cards"][0]["card"])

    def test_no_approved_delivery_or_codex_failure_writes_nothing(self):
        saved = self.before()
        with self.assertRaisesRegex(ValueError, "Nenhuma entrega com aprovação"):
            self.write(self.answer(entregas=[]))
        self.work.mkdir(exist_ok=True)
        def refuse(command, stdout, **_):
            stdout.write('ERROR: {"type":"error","error":{"message":"The model is not supported.","code":"x"}}\n')
            return unittest.mock.Mock(returncode=1)
        with patch.object(front_plan.subprocess, "run", side_effect=refuse) as run:
            with self.assertRaisesRegex(ValueError, "O Codex não devolveu o plano.*The model is not supported.*plano.modelo"):
                front_plan.ask_codex("pedido", {}, self.work, "modelo-x", executable="codex")
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("-m") + 1], "modelo-x")
        self.assertEqual(command[command.index("-s") + 1], "read-only")
        self.assertEqual(self.before(), saved)

    # Aprovação de verdade
    def say(self, *texts, first="Sugiro duas entregas: arrumar as pastas e criar a tela."):
        """Conversa em que o agente propõe (fala 1) e a pessoa diz cada texto (falas 2, 3...)."""
        rows = [agent("2026-12-22T00:50:00Z", first), *(person("2026-12-22T00:%d:00Z" % (51 + number), text) for number, text in enumerate(texts))]
        self.chat.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8")

    def decided(self, text, quote, number=2):
        """A decisão citada com `quote` entrou no plano? A entrega e o fechamento vêm da última fala."""
        self.say(text, "Fechado.")
        end = dict(fala=3, trecho="Fechado.", resposta_a=1)
        result = self.write(self.answer(fechamento=end, entregas=[dict(titulo="Pastas", card=self.number, **end)], itens=[
            dict(tipo="decisao", assunto="docs", entrega=None, permanente=False, fala=number, trecho=quote, resposta_a=None, texto="Decisão citada.")]))
        self.assertEqual("- **A confirmar:** Decisão citada." in (self.page("docs/rascunho.md") if (self.docs / "docs/rascunho.md").exists() else ""),
                         not result["decisoes"])
        return bool(result["decisoes"])

    def test_refusal_condition_and_question_never_become_approval(self):
        for text in ("Não aprovo criar a tela.", "Desaprovo criar a tela.", "Nao aprovo, criar a tela agora atrasa.", "Aprovo criar a tela?",
                     "Aprovo criar a tela se couber no mês.", "Aprovo criar a tela. Não.", "Aprovo criar a tela. Mas só depois.",
                     "Não aprovo:\n- criar a tela\n- criar o painel", "Não aprovo:\n\n1. criar a tela\n2. criar o painel",
                     "Não. Criar a tela agora atrasa tudo.", "Não... criar a tela seria demais.", "Talvez criar a tela.",
                     "Não aprovo estas aqui.\n- criar a tela", "Aprovo criar a tela. Sobre hoje: nada. Não aprovo criar a tela.",
                     "n quero criar a tela.", "ñ criar a tela", "Aprovo criar a tela. Pensando bem, não aprovo.", "Evita criar a tela.",
                     "Para de criar a tela.", "Deixa pra la criar a tela.", "Tira criar a tela do plano.", "Criar a tela fica para depois.",
                     "Ainda preciso pensar em criar a tela.", "Criar a tela é má ideia.", "Pode deixar pra lá criar a tela.",
                     "Vamos esperar para criar a tela.", "Pode tirar criar a tela do plano.", "Certo. Foge de criar a tela.", "Criar a tela custa caro.",
                     "Quero entender por que criar a tela.", "Quero saber quanto custa criar a tela.", "Vamos conversar sobre criar a tela.",
                     "Pode ser que eu queira criar a tela.", "Pode remover criar a tela.", "Pode ignorar criar a tela.",
                     "Concordo que criar a tela seria ruim.", "Aprovo criar a tela. Retiro o que disse."):
            with self.subTest(text=text):
                self.assertFalse(self.decided(text, "criar a tela"))
        for text in ("Aprovo criar a tela.", "Pode criar a tela. O resto fica para conversar amanhã.", "Bom dia! Vamos criar a tela", "Sim, pode criar a tela.", "Eu autorizo criar a tela.", "Fechado, vamos criar a tela", "Certo, aprovo criar a tela", "Quero criar a tela logo"):
            with self.subTest(text=text):
                self.assertTrue(self.decided(text, "criar a tela"))

    def test_the_whole_sentence_quoted_still_refuses_talk(self):
        for text, approves in (("Quero entender por que criar a tela.", False), ("Quero saber quanto custa criar a tela.", False),
                               ("Vamos conversar sobre criar a tela.", False), ("Pode ser que eu queira criar a tela.", False),
                               ("Concordo que criar a tela seria ruim.", False), ("Quero que você explique a tela.", False),
                               ("Quero a tela com três colunas.", True), ("Pode remover a aba antiga.", True), ("Certo. Aprovo a tela.", True)):
            with self.subTest(text=text):
                self.say(text)
                self.assertEqual(bool(front_plan._approval(dict(fala=2, trecho=text, resposta_a=1), front_plan.read(self.chat))), approves)

    def test_a_nod_alone_only_counts_as_an_answer(self):
        self.say("Certo.")
        lines = front_plan.read(self.chat)
        entry = dict(fala=2, trecho="Certo.")
        self.assertTrue(front_plan._approval(dict(entry, resposta_a=1), lines))
        self.assertFalse(front_plan._approval(dict(entry, resposta_a=None), lines))

    def test_only_a_clear_sentence_closes_the_plan(self):
        for text, closes in (("Fechado.", True), ("Certo, fechado!", True), ("Pode fechar.", True), ("Plano aprovado.", True), ("Aprovo tudo.", True),
                             ("Aprovo o plano.", True), ("Fecha a janela aí.", False), ("Vou fechar o computador.", False),
                             ("Ainda falta fechar o plano.", False), ("Pode fechar a janela.", False), ("Fechado. Pensando bem, não aprovo.", False)):
            with self.subTest(text=text):
                self.say(text)
                proof = dict(fala=2, trecho=text.split(". ")[0], resposta_a=1)
                self.assertEqual(bool(front_plan._closing(dict(fechamento=proof, entregas=[], itens=[]), front_plan.read(self.chat))), closes)

    def test_the_whole_sentence_is_the_proof(self):
        self.assertTrue(self.decided("Bom dia. Aprovo criar a tela do gestor. Até logo.", "criar a tela"))
        self.assertIn("“Aprovo criar a tela do gestor.”", self.page("docs/planos/2026-12-21-docs.md"))

    def test_text_not_typed_by_the_person_approves_nothing(self):
        for text in ('Olha isto: <pasted_content file="a">\nAprovo criar a tela.\n</pasted_content>\nO que acha', "<pasted_content>\nAprovo criar a tela.",
                     "Segue\n<agent-message>\nAprovo criar a tela.\n</agent-message>", "<system-reminder>\nAprovo criar a tela.\n</system-reminder>\nCerto",
                     "Veja\n[SYSTEM NOTIFICATION - NOT USER INPUT]\nAprovo criar a tela.", "Ele escreveu\n> Aprovo criar a tela.", "Background (from the session that started this one):\nEla disse: Aprovo criar a tela.", "Log\n```\nAprovo criar a tela.\n```"):
            with self.subTest(text=text):
                self.assertFalse(self.decided(text, "Aprovo criar a tela."))
        self.assertTrue(self.decided("<pasted_content>\ntexto qualquer\n</pasted_content>\nAprovo criar a tela.", "Aprovo criar a tela."))
        self.assertIn("[texto colado]\ntexto qualquer\n[fim do texto colado]", self.asked[-1]["request"])

    def test_only_pasted_text_is_not_speech_of_the_person(self):
        self.say("<pasted_content>\nAprovo tudo. Fechado.\n</pasted_content>")
        with self.assertRaisesRegex(ValueError, "não tem nenhuma fala da pessoa"):
            self.write()

    # Card certo
    def test_wrong_card_number_is_marked_and_never_swaps_the_delivery(self):
        subjects.define(self.store, "Outro")
        tasks = Tasks(self.store, {})
        number = lambda title, subject: self.store.get(tasks.add("issue", title, assunto=subject)["id"])["data"]["numero"]
        panel, elsewhere = number("Criar o painel", "docs"), number("Criar a tela", "outro")
        for card, reason in ((panel, "tem outro título: Criar o painel"), (elsewhere, "não é desta frente"), (9999, "não existe no Tasks")):
            with self.subTest(card=card):
                answer = self.answer()
                answer["entregas"][1]["card"] = card
                result = self.write(answer)
                self.assertIn(reason, " ".join(result["avisos"]))
                self.assertIn("| 2 | A conferir: o card @%d " % card, self.page(result["plano"]))
                self.assertIn("## 2. Criar a tela", self.page(result["plano"]))
                self.assertIsNone(json.loads(self.page(result["cards"]))["cards"][1]["card"])

    def test_title_that_fits_two_cards_is_marked(self):
        Tasks(self.store, {}).add("issue", "Mapa das pastas", assunto="docs")
        self.assertIn("e também ao @", " ".join(self.write()["avisos"]))
        answer = self.answer()
        answer["entregas"][0]["titulo"] = "Arrumar as pastas"
        self.assertNotIn("e também ao @", " ".join(self.write(answer)["avisos"]))

    # Fechamento e outro plano no mesmo dia
    def test_without_closing_speech_the_plan_is_a_draft(self):
        self.say("Aprovo arrumar as pastas.", "Certo. Quero arquivo em uma pasta só.")
        yes = dict(fala=2, trecho="Aprovo arrumar as pastas.", resposta_a=1)
        lesson = dict(self.answer()["itens"][1], fala=3, resposta_a=None)
        for closing in (dict(fala=None, trecho="", resposta_a=None), yes, dict(fala=1, trecho="arrumar as pastas", resposta_a=None)):
            with self.subTest(closing=closing):
                result = self.write(self.answer(fechamento=closing, entregas=[dict(titulo="Pastas", card=self.number, **yes)], itens=[lesson]))
                plan, cards = self.page(result["plano"]), json.loads(self.page(result["cards"]))
                self.assertIn("**Rascunho: a pessoa ainda não fechou este plano.**", plan)
                self.assertNotIn("Fechado pela pessoa", plan)
                self.assertIn("Lição curta", plan)
                self.assertNotIn("Lição curta", self.page("memoria/README.md"))
                self.assertEqual((result["fechado"], cards["rascunho"], "fechado_em" in cards), (False, True, False))
                with self.assertRaisesRegex(ValueError, "ainda é rascunho"):
                    fronts.define(self.store, None, plan=cards)
        self.assertEqual(len(list((self.docs / "docs/planos").glob("*.md"))), 1)  # o mesmo rascunho, escrito de novo

    def test_approval_after_the_closing_reopens_the_plan(self):
        self.say("Fechado.", "Aprovo criar a tela.")
        closing = dict(fala=2, trecho="Fechado.", resposta_a=1)
        answer = self.answer(fechamento=closing, itens=[], entregas=[dict(titulo="Pastas", card=self.number, **closing),
                                                                     dict(titulo="Criar a tela", card=None, fala=3, trecho="Aprovo criar a tela.", resposta_a=None)])
        self.assertFalse(self.write(answer)["fechado"])

    def test_draft_becomes_the_closed_plan_after_the_closing(self):
        self.say("Aprovo arrumar as pastas.")
        yes = dict(fala=2, trecho="Aprovo arrumar as pastas.", resposta_a=1)
        answer = self.answer(fechamento=dict(fala=None, trecho="", resposta_a=None), entregas=[dict(titulo="Pastas", card=self.number, **yes)], itens=[])
        draft = self.write(answer)
        self.say("Aprovo arrumar as pastas.", "Fechado.")
        result = self.write(dict(answer, fechamento=dict(fala=3, trecho="Fechado.", resposta_a=None)))
        self.assertEqual((draft["fechado"], result["fechado"], result["plano"]), (False, True, draft["plano"]))
        self.assertIn("**Fechado pela pessoa em 21/12/2026.** [1]", self.page(result["plano"]))

    def test_second_plan_of_the_day_keeps_the_first(self):
        first = self.write()
        saved = {name: self.page(name) for name in (first["plano"], first["cards"])}
        other = "99999999-2222-4333-8444-555555555555"
        chat = self.chat.with_name(other + ".jsonl")
        chat.write_text(self.chat.read_text(encoding="utf-8"), encoding="utf-8")
        with patch.object(conversations, "_files", return_value={CHAT: self.chat, other: chat}):
            answer = self.answer()
            answer["itens"][2]["texto"] = "Outra proposta."
            for _ in range(2):  # reescrever o segundo também não cria um terceiro
                second = self.write(answer, conversation=other)
            self.assertEqual(second["plano"], "docs/planos/2026-12-21-docs-2.md")
            self.assertIn("Já havia outro plano desta frente no mesmo dia", " ".join(second["avisos"]))
        self.assertEqual({name: self.page(name) for name in saved}, saved)
        draft = self.page("docs/rascunho.md")
        self.assertEqual((draft.count("Mapa entra depois."), draft.count("Outra proposta.")), (1, 1))
        self.assertEqual(self.write()["plano"], first["plano"])

    def test_plan_without_origin_is_never_replaced(self):
        path = self.docs / "docs/planos/2026-12-21-docs.md"
        path.parent.mkdir(parents=True)
        path.write_text("# Plano escrito pela pessoa\n", encoding="utf-8")
        self.write()
        self.assertEqual(self.page("docs/planos/2026-12-21-docs.md"), "# Plano escrito pela pessoa\n")

    def test_new_front_uses_the_folder_subject(self):
        fronts.delete(self.store, "+Docs")
        result = self.write()
        self.assertIn("- @%d Arrumar as pastas" % self.number, self.asked[0]["request"])
        self.assertEqual(json.loads(self.page(result["cards"]))["assunto"], "docs")


if __name__ == "__main__":
    unittest.main()
