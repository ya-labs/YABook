"""Pista de memória com a tarefa vinculada de propósito e os documentos dela (#877)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from tasks_runtime import fmt, memory_clue, memory_links
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

PAGE = "YABook-docs-exemplo/entregas/plano.md#2-prazo"
URL = "https://github.com/exemplo/YABook-docs-exemplo/blob/main/entregas/plano.md#2-prazo"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"), YABOOK_STATE=str(self.home / "sessions"),
                         YABOOK_QUEUE=str(self.home / "queue"))
        env.start(); self.addCleanup(env.stop)
        scaffold(self.home / "tasks")
        self.docs = self.home / "YABook-docs-exemplo"
        for name in ("entregas/plano.md", *("a/p%d.md" % n for n in range(5))):
            (self.docs / name).parent.mkdir(parents=True, exist_ok=True)
            (self.docs / name).write_text("# Página\n", encoding="utf-8")
        self.plan = dict(docs=str(self.docs))
        self.store = TaskStore(self.home / "tasks")
        self.tasks = Tasks(self.store, dict(machine="casa"))
        entries = patch.object(memory_links, "entries", return_value={"kn-a": {}, "kn-b": {}})
        entries.start(); self.addCleanup(entries.stop)

    def card(self, title="Entrega de exemplo", **fields):
        return self.tasks.add("tarefa", title, numero=self.store.next_number(), **fields)["id"]

    def link(self, task, memory="kn-a", action="vincular", **options):
        memory_links.update(self.store, "base", task, memory, action, self.store.get(task)["revision"], **options)

    def tarefa(self, *memories, delivered=(), budget=3500, cfg=None):
        result = dict(knowledge=[dict(id=item, title=item) for item in memories])
        memory_clue.attach(result, self.store, delivered, budget, cfg or dict(plano=self.plan))
        return [item.get("tarefa") for item in result["knowledge"]]


class OriginTest(Base):
    def test_only_a_deliberate_link_reaches_the_clue(self):
        task = self.card()
        self.link(task, deliberate=False)  # pelo uso, no fim da resposta
        self.assertEqual(self.store.get(task)["data"]["memorias"], ["kn-a"])
        self.assertEqual(self.tarefa("kn-a"), [None])
        self.link(task)  # a pessoa confirma o que o hook tinha vinculado
        self.assertEqual(self.tarefa("kn-a"), ["@1 Entrega de exemplo"])
        self.link(task, deliberate=False)  # novo uso não desfaz a marca
        self.assertEqual(self.tarefa("kn-a"), ["@1 Entrega de exemplo"])
        self.link(task, action="desvincular")
        self.assertEqual(self.tarefa("kn-a"), [None])
        self.assertNotIn("memorias_proposito", self.store.get(task)["data"])

    def test_old_link_without_origin_stays_out(self):
        self.card(memorias=["kn-a"])
        self.assertEqual(self.tarefa("kn-a"), [None])

    def test_board_tells_links_apart(self):
        rows = memory_links.related(dict(memorias=["kn-a", "kn-b"], memorias_proposito=["kn-b"]), {})
        self.assertEqual([row["proposital"] for row in rows], [False, True])


class ClueTest(Base):
    def test_documents_come_from_docs_pages_and_attachments(self):
        attachment = dict(id="a" * 64, nome="roteiro.pdf", local=True, tamanho=10)
        task = self.card(descricao="Segue o [plano](%s), de novo em %s." % (URL, PAGE), anexos=[attachment],
                         links=["https://example.com/outra.md"])
        self.link(task)
        self.assertEqual(self.tarefa("kn-a"), ["@1 Entrega de exemplo · documentos: %s, roteiro.pdf" % PAGE])

    def test_pages_are_found_however_the_card_cites_them(self):
        page = "YABook-docs-exemplo/a/p.md"
        for text, expected in (("C:\\casa\\YABook-docs-exemplo\\a\\p.md", [page]),
                               ("%s,YABook-docs-exemplo/b.md;%s#fim" % (page, page), [page, "YABook-docs-exemplo/b.md", page + "#fim"]),
                               ("**%s#fim** e _%s_" % (page, page), [page + "#fim", page]),
                               (URL.replace("plano.md", "a%C3%A7%C3%A3o.md?plain=1"), ["YABook-docs-exemplo/entregas/ação.md#2-prazo"]),
                               (page + "x", [])):
            with self.subTest(text):
                self.assertEqual(["/".join(item) for item in memory_clue.pages({}, text)], expected)

    def test_linked_documents_are_included_once(self):
        linked = [dict(pagina="entregas/plano.md", secao="2-prazo"), dict(pagina="a/p1.md", secao="inicio")]
        self.link(self.card(descricao="Segue %s." % URL, documentos=linked))
        self.assertEqual(self.tarefa("kn-a"), ["@1 Entrega de exemplo · documentos: YABook-docs-exemplo/a/p1.md#inicio, " + PAGE])

    def test_page_that_is_gone_is_not_delivered(self):
        self.link(self.card(descricao=URL + " YABook-docs-exemplo/a/p0.md", documentos=[dict(pagina="a/p1.md")]))
        self.tarefa("kn-a")
        for name in ("entregas/plano.md", "a/p1.md"):  # some depois de o índice da pista estar pronto
            (self.docs / name).unlink()
        self.assertEqual(self.tarefa("kn-a"), ["@1 Entrega de exemplo · documentos: YABook-docs-exemplo/a/p0.md"])

    def test_page_that_cannot_be_checked_is_not_affirmed(self):
        self.link(self.card(descricao="YABook-docs-outro/a/p0.md", documentos=[dict(pagina="a/p1.md")]))
        self.assertEqual(self.tarefa("kn-a"), ["@1 Entrega de exemplo · documentos: YABook-docs-exemplo/a/p1.md, "
                                               "YABook-docs-outro/a/p0.md (não conferido)"])
        away = dict(plano=dict(docs=str(self.home / "nada")))
        self.assertEqual(self.tarefa("kn-a", cfg=away), ["@1 Entrega de exemplo · documentos: a/p1.md (não conferido), "
                                                         "YABook-docs-outro/a/p0.md (não conferido)"])

    def test_extra_documents_become_a_count(self):
        text = " ".join("YABook-docs-exemplo/a/p%d.md" % n for n in range(5))
        self.link(self.card(descricao=text))
        self.assertTrue(self.tarefa("kn-a")[0].endswith("p2.md e mais 2"))

    def test_latest_task_wins_and_archived_is_ignored(self):
        first, second = self.card("Antiga"), self.card("Recente")
        for task in (first, second):
            self.link(task)
        for task, when in ((first, "2026-01-01"), (second, "2026-01-02")):
            path = self.store.path(task)
            data, body = fmt.split_frontmatter(path.read_text(encoding="utf-8"))
            path.write_text(fmt.join_frontmatter(dict(data, atualizada=when + "T10:00:00-03:00"), body), encoding="utf-8")
        self.assertEqual(self.tarefa("kn-a"), ["@2 Recente"])
        self.tasks.edit(second, dict(coluna="arquivado"))
        self.assertEqual(self.tarefa("kn-a"), ["@1 Antiga"])

    def test_budget_and_repetition(self):
        task = self.card()
        self.link(task); self.link(task, "kn-b")
        self.assertEqual(self.tarefa("kn-a", "kn-b"), ["@1 Entrega de exemplo", None])
        self.assertEqual(self.tarefa("kn-a", delivered=[task]), [None])
        self.assertEqual(self.tarefa("kn-a", budget=60), [None])

    def test_unchanged_cards_are_not_read_again(self):
        task = self.card()
        self.link(task)
        old = 1_700_000_000
        os.utime(self.store.path(task), (old, old))
        self.assertEqual(self.tarefa("kn-a"), ["@1 Entrega de exemplo"])
        with patch.object(memory_clue, "_card", side_effect=AssertionError("releu o card")):
            self.assertEqual(self.tarefa("kn-a"), ["@1 Entrega de exemplo"])
        self.tasks.edit(task, dict(titulo="Outro título"))
        self.assertEqual(self.tarefa("kn-a"), ["@1 Outro título"])


class HookTest(Base):
    def setUp(self):
        super().setUp()
        self.event = dict(session_id="s1", cwd=self.tmp.name)
        git = patch.object(hook, "git", return_value="")
        git.start(); self.addCleanup(git.stop)
        self.config(tasks=dict(root=str(self.store.root), machine="casa"))
        self.task = self.card(descricao=URL)
        self.link(self.task)

    def config(self, **extra):
        hook.write_json(hook.config_path(), dict(memory_root=self.tmp.name, plano=self.plan, **extra))

    def prompt(self):
        found = dict(knowledge=[dict(id="kn-a", revision=1, title="Prazo da entrega", content="c")], topics=[],
                     already_delivered=0, strength=9)
        with patch("memory_runtime.retrieval.retrieve", return_value=found):
            result = hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="qual é o prazo da entrega de exemplo?"))
        text = result["hookSpecificOutput"]["additionalContext"]
        return next(line for line in text.splitlines() if line.startswith("Pistas de memória"))

    def test_clue_brings_the_task_once_per_conversation(self):
        self.assertIn('"tarefa": "@1 Entrega de exemplo · documentos: %s"' % PAGE, self.prompt())
        self.assertNotIn('"tarefa"', self.prompt())
        hook.run(dict(self.event, hook_event_name="SessionStart", source="compact"))
        self.assertIn('"tarefa"', self.prompt())  # a compactação descartou o contexto

    def test_without_tasks_the_clue_is_the_same(self):
        self.config()
        with patch.dict(sys.modules, {"tasks_runtime.memory_clue": None}):
            self.assertNotIn("tarefa\"", self.prompt())
        self.assertNotIn("MemoriaTarefa", (self.home / "hook-stats.jsonl").read_text(encoding="utf-8"))

    def test_failure_keeps_the_clue(self):
        with patch.object(memory_clue, "attach", side_effect=OSError("disco")):
            self.assertIn("kn-a", self.prompt())

    def turn(self, **call):
        self.prompt()
        for name in ("PreToolUse", "PostToolUse"):  # o host manda os dois; a leitura conta no segundo
            hook.run(dict(self.event, hook_event_name=name, **call))
        with patch.object(hook, "publish_automatic"), patch.object(hook, "apply_learning_queue"), \
                patch("tasks_runtime.sync_worker.schedule"):
            hook.run(dict(self.event, hook_event_name="Stop", last_assistant_message="Pronto."))
        rows = [json.loads(row) for row in (self.home / "hook-stats.jsonl").read_text(encoding="utf-8").splitlines()]
        row = next(row for row in rows if row["event"] == "MemoriaUso")
        return row["tarefas"], row["tarefas_abertas"]

    def test_measures_the_task_opened_by_command(self):
        self.assertEqual(self.turn(tool_name="Bash", tool_input=dict(command="python yabook_tasks.py show @1")), (1, 1))

    def test_measures_the_document_opened(self):
        path = "C:\\casa\\YABook-docs-exemplo\\entregas\\plano.md"
        self.assertEqual(self.turn(tool_name="Read", tool_input=dict(file_path=path)), (1, 1))

    def test_other_task_does_not_count_as_opened(self):
        self.assertEqual(self.turn(tool_name="Bash", tool_input=dict(command="python yabook_tasks.py show @12")), (1, 0))


if __name__ == "__main__":
    unittest.main()
