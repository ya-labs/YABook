"""Protótipo dos plugins separados (#847): cada parte só com a base, em processos reais e numa pasta temporária."""
import compileall
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / ".github/scripts"), str(ROOT / "skills/yabook/scripts")]
import plugins_separados
import publicar_plugin
from tasks_runtime.description import description_model
from tasks_runtime.store import scaffold


class SeparatedPluginsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.market = Path(cls.tmp.name) / "montagem"
        cls.market.mkdir()
        cls.owners = plugins_separados.assemble(cls.market)
        compileall.compile_dir(cls.market, quiet=1)  # uma vez só: cada teste liga estes mesmos arquivos

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.data = self.home / "cards"
        self.project = self.home / "app"
        self.project.mkdir()
        scaffold(self.data)
        self.config = self.home / "config.json"
        self.config.write_text(json.dumps(dict(tasks=dict(root=str(self.data), machine="casa"))), encoding="utf-8")
        self.env = {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "CLAUDE_PROJECT_DIR")}
        self.env.update(YABOOK_CONFIG=str(self.config), CLAUDE_CONFIG_DIR=str(self.home / "claude"), PYTHONUTF8="1",
                        HOME=str(self.home), USERPROFILE=str(self.home))

    def install(self, *parts):
        """Só a base e as partes pedidas, como pastas vizinhas; as outras não existem no disco."""
        plugins = self.home / "plugins"
        shutil.rmtree(plugins, ignore_errors=True)
        for part in ("base", *parts):
            shutil.copytree(self.market / "plugins" / ("yabook-" + part), plugins / ("yabook-" + part),
                            copy_function=os.link)  # sem copiar o conteúdo a cada teste
        self.scripts = plugins / "yabook-base/scripts"

    def run_script(self, *args, stdin=None):
        return subprocess.run([sys.executable, *map(str, args)], input=stdin, capture_output=True, text=True, encoding="utf-8",
                              cwd=self.project, env=self.env, timeout=60)

    def cards(self, *args):
        result = self.run_script(self.scripts / "yabook.py", "cards", *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def hook(self, name, session="c1", **fields):
        event = dict(hook_event_name=name, session_id=session, cwd=str(self.project), **fields)
        result = self.run_script(self.scripts / "yabook_hook.py", stdin=json.dumps(event))
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual([row for row in self.stats() if row.get("result") == "erro"], [])
        return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"] if result.stdout.strip() else ""

    def stats(self):
        path = self.config.parent / "hook-stats.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def add(self, title="Corrigir o relatório"):
        return self.cards("add", "--tipo", "tarefa", "--titulo", title, "--descricao", description_model(), "--size", "1")

    def work(self, card, session="c1"):
        """Uma conversa assume o card pela CLI e termina a resposta, como no Claude Code."""
        call = dict(tool_name="Bash", tool_input=dict(command='python3 "x/yabook.py" cards start %s' % card))
        self.hook("PreToolUse", session, **call)
        output = json.dumps(self.cards("start", card), ensure_ascii=False)
        bound = self.hook("PostToolUse", session, tool_response=dict(stdout=output), **call)
        self.hook("Stop", session, last_assistant_message="Feito.\n\n**Resultado:** relatório corrigido.\n\n"
                                                          "**Próxima etapa:** conferir o relatório.")
        return bound

    # Montagem ---------------------------------------------------------------
    def test_every_file_goes_to_one_plugin_only(self):
        seen = {}
        for part in plugins_separados.PARTS:
            folder = self.market / "plugins" / ("yabook-" + part) / "scripts"
            for path in folder.rglob("*"):
                if path.is_file() and path.suffix != ".pyc":
                    name = path.relative_to(folder).as_posix()
                    self.assertNotIn(name, seen, part)
                    seen[name] = part
        self.assertEqual(seen["tasks_runtime/agents.py"], "base")
        self.assertEqual(seen["tasks_runtime/server.py"], "tasks")
        self.assertEqual([name for name, part in seen.items() if part == "base" and name.startswith("memory_runtime/")
                          and name.rsplit("/", 1)[1] not in ("__init__.py", "file_lock.py", "padroes.py", "secrets_filter.py")], [])

    def test_no_module_breaks_on_load_without_another_part(self):
        # a montagem do setUpClass já recusaria um import assim no código atual; aqui, a prova de que ela enxerga
        moved = dict(self.owners, **{"tasks_runtime/store.py": "tasks"})
        self.assertIn(("tasks_runtime/fronts.py", "tasks_runtime.store", "tasks", "carga"), plugins_separados.crossings(moved))

    def test_current_package_stays_as_it_is(self):
        folder = self.home / "atual"
        folder.mkdir()
        publicar_plugin.assemble(folder)
        market = json.loads((folder / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual([item["name"] for item in market["plugins"]], ["yabook", "yabook-memoria"])
        self.assertFalse([path for path in folder.rglob("*") if path.name in ("partes.py", "separados")])

    # Agentes sem o Tasks ------------------------------------------------------
    def test_agents_work_without_tasks_from_card_to_done(self):
        self.install("agentes")
        card, second = self.add(), self.add("Revisar o cadastro")
        self.assertEqual({item["id"] for item in self.cards("fila")["tarefas"]}, {card["id"], second["id"]})
        self.assertIn(card["id"], self.work(card["id"]))
        agents = self.cards("agente", "lista")["agentes"]
        self.assertEqual([(item["numero"], item["frente"]) for item in agents], [(1, card["id"])])
        number = "$1@casa"
        self.cards("frente", "definir", "Relatórios", "--agente", number, "--desenvolvedor", "novo")
        for item in (card, second):
            self.cards("frente", "incluir", "Relatórios", item["id"])
        queue = self.cards("frente", "fila", "Relatórios")
        self.assertEqual([queue["proxima"]["numero"], *(item["numero"] for item in queue["depois"])], [1, 2])
        self.cards("frente", "devolver", "Relatórios", card["id"], "--estado", "bloqueada", "--texto", "Falta a regra")
        self.assertIn("Falta a regra", json.dumps(self.cards("frente", "caixa", "Relatórios"), ensure_ascii=False))
        start = self.hook("SessionStart", source="startup")
        self.assertIn("Partes instaladas: agentes.", start)
        self.assertIn(card["titulo"] if "titulo" in card else "Corrigir o relatório", start)
        for word in ("Memória YABook", "YABook Tasks", "lembrete"):
            self.assertNotIn(word, start)
        sheet = "Papel deste chat: Coordenador da frente Relatórios."  # #1103: na abertura e depois da compactação
        self.assertIn(sheet, start)
        self.assertIn(sheet, self.hook("SessionStart", source="compact"))
        self.cards("edit", second["id"], "--coluna", "concluido")
        self.assertEqual(self.cards("show", second["id"])["data"]["coluna"], "concluido")

    def test_command_of_a_missing_part_says_which_one(self):
        self.install("agentes")
        for command, part in ((("cards", "lembrete", "list"), "tasks"), (("cards", "board", "--output", "x.html"), "tasks"),
                              (("cards", "rotina"), "tasks"),
                              (("memoria", "--root", "x", "review"), "memoria"), (("docs", "conferir"), "docs")):
            with self.subTest(command=command):
                result = self.run_script(self.scripts / "yabook.py", *command)
                self.assertEqual(result.returncode, 3, result.stderr)
                self.assertIn("yabook-" + part, result.stderr)

    def test_missing_command_is_recognized_on_older_python(self):
        """Até o Python 3.13, o `runpy` levanta o erro sem `name`; é o caso da maioria dos computadores."""
        self.install("agentes")
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import partes\n"
                "print(partes.missing_part(ImportError('No module named yabook_docs')), partes.missing_part(ImportError('outra falha')))")
        result = self.run_script("-c", code, self.scripts)
        self.assertEqual(result.stdout.split(), ["docs", "None"], result.stderr)

    # Cada parte só com a base -------------------------------------------------
    def test_base_alone_has_cards_queue_and_number(self):
        self.install()
        card = self.add()
        self.work(card["id"])
        self.assertEqual(self.cards("agente", "lista")["agentes"][0]["numero"], 1)
        self.assertIn("Partes instaladas: nenhuma.", self.hook("SessionStart", source="startup"))
        self.assertIn(card["id"], json.dumps(self.cards("agente", "retomar", "$1@casa")))
        self.cards("subetapa", card["id"], "incluir", "--titulo", "Conferir")
        done = self.cards("subetapa", card["id"], "marcar", "--numero", "1", "--estado", "feita")
        self.assertEqual([item["estado"] for item in done["subetapas"]], ["feita"])
        tested = self.run_script(self.scripts / "yabook.py", "cards", "subetapa", card["id"], "incluir", "--titulo", "Testar",
                                 "--teste", "python -V")
        self.assertEqual(tested.returncode, 3, tested.stdout + tested.stderr)
        self.assertIn("yabook-agentes", tested.stderr)

    def test_removing_parts_keeps_the_metrics_already_saved(self):
        self.install()
        day = datetime.date.today().isoformat()
        path = self.data / "metricas" / (day[:7] + "-casa.jsonl")
        path.parent.mkdir(exist_ok=True)
        saved = dict(memoria=dict(aprendizado=dict(n=3), faxina=dict(n=1), qualidade=dict(n=2)), tarefas=dict(lembretes=dict(n=4)))
        path.write_text(json.dumps(dict(saved, dia=day, maquina="casa")) + "\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.data), "init", "-q"], check=True, capture_output=True)
        self.add()
        self.hook("Stop", last_assistant_message="Feito.")
        row = json.loads(path.read_text(encoding="utf-8"))
        self.assertIn("eventos", row["tarefas"])  # a linha do dia foi mesmo regravada
        for group, values in saved.items():
            self.assertEqual({key: row[group].get(key) for key in values}, values)

    def test_removing_tasks_keeps_every_card_and_reminder(self):
        self.install("tasks")
        card = self.add()
        self.cards("lembrete", "add", "--texto", "Ligar para o suporte", "--destino", "maquina:casa")
        self.assertIn("Ligar para o suporte", self.hook("SessionStart", source="startup"))
        page = self.home / "quadro.html"
        self.cards("board", "--output", str(page))
        self.assertIn("Corrigir o relatório", page.read_text(encoding="utf-8"))
        files = lambda: {path.relative_to(self.data).as_posix(): path.read_bytes() for path in self.data.rglob("*")
                         if path.is_file() and path.relative_to(self.data).parts[0] in ("tarefas", "lembretes")}
        before = files()
        self.install()
        self.assertEqual(self.cards("show", card["id"])["data"]["titulo"], "Corrigir o relatório")
        self.assertNotIn("Ligar para o suporte", self.hook("SessionStart", source="startup"))
        self.assertEqual(files(), before)
        self.install("tasks")
        self.assertIn("Ligar para o suporte", self.hook("SessionStart", source="startup"))

    def test_board_screens_open_without_the_other_parts(self):
        self.install("tasks")
        self.add()
        code = ("import sys; sys.path.insert(0, sys.argv[1])\nfrom tasks_runtime import server, store\n"
                "board = server.Board(store.TaskStore(sys.argv[2]), dict(root=sys.argv[2], machine='casa'))\n"
                "state = board.state(); board.task(state['tarefas'][0]['id']); board.metrics()\n"
                "print(state['frentes'], board.plan()['pegar'], board.plan()['concluidos'])")
        result = self.run_script("-c", code, self.scripts, self.data)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "[] [] None"), result.stderr)

    def test_card_with_a_document_opens_without_docs(self):
        self.install("tasks")
        page = "plugin/README.md"
        card = self.add()
        code = ("import json, sys; sys.path.insert(0, sys.argv[1])\nfrom tasks_runtime import editing, server, store\n"
                "data = store.TaskStore(sys.argv[2]); task = data.get(sys.argv[3])\n"
                "data.save(dict(task['data'], documentos=[dict(pagina=sys.argv[4])]), task['body'], task['revision'])\n"
                "board = server.Board(data, dict(root=sys.argv[2], machine='casa'))\n"
                "print(json.dumps([board.task(sys.argv[3])['docs'], editing.handle(board, '/api/documentos', {})]))")
        result = self.run_script("-c", code, self.scripts, self.data, card["id"], page)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [
            dict(ligado=False, documentos=[dict(pagina=page, nome="README.md", disponivel=False)]),
            [404, dict(error="Parte Docs não instalada")]])

    def test_routines_and_choice_origin_work_without_agents(self):
        self.install("tasks")
        card = self.add()
        self.cards("rotina", "definir", "Backup", "--quando", "todo-dia 07:00")
        self.assertEqual([item["nome"] for item in self.cards("rotina")["rotinas"]], ["Backup"])
        self.cards("fila")
        self.cards("start", card["id"])
        self.cards("edit", card["id"], "--coluna", "concluido")
        code = ("import sys; sys.path.insert(0, sys.argv[1])\nimport partes, yabook_plan_retro\nfrom tasks_runtime import choice, store\n"
                "print(len(choice.delivered(store.TaskStore(sys.argv[2]), 7)))")
        result = self.run_script("-c", code, self.scripts, self.data)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "1"), result.stderr)

    def test_memory_docs_and_git_flow_start_only_with_the_base(self):
        docs = self.home / "YABook-docs-teste"
        (docs / "plugin").mkdir(parents=True)
        (docs / "README.md").write_text("# Docs\n\n- [Plugin](plugin/README.md)\n", encoding="utf-8")
        (docs / "plugin/README.md").write_text("# Plugin\n", encoding="utf-8")
        for command in (("init", "-q"), ("add", "-A")):
            subprocess.run(["git", "-C", str(docs), *command], check=True, capture_output=True)
        expected = {"memoria": "sem base", "docs": docs.as_posix(), "fluxo-git": "skill `fluxo-git`"}
        commands = {"memoria": ("memoria", "--help"), "docs": ("docs", "conferir"), "fluxo-git": ("diff", "--help")}
        for part, text in expected.items():
            with self.subTest(part=part):
                self.install(part)
                self.assertIn(text, self.hook("SessionStart", source="startup"))
                result = self.run_script(self.scripts / "yabook.py", *commands[part])
                self.assertEqual(result.returncode, 0, result.stderr)
                rows = {row["plugin"] for row in self.stats() if row["event"] == "SessionStart"}
                self.assertIn("yabook-" + part, rows)

    # Convivência --------------------------------------------------------------
    def test_complete_plugin_enabled_keeps_the_base_quiet(self):
        self.install("agentes")
        settings = self.home / "claude/settings.json"
        settings.parent.mkdir()
        settings.write_text(json.dumps(dict(enabledPlugins={"yabook@ya-labs": True})), encoding="utf-8")
        self.assertEqual(self.hook("SessionStart", source="startup"), "")
        self.assertEqual(self.stats(), [])

    def test_complete_plugin_enabled_only_in_the_project_counts_from_a_subfolder(self):
        self.install("agentes")
        settings = self.project / ".claude/settings.json"
        settings.parent.mkdir()
        settings.write_text(json.dumps(dict(enabledPlugins={"yabook@ya-labs": True})), encoding="utf-8")
        root, self.project = self.project, self.project / "src"
        self.project.mkdir()
        for project in (None, root):  # comando no terminal e hook, que recebe a pasta do projeto
            if project:
                self.env["CLAUDE_PROJECT_DIR"] = str(project)
            self.assertEqual(self.hook("SessionStart", source="startup"), "")
        self.assertEqual(self.stats(), [])

    def test_only_plugins_in_the_claude_registry_count_as_installed(self):
        """Num marketplace de pasta, as partes não instaladas também estão no disco."""
        claude = self.home / "claude"
        (claude / "plugins").mkdir(parents=True)
        names = ["yabook-%s@yabook-partes" % part for part in ("base", "agentes", "docs")]
        (claude / "plugins/installed_plugins.json").write_text(json.dumps(dict(version=2, plugins={
            name: [dict(scope="user", installPath=str(self.home / "nao-usado"))] for name in names})), encoding="utf-8")
        (claude / "settings.json").write_text(json.dumps(dict(enabledPlugins={
            names[0]: True, names[1]: True, names[2]: False})), encoding="utf-8")
        result = self.run_script("-c", "import sys; sys.path.insert(0, sys.argv[1]); import partes; print(*partes.installed())",
                                 self.market / "plugins/yabook-base/scripts")
        self.assertEqual(result.stdout.split(), ["agentes"], result.stderr)


if __name__ == "__main__":
    unittest.main()
