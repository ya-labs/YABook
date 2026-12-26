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
    voice("2026-12-22T00:52:00Z", "User", "Não. Arquivo em uma pasta só."),
    person("2026-12-22T00:53:00Z", CALL + "Não. Arquivo em uma pasta só."),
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
        item = dict(tipo="decisao", assunto="docs", entrega=1, permanente=False, fala=3, trecho="uma pasta só", resposta_a=2)
        return dict(dict(objetivo="Achar os documentos.",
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
        self.assertEqual(lines[2]["texto"], "Não. Arquivo em uma pasta só.")
        self.assertNotIn("segredo123", str(lines))

    def test_until_includes_the_whole_minute_and_stops_there(self):
        self.chat.write_text(self.chat.read_text(encoding="utf-8").replace("00:53:00Z", "00:53:40Z"), encoding="utf-8")
        lines = front_plan.excerpt(self.chat, until=front_plan.parse_moment("2026-12-21 21:52"))
        self.assertEqual(lines[-1]["texto"], "Não. Arquivo em uma pasta só.")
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
        self.assertIn("1. 21/12/2026 21:55: “Fechado”. Respondia a: “Sugiro duas entregas", plan)
        self.assertNotIn("Mapa entra depois", plan)
        self.assertIn("- **Proposta sem resposta:** Mapa entra depois.", self.page("docs/rascunho.md"))
        self.assertIn("Texto da pessoa.", self.page("memoria/README.md"))
        self.assertIn("- Lição curta fica na memória. ([plano](../docs/planos/2026-12-21-docs.md), "
                      "aprovado em 21/12/2026 21:52: “uma pasta só”)", self.page("memoria/README.md"))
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
            self.assertIn("- **Proposta sem resposta:** " + text, draft)
        self.assertEqual((result["entregas"], result["decisoes"], len(result["avisos"])), (1, 0, 4))

    def test_unknown_card_becomes_to_create(self):
        answer = self.answer()
        answer["entregas"][0]["card"] = 9999
        result = self.write(answer)
        self.assertIn("O card @9999 não existe no Tasks", " ".join(result["avisos"]))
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

    def test_new_front_uses_the_folder_subject(self):
        fronts.delete(self.store, "+Docs")
        result = self.write()
        self.assertIn("- @%d Arrumar as pastas" % self.number, self.asked[0]["request"])
        self.assertEqual(json.loads(self.page(result["cards"]))["assunto"], "docs")


if __name__ == "__main__":
    unittest.main()
