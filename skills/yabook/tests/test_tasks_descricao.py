import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks
from tasks_runtime import editing
from tasks_runtime.commands import Tasks
from tasks_runtime.description import description_issues, description_model
from tasks_runtime.store import TaskStore, fmt, scaffold


class DescriptionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        (self.root / "quadro.yml").write_text((self.root / "quadro.yml").read_text(encoding="utf-8").replace(
            "  - {id: testes, nome: Testes, papel: validacao}\n",
            "  - {id: testes, nome: Testes, papel: validacao}\n  - {id: qa, nome: Validação QA, papel: validacao}\n"), encoding="utf-8")
        self.store = TaskStore(self.root)
        self.tasks = Tasks(self.store, dict(machine="trabalho"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_description_in_cli_brief_and_site_editing(self):
        config = Path(self.tmp.name) / "cfg.json"
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.root), machine="trabalho"))), encoding="utf-8")
        description = description_model().replace("O que precisa ser feito.", "Bloquear pedidos por dia da semana no app.")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            yabook_tasks.main(["--config", str(config), "add", "--tipo", "tarefa", "--titulo", "Bloquear pedidos",
                               "--descricao", description, "--size", "1"])
        identifier = json.loads(out.getvalue())["id"]
        self.assertEqual(self.tasks.search("")["tarefas"][0]["descricao"], description)
        revision = self.store.get(identifier)["revision"]
        editing.save(self.store, dict(machine="trabalho"), dict(tarefas=[dict(id=identifier, revision=revision, campos=dict(descricao="Nova"))]))
        self.assertEqual(self.store.get(identifier)["data"]["descricao"], "Nova")

    def test_title_refuses_duplicate_demand_but_allows_other_numbers(self):
        with self.assertRaisesRegex(ValueError, "titulo: .*somente em demanda"):
            self.tasks.add("demanda", "123456 - Transferir carteira", demanda="123456")
        task = self.tasks.add("demanda", "Transferir carteira na versão 2", demanda="123456")
        with self.assertRaisesRegex(ValueError, "titulo:"):
            self.tasks.edit(task["id"], {"titulo": "Transferir carteira (123456)"})
        revision = self.store.get(task["id"])["revision"]
        with self.assertRaisesRegex(ValueError, "titulo:"):
            editing.save(self.store, {}, dict(tarefas=[
                dict(id=task["id"], revision=revision, campos={"titulo": "Chamado #123456"})]))

    def test_existing_titles_can_receive_unrelated_edits(self):
        task = self.tasks.add("demanda", "Transferir carteira", demanda="123456")
        path = self.store.path(task["id"])
        path.write_text(path.read_text(encoding="utf-8").replace(
            "titulo: Transferir carteira", "titulo: 123456 - Transferir carteira"), encoding="utf-8")
        self.assertTrue(self.store.get(task["id"])["data"]["titulo"].startswith("123456"))
        self.tasks.edit(task["id"], {"proximo_passo": "Validar regras"})
        self.assertEqual(self.store.get(task["id"])["data"]["proximo_passo"], "Validar regras")

    def test_cli_add_refuses_missing_fields(self):
        config = Path(self.tmp.name) / "cfg.json"
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.root), machine="trabalho"))), encoding="utf-8")
        cases = [(("--size", "1"), "descricao"), (("--size", "1", "--descricao", "  "), "descricao"),
                 (("--descricao", "Escopo"), "size")]
        for flags, field in cases:
            with self.subTest(flags=flags), contextlib.redirect_stdout(io.StringIO()) as out:
                code = yabook_tasks.main(["--config", str(config), "add", "--tipo", "tarefa", "--titulo", "Nova", *flags])
                self.assertEqual(code, 1)
                self.assertIn(field + ":", json.loads(out.getvalue())["error"])
        self.assertEqual(self.store.list(), [])

    def test_cli_accepts_package_model_with_colons_inside_bold_fields(self):
        config = Path(self.tmp.name) / "cfg.json"
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.root), machine="trabalho"))), encoding="utf-8")
        description = description_model(package=True).replace("** — ", ":** ")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = yabook_tasks.main(["--config", str(config), "add", "--tipo", "issue", "--titulo", "Pacote",
                                     "--descricao", description, "--size", "1"])
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual(self.store.get(json.loads(out.getvalue())["id"])["data"]["descricao"], description)

    def test_cli_refuses_free_text_identifying_missing_sections(self):
        config = Path(self.tmp.name) / "cfg.json"
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.root), machine="trabalho"))), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = yabook_tasks.main(["--config", str(config), "add", "--tipo", "tarefa", "--titulo", "Nova",
                                     "--descricao", "Um parágrafo sem contrato.", "--size", "1"])
        self.assertEqual(code, 1)
        error = json.loads(out.getvalue())["error"]
        self.assertIn("## Resumo rápido", error)
        self.assertIn("## Informações para IA", error)
        self.assertIn("add --help", error)
        self.assertEqual(self.store.list(), [])

    def test_contract_requires_populated_fields_and_real_headings(self):
        description = description_model().replace("O que precisa ser feito.", "")
        self.assertTrue(any("Tarefa" in issue for issue in description_issues(description)))
        description = description_model().replace("Como verificar a entrega e o que já foi verificado.", "")
        self.assertTrue(any("Validações executadas ou esperadas" in issue for issue in description_issues(description)))
        self.assertTrue(description_issues("```md\n" + description_model() + "\n```"))

    def test_add_and_capture_show_both_models_without_wrapping_markdown(self):
        reference = Path(__file__).resolve().parents[1] / "references/task/contratos.md"
        self.assertIn(description_model(), reference.read_text(encoding="utf-8"))
        parser = yabook_tasks.build_parser()
        for command in ("add", "capture"):
            with self.subTest(command=command), contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit) as exited:
                parser.parse_args([command, "--help"])
            self.assertEqual(exited.exception.code, 0)
            self.assertIn(description_model(), out.getvalue())
            self.assertIn(description_model(package=True), out.getvalue())

    def test_review_lists_only_open_work_items_without_description(self):
        self.tasks.add("tarefa", "Legada")
        self.tasks.add("tarefa", "Com descrição", descricao="Descrever o escopo")
        self.tasks.add("tarefa", "Encerrada", coluna="concluido")
        self.tasks.ask("Uma pergunta?")
        self.assertEqual([task["id"] for task in self.tasks.review()["sem_descricao"]], ["tarefa-legada"])
        self.tasks.edit("tarefa-legada", dict(descricao="Escopo recuperado"))
        self.assertEqual(self.tasks.review()["sem_descricao"], [])

    def test_validation_clears_wait_by_role(self):
        path = self.root / "quadro.yml"
        board = fmt.loads(path.read_text(encoding="utf-8"))
        board["colunas"].append(dict(id="cliente", nome="Validação Cliente", papel="validacao"))
        path.write_text(fmt.dumps(board, ["formato", "colunas"]), encoding="utf-8")
        for column in ("qa", "cliente"):
            with self.subTest(column=column):
                item = self.tasks.add("tarefa", column, coluna="andamento", aguardando="retorno do solicitante")
                for changes in (dict(coluna=column), dict(aguardando="solicitante aplicar")):
                    self.tasks.edit(item["id"], changes)
                    data = self.store.get(item["id"])["data"]
                    self.assertNotIn("aguardando", data)
                    self.assertNotIn("aguardando_desde", data)


class ModelCommandTest(unittest.TestCase):
    def test_model_command_returns_both_templates_without_config(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = yabook_tasks.main(["--config", str(Path(tempfile.gettempdir()) / "ausente.json"), "model"])
        self.assertEqual(code, 0)
        models = json.loads(out.getvalue())
        self.assertEqual(models, dict(issue=description_model(), pacote=description_model(package=True)))


if __name__ == "__main__":
    unittest.main()
