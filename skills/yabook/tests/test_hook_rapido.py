"""O hook abre a cada ferramenta: o que o deixa leve não pode tirar nada do que ele faz."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "skills/yabook/scripts"
sys.path.insert(0, str(SCRIPTS))
import yabook_hook as hook
from diff_runtime import capture as diff
from memory_runtime.core import Vault
from tasks_runtime import store as task_store
from tasks_runtime import agents, capture, events, metrics, reminders, sync_worker, tree
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV


def registered(name):
    return json.loads((ROOT / "hooks" / name).read_text(encoding="utf-8"))["hooks"]


class RegistroTest(unittest.TestCase):
    def test_claude_and_codex_register_the_same_events_and_tools(self):
        claude, codex = registered("hooks.json"), registered("codex.json")
        self.assertEqual({event: [group.get("matcher") for group in groups] for event, groups in claude.items()},
                         {event: [group.get("matcher") for group in groups] for event, groups in codex.items()})
        self.assertEqual(json.loads((ROOT / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))["hooks"],
                         "./hooks/codex.json")
        for groups in codex.values():  # o Codex não documenta `args`: sem ele, `python3` abriria sozinho
            self.assertNotIn("args", groups[0]["hooks"][0])

    def test_every_registered_script_exists(self):
        for name in ("hooks.json", "codex.json", "claude.json"):
            for groups in registered(name).values():
                for command in (group["hooks"][0] for group in groups):
                    text = " ".join([command["command"], *command.get("args", [])])
                    path = re.search(r"\$\{CLAUDE_PLUGIN_ROOT\}/([\w/.]+)", text)[1]
                    self.assertTrue((ROOT / path).is_file(), path)

    def test_opening_has_time_to_deliver_the_rules_on_a_busy_machine(self):
        # O host cancela o hook que passa do limite e descarta o texto: a conversa inteira ficaria sem as regras.
        for name in ("hooks/hooks.json", "hooks/claude.json", "hooks/codex.json", "plugins/separados/base/hooks/hooks.json",
                     "plugins/yabook-memoria/hooks/hooks.json"):
            for group in json.loads((ROOT / name).read_text(encoding="utf-8"))["hooks"].get("SessionStart", []):
                self.assertGreaterEqual(group["hooks"][0]["timeout"], 60, name)

    def test_filter_keeps_every_tool_the_hook_acts_on(self):
        shell, edits = {"Bash", "PowerShell", "Monitor"}, {"Edit", "Write", "MultiEdit", "apply_patch"}
        events = registered("hooks.json")
        self.assertLessEqual(shell | edits, set(events["PreToolUse"][0]["matcher"].split("|")))
        self.assertLessEqual(shell | edits | {"Read", "NotebookEdit"}, set(events["PostToolUse"][0]["matcher"].split("|")))
        for event in ("SessionStart", "UserPromptSubmit", "Stop"):
            self.assertNotIn("matcher", events[event][0])


class HookRapidoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        env = patch.dict(os.environ, dict(GIT_ENV, YABOOK_CONFIG=str(self.home / "config.json"),
                                          YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue")))
        env.start(); self.addCleanup(env.stop)
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_CEILING_DIRECTORIES"):  # com elas, o hook deixa a resposta para o Git
            os.environ.pop(name, None)
        self.repo = self.home / "repo"; self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.repo / "a.txt").write_text("um\n", encoding="utf-8")
        self.git("add", "-A"); self.git("commit", "-q", "-m", "inicio")
        self.event = dict(session_id="s1", cwd=str(self.repo))

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-C", str(cwd or self.repo), *args], check=True, capture_output=True, text=True,
                              encoding="utf-8").stdout.strip()

    def tasks(self):
        root = self.home / "dados"
        scaffold(root)
        hook.write_json(hook.config_path(), dict(tasks=dict(root=str(root), machine="casa")))
        store = TaskStore(root)
        return store, Tasks(store, dict(machine="casa"))

    def test_simple_command_does_not_load_what_it_does_not_use(self):
        self.tasks()
        event = dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input=dict(command="ls"))
        code = ("import sys; from yabook_hook import start; start(); "
                "print(sorted({'argparse','difflib','sqlite3','urllib.request','tasks_runtime','memory_runtime.search'}"
                " & set(sys.modules)), file=sys.stderr)")
        for name in ("PreToolUse", "PostToolUse"):
            result = subprocess.run([sys.executable, "-c", code], input=json.dumps(dict(event, hook_event_name=name)),
                                    cwd=str(SCRIPTS), capture_output=True, text=True, encoding="utf-8")
            self.assertEqual((json.loads(result.stdout), result.stderr.strip()), ({}, "[]"))

    def test_context_notice_reads_only_the_end_of_a_big_recording(self):
        hook.write_json(hook.config_path(), dict(avisar_contexto=dict(ligado=True, chat=[150_000])))
        chat, usage = self.home / "s1.jsonl", dict(input_tokens=160_000)
        with open(chat, "wb") as stream:
            stream.truncate(64 * 1024 * 1024)  # só o tamanho: nada disto pode ser lido
            stream.seek(0, 2)
            stream.write(b"\n" + json.dumps(dict(type="assistant", message=dict(usage=usage))).encode() + b"\n")
        event = dict(self.event, hook_event_name="PostToolUse", tool_name="Bash", tool_input=dict(command="ls"),
                     transcript_path=str(chat))
        code = ("import os, sys; from tasks_runtime import tokens; real = tokens.entries; lido = []\n"
                "def entries(path, start=0, *rest):\n"
                "    lido.append(os.path.getsize(path) - start); return real(path, start, *rest)\n"
                "tokens.entries = entries; from yabook_hook import start; start()\n"
                "print(lido, sorted({'argparse','difflib','sqlite3','urllib.request','memory_runtime.search'}"
                " & set(sys.modules)), file=sys.stderr)")
        for notice in (True, False):  # o segundo evento é o comum: mede e não tem o que dizer
            result = subprocess.run([sys.executable, "-c", code], input=json.dumps(event), cwd=str(SCRIPTS),
                                    capture_output=True, text=True, encoding="utf-8")
            self.assertEqual("160 mil tokens" in result.stdout, notice, result.stderr)
        self.assertEqual(result.stderr.strip(), "[%d] []" % (4 * 1024 * 1024))

    def test_compiled_code_is_kept_even_when_the_app_forbids_it(self):
        copy = self.home / "plugin/scripts"
        shutil.copytree(SCRIPTS, copy, ignore=shutil.ignore_patterns("__pycache__"))
        event = dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input=dict(command="ls"))
        env = {key: value for key, value in os.environ.items() if key != "PYTHONPYCACHEPREFIX"}
        result = subprocess.run([sys.executable, str(copy / "hook_entrada.py")], input=json.dumps(event), text=True,
                                env=dict(env, PYTHONDONTWRITEBYTECODE="1"), capture_output=True, encoding="utf-8")
        self.assertEqual((result.returncode, json.loads(result.stdout)), (0, {}), result.stderr)
        self.assertTrue(list((copy / "__pycache__").glob("yabook_hook.*.pyc")))

    def test_project_root_is_the_one_git_gives(self):
        inside = self.repo / "pasta/funda"; inside.mkdir(parents=True)
        linked = self.home / "ligada"; self.git("worktree", "add", "-q", str(linked), "-b", "outra")
        moved = self.home / "movida"; moved.mkdir()
        self.git("init", "-q", cwd=moved); self.git("config", "core.worktree", str(self.repo), cwd=moved)
        broken = self.repo / "quebrada"; broken.mkdir(); (broken / ".git").mkdir()
        for folder in (self.repo, inside, linked, moved, broken):
            self.assertEqual(hook.project(str(folder)), self.git("rev-parse", "--show-toplevel", cwd=folder), folder)
        with patch.object(hook, "git", side_effect=AssertionError("abriu o Git")):
            for folder in (inside, linked):
                hook.project(str(folder))

    def test_snapshot_does_not_ask_git_for_the_paths(self):
        state, calls, original = {}, [], diff._git
        event = dict(self.event, hook_event_name="PostToolUse", tool_name="Bash", tool_input=dict(command="gera"))

        def spy(cwd, *args, **options):
            calls.append(args)
            return original(cwd, *args, **options)
        with patch.object(diff, "_git", spy):
            mark = self.home / "marca-1.json"
            diff.before_shell({}, self.repo / "", "gera", state, mark)
            (self.repo / "a.txt").write_text("dois\n", encoding="utf-8")
            self.assertEqual(diff.after_shell({}, event, mark), 1)
        self.assertEqual(sum("rev-parse" in args for args in calls), 0)

    def test_snapshot_paths_are_the_ones_git_gives(self):
        linked = self.home / "ligada"; self.git("worktree", "add", "-q", str(linked), "-b", "outra")
        for folder in (self.repo, linked):
            top, index, objects = diff._layout(str(folder))
            real = self.git("rev-parse", "--show-toplevel", "--git-path", "index", "--git-path", "objects",
                            cwd=folder).splitlines()
            self.assertEqual([top] + [os.path.normcase(path) for path in (index, objects)],
                             [real[0]] + [os.path.normcase(os.path.abspath(folder / path)) for path in real[1:]])
        self.git("config", "extensions.worktreeConfig", "true")
        self.assertIsNone(diff._layout(str(self.repo)))  # raiz pode estar em outra pasta: quem responde é o Git
        self.assertIsNone(diff._layout(str(self.home)))
        with patch.dict(os.environ, GIT_INDEX_FILE=str(self.home / "outro")):
            self.assertIsNone(diff._layout(str(linked)))

    def test_message_reads_only_the_parents_and_gets_the_same_answer(self):
        store, tasks = self.tasks()
        epic = tasks.add("tarefa", "Épico", nivel="epico", coluna="andamento", demanda="123")["id"]
        story = tasks.add("tarefa", "História", nivel="historia", pai=epic)["id"]
        task = tasks.add("tarefa", "Tarefa", pai=story, coluna="andamento")["id"]
        tasks.add("tarefa", "Outra")
        index = tree.index_of(store.list())
        self.assertEqual([item["id"] for item in tree.chain(index[task], index)], [task, story, epic])
        with patch.object(TaskStore, "list", side_effect=AssertionError("leu o quadro inteiro")):
            self.assertEqual(reminders.chain_ids(store, task), [task, story, epic])
            self.assertEqual(agents.title(store, dict(frente=task)), "123 Tarefa")
            self.assertEqual(set(tree.index_for(store, None, "nao-existe", task)), {task, story, epic})
            self.assertEqual(tree.index_for(store, "id inválido"), {})

    def test_wrong_parent_edited_by_hand_ends_the_chain(self):
        store, tasks = self.tasks()
        task = tasks.add("tarefa", "Tarefa")["id"]
        path = store.path(task)
        text, number = path.read_text(encoding="utf-8"), store.get(task)["data"].get("numero") or 1
        if "\nnumero:" not in text:
            text = text.replace("\ntipo:", "\nnumero: 1\ntipo:", 1)
        for parent in ('"@%d"' % number, task, "nao-existe"):
            path.write_text(text.replace("\ntipo:", "\npai: %s\ntipo:" % parent, 1), encoding="utf-8")
            self.assertEqual(reminders.chain_ids(store, task), [task], parent)

    def test_pending_events_are_the_same_without_reading_the_analyzed_ones(self):
        self.tasks()
        root = self.home / "dados"
        events.record(root, "casa", "agente", "criar", titulo='texto com "analisado":true}')
        kept = events.record(root, "casa", "quadro", "mover", titulo='texto com "analisado":true}')
        nested = events.record(root, "casa", "quadro", "mover", extra=dict(analisado=True))
        done = events.record(root, "casa", "quadro", "mover")
        events.analyze(root, "casa", [done["id"]], "visto")
        self.assertEqual([item["id"] for item in events.pending(root)], [kept["id"], nested["id"]])

    def test_opening_does_not_compare_cards_in_pairs(self):
        _, tasks = self.tasks()
        tasks.add("tarefa", "Ajustar a tela de pedidos", descricao="mesmo texto")
        tasks.add("tarefa", "Ajustar a tela de pedidos", descricao="mesmo texto", issue=["org/app#1"])
        with patch.object(Tasks, "suspected_duplicates", side_effect=AssertionError("comparou os cards")):
            self.assertIn("YABook Tasks:", capture.session_start(hook.config(), "s1"))

    def test_end_of_answer_leaves_the_metrics_to_the_queue_and_does_not_wait_for_the_lock(self):
        store, tasks = self.tasks()
        self.git("init", "-q", "-b", "main", cwd=store.root)
        cfg = dict(tasks=dict(root=str(store.root), machine="casa", repository="org/dados"))
        found = []
        with patch.object(metrics, "refresh") as refresh, \
                patch("tasks_runtime.sync_worker.launch") as queue, patch.object(capture, "launch") as mirror, store.lock():
            worker = threading.Thread(target=lambda: found.append(capture.stop(cfg, hook.config_path())), daemon=True)
            worker.start(); worker.join(15)
            self.assertFalse(worker.is_alive(), "o fim da resposta esperou a trava dos cards")
        self.assertEqual(found, [dict(commit=None, push=True, espelho=True)])
        self.assertEqual((queue.call_count, mirror.call_count, refresh.call_count), (1, 1, 0))

    def test_end_of_answer_asks_for_the_queue_only_when_there_is_something_to_send(self):
        store, tasks = self.tasks()
        cfg = dict(tasks=dict(root=str(store.root), machine="casa", repository="org/dados"))
        marker = store.root / "local/metricas.json"

        def stop():
            with patch("tasks_runtime.sync_worker.launch") as queue, patch.object(capture, "launch") as mirror:
                capture.stop(cfg, hook.config_path())
            return queue.call_count, mirror.call_count
        self.assertEqual(stop(), (0, 0))  # pasta fora do Git
        self.git("init", "-q", "-b", "main", cwd=store.root)
        self.git("add", "-A", cwd=store.root); self.git("commit", "-q", "-m", "dados", cwd=store.root)
        self.assertEqual(stop(), (1, 0))  # nada mudou, mas o resumo de métricas venceu
        marker.write_text(json.dumps(dict(em=time.time())), encoding="utf-8")
        self.assertEqual(stop(), (0, 0))  # sem upstream e sem mudança
        remote = self.home / "remoto.git"; self.git("init", "-q", "--bare", str(remote))
        self.git("remote", "add", "origin", str(remote), cwd=store.root)
        self.git("push", "-q", "-u", "origin", "main", cwd=store.root)
        self.assertEqual(stop(), (0, 0))
        self.git("commit", "-q", "--allow-empty", "-m", "falta enviar", cwd=store.root)
        self.assertEqual(stop(), (1, 0))
        tasks.add("tarefa", "Nova")
        self.assertEqual(stop(), (1, 1))

    def test_background_command_writes_the_metrics_with_the_data_lock_only_at_the_end(self):
        import yabook_tasks
        store, _ = self.tasks()
        config = json.loads(hook.config_path().read_text(encoding="utf-8"))
        config["tasks"]["repository"] = "org/dados"
        hook.write_json(hook.config_path(), config)
        hook.record_stats("Stop", 0, result="ok")
        (store.root / "local").mkdir(exist_ok=True)
        (store.root / "local" / sync_worker.REQUEST).write_text("p1", encoding="utf-8")
        held, summarize, write = [], metrics.summarize, metrics.write

        def busy():
            state = task_store._LOCKS.get(os.path.normcase(str(store.root)))
            return bool(state and state["depth"])
        with patch.object(sync_worker, "DEBOUNCE", 0), patch.object(sync_worker, "sync"), \
                patch.object(metrics, "summarize", side_effect=lambda *a: held.append(("conta", busy())) or summarize(*a)), \
                patch.object(metrics, "write", side_effect=lambda *a: held.append(("grava", busy())) or write(*a)), \
                patch.object(sys, "argv", ["yabook_tasks.py", "--config", str(hook.config_path()), "sync-background"]), \
                contextlib.redirect_stdout(io.StringIO()):
            yabook_tasks.main()
        self.assertEqual(set(held), {("conta", False), ("grava", True)})
        self.assertEqual(metrics.read(store.root, 1)[0]["hook"]["eventos"], {"Stop": 1})

    def test_metrics_that_fail_wait_for_the_next_interval(self):
        store, _ = self.tasks()
        with patch.object(metrics, "summarize", side_effect=ValueError("falhou")), self.assertRaises(ValueError):
            metrics.refresh(store.root, "casa", self.home / "hook-stats.jsonl")
        self.assertFalse(metrics.due(store.root))

    def test_memory_read_without_a_stamp_is_checked_again(self):
        vault = Vault(self.home / "memoria")
        vault.bootstrap("demo")
        for _ in range(3):
            vault.valid_snapshot()
        with patch.object(Vault, "validate") as check:
            vault.valid_snapshot()
            check.assert_not_called()
            with patch.object(Vault, "_stamp", side_effect=OSError("em uso")):
                vault.valid_snapshot()
            check.assert_called_once()

    def test_cut_session_state_starts_over(self):
        event = dict(self.event, hook_event_name="PreToolUse", tool_name="Edit", tool_input=dict(file_path=str(self.repo / "a.txt")))
        path = hook.state_path(event)
        path.parent.mkdir(parents=True, exist_ok=True)
        for broken in (b"", b'{"pretool', bytes(40)):
            path.write_bytes(broken)
            hook.run(event)
            self.assertTrue(json.loads(path.read_text(encoding="utf-8"))["pretool_seen"])

    def test_queue_updates_the_metrics_before_sending(self):
        store, _ = self.tasks()
        order = []
        (store.root / "local").mkdir(exist_ok=True)
        (store.root / "local" / sync_worker.REQUEST).write_text("p1", encoding="utf-8")
        for failure in (None, OSError("cheio")):
            (store.root / "local" / sync_worker.REQUEST).write_text("p%s" % failure, encoding="utf-8")
            with patch.object(sync_worker, "DEBOUNCE", 0), \
                    patch.object(sync_worker, "sync", side_effect=lambda *a, **k: order.append("envio")):
                def before():
                    order.append("resumo")
                    if failure:
                        raise failure
                sync_worker.work(store, "org/dados", before=before)
        self.assertEqual(order, ["resumo", "envio"] * 2)

    def test_read_is_measured_once_after_the_tool(self):
        read = dict(self.event, tool_name="Read", tool_input=dict(file_path=str(self.repo / "a.txt")))
        with patch.object(hook, "track_call") as track:
            hook.run(dict(read, hook_event_name="PreToolUse"))
            track.assert_not_called()
            hook.run(dict(read, hook_event_name="PostToolUse"))
            track.assert_called_once()

    def test_open_task_does_not_wait_for_the_data_lock_and_the_return_to_the_epic_stays(self):
        store, tasks = self.tasks()
        epic = tasks.add("tarefa", "Épico", nivel="epico", coluna="andamento")["id"]
        task = tasks.add("tarefa", "Tarefa", pai=epic, coluna="andamento")["id"]
        event = dict(self.event, hook_event_name="PostToolUse", tool_name="Bash", tool_input=dict(command="ls"))
        session = hook.state_path(event).stem
        capture.set_active(store, session, task)
        for _ in range(2):  # a primeira confere o card; a segunda nem o relê
            worker = threading.Thread(target=hook.run, args=(event,), daemon=True)
            with store.lock():
                worker.start()
                worker.join(15)
                waiting = worker.is_alive()
            worker.join(15)
            self.assertFalse(waiting, "o hook esperou a trava sem ter o que mudar")
        with patch.object(capture, "pending_return", side_effect=AssertionError("releu o card")), \
                patch.object(hook, "tasks_capture", side_effect=AssertionError("pediu a trava")):
            hook.run(event)
        tasks.edit(task, dict(coluna=tasks.first_column("concluido")))
        hook.run(event)
        state = capture._read(capture._session_file(store, session), {})
        self.assertEqual((state.get("ativa"), state.get("epico")), (None, epic))

    def test_finished_task_without_epic_does_not_wait_for_the_lock_and_returns_when_the_epic_appears(self):
        store, tasks = self.tasks()
        task = tasks.add("tarefa", "Solta", coluna="andamento")["id"]
        event = dict(self.event, hook_event_name="PostToolUse", tool_name="Bash", tool_input=dict(command="ls"))
        session = hook.state_path(event).stem
        capture.set_active(store, session, task)
        tasks.edit(task, dict(coluna=tasks.first_column("concluido")))
        with patch.object(hook, "tasks_capture", side_effect=AssertionError("pediu a trava")):
            hook.run(event)
        epic = tasks.add("tarefa", "Épico", nivel="epico", coluna="andamento")["id"]
        tasks.edit(task, dict(pai=epic))
        hook.run(event)
        self.assertEqual(capture._read(capture._session_file(store, session), {}).get("epico"), epic)


if __name__ == "__main__":
    unittest.main()
