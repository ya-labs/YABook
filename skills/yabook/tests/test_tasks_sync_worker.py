import contextlib
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import yabook_hook as hook
from tasks_runtime import agents, calibration, commands, decisions, events, flow, issueflow, reminders, remote, sync_data, sync_worker
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, atomic_write, scaffold
from test_tasks_store import GIT_ENV


class SyncWorkerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.local = self.root / "local"
        scaffold(self.root)
        self.store = TaskStore(self.root)
        atomic_write(self.local / sync_worker.REQUEST, "primeiro")

    def test_retry_preserves_pending_state_and_confirms_only_after_success(self):
        seen = []

        def sync(root, *, repository, confidential=None):
            seen.append(sync_worker.status(self.store))
            if len(seen) == 1:
                raise ValueError("offline")

        with patch.object(sync_worker, "sync", side_effect=sync), patch.object(sync_worker.time, "sleep") as sleep:
            sync_worker.work(self.store, "owner/tasks")
        self.assertEqual(seen, ["sincronizando", "sincronizando"])
        sleep.assert_any_call(sync_worker.RETRY_DELAYS[0])
        self.assertEqual(sync_worker.status(self.store), "sincronizado")

    def test_file_in_use_does_not_leave_the_worker_stuck_as_syncing(self):
        real, denied = os.replace, []

        def replace(source, target):
            if Path(target).name == sync_worker.RESULT and "sincronizado" in Path(source).read_text(encoding="utf-8") \
                    and not denied:
                denied.append(target)
                raise PermissionError(13, "Acesso negado")
            real(source, target)

        with patch.object(sync_worker, "sync"), patch.object(sync_worker.time, "sleep"), \
                patch("tasks_runtime.store.os.replace", replace):
            sync_worker.work(self.store, "owner/tasks")
        self.assertEqual(sync_worker.status(self.store), "sincronizado")

    def test_simultaneous_events_get_different_ids(self):
        real, together = events._new_id, threading.Barrier(2)

        def new_id(*args):
            value = real(*args)
            with contextlib.suppress(threading.BrokenBarrierError):  # com trava, o segundo só chega depois
                together.wait(0.3)
            return value

        with patch.object(events, "_new_id", new_id):
            writers = [threading.Thread(target=events.record, args=(self.root, "casa", "quadro", "x")) for _ in range(2)]
            for writer in writers:
                writer.start()
            for writer in writers:
                writer.join(10)
        self.assertEqual(len({row["id"] for row in events.read_all(self.root)}), 2)

    def test_conflict_waits_for_new_request(self):
        with patch.object(sync_worker, "sync", side_effect=sync_worker.SyncConflict("conflito")) as sync:
            with patch.object(sync_worker.time, "sleep"):
                sync_worker.work(self.store, "owner/tasks")
                sync_worker.work(self.store, "owner/tasks")
            sync.assert_called_once()
        self.assertEqual(sync_worker.status(self.store), "revisao")

    def test_two_clones_share_edit_without_sending_local_files(self):
        def git(directory, *args):
            subprocess.run(["git", "-C", str(directory), *args], check=True, capture_output=True)

        remote = self.root / "remote"
        home = self.root / "home"
        work = self.root / "work"
        git(self.root, "init", "-q", "--bare", "--initial-branch=main", str(remote))
        git(self.root, "clone", "-q", str(remote), str(home))
        git(home, "config", "user.name", "Teste")
        git(home, "config", "user.email", "teste@example.invalid")
        scaffold(home)
        (home / "card.md").write_text("original\n", encoding="utf-8")
        git(home, "add", ".")
        git(home, "commit", "-qm", "original")
        git(home, "push", "-u", "origin", "main")
        git(self.root, "clone", "-q", str(remote), str(work))
        (home / "card.md").write_text("salvo em casa\n", encoding="utf-8")
        atomic_write(home / "local" / "rascunho", "apenas local")
        for root in (home, work):
            atomic_write(root / "local" / sync_worker.REQUEST, "pedido")
            with patch("tasks_runtime.remote.url", return_value=str(remote)), patch.object(sync_worker.time, "sleep"):
                sync_worker.work(TaskStore(root), "owner/tasks")
            self.assertEqual(sync_worker.status(TaskStore(root)), "sincronizado")
        self.assertEqual((work / "card.md").read_text(encoding="utf-8"), "salvo em casa\n")
        self.assertFalse((work / "local" / "rascunho").exists())

        git(work, "config", "user.name", "Teste")
        git(work, "config", "user.email", "teste@example.invalid")
        (home / "card.md").write_text("nova edição em casa\n", encoding="utf-8")
        (work / "card.md").write_text("edição concorrente no trabalho\n", encoding="utf-8")
        for root in (home, work):
            atomic_write(root / "local" / sync_worker.REQUEST, "segundo")
            with patch("tasks_runtime.remote.url", return_value=str(remote)), patch.object(sync_worker.time, "sleep"):
                sync_worker.work(TaskStore(root), "owner/tasks")
        self.assertEqual(sync_worker.status(TaskStore(work)), "revisao")
        atomic_write(work / "local" / sync_worker.PENDING, "0")
        self.assertIn("conflito para revisar em card.md", sync_worker.overdue(TaskStore(work)))
        self.assertEqual((work / "card.md").read_text(encoding="utf-8"), "edição concorrente no trabalho\n")
        self.assertFalse((work / ".git" / "rebase-merge").exists())

    def test_two_clones_discard_decisions_at_the_same_time_without_conflict(self):
        def git(directory, *args):
            subprocess.run(["git", "-C", str(directory), *args], check=True, capture_output=True)

        remote, home, work = (self.root / name for name in ("remote", "home", "work"))
        same, own = "a" * 16, dict(casa="b" * 16, trabalho="c" * 16)
        git(self.root, "init", "-q", "--bare", "--initial-branch=main", str(remote))
        git(self.root, "clone", "-q", str(remote), str(home))
        scaffold(home)
        for root in (home, work):
            if root == work:
                git(self.root, "clone", "-q", str(remote), str(work))
            git(root, "config", "user.name", "Teste")
            git(root, "config", "user.email", "teste@example.invalid")
            if root == home:
                git(home, "add", ".")
                git(home, "commit", "-qm", "original")
                git(home, "push", "-u", "origin", "main")

        def together(mark, **keys):
            for root, machine in ((home, "casa"), (work, "trabalho")):  # os dois marcam antes de qualquer um sincronizar
                decisions.handle(TaskStore(root), dict(chaves=keys[machine], marca=mark), machine=machine)
            for root in (home, work, home):
                atomic_write(root / "local" / sync_worker.REQUEST, os.urandom(4).hex())
                with patch("tasks_runtime.remote.url", return_value=str(remote)), patch.object(sync_worker.time, "sleep"):
                    sync_worker.work(TaskStore(root), "owner/tasks")
                self.assertEqual(sync_worker.status(TaskStore(root)), "sincronizado")
            found = [set(decisions.discarded(TaskStore(root))) for root in (home, work)]
            self.assertEqual(found[0], found[1])
            return found[0]

        self.assertEqual(together("descartada", casa=[same, own["casa"]], trabalho=[same, own["trabalho"]]), {same, *own.values()})
        self.assertEqual(together(None, casa=[same], trabalho=[same]), set(own.values()))

    def test_session_start_does_not_wait_for_the_check(self):
        order = []
        with patch.dict(os.environ, YABOOK_CONFIG=str(self.root / "config.json"), YABOOK_STATE=str(self.root / "estado")), \
                patch.object(hook, "spawn_background", side_effect=lambda args, **options: order.append(args[-1])), \
                patch.object(hook, "tasks_capture", side_effect=lambda name, *args: order.append(name) or ""):
            hook.write_json(hook.config_path(), dict(tasks=dict(root=str(self.root), machine="casa")))
            hook.run(dict(hook_event_name="SessionStart", session_id="s", cwd=str(self.root), source="startup"))
        self.assertLess(order.index("session_start"), order.index("--tasks-reconcile-merges"))


