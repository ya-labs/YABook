"""`cuida`, `frente quem` e `frente fichas` (#1103): quem coordena um assunto e o que o programa entrega a cada chat."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks as cli
from tasks_runtime import agents, fronts, role_sheet
from tasks_runtime.commands import Tasks
from tasks_runtime.description import description_model
from tasks_runtime.store import TaskStore, scaffold


class FrenteQuemTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root, terms=["Segredo"])
        self.design = agents.create(self.store, "claude", "casa", "c-design", None)
        self.docs = agents.create(self.store, "claude", "casa", "c-docs", None)
        self.far = agents.create(self.store, "claude", "trabalho", "c-longe", None)
        fronts.define(self.store, "+Design", agent=agents.reference(self.design), cares="Telas, ícones e guia visual")
        fronts.define(self.store, "+Docs", agent=agents.reference(self.docs), cares="Formato, índice e ordem dos documentos")
        fronts.define(self.store, "+Remoto", agent=agents.reference(self.far), cares="Chamados e telas do sistema remoto")

    def run_cli(self, *args):
        config = Path(self.tmp.name) / "config.json"
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.root), machine="casa"))), encoding="utf-8")
        output = io.StringIO()
        with patch("tasks_runtime.sync_worker.schedule") as schedule, redirect_stdout(output):
            self.assertEqual(cli.main(["--config", str(config), *args]), 0)
        self.assertFalse(schedule.called)  # consulta não sincroniza
        return output.getvalue()

    def test_cares_is_saved_cleared_and_warned_when_missing(self):
        found = fronts.find(self.store, "+Design")
        self.assertEqual(found["cuida"], "Telas, ícones e guia visual")
        new = fronts.define(self.store, "+Vendas")
        self.assertIn("Falta o campo cuida", " ".join(new["avisos"]))
        self.assertNotIn("avisos", fronts.define(self.store, "+Vendas", cares="propostas e preço"))
        cleared = fronts.define(self.store, "+Vendas", cares="-")
        self.assertIsNone(fronts.find(self.store, "+Vendas")["cuida"])
        self.assertIn("Falta o campo cuida", " ".join(cleared["avisos"]))
        with self.assertRaises(ValueError):
            fronts.define(self.store, "+Vendas", cares="dados do Segredo")
        with self.assertRaises(ValueError):
            fronts.define(self.store, "+Vendas", cares="x" * (fronts.MAX_CARES + 1))

    def test_who_finds_one_coordinator_ignoring_accent_and_case(self):
        self.assertEqual(fronts.who(self.store, "ICONES", "casa"),
                         dict(linha="+Design · %s · mensagem: SendMessage ao chat %%%d"
                              % (agents.reference(self.design), self.design["numero"])))
        self.assertIn("+Docs", fronts.who(self.store, "o índice do documento", "casa")["linha"])
        self.assertIn("+Design", fronts.who(self.store, "design", "casa")["linha"])  # o nome também vale

    def test_who_without_clear_answer_gives_the_likely_ones(self):
        found = fronts.who(self.store, "telas", "casa")["provaveis"]
        self.assertEqual(len(found), 2)
        far = next(line for line in found if line.startswith("+Remoto"))
        self.assertIn("outra máquina (trabalho): use task lembrete add --destino maquina:trabalho", far)
        self.assertIn("Nenhuma frente", fronts.who(self.store, "financeiro", "casa")["linha"])
        with self.assertRaises(ValueError):
            fronts.who(self.store, "de da", "casa")

    def test_close_words_do_not_tie(self):
        fronts.define(self.store, "+Contas", cares="contas a pagar e boletos")
        fronts.define(self.store, "+Jurídico", cares="contrato e assinatura")
        fronts.define(self.store, "+Fábrica", cares="produção e estoque")
        fronts.define(self.store, "+Produto", cares="preço e adoção")
        self.assertTrue(fronts.who(self.store, "contas", "casa")["linha"].startswith("+Contas"))
        self.assertTrue(fronts.who(self.store, "contrato", "casa")["linha"].startswith("+Jurídico"))
        self.assertTrue(fronts.who(self.store, "produto", "casa")["linha"].startswith("+Produto"))
        self.assertTrue(fronts.who(self.store, "documentação", "casa")["linha"].startswith("+Docs"))

    def test_unknown_field_survives_a_change(self):
        path = self.root / "frentes" / (fronts.find(self.store, "+Design")["id"] + ".json")
        path.write_text(json.dumps(dict(json.loads(path.read_text(encoding="utf-8")), campo_novo={"a": 1})), encoding="utf-8")
        task = Tasks(self.store, dict(machine="casa")).add("tarefa", "Tela nova", descricao=description_model(), size=1)
        fronts.include(self.store, "+Design", task["id"])
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["campo_novo"], {"a": 1})

    def test_cli_takes_the_subject_without_quotes(self):
        self.assertTrue(self.run_cli("frente", "quem", "guia", "de", "visual").startswith("+Design"))

    def test_cli_prints_one_line_and_writes_nothing(self):
        before = sorted(path.name for path in (self.root / "frentes").glob("*.json"))
        self.assertEqual(self.run_cli("frente", "quem", "guia visual").strip().count("\n"), 0)
        self.assertEqual(sorted(path.name for path in (self.root / "frentes").glob("*.json")), before)

    def test_sheets_board_uses_the_hook_text(self):
        fronts.define(self.store, "+Vendas", agent=agents.reference(agents.create(self.store, "claude", "casa", "c-vendas", None)))
        board = self.run_cli("frente", "fichas")
        hook_text, role = role_sheet.text(self.store, "casa", "s", "claude", "c-design")
        self.assertEqual(role, "coordenador")
        self.assertIn(hook_text, board)
        self.assertIn("- **tokens:** %d" % role_sheet.tokens(hook_text), board)
        self.assertIn("## Orquestrador · casa", board)
        self.assertIn("## Orquestrador · trabalho", board)
        self.assertIn(role_sheet.WHO, board)
        missing = board.split("## O que falta", 1)[1]
        self.assertIn("**Frente sem cuida:** +Vendas", missing)
        self.assertIn("Cargo sem ficha", missing)
        self.assertNotIn("Desenhista de telas (previsto)", missing)
        self.assertNotIn("@1126", board)
        (Path(self.tmp.name) / role_sheet.LOCAL_NAME).write_text("## Coordenador\n- Linha local.\n", encoding="utf-8")
        self.assertIn("- Linha local.", self.run_cli("frente", "fichas"))  # o papeis.md segue o --config


if __name__ == "__main__":
    unittest.main()
