import contextlib
import errno
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from memory_runtime.core import Vault, write_json
from memory_runtime.learning import learn
from memory_runtime.sandbox import codex_blocks, read_codex_sandbox
import yabook_hook as hook

try:
    import tomllib
except ImportError:  # Python 3.10
    tomllib = None


@contextlib.contextmanager
def read_only(vault):
    """Base somente leitura como no sandbox: chmod no POSIX; no Windows, chmod não protege diretório."""
    if os.name != "nt":
        vault.local.chmod(0o555)
        try:
            yield
        finally:
            vault.local.chmod(0o755)
        return
    original = Vault.prepare

    def prepare(self, *args, dry_run=False, **kwargs):
        if not dry_run:
            raise PermissionError(errno.EACCES, "somente leitura", str(self.local))
        return original(self, *args, dry_run=dry_run, **kwargs)

    with patch.object(Vault, "prepare", prepare):
        yield


class SandboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.toml = self.root / "config.toml"
        env = patch.dict(os.environ, YABOOK_QUEUE=str(self.root / "queue"))
        env.start(); self.addCleanup(env.stop)

    def test_reads_writable_roots_and_permission_profiles(self):
        self.toml.write_text('model = "x"\n[plugins."a"]\nenabled = true\n\n[sandbox_workspace_write]\n'
                             'writable_roots = [\n  "/data/memory",\n  "~/outro",\n]\n', encoding="utf-8")
        settings = read_codex_sandbox(self.toml)
        self.assertEqual(settings, dict(default_permissions=False, writable_roots=["/data/memory", "~/outro"]))
        self.assertIsNone(codex_blocks("/data/memory/sub", settings))
        blocked = codex_blocks("/data/outra-base", settings)
        expected = str(Path("/data/outra-base").resolve())  # no Windows ganha unidade e barra invertida
        self.assertIn("writable_roots = [" + json.dumps(expected) + "]", blocked["suggestion"])
        if tomllib:  # a sugestão precisa ser TOML válido para colar no config.toml
            parsed = tomllib.loads(blocked["suggestion"])
            self.assertEqual(parsed["sandbox_workspace_write"]["writable_roots"], [expected])
        self.toml.write_text('default_permissions = "dev"\n[permissions.dev]\nextends = ":workspace"\n', encoding="utf-8")
        self.assertIn("perfil", codex_blocks("/data/memory", read_codex_sandbox(self.toml))["suggestion"])
        self.assertIsNone(read_codex_sandbox(self.root / "ausente.toml"))

    def test_learn_queues_and_hook_applies_outside_sandbox(self):
        from memory_runtime.queue import apply_queue, pending_notices
        vault, config, payload = self.read_only_setup()
        with read_only(vault):
            result = learn(vault, payload, "test", config, self.root)
        self.assertEqual((result["status"], result["changed"]), ("queued", False))
        self.assertEqual(vault.snapshot()["records"], {})
        applied = apply_queue(config)
        self.assertEqual([r["status"] for r in applied], ["memory_updated"])
        self.assertIn("R", vault.snapshot()["records"])
        self.assertEqual(list((self.root / "queue").glob("*.json")), [])
        self.assertEqual(pending_notices(), [])

    def test_similar_record_is_pointed_before_queue_and_after_it(self):
        from memory_runtime.queue import apply_queue, enqueue, pending_notices
        vault, config, payload = self.read_only_setup()
        payload["changes"][0]["value"].update(title="Relatório de estoque mostra saldo negativo no fechamento do mês",
                                              triggers=["saldo negativo no relatório de estoque"])
        self.assertEqual(learn(vault, payload, "test", config, self.root)["status"], "memory_updated")
        payload["changes"][0]["id"] = "R2"
        payload["changes"][0]["value"]["triggers"] = ["fechamento do mês com saldo negativo"]
        with read_only(vault):
            self.assertEqual(learn(vault, payload, "test", config, self.root)["status"], "similar_found")
        self.assertFalse((self.root / "queue").exists() and list((self.root / "queue").glob("*.json")))
        # Registro parecido gravado entre o enfileiramento e a aplicação: o lote não entra e o aviso aparece.
        enqueue(vault.root, payload, "test", config, self.root)
        self.assertEqual([r["status"] for r in apply_queue(config)], ["similar_found"])
        self.assertNotIn("R2", vault.snapshot()["records"])
        self.assertEqual([n["status"] for n in pending_notices()], ["similar_found"])

    def test_queue_rejects_other_base_and_tampering(self):
        from memory_runtime.queue import apply_queue, enqueue, pending_notices
        vault, config, payload = self.read_only_setup()
        other = enqueue(self.root / "outra", payload, "test", config, self.root)
        tampered = enqueue(vault.root, payload, "test", config, self.root)
        text = tampered.read_text(encoding="utf-8").replace('"test"', '"intruso"', 1); tampered.write_text(text, encoding="utf-8")
        results = apply_queue(config)
        self.assertEqual([r["status"] for r in results], ["failed", "failed"])
        self.assertEqual(vault.snapshot()["records"], {})
        self.assertEqual(len(pending_notices()), 2)
        self.assertFalse(other.exists())

    def test_batch_waits_in_queue_while_base_needs_recovery(self):
        from memory_runtime.queue import apply_queue, enqueue
        vault, config, payload = self.read_only_setup()
        other = json.loads(json.dumps(payload["changes"]))
        other[0]["id"] = "R0"
        other[0]["value"].update(title="Outro assunto", content="outro", triggers=["tela em branco"])
        write_json(vault.local / "transaction.json", vault.prepare(other, payload["assessment"], "test"))
        enqueue(vault.root, payload, "test", config, self.root)
        apply_queue(config)
        self.assertEqual(len(list((self.root / "queue").glob("*.json"))), 1)
        vault.recover()
        self.assertEqual([r["status"] for r in apply_queue(config)], ["memory_updated"])
        self.assertEqual(list((self.root / "queue").glob("*.json")), [])

    def test_batch_survives_a_failure_of_the_moment(self):
        from memory_runtime.queue import apply_queue, enqueue
        vault, config, payload = self.read_only_setup()
        enqueue(vault.root, payload, "test", config, self.root)
        for error in (ValueError("Base mudou durante a curadoria; reavaliar aprendizado"), PermissionError("em uso")):
            with patch("memory_runtime.learning.learn", side_effect=error):
                self.assertEqual(apply_queue(config), [])
            self.assertEqual(len(list((self.root / "queue").glob("*.json"))), 1)
        self.assertEqual([r["status"] for r in apply_queue(config)], ["memory_updated"])

    def test_batch_that_can_never_be_read_warns_once_and_does_not_hold_the_others(self):
        from memory_runtime import queue
        vault, config, payload = self.read_only_setup()
        stuck = queue.enqueue(vault.root, payload, "test", config, self.root)
        real = Path.read_text

        def read(path, *args, **options):
            if path == stuck:
                raise PermissionError("em uso")
            return real(path, *args, **options)
        with patch.object(Path, "read_text", read):
            other = queue.enqueue(vault.root, payload, "test", config, self.root)
            self.assertGreater(other.name, stuck.name)
            self.assertEqual([r["status"] for r in queue.apply_queue(config)], ["memory_updated"])
            for _ in range(queue.TRIES + 2):
                queue.apply_queue(config)
        self.assertEqual(len(queue.pending_notices()), 1)
        self.assertTrue(stuck.exists())

    def test_base_changed_while_applying_leaves_no_proposal_behind(self):
        vault, config, payload = self.read_only_setup()
        with patch.object(type(vault), "apply", side_effect=ValueError("Base mudou; reavaliar proposta")), self.assertRaises(ValueError):
            learn(vault, payload, "test", config, self.root)
        self.assertEqual(list((vault.local / "proposals").glob("*.json")), [])

    def test_hook_never_sees_half_written_batch(self):
        from memory_runtime import queue
        vault, config, payload = self.read_only_setup()
        dump, seen = json.dump, []

        def slow(value, stream, **options):
            stream.write("{"); stream.flush()
            seen.extend(path.name for path in (self.root / "queue").glob("*.json"))  # o que o hook leria agora
            stream.seek(0); stream.truncate()
            dump(value, stream, **options)

        with patch("json.dump", slow):
            queue.enqueue(vault.root, payload, "test", config, self.root)
        self.assertEqual(seen, [])
        self.assertEqual([r["status"] for r in queue.apply_queue(config)], ["memory_updated"])

    def test_notice_written_while_reading_is_not_lost(self):
        from memory_runtime import queue
        directory = self.root / "queue"; directory.mkdir(mode=0o700)
        log, locked = directory / "results.jsonl", queue._locked
        line = lambda name: json.dumps(dict(file=name, status="failed", workspace=None)) + "\n"
        log.write_text(line("antigo"), encoding="utf-8")

        @contextlib.contextmanager
        def after_other_hook(folder):  # outro hook conclui um lote enquanto este espera a trava
            with log.open("a", encoding="utf-8") as stream:
                stream.write(line("novo"))
            with locked(folder):
                yield

        with patch.object(queue, "_locked", after_other_hook):
            notices = queue.pending_notices()
        self.assertEqual([n["file"] for n in notices + queue.pending_notices()], ["antigo", "novo"])

    def test_invalid_batch_is_rejected_before_queue_and_notices_stay_per_project(self):
        from memory_runtime.queue import apply_queue, enqueue, pending_notices
        vault, config, payload = self.read_only_setup()
        payload["changes"][0]["value"]["evidence"] = ["texto livre"]
        with read_only(vault), self.assertRaisesRegex(ValueError, "type e level"):
            learn(vault, payload, "test", config, self.root)
        self.assertFalse(list((self.root / "queue").glob("*.json")) if (self.root / "queue").exists() else [])
        enqueue(self.root / "outra", payload, "test", config, "/projeto/a")
        enqueue(self.root / "outra", payload, "test", config, "/projeto/b")
        apply_queue(config)
        self.assertEqual([n["workspace"] for n in pending_notices("/projeto/b")], ["/projeto/b"])
        self.assertEqual([n["workspace"] for n in pending_notices("/projeto/a")], ["/projeto/a"])
        self.assertEqual(pending_notices("/projeto/a"), [])

    def read_only_setup(self):
        vault = Vault(self.root / "memory"); vault.bootstrap("demo")
        config = self.root / "yabook.json"
        write_json(config, {"memory_root": str(vault.root), "projects": {str(self.root): ["Demo"]},
                            "learning": {"mode": "automatic"}})
        vault.local.mkdir(exist_ok=True)
        payload = {"learning": {"source": "development", "conflicts": []},
                   "assessment": dict(verdict="add", reason="r", utility="u", application="a", evidence_status="e"),
                   "changes": [dict(collection="records", id="R", value=dict(
                       title="T", kind="knowledge", scope=["Demo"], content="c", application="a", state="confirmed",
                       evidence=[dict(type="code", ref="x", level="static")], triggers=["dado não aparece"]))]}
        return vault, config, payload

    def test_learn_reports_read_only_sandbox_without_changing_base(self):
        vault = Vault(self.root / "memory"); vault.bootstrap("demo")
        config = self.root / "yabook.json"
        write_json(config, {"memory_root": str(vault.root), "projects": {str(self.root): ["Demo"]},
                            "learning": {"mode": "automatic"}})
        vault.local.mkdir(exist_ok=True)
        payload = {"learning": {"source": "development", "conflicts": []},
                   "assessment": dict(verdict="add", reason="r", utility="u", application="a", evidence_status="e"),
                   "changes": [dict(collection="records", id="R", value=dict(
                       title="T", kind="knowledge", scope=["Demo"], content="c", application="a", state="confirmed",
                       evidence=[dict(type="code", ref="x", level="static")], triggers=["dado não aparece"]))]}
        (self.root / "queue").write_text("", encoding="utf-8")  # fila indisponível, como no modo somente leitura
        with read_only(vault), patch("memory_runtime.sandbox.read_codex_sandbox",
                                     return_value={"default_permissions": False, "writable_roots": []}):
            result = learn(vault, payload, "test", config, self.root)
        self.assertEqual((result["status"], result["changed"]), ("sandbox_read_only", False))
        self.assertIn(json.dumps(str(vault.root))[1:-1], result["hint"]["suggestion"])  # escapado como no TOML
        self.assertEqual(vault.snapshot()["records"], {})

    def test_session_start_warns_only_when_codex_blocks_memory(self):
        self.toml.write_text('model = "x"\n', encoding="utf-8")
        cfg = self.root / "yabook.json"
        write_json(cfg, {"memory_root": str(self.root / "memory"), "learning": {"mode": "automatic"}})
        env = dict(YABOOK_CONFIG=str(cfg), YABOOK_STATE=str(self.root / "s"), CODEX_HOME=str(self.root))
        event = dict(session_id="s", hook_event_name="SessionStart", source="startup", cwd=self.tmp.name)
        with patch.dict(os.environ, env), patch.object(hook, "git", return_value=""):
            text = hook.run(event)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("não grava no sandbox do Codex", text)
            self.toml.write_text('[sandbox_workspace_write]\nwritable_roots = ["%s"]\n' % (self.root / "memory"), encoding="utf-8")
            text = hook.run(event)["hookSpecificOutput"]["additionalContext"]
            self.assertNotIn("não grava no sandbox do Codex", text)


if __name__ == "__main__":
    unittest.main()
