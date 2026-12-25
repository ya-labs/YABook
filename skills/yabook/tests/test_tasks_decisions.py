"""Caixa de decisões: o que sai do fim dos chats, dos cards e da fila, com histórico e aplicativo falsos."""
import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import decisions
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

CHAT = "11111111-2222-4333-8444-%012d"
NOW = datetime.datetime.now().astimezone()


class DecisionTextTest(unittest.TestCase):
    def test_reads_the_field_and_the_closing_question(self):
        card = "Pronto.\n\n- **Resultado:** feito.\n- **Você decide:** se publico hoje. Recomendo que sim.\n- **Próxima etapa:** esperar."
        self.assertEqual(decisions.decision(card), dict(texto="Se publico hoje.", recomendacao="Recomendo que sim."))
        self.assertEqual(decisions.decision("Terminei.\n\nRecomendo publicar.\n\nPosso **publicar** a versão?"),
                         dict(texto="Posso publicar a versão?", recomendacao="Recomendo publicar."))

    def test_nothing_to_decide(self):
        for text in ("Pronto. Quer ver?\n\nEstá tudo salvo.", "**Você decide:** nada por agora.\n\n**Próxima etapa:** fim.", "", None):
            self.assertIsNone(decisions.decision(text), text)

    def test_a_recommendation_about_something_else_is_not_used(self):
        text = "Recomendo trocar o índice.\n\nMedi os três jeitos.\n\nPosso rodar o teste?"
        self.assertEqual(decisions.decision(text)["recomendacao"], "")

    def test_several_questions_stay_whole(self):
        text = "1) Troco a cor? Recomendo que sim. 2) Apago o antigo?"
        self.assertEqual(decisions.decision(text), dict(texto=text, recomendacao=""))


class DecisionsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for item in (patch.object(Path, "home", return_value=self.home),
                     patch.dict(os.environ, dict(CLAUDE_CONFIG_DIR=str(self.home / ".claude"), CODEX_HOME=str(self.home / ".codex"))),
                     patch.object(decisions, "_app_folders", return_value=[self.home / "app"])):
            item.start()
            self.addCleanup(item.stop)
        scaffold(self.home / "dados")
        self.store = TaskStore(self.home / "dados")
        self.cfg = dict(machine="casa", fila=str(self.home / "fila"))
        self.tasks = Tasks(self.store, self.cfg)
        decisions._found.clear()
        decisions._kinds.clear()

    def chat(self, number, *rows, entry="claude-desktop", days=0):
        """`rows`: "P: texto" da pessoa, "O: texto" de outra sessão e o resto do agente."""
        conversation, lines = CHAT % number, []
        for position, row in enumerate(rows):
            stamp = (NOW - datetime.timedelta(days=days, minutes=len(rows) - position)).isoformat()
            if row[:3] in ("P: ", "O: "):
                item = dict(type="user", origin=dict(kind="human" if row[0] == "P" else "peer"), message=dict(role="user", content=row[3:]))
            else:
                item = dict(type="assistant", message=dict(role="assistant", stop_reason="end_turn", content=[dict(type="text", text=row)]))
            lines.append(json.dumps(dict(item, entrypoint=entry, timestamp=stamp), separators=(",", ":"), ensure_ascii=False))
        path = self.home / ".claude/projects/p" / (conversation + ".jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return conversation

    def app(self, number, archived=False):
        path = self.home / ("app/claude-code-sessions/a/b/local_%d.json" % number)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(cliSessionId=CHAT % number, title="Chat %d" % number, isArchived=archived)), encoding="utf-8")

    def found(self):
        return decisions.overview(self.store, self.cfg)["decisoes"]

    def test_chat_waits_until_the_person_writes_again(self):
        self.chat(1, "P: arrume", "Pronto.\n\nPosso publicar?")
        self.app(1)
        item, = self.found()
        self.assertEqual((item["origem"], item["texto"], item["nome"], item["link"]),
                         ("chat", "Posso publicar?", "Chat 1", "claude://code/continue?session=local_1"))
        # O recado de outra sessão não é resposta da pessoa.
        self.chat(1, "P: arrume", "Pronto.\n\nPosso publicar?", "O: segue o aviso", "Combinado, sigo esperando.")
        self.assertEqual([item["texto"] for item in self.found()], ["Posso publicar?"])
        self.chat(1, "P: arrume", "Pronto.\n\nPosso publicar?", "P: pode", "Publicado.")
        self.assertEqual(self.found(), [])

    def test_automatic_archived_and_old_chats_stay_out(self):
        self.chat(1, "P: rode", "Posso seguir?", entry="sdk-cli")
        self.chat(2, "P: rode", "Posso seguir?")
        self.app(2, archived=True)
        self.chat(3, "P: rode", "Posso seguir?", days=30)
        self.assertEqual(self.found(), [])

    def test_cards_and_queue_enter_once_and_leave_when_solved(self):
        task = self.add("Trocar a vitrine")
        self.tasks.edit(task, dict(aguardando="Você", proximo_passo="Qual cor usar? Recomendo azul."))
        other = self.add("Entregar a loja")
        self.tasks.edit(other, dict(aguardando="Transportadora"))
        folder = self.home / "fila"
        folder.mkdir()
        number = self.store.get(task)["data"]["numero"]
        jobs = [dict(id="a", titulo="Vitrine", card=number, situacao="espera ok", detalhe="Qual cor usar? Recomendo azul."),
                dict(id="b", titulo="Solto", situacao="espera ok", detalhe="Posso repetir?")]
        (folder / "situacao.json").write_text(json.dumps(dict(trabalhos=jobs)), encoding="utf-8")
        found = {item["origem"]: item for item in self.found()}
        self.assertEqual(len(self.found()), 2)  # a mesma pergunta do card não se repete na fila
        self.assertEqual((found["card"]["texto"], found["card"]["recomendacao"], found["card"]["tarefa"]), ("Qual cor usar?", "Recomendo azul.", task))
        self.assertEqual((found["fila"]["texto"], found["fila"]["nome"]), ("Posso repetir?", "Solto"))
        self.tasks.edit(task, dict(aguardando=None))
        (folder / "situacao.json").write_text(json.dumps(dict(trabalhos=[])), encoding="utf-8")
        self.assertEqual(self.found(), [])

    def add(self, title):
        return self.tasks.add("tarefa", title)["id"]


if __name__ == "__main__":
    unittest.main()
