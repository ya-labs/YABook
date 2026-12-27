"""Assunto em cada card (#892): herança, troca pela CLI e pelo quadro, lista editável e filtro."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks
from tasks_runtime import editing, saved_filters, server, subjects
from tasks_runtime.batch import Capture
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
import test_tasks_site


class SubjectCardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root, terms=["Segredo"])
        self.cfg = dict(machine="trabalho")
        self.tasks = Tasks(self.store, self.cfg)
        for name in ("Memória", "Plugin"):
            subjects.define(self.store, name)
        self.epic = self.add("Uso pela equipe", nivel="epico", assunto="Plugin")
        self.other = self.add("Memória separada", nivel="epico", assunto="memoria")
        self.story = self.add("Ajustar a busca", nivel="historia", pai=self.epic)
        self.child = self.add("Medir a busca", nivel="tarefa", pai=self.story)
        self.loose = self.add("Solta")

    def add(self, title, **fields):
        return self.tasks.add("tarefa", title, **fields)["id"]

    def data(self, identifier):
        return self.store.get(identifier)["data"]

    def titles(self, subject):
        return sorted(t["titulo"] for t in self.tasks.search(assunto=subject, limit=50)["tarefas"])

    def board(self, identifier, **campos):
        change = dict(id=identifier, revision=self.store.get(identifier)["revision"], campos=campos)
        return editing.save(self.store, self.cfg, dict(tarefas=[change]))

    def cli(self, *argv):
        config = Path(self.tmp.name) / "cfg.json"
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.root), machine="trabalho"))), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch("tasks_runtime.sync_worker.schedule"):
            code = yabook_tasks.main(["--config", str(config), *argv])
        return code, json.loads(out.getvalue())

    def test_card_follows_the_parent_until_it_has_its_own(self):
        self.assertNotIn("assunto", self.data(self.child))  # herdar não grava nada no card
        self.assertEqual(self.titles("Plugin"), ["Ajustar a busca", "Medir a busca", "Uso pela equipe"])
        self.assertEqual(self.tasks.show(self.child)["assunto"], dict(id="plugin", nome="Plugin", herdado_de=self.epic))
        self.tasks.edit(self.story, dict(pai=self.other))
        self.assertEqual(self.titles("memória"), ["Ajustar a busca", "Medir a busca", "Memória separada"])
        self.tasks.edit(self.story, dict(assunto="memoria"))
        self.tasks.edit(self.story, dict(pai=self.epic))  # o próprio permanece ao mudar de épico
        self.assertEqual(self.tasks.show(self.story)["assunto"], dict(id="memoria", nome="Memória"))
        self.assertEqual(self.titles("memória"), ["Ajustar a busca", "Medir a busca", "Memória separada"])

    def test_cli_sets_changes_and_clears(self):
        text = "## Resumo rápido\n\n- **Tarefa** — Teste\n- **Entrega esperada** — Teste"
        with patch("tasks_runtime.commands.validate_task_details"):
            code, added = self.cli("add", "--tipo", "tarefa", "--titulo", "Nova", "--descricao", text, "--size", "1", "--assunto", "plugin")
        self.assertEqual((code, self.data(added["id"])["assunto"]), (0, "plugin"))
        self.assertEqual(self.cli("edit", added["id"], "--assunto", "Memória")[0], 0)
        self.assertEqual(self.data(added["id"])["assunto"], "memoria")
        self.cli("edit", added["id"], "--unset", "assunto")
        self.assertNotIn("assunto", self.data(added["id"]))
        code, result = self.cli("edit", added["id"], "--assunto", "Financeiro")
        self.assertEqual(code, 1)
        self.assertIn("Cadastrados: Memória, Plugin", result["error"])
        self.assertEqual([t["titulo"] for t in self.cli("search", "", "--assunto", "-")[1]["tarefas"]], ["Nova", "Solta"])

    def test_board_changes_and_refuses_unknown_before_writing(self):
        self.board(self.loose, assunto="memoria")
        self.assertEqual(self.data(self.loose)["assunto"], "memoria")
        with self.assertRaisesRegex(ValueError, "Cadastrados"):
            self.board(self.loose, assunto="nada", titulo="Outro título")
        self.assertEqual(self.data(self.loose)["titulo"], "Solta")
        self.board(self.loose, assunto=None)
        self.assertNotIn("assunto", self.data(self.loose))

    def test_missing_subject_never_blocks_other_changes(self):
        self.tasks.edit(self.child, dict(assunto="memoria"))
        self.assertEqual(subjects.delete(self.store, "Memória")["cards_afetados"], 2)
        self.assertEqual(self.titles("Plugin"), ["Ajustar a busca", "Medir a busca", "Uso pela equipe"])  # volta a seguir o pai
        self.assertEqual(self.titles("-"), ["Memória separada", "Solta"])
        self.tasks.edit(self.child, dict(titulo="Medir de novo"))
        self.board(self.child, coluna="andamento")
        self.assertEqual(self.data(self.child)["coluna"], "andamento")

    def test_person_edits_the_list_and_rename_keeps_the_cards(self):
        code, result = self.cli("assunto", "definir", "Memória", "--novo-nome", "Lembranças")
        self.assertEqual((code, result["id"], result["nome"]), (0, "memoria", "Lembranças"))
        self.assertEqual(self.titles("lembranças"), ["Memória separada"])
        self.assertEqual(subjects.define(self.store, "Memória")["id"], "memoria-2")  # o id antigo continua com os cards dele
        with self.assertRaisesRegex(ValueError, "Já existe"):
            subjects.define(self.store, "Plugin", rename="memória")
        with self.assertRaisesRegex(ValueError, "inexistente"):
            subjects.define(self.store, "Financeiro", rename="Outro")
        with self.assertRaisesRegex(ValueError, "confidencial"):
            subjects.define(self.store, "Segredo")
        with self.assertRaisesRegex(ValueError, "confidencial"):
            subjects.define(self.store, "Plugin", rename="Segredo")
        self.assertEqual(subjects.notice(self.store, "o plugin e a memória", []), ("", []))  # sem documento, sem aviso
        with self.assertRaisesRegex(KeyError, "ainda não tem documento"):
            subjects.read(self.store, {}, "Plugin")

    def test_state_lists_subjects_and_notices_changes(self):
        board = server.Board(self.store, self.cfg)
        before = board.fingerprint()
        self.assertEqual(board.state()["assuntos"], [dict(id="memoria", nome="Memória"), dict(id="plugin", nome="Plugin")])
        subjects.define(self.store, "Docs")
        self.assertNotEqual(board.fingerprint(), before)

    def test_saved_filter_keeps_the_subject(self):
        saved_filters.handle(self.store, dict(acao="salvar", filtro=dict(nome="Memória", filtros=dict(assunto="memoria", prioridade="1"))))
        self.assertEqual(saved_filters.listing(self.store)[0]["filtros"], dict(assunto="memoria", prioridade="1"))

    def test_secondary_subjects_come_after_the_main_ones_and_are_not_inherited(self):
        self.assertEqual(self.cli("edit", self.epic, "--assunto-secundario", "Memória", "--assunto-secundario", "plugin")[0], 0)
        self.assertEqual(self.data(self.epic)["assuntos_secundarios"], ["memoria", "plugin"])
        self.assertEqual(self.tasks.show(self.epic)["assuntos_secundarios"], [dict(id="memoria", nome="Memória")])  # sem o principal
        found = [t["titulo"] for t in self.tasks.search(assunto="memória")["tarefas"]]
        self.assertEqual(found, ["Memória separada", "Uso pela equipe"])
        with self.assertRaisesRegex(ValueError, "Cadastrados"):
            self.board(self.loose, assuntos_secundarios=["nada"])
        self.board(self.loose, assuntos_secundarios=["memoria"])
        self.assertEqual(self.titles("-"), ["Solta"])  # sem principal, continua achável dos dois jeitos
        self.assertIn("Solta", self.titles("memória"))
        self.assertEqual(subjects.delete(self.store, "Memória")["cards_afetados"], 3)
        self.board(self.loose, assuntos_secundarios=None)
        self.assertNotIn("assuntos_secundarios", self.data(self.loose))

    def test_work_type_is_optional_and_searchable(self):
        self.assertEqual(self.cli("edit", self.loose, "--tipo-trabalho", "Correção")[0], 0)
        self.board(self.child, tipo_trabalho="ideia")
        with self.assertRaisesRegex(ValueError, "tipo de trabalho"):
            self.board(self.child, tipo_trabalho="outro")
        with self.assertRaisesRegex(ValueError, "Tipo de trabalho"):
            self.tasks.edit(self.child, dict(tipo_trabalho="outro"))
        titles = lambda *argv: sorted(t["titulo"] for t in self.cli("search", "", *argv)[1]["tarefas"])
        self.assertEqual(titles("--tipo-trabalho", "correcao"), ["Solta"])
        self.assertEqual(titles("--tipo-trabalho", "ideia", "--assunto", "plugin"), ["Medir a busca"])
        self.assertEqual(titles("--tipo-trabalho", "-"), ["Ajustar a busca", "Memória separada", "Uso pela equipe"])

    def test_batch_accepts_subjects_and_work_type(self):
        item = dict(tipo="tarefa", id=self.loose, assunto="Memória", assuntos_secundarios=["Plugin"], tipo_trabalho="Correção")
        Capture(self.store, self.cfg).apply(dict(itens=[item]))
        data = self.data(self.loose)
        self.assertEqual((data["assunto"], data["assuntos_secundarios"], data["tipo_trabalho"]), ("memoria", ["plugin"], "correcao"))
        with self.assertRaisesRegex(ValueError, "tipo_trabalho"):
            Capture(self.store, self.cfg).plan(dict(itens=[dict(item, tipo_trabalho="outro")]))
        with self.assertRaisesRegex(ValueError, "tipo_trabalho"):
            Capture(self.store, self.cfg).plan(dict(itens=[dict(item, tipo_trabalho=["ideia"])]))


SUBJECTS = [dict(id="memoria", nome="Memória"), dict(id="plugin", nome="Plugin")]
TASKS = [dict(id="epico", numero=1, titulo="Equipe", nivel="epico", assunto="plugin"),
         dict(id="historia", numero=2, titulo="Busca", nivel="historia", pai="epico"),
         dict(id="propria", numero=3, titulo="Falha", nivel="historia", pai="epico", assunto="memoria", prioridade=1),
         dict(id="neta", numero=4, titulo="Medir", pai="propria"),
         dict(id="solta", numero=5, titulo="Solta"),
         dict(id="orfa", numero=6, titulo="Órfã", assunto="excluido")]
SETUP = """
    h = (tag, attrs, ...children) => ({ tag, attrs: attrs || {}, children: children.flat(9),
      setAttribute(name, value) { this.attrs[name] = value; }, addEventListener() {} });
    globalThis.matchMedia = () => ({ matches: false });
    const prefs = {};
    globalThis.localStorage = { getItem: key => prefs[key], setItem: (key, value) => { prefs[key] = value; } };
    Object.assign(app.estado, { assuntos: %s, hoje: "2026-12-19", epicos: [], filtros_salvos: [],
      colunas: [{ id: "andamento", nome: "Em andamento", papel: "ativo" }],
      tarefas: tasks.map((task, ordem) => ({ papel: "ativo", tipo: "tarefa", ...task, ordem, coluna: "andamento" })) });
    app.rascunho = emptyDraft();
    const find = (node, name) => !node?.attrs ? [] : [...(String(node.attrs.class || "").split(" ").includes(name) ? [node] : []),
      ...node.children.flatMap(child => find(child, name))];
