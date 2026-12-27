"""Publicação automática da memória fora do hook (#817): o hook agenda; um processo próprio envia."""
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from memory_runtime import publish_worker
from memory_runtime.core import Vault
from memory_runtime.file_lock import file_lock
from memory_runtime.gitstore import apply_and_publish, git
from tasks_runtime.front_runner import _born
from test_tasks_store import GIT_ENV

ASSESSMENT = dict(verdict="add", reason="r", utility="u", application="a", evidence_status="e",
                  learning=dict(execution="automatic"))
# Remoto lento: o push espera no pre-receive para o teste agir durante o envio.
SLOW_PUSH = "#!/bin/sh\ntouch \"$MARK\"\nsleep %s\n"
WORKER_PID = """import os, pathlib, sys
if "publish-background" in sys.argv:
    pathlib.Path(__file__).with_name("envio.pid").write_text(str(os.getpid()), encoding="utf-8")
"""


class PublishWorkerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.settings = dict(GIT_ENV, HOME=str(self.home), USERPROFILE=str(self.home),
                             YABOOK_CONFIG=str(self.home / "config.json"), YABOOK_STATE=str(self.home / "sessions"),
                             YABOOK_QUEUE=str(self.home / "queue"), MARK=str(self.home / "push-iniciado"))
        env = patch.dict(os.environ, self.settings)
        env.start(); self.addCleanup(env.stop)
        self.remote = self.home / "remote.git"
        seed = Vault(self.home / "seed"); seed.bootstrap("demo")
        git(seed.root, "init", "-q", "-b", "main"); git(seed.root, "add", "-A"); git(seed.root, "commit", "-qm", "docs: base")
        git(self.home, "clone", "-q", "--bare", str(seed.root), str(self.remote))
        self.vault = self.clone("maquina")
        (self.home / "config.json").write_text(json.dumps(dict(memory_root=str(self.vault.root))), encoding="utf-8")

    def clone(self, name):
        git(self.home, "clone", "-q", str(self.remote), str(self.home / name))
        return Vault(self.home / name)

    def learn(self, vault, identifier):
        """Lote automático aplicado sem envio, como faz o hook ao esvaziar a fila do sandbox."""
        entry = dict(id=identifier, title="Registro " + identifier, scope=["Demo"], content="c " + identifier,
                     application="Investigar", state="hypothesis")
        proposal = vault.prepare([dict(collection="records", id=identifier, value=entry)], ASSESSMENT, "test")
        result = apply_and_publish(vault, proposal["id"], proposal["approval_hash"], automatic=True, publish_now=False)
        self.assertEqual(result["publication"]["status"], "scheduled")
        return identifier

    def remote_files(self):
        return git(self.remote, "ls-tree", "-r", "--name-only", "main").stdout.split()

    def wait(self, condition, seconds=30):
        limit = time.monotonic() + seconds
        while not condition() and time.monotonic() < limit:
            time.sleep(0.05)
        return condition()

    def slow_remote(self, seconds):
        hook = self.remote / "hooks" / "pre-receive"
        hook.write_text(SLOW_PUSH % seconds, encoding="utf-8")
        hook.chmod(0o755)

    def test_hook_only_schedules_and_never_commits(self):
        import yabook_hook as hook
        self.learn(self.vault, "R1")
        head = git(self.vault.root, "rev-parse", "HEAD").stdout
        event = dict(session_id="s", cwd=str(self.home), hook_event_name="Stop", last_assistant_message="ok")
        with patch("memory_runtime.publish_worker.launch") as launch:
            hook.run(event)
        self.assertEqual(git(self.vault.root, "rev-parse", "HEAD").stdout, head)
        self.assertIn("publish-background", launch.call_args.args[0])
        self.assertTrue(publish_worker.pending(self.vault))

    def test_killing_the_hook_during_the_push_does_not_interrupt_it(self):
        self.learn(self.vault, "R1")
        self.slow_remote(3)
        # O envio não é filho deste teste: ele anota o próprio número para o teste poder esperar o fim dele.
        (self.home / "sitecustomize.py").write_text(WORKER_PID, encoding="utf-8")
        os.environ["PYTHONPATH"] = str(self.home)  # o patch de os.environ do setUp desfaz
        event = dict(session_id="s", cwd=str(self.home), hook_event_name="Stop", last_assistant_message="ok")
        started = time.monotonic()
        process = subprocess.Popen([sys.executable, str(SCRIPTS / "yabook_hook.py")], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                   start_new_session=os.name != "nt")
        process.stdin.write(json.dumps(event)); process.stdin.close()
        self.assertTrue(self.wait(lambda: Path(os.environ["MARK"]).exists()), "o envio não começou")
        finished = self.wait(lambda: process.poll() is not None, 1.5)
        elapsed = time.monotonic() - started
        # O host encerra o hook com a árvore de processos ao esgotar o tempo.
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.wait(timeout=10)
        process.stdout.close(); process.stderr.close()
        self.assertTrue(finished, "o hook seguia rodando durante o push (%.1f s)" % elapsed)
        self.assertTrue(self.wait(lambda: "records/R1.json" in self.remote_files()), "o push foi interrompido")
        self.assertTrue(self.wait(lambda: not publish_worker.pending(self.vault)))
        # Depois do envio o processo ainda usa a pasta (resultado, trava e pedido); a limpeza só pode vir quando ele acabar.
        worker = int((self.home / "envio.pid").read_text(encoding="utf-8"))
        self.assertTrue(self.wait(lambda: _born(worker) is None), "o processo de envio não terminou")
        self.assertIn('"published"', (self.vault.local / publish_worker.RESULT).read_text(encoding="utf-8"))

    def test_failed_push_stays_pending_and_is_resumed(self):
        self.learn(self.vault, "R1")
        git(self.vault.root, "remote", "set-url", "origin", str(self.home / "ausente.git"))
        with patch.object(publish_worker, "RETRY_DELAYS", ()):
            publish_worker.work(self.vault.root)
        receipt = publish_worker.pending(self.vault)
        self.assertTrue(receipt["commit"])  # commit local feito; falta só o envio
        self.assertEqual(publish_worker.last_failure(self.vault), "pending_push")
        git(self.vault.root, "remote", "set-url", "origin", str(self.remote))
        with patch("memory_runtime.publish_worker.launch") as launch:
            self.assertEqual(publish_worker.schedule(self.vault.root), "pending_push")  # o aviso continua
        launch.assert_called_once()
        publish_worker.work(self.vault.root)
        self.assertIn("records/R1.json", self.remote_files())
        self.assertIsNone(publish_worker.pending(self.vault))
        self.assertIsNone(publish_worker.last_failure(self.vault))

    def test_remote_ahead_keeps_local_record_and_publishes_both(self):
        other = self.clone("outra")
        self.learn(other, "RB")
        publish_worker.work(other.root)
        self.learn(self.vault, "RA")
        publish_worker.work(self.vault.root)
        self.assertTrue({"records/RA.json", "records/RB.json"} <= set(self.remote_files()))
        self.assertTrue((self.vault.root / "records" / "RA.json").exists())
        self.assertIsNone(publish_worker.pending(self.vault))

    def test_second_worker_leaves_while_another_is_sending(self):
        self.learn(self.vault, "R1")
        self.vault.local.mkdir(exist_ok=True)
        with (self.vault.local / "publish-worker.lock").open("a+", encoding="utf-8") as stream, file_lock(stream):
            publish_worker.work(self.vault.root)
            self.assertTrue(publish_worker.pending(self.vault))
        self.assertNotIn("records/R1.json", self.remote_files())

    def command(self, identifier):
        """O `learn` do comando: commit na hora e só o envio em segundo plano, aqui sem abrir o processo."""
        from memory_runtime.learning import learn
        config = self.home / "config.json"
        config.write_text(json.dumps(dict(memory_root=str(self.vault.root), projects={str(self.home): ["Demo"]},
                                          learning=dict(mode="automatic"))), encoding="utf-8")
        payload = {"learning": {"source": "development", "conflicts": []},
                   "assessment": {k: v for k, v in ASSESSMENT.items() if k != "learning"},
                   "changes": [dict(collection="records", id=identifier, value=dict(
                       title="Registro " + identifier, kind="knowledge", scope=["Demo"], content="c " + identifier,
                       application="a", state="confirmed", evidence=[dict(type="code", ref="x", level="static")],
                       triggers=["sintoma " + identifier]))]}
        with patch("memory_runtime.publish_worker.launch") as launch:
            result = learn(self.vault, payload, "test", config, self.home, publish="background")
        self.assertEqual((result["status"], launch.call_count), ("memory_updated", 1))
        return result["publication"]

    def test_command_commits_and_leaves_only_the_push_pending(self):
        publication = self.command("R1")
        head = git(self.vault.root, "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(publication, dict(status="scheduled", commit=head))
        self.assertEqual(git(self.vault.root, "status", "--porcelain", "-uall").stdout, "")
        self.assertEqual(publish_worker.pending(self.vault)["commit"], head)
        self.assertNotIn("records/R1.json", self.remote_files())
        publish_worker.work(self.vault.root)
        self.assertEqual(git(self.remote, "rev-parse", "main").stdout.strip(), head)
        self.assertIsNone(publish_worker.pending(self.vault))

    def test_next_command_does_not_wait_for_the_previous_push(self):
        first = self.command("R1")
        git(self.vault.root, "remote", "set-url", "origin", str(self.home / "ausente.git"))
        with patch.object(publish_worker, "RETRY_DELAYS", ()):
            publish_worker.work(self.vault.root)
        second = self.command("R2")  # sem rede: grava, faz o commit e mostra que o envio anterior falhou
        self.assertEqual((second["status"], second["falha"]), ("scheduled", "pending_push"))
        self.assertNotEqual(first["commit"], second["commit"])
        git(self.vault.root, "remote", "set-url", "origin", str(self.remote))
        publish_worker.work(self.vault.root)
        self.assertTrue({"records/R1.json", "records/R2.json"} <= set(self.remote_files()))
        self.assertIsNone(publish_worker.pending(self.vault))

    def manual(self, identifier):
        entry = dict(id=identifier, title="Registro " + identifier, scope=["Demo"], content="c " + identifier,
                     application="a", state="hypothesis")
        proposal = self.vault.prepare([dict(collection="records", id=identifier, value=entry)],
                                      {k: v for k, v in ASSESSMENT.items() if k != "learning"}, "test")
        return apply_and_publish(self.vault, proposal["id"], proposal["approval_hash"])["publication"]

    def test_manual_command_right_after_a_learn_carries_both(self):
        self.command("R1")
        self.assertEqual(self.manual("R2")["status"], "published")
        self.learn(self.vault, "R3")  # o do hook, ainda sem commit, também não barra
        self.assertEqual(self.manual("R4")["status"], "published")
        self.assertTrue({"records/R%d.json" % i for i in (1, 2, 3, 4)} <= set(self.remote_files()))
        self.assertIsNone(publish_worker.pending(self.vault))

    def test_receipt_cleared_by_another_process_stays_automatic(self):
        from memory_runtime import gitstore
        real = gitstore.publish
        def raced(vault, *args, **options):
            if args:  # outro processo fez commit e envio entre o apply e o publish
                real(vault)
                git(self.vault.root, "remote", "set-url", "origin", str(self.home / "ausente.git"))
            return real(vault, *args, **options)
        with patch.object(gitstore, "publish", raced):
            self.command("R1")
        self.assertTrue(publish_worker.pending(self.vault)["automatic"])

    def test_command_refuses_when_someone_else_committed_after_the_pending_one(self):
        self.command("R1")
        git(self.vault.root, "remote", "set-url", "origin", str(self.home / "ausente.git"))
        git(self.vault.root, "commit", "-q", "--allow-empty", "-m", "docs: alheio")
        with self.assertRaisesRegex(ValueError, "pendente"):
            self.command("R2")
        self.assertFalse((self.vault.root / "records/R2.json").exists())

    def test_notice_reaches_the_same_folder_written_in_another_way(self):
        from memory_runtime import queue
        folder = Path(os.environ["YABOOK_QUEUE"])
        folder.mkdir(mode=0o700)
        (folder / "results.jsonl").write_text(json.dumps(dict(status="failed", workspace=self.home.as_posix())) + "\n", encoding="utf-8")
        self.assertEqual(len(queue.pending_notices(str(self.home))), 1)

    def test_time_limit_holds_with_a_grandchild_alive(self):
        from memory_runtime.gitstore import run
        child = "import time; time.sleep(20)"
        parent = "import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', %r]); open(sys.argv[1], 'w').write(str(p.pid)); " % child
        mark = self.home / "neto.pid"
        started = time.monotonic()
        with self.assertRaisesRegex(ValueError, "Tempo esgotado"):
            run(sys.executable, "-c", parent + "p.wait()", str(mark), timeout=3)
        self.assertLess(time.monotonic() - started, 15)
        self.assertTrue(self.wait(lambda: _born(int(mark.read_text())) is None, 5), "o neto ficou vivo")

    def test_queue_applied_by_the_hook_does_not_commit(self):
        from memory_runtime.queue import apply_queue, enqueue
        config = self.home / "config.json"
        config.write_text(json.dumps(dict(memory_root=str(self.vault.root), projects={str(self.home): ["Demo"]},
                                          learning=dict(mode="automatic"))), encoding="utf-8")
        payload = {"learning": {"source": "development", "conflicts": []},
                   "assessment": {k: v for k, v in ASSESSMENT.items() if k != "learning"},
                   "changes": [dict(collection="records", id="RQ", value=dict(
                       title="T", kind="knowledge", scope=["Demo"], content="c", application="a", state="confirmed",
                       evidence=[dict(type="code", ref="x", level="static")], triggers=["dado não aparece"]))]}
        enqueue(self.vault.root, payload, "test", config, self.home)
        head = git(self.vault.root, "rev-parse", "HEAD").stdout
        results = apply_queue(config)
        self.assertEqual([(r["status"], r.get("publication", r)["status"]) for r in results],
                         [("memory_updated", "scheduled")], results)
        self.assertEqual(git(self.vault.root, "rev-parse", "HEAD").stdout, head)
        self.assertTrue(publish_worker.pending(self.vault))


if __name__ == "__main__":
    unittest.main()