class MergeCardTest(unittest.TestCase):
    """Regras da junção do card, sem Git."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        scaffold(tmp.name)
        self.store = TaskStore(tmp.name)

    def card(self, hour="10:00", log=(), text="", **fields):
        data = dict(dict(id="issue-agenda", numero=1, tipo="issue", titulo="Agenda", coluna="backlog", ordem=1,
                         atualizada="2026-12-21T%s:00-03:00" % hour), **fields)
        lines = "".join("- 2026-12-21 %s — %s\n" % entry for entry in log)
        return self.store.render(data, text + ("\n\n## Registro\n\n" + lines if log else ""))

    def merge(self, *versions):
        return sync_data._merge_card(self.store, *versions)

    def test_different_fields_and_log_entries_are_joined_by_time(self):
        first, late, early = ("09:00", "Criada."), ("15:00", "Fim.\ncom detalhe"), ("14:00", "Meio.")
        base = self.card(log=[first], proximo_passo="Antes")
        ours = self.card("15:00", [first, late], coluna="concluido", ordem=9, motivo_conclusao="entregue")
        theirs = self.card("14:00", [first, early], proximo_passo="Antes", coluna="concluido", ordem=7,
                           motivo_conclusao="entregue", memorias=["kn-a"])
        expected = self.card("15:00", [first, early, late], coluna="concluido", ordem=9, motivo_conclusao="entregue",
                             memorias=["kn-a"])
        self.assertEqual(self.merge(base, ours, theirs), expected)
        self.assertEqual(self.merge(base, theirs, ours), expected)

    def test_conversations_of_both_machines_are_joined(self):
        """A lista é escrita sozinha a cada entrega: não é escolha da pessoa e não pode parar a sincronização."""
        def talk(name, hour):
            return dict(provedor="claude", conversa=name * 8, em="2026-12-21T%s:00-03:00" % hour)
        ours, theirs = [talk("a", "09:00"), talk("b", "11:00")], [talk("b", "10:00"), talk("c", "10:30")]
        versions = self.card(), self.card("11:00", conversas=ours), self.card("10:30", conversas=theirs)
        expected = self.card("11:00", conversas=[talk("a", "09:00"), talk("c", "10:30"), talk("b", "11:00")])
        self.assertEqual(self.merge(*versions), expected)
        self.assertEqual(self.merge(versions[0], versions[2], versions[1]), expected)

    def test_unicode_line_separator_is_kept_as_text(self):
        entry, row = "um\u2028dois", json.dumps(dict(id="a", texto="um\u2028dois"), ensure_ascii=False) + "\n"
        merged = self.merge(self.card(), self.card(log=[("09:00", entry)]), self.card(log=[("10:00", "Outra.")]))
        self.assertIn(entry, merged)
        self.assertEqual(sync_data._merge_rows("", row, '{"id": "b"}\n'), row + '{"id": "b"}\n')

    def test_contradiction_or_rewritten_log_is_left_to_the_person(self):
        first = ("09:00", "Texto a remover.")
        base = self.card(log=[first], text="Contexto", proximo_passo="Antes")
        added = self.card(log=[first, ("11:00", "Nova.")], text="Contexto", proximo_passo="Antes")
        cases = dict(
            campo=(self.card(proximo_passo="A", log=[first]), self.card(proximo_passo="B", log=[first])),
            removido=(self.card(log=[first]), self.card(proximo_passo="B", log=[first])),
            coluna=(self.card(coluna="testes", log=[first]), self.card(coluna="concluido", log=[first])),
            texto=(self.card(text="A", log=[first]), self.card(text="B", log=[first])),
            registro=(added, self.card(log=[("09:00", "Removido.")], text="Contexto", proximo_passo="Antes")))
        for name, (ours, theirs) in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                self.merge(base, ours, theirs)


class TwoMachinesTest(unittest.TestCase):
    """Casa e trabalho com a mesma base e um remoto local, sem rede (#957)."""

    CARD = "issue-agenda"
    REF = "org/app#12"
    REMOTE = "../remoto"

    @classmethod
    def setUpClass(cls):
        """Monta os dois clones uma vez; cada teste usa uma cópia, com o remoto em caminho relativo."""
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        env = patch.dict(os.environ, GIT_ENV)
        env.start()
        cls.addClassCleanup(env.stop)
        cls.model = Path(tmp.name) / "modelo"
        home = cls.model / "casa"
        scaffold(home)
        cls.tasks(home).add("issue", "Agenda", issue=[cls.REF], size=2)
        cls.save_flow(home, "2026-12-18", [1], ["a"])
        cls.git(cls.model, "init", "-q", "--bare", "-b", "main", "remoto")
        cls.git(home, "init", "-q", "-b", "main")
        cls.git(home, "remote", "add", "origin", cls.REMOTE)
        cls.git(home, "add", "-A")
        cls.git(home, "commit", "-qm", "inicio")
        cls.git(home, "push", "-q", "-u", "origin", "main")
        shutil.copytree(home, cls.model / "trabalho")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "base"
        shutil.copytree(self.model, self.base)
        self.home, self.work, self.remote = (self.base / name for name in ("casa", "trabalho", "remoto"))
        for item in (patch.dict(os.environ, YABOOK_CONFIG=str(self.base / "config.json")),
                     patch("tasks_runtime.remote.url", return_value=self.REMOTE)):
            item.start()
            self.addCleanup(item.stop)

    @staticmethod
    def git(directory, *args):
        return subprocess.run(["git", "-C", str(directory), *args], check=True, capture_output=True, text=True,
                              encoding="utf-8").stdout

    @staticmethod
    def cfg(root):
        return dict(root=str(root), machine=Path(root).name, repository="org/tarefas")

    @staticmethod
    def tasks(root):
        return Tasks(TaskStore(root), TwoMachinesTest.cfg(root))

    def card(self, root):
        return TaskStore(root).get(self.CARD)

    @staticmethod
    def save_flow(root, day, prs, commits):
        atomic_write(root / "metricas" / "fluxo.json", json.dumps(dict(atualizado=day, repos={"org/app": dict(
            consultado=day, prs=[dict(numero=n, mergeado=day, issues=[]) for n in prs],
            diretos=[dict(oid=oid, data=day) for oid in commits])}), indent=1))

    def sync(self, root):
        return commands.sync(root, repository="org/tarefas")

    def conclude(self, root, hour):
        with patch("tasks_runtime.store.now", return_value="2026-12-21T%s:00-03:00" % hour):
            issueflow.advance(TaskStore(root), self.cfg(root), self.REF, "integrado", pr="#42", relatorio="Entregue.",
                              automatic=True)

    def test_both_machines_conclude_the_same_card(self):
        self.tasks(self.work).add("issue", "Outra", issue=["org/app#13"], coluna="concluido")  # muda a posição calculada
        self.tasks(self.work).edit(self.CARD, append="Correção feita no trabalho.")
        self.conclude(self.work, "14:21")
        self.tasks(self.work).edit(self.CARD, dict(proximo_passo="Atualizar o plugin"))
        self.save_flow(self.work, "2026-12-21", [1, 2, 3], ["a", "b"])
        self.sync(self.work)
        self.conclude(self.home, "15:29")
        self.save_flow(self.home, "2026-12-20", [1, 2, 4], ["a", "c"])
        self.git(self.home, "add", "-A")
        self.git(self.home, "commit", "-qm", "conclusão em casa")  # commits acumulados de tentativas anteriores
        self.tasks(self.home).edit(self.CARD, append="Conferido em casa.")
        self.sync(self.home)
        self.git(self.work, "pull", "-q", "--ff-only")
        merged = self.card(self.home)
        self.assertEqual(merged, self.card(self.work))
        self.assertEqual((merged["data"]["coluna"], merged["data"]["proximo_passo"], merged["data"]["relatorio_conclusao"]),
                         ("concluido", "Atualizar o plugin", "Entregue."))
        for text in ("Correção feita no trabalho.", "Conferido em casa."):
            self.assertEqual(merged["body"].count(text), 1)
        repo = flow.load(self.work)["repos"]["org/app"]
        self.assertEqual([row["numero"] for row in repo["prs"]], [1, 2, 3, 4])
        self.assertEqual(sorted(row["oid"] for row in repo["diretos"]), ["a", "b", "c"])
        self.assertEqual(repo["consultado"], "2026-12-20")  # a próxima busca cobre o que só um lado consultou

    def test_same_field_with_different_values_waits_for_the_person(self):
        self.tasks(self.work).edit(self.CARD, dict(proximo_passo="Publicar"))
        self.sync(self.work)
        self.tasks(self.home).edit(self.CARD, dict(proximo_passo="Testar"))
        name = "tarefas/%s.md" % self.CARD
        with self.assertRaises(commands.SyncConflict) as raised:
            self.sync(self.home)
        self.assertEqual((raised.exception.code, raised.exception.files), ("conflito", [name]))
        self.assertIn(name, str(raised.exception))
        self.assertNotIn("Testar", str(raised.exception))
        self.assertEqual(self.card(self.home)["data"]["proximo_passo"], "Testar")
        self.assertIn("Publicar", self.git(self.home, "show", "origin/main:" + name))
        self.assertFalse((self.home / ".git" / "rebase-merge").exists())

    def test_manual_sync_conflict_blocks_the_check_and_keeps_files_whole(self):
        self.save_flow(self.work, "2026-12-21", [1, 2], ["a"])
        self.sync(self.work)
        self.save_flow(self.home, "2026-12-20", [1, 4], ["a"])  # ainda sem commit
        before = flow.load(self.home)
        manual = dict(self.cfg(self.home), sync_automatico=False)
        for _ in range(2):  # a segunda conferência também encontra o conflito
            self.assertFalse(sync_worker.receive(TaskStore(self.home), manual))
            self.assertEqual(flow.load(self.home), before)
        self.assertEqual(self.git(self.home, "stash", "list"), "")
        self.sync(self.home)  # a sincronização manual junta os dois lados
        self.assertEqual([row["numero"] for row in flow.load(self.home)["repos"]["org/app"]["prs"]], [1, 2, 4])
        self.git(self.home, "checkout", "-q", "--detach")  # como fica durante um rebase parado
        self.assertFalse(sync_worker.receive(TaskStore(self.home), manual))

    def reconcile(self, root):
        hook.write_json(hook.config_path(), dict(tasks=self.cfg(root)))
        for name in ("merge-check", "cards-check"):
            (root / "local" / name).unlink(missing_ok=True)
        pr = dict(number=42, url="https://github.com/org/app/pull/42", title="Agenda", body="", mergedAt="2999-01-01T00:00:00Z")
        facts = {self.REF: dict(merged=pr)}
        with patch.object(issueflow, "_facts", side_effect=lambda refs: facts) as asked, \
                patch.object(sync_worker, "launch"), patch.object(hook, "tasks_missing_cards") as cards, \
                patch.object(flow, "refresh") as refresh:
            hook.tasks_reconcile_merges()
        return asked.called, cards.called, refresh.called

    def test_late_machine_only_checks_after_receiving(self):
        self.conclude(self.work, "14:21")
        self.sync(self.work)
        before = self.card(self.home)
        away = self.remote.rename(self.base / "fora")
        self.assertEqual(self.reconcile(self.home), (False, False, False))  # sem rede, nada é gravado
        self.assertEqual(self.card(self.home), before)
        away.rename(self.remote)
        self.assertEqual(self.reconcile(self.home), (False, True, True))  # o card já chegou concluído
        self.assertEqual(self.card(self.home), self.card(self.work))
        self.assertEqual(self.git(self.home, "status", "--porcelain", "-b").strip(), "## main...origin/main")

    def write_during_sync(self, write):
        """Outro processo grava no meio da sincronização; com trava, a gravação espera ela terminar."""
        writer = threading.Thread(target=write)
        writer.start()
        self.addCleanup(writer.join, 10)
        writer.join(0.3)
        return writer

    def test_reminder_created_during_the_join_is_kept(self):
        reminders.create(self.home, "casa", "Antigo", "maquina:casa")
        self.sync(self.home)
        self.tasks(self.work).edit(self.CARD, append="Do trabalho.")
        self.sync(self.work)
        self.tasks(self.home).edit(self.CARD, append="De casa.")
        real, writers = sync_data.merge_conflicts, []

        def merge(root, git):
            result = real(root, git)
            if not writers:
                writers.append(self.write_during_sync(
                    lambda: reminders.create(self.home, "casa", "Novo", "maquina:casa")))
            return result

        with patch.object(sync_data, "merge_conflicts", merge), contextlib.suppress(commands.SyncConflict):
            self.sync(self.home)
        writers[0].join(10)
        self.assertEqual(sorted(item["texto"] for item in reminders.pending(self.home)), ["Antigo", "Novo"])

    def interfere(self, when, action):
        """Sincroniza com conflito no card; `action` roda uma vez, logo antes ou depois do Git que `when` aponta."""
        self.tasks(self.work).edit(self.CARD, dict(proximo_passo="Publicar"))
        self.sync(self.work)
        self.tasks(self.home).edit(self.CARD, dict(proximo_passo="Testar"))
        real, done = remote.git, []

        def git(root, *args, **options):
            if when == "antes" and "rebase" in args and not done:
                done.append(action())
            result = real(root, *args, **options)
            if when in args and not done:
                done.append(action())
            return result

        with patch.object(remote, "git", git), self.assertRaises(commands.SyncConflict) as raised:
            self.sync(self.home)
        return raised.exception

    def check_rebase_of_another_person(self, when):
        page = self.home / "tarefas" / (self.CARD + ".md")

        def start():
            subprocess.run(["git", "-C", str(self.home), "rebase", "-q", "origin/main"], capture_output=True)
            page.write_text("resolvido por outra pessoa", encoding="utf-8")

        self.assertIn("integração Git em andamento", str(self.interfere(when, start)))
        self.assertEqual(page.read_text(encoding="utf-8"), "resolvido por outra pessoa")
        self.assertTrue((self.home / ".git/rebase-merge").is_dir())

    def test_rebase_started_by_another_person_during_the_fetch_is_kept(self):
        self.check_rebase_of_another_person("fetch")

    def test_rebase_started_by_another_person_right_before_ours_is_kept(self):
        self.check_rebase_of_another_person("antes")

    def test_page_edited_while_our_rebase_is_stopped_is_kept(self):
        page = self.home / "quadro.yml"

        def edit():
            page.write_text(page.read_text(encoding="utf-8") + "# editado no meio\n", encoding="utf-8")

        self.assertIn("nada foi desfeito", str(self.interfere("rebase", edit)))
        self.assertIn("# editado no meio", page.read_text(encoding="utf-8"))

    def test_commit_made_while_our_rebase_is_stopped_is_kept(self):
        def commit():
            (self.home / "nota.md").write_text("de outra pessoa", encoding="utf-8")
            self.git(self.home, "add", "nota.md")
            self.git(self.home, "checkout", "-q", "--ours", "--", "tarefas")
            self.git(self.home, "add", "tarefas")
            self.git(self.home, "commit", "-qm", "nota de outra pessoa")

        self.assertIn("nada foi desfeito", str(self.interfere("rebase", commit)))
        self.assertTrue((self.home / "nota.md").is_file())

    def check_guidance_is_repeated(self, first, page, text):
        """Da segunda chamada em diante a pessoa lê a mesma orientação, e o que foi gravado no meio continua lá."""
        messages = [str(first)]
        for _ in range(2):
            with self.assertRaises(commands.SyncConflict) as raised:
                self.sync(self.home)
            messages.append(str(raised.exception))
        for message in messages:
            self.assertIn("integração Git em andamento", message)
            self.assertLess(message.index("guarde uma cópia"), message.index("--abort"))
        self.assertIn(text, page.read_text(encoding="utf-8"))

    def test_guidance_is_repeated_after_an_edit_in_the_middle(self):
        page = self.home / "quadro.yml"
        first = self.interfere("rebase", lambda: page.write_text("editado no meio", encoding="utf-8"))
        self.check_guidance_is_repeated(first, page, "editado no meio")

    def test_guidance_is_repeated_with_the_lock_of_a_dead_git(self):
        first = self.interfere("rebase", (self.home / ".git/index.lock").touch)  # o `--abort` não consegue rodar
        self.check_guidance_is_repeated(first, self.home / ".git/rebase-merge/head-name", "refs/heads/main")

    def test_guidance_is_repeated_after_a_hook_writes_without_conflict(self):
        events.record(self.home, "casa", "agente", "antigo")
        self.sync(self.home)
        self.tasks(self.work).edit(self.CARD, append="Do trabalho.")
        self.sync(self.work)
        events.record(self.home, "casa", "agente", "daqui")
        real = remote.git

        def git(root, *args, **options):
            if "rebase" not in args or "--abort" in args:
                return real(root, *args, **options)
            real(root, *args, "--exec", "false", **options)  # sem conflito: o rebase só não terminou
            events.record(self.home, "casa", "agente", "do hook")
            raise ValueError("Tempo esgotado em git")

        with patch.object(remote, "git", git), self.assertRaises(commands.SyncConflict) as raised:
            self.sync(self.home)
        page, = (path for path in (self.home / "eventos").rglob("*.jsonl") if "do hook" in path.read_text(encoding="utf-8"))
        self.check_guidance_is_repeated(raised.exception, page, "do hook")

    def test_event_recorded_before_the_rebase_does_not_ask_for_review(self):
        events.record(self.home, "casa", "agente", "antigo")
        self.sync(self.home)
        self.tasks(self.work).edit(self.CARD, append="Do trabalho.")
        self.sync(self.work)
        real, writers = remote.git, []

        def git(root, *args, **options):
            result = real(root, *args, **options)
            if args[:1] == ("fetch",):
                writers.append(self.write_during_sync(lambda: events.record(self.home, "casa", "agente", "novo")))
            return result

        atomic_write(self.home / "local" / sync_worker.REQUEST, "pedido")
        with patch.object(remote, "git", git), patch.object(sync_worker.time, "sleep"):
            sync_worker.work(TaskStore(self.home), "org/tarefas")
        writers[0].join(10)
        self.assertEqual(sync_worker.status(TaskStore(self.home)), "sincronizado")
        self.assertIn("novo", [row["acao"] for row in events.read_all(self.home)])

    def test_write_without_the_lock_during_the_sync_is_retried(self):
        """O hook grava sem a trava quando a rede passa de 8 s; a pasta suja não é conflito para a pessoa."""
        events.record(self.home, "casa", "agente", "antigo")
        self.sync(self.home)
        self.tasks(self.work).edit(self.CARD, append="Do trabalho.")
        self.sync(self.work)
        real, written = remote.git, []

        def git(root, *args, **options):
            result = real(root, *args, **options)
            if args[:1] == ("fetch",) and not written:
                written.append(events.record(self.home, "casa", "agente", "novo"))  # mesma thread: a trava é reentrante
            return result

        atomic_write(self.home / "local" / sync_worker.REQUEST, "pedido")
        with patch.object(remote, "git", git), patch.object(sync_worker.time, "sleep"):
            sync_worker.work(TaskStore(self.home), "org/tarefas")
        self.assertEqual(sync_worker.status(TaskStore(self.home)), "sincronizado")
        self.assertIn("novo", [row["acao"] for row in events.read_all(self.home)])

    def test_agent_used_on_both_machines_is_joined(self):
        agents.create(TaskStore(self.home), "claude", "casa", "c1", self.CARD)
        self.sync(self.home)
        self.sync(self.work)
        agents.bind(TaskStore(self.work), "$1", "codex", "trabalho", "c2")
        self.sync(self.work)
        later = datetime.datetime.now().astimezone() + datetime.timedelta(minutes=5)
        agents.ensure(TaskStore(self.home), "claude", "casa", "c1", self.CARD, later)
        self.sync(self.home)
        chats = {chat["conversa"]: chat["ultimo"] for chat in agents.get(TaskStore(self.home), 1)["chats"]}
        self.assertEqual(sorted(chats), ["c1", "c2"])
        self.assertEqual(chats["c1"], later.isoformat(timespec="seconds"))

    def test_size_rules_calculated_on_both_machines_are_joined(self):
        for root, median in ((self.work, 60), (self.home, 75)):
            rule = {"3": dict(sugerido=2, mediana_min=median, amostra=10, dentro=1)}
            with patch.object(calibration, "by_size", return_value=rule):
                calibration.size_rules(TaskStore(root), rows=[])
            self.sync(root)
        saved = json.loads((self.home / "calibracao" / "por-size" / "regras.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(item["regras"]["3"]["mediana_min"] for item in saved["historico"] if item["regras"]), [60, 75])

    def test_flow_received_during_the_query_is_kept(self):
        page, today = dict(nodes=[], pageInfo=dict(hasNextPage=False)), datetime.date.today().isoformat()

        def query(text, **variables):  # enquanto a rede responde, a sincronização traz o retrato da outra máquina
            received = flow.load(self.home)
            received["repos"]["org/outro"] = dict(consultado=today, prs=[], diretos=[dict(oid="z", data=today)])
            atomic_write(self.home / "metricas" / "fluxo.json", json.dumps(received))
            if "history" in text:
                return dict(repository=dict(nameWithOwner="org/app", defaultBranchRef=dict(target=dict(history=page))))
            return dict(search=page)

        flow.refresh(TaskStore(self.home), query=query)
        repos = flow.load(self.home)["repos"]
        self.assertIn("org/outro", repos)
        self.assertEqual(repos["org/app"]["consultado"], today)