""" % json.dumps(SUBJECTS)


class SubjectSiteTest(unittest.TestCase):
    def evaluate(self, expression, tasks=TASKS):
        return test_tasks_site.TasksSiteTest.evaluate(self, SETUP + expression, tasks)

    def test_filter_uses_own_or_inherited_and_combines_with_others(self):
        result = self.evaluate("""
            let drawn;
            card = task => drawn.push(task.id);
            const visible = (subject, priority = "") => {
              drawn = []; prefs["yabook.quadro.assunto"] = subject; prefs["yabook.quadro.prioridade"] = priority;
              VIEWS.quadro.render(app.estado); return drawn.sort();
            };
            [visible(""), visible("memoria"), visible("plugin"), visible("-"), visible("memoria", "1")]
        """)
        self.assertEqual(result, [["epico", "historia", "neta", "orfa", "propria", "solta"], ["neta", "propria"],
                                  ["epico", "historia"], ["orfa", "solta"], ["propria"]])

    def test_saved_filter_restores_the_subject_and_chip_names_it(self):
        result = self.evaluate("""
            render = () => {}; searchBoard = () => {};
            prefs["yabook.quadro.assunto"] = "memoria";
            const saved = { nome: "Memória", ...currentBoardFilter() };
            const chips = () => activeBoardFilters(app.estado).map(chip => chip.label);
            const first = chips();
            prefs["yabook.quadro.assunto"] = "-";
            const none = chips();
            applySavedBoardFilter({ nome: "Antigo", filtros: {} });
            const old = currentBoardFilter().filtros.assunto;
            applySavedBoardFilter(saved);
            [first, none, old, currentBoardFilter().filtros.assunto, sameBoardFilter(saved, currentBoardFilter())]
        """)
        self.assertEqual(result, [["Assunto: Memória"], ["Sem assunto"], "", "memoria", True])

    def test_card_shows_the_subject_and_only_open_cards_show_its_absence(self):
        tasks = TASKS + [dict(id="fechada", titulo="Fechada", papel="concluido"),
                         dict(id="fechada-com", titulo="Fechada com", papel="concluido", assunto="plugin")]
        label = """Object.fromEntries(app.estado.tarefas.map(task => [task.id, find(card(task), "card-assunto")[0]?.attrs["aria-label"].split(" · ")[0] || null]))"""
        self.assertEqual(self.evaluate(label, tasks), {
            "epico": "Assunto: Plugin", "historia": "Assunto: Plugin, herdado de @1 Equipe", "propria": "Assunto: Memória",
            "neta": "Assunto: Memória, herdado de @3 Falha", "solta": "Sem assunto", "orfa": "Sem assunto",
            "fechada": None, "fechada-com": "Assunto: Plugin"})
        self.assertEqual(set(self.evaluate("app.estado.assuntos = []; " + label, tasks).values()), {None})

    def test_draft_changes_the_subject_of_the_children_too(self):
        result = self.evaluate("""
            app.editando = true;
            const names = () => { const all = effectiveState().tarefas; return all.map(task => cardSubject(task, all)?.nome || null); };
            draftField("epico", "assunto", "memoria"); draftField("propria", "assunto", null);
            const changed = names();
            draftField("epico", "assunto", "plugin"); draftField("propria", "assunto", "memoria");
            [changed, names(), draftCount()]
        """)
        self.assertEqual(result[0], ["Memória", "Memória", "Memória", "Memória", None, None])
        self.assertEqual(result[1:], [["Plugin", "Plugin", "Memória", "Memória", None, None], 0])

    def test_click_on_the_card_filters_and_only_edit_mode_changes(self):
        result = self.evaluate("""
            let changed = 0;
            render = () => {}; openSubjectMenu = () => { changed++; };
            const badge = id => find(card(app.estado.tarefas.find(task => task.id === id)), "card-assunto")[0];
            const click = id => { badge(id).attrs.onclick({ stopPropagation() {} }); return prefs["yabook.quadro.assunto"]; };
            const clicks = [click("neta"), click("propria"), click("solta"), click("orfa")];
            const panel = subjectBadge(app.estado.tarefas[0], app.estado.tarefas, "selo").tag;
            const before = changed;
            app.editando = true; click("neta");
            const options = VIEWS.quadro.opcoes(app.estado).filter(Boolean).map(node => node.attrs?.["aria-label"]);
            [clicks, panel, before, changed, options.includes("Assunto"), options.includes("Tipo de trabalho")]
        """)
        # "Assunto" está no painel desde o card enxuto (#1022): no Quadro o card não mostra mais o assunto.
        self.assertEqual(result, [["memoria", "", "-", ""], "span", 0, 1, True, True])

    def test_filter_brings_secondary_after_main_and_combines_with_type(self):
        tasks = [dict(id="outro", titulo="Outro", assunto="plugin", assuntos_secundarios=["memoria"], tipo_trabalho="feature"),
                 dict(id="dela", titulo="Dela", assunto="memoria"),
                 dict(id="ideia", titulo="Ideia", assunto="memoria", tipo_trabalho="ideia")]
        result = self.evaluate("""
            const original = card;
            const others = find(original(app.estado.tarefas[0]), "secundario").map(node => node.attrs["aria-label"]);
            let drawn;
            card = task => drawn.push(task.id);
            prefs["yabook.quadro.ordem"] = "manual";
            const visible = (subject, type, search = "") => {
              drawn = []; prefs["yabook.quadro.assunto"] = subject; prefs["yabook.quadro.tipoTrabalho"] = type; app.busca = search;
              VIEWS.quadro.render(app.estado); return drawn;
            };
            [others, visible("", ""), visible("memoria", ""), visible("", "ideia"), visible("memoria", "feature"),
              visible("", "-"), visible("", "", "ideia"), activeBoardFilters(app.estado).map(chip => chip.label),
              (app.editando = true, visible("memoria", ""))]
        """, tasks)
        # Na ordem manual em edição, a coluna segue a posição gravada para o arraste não embaralhar.
        self.assertEqual(result, [["Também mexe em: Memória · Filtrar"], ["outro", "dela", "ideia"], ["dela", "ideia", "outro"],
                                  ["ideia"], ["outro"], ["dela"], ["ideia"], ["Busca: ideia"], ["outro", "dela", "ideia"]])

    def test_card_brought_by_the_repository_of_the_epic_says_so(self):
        tasks = [dict(id="epico", titulo="Equipe", nivel="epico", issue=["org/app#1", "ya-labs/YABook#1"]),
                 dict(id="filha", titulo="Filha", pai="epico"), dict(id="propria", titulo="Própria", pai="epico", issue=["org/app#2"])]
        result = self.evaluate("""
            app.view = "quadro";
            const inherited = () => app.estado.tarefas.map(task => find(card(task), "card-repositorio-herdado")[0]?.children[0] || null);
            const none = inherited();
            prefs["yabook.quadro.repositorio"] = "ya-labs/yabook";
            [none, inherited()]
        """, tasks)
        self.assertEqual(result, [[None] * 3, [None, "YABook, pelo épico", None]])


if __name__ == "__main__":
    unittest.main()
