"""Nenhum teste grava na configuração real da pessoa (#839).

O discovery importa todos os módulos antes do primeiro teste, e este vem primeiro na ordem alfabética, antes
de quem guarda `YABOOK_CONFIG` ao importar: daqui em diante a configuração padrão é uma pasta vazia, herdada
pelos subprocessos. O que aparecer nela veio de um teste que não apontou `YABOOK_CONFIG` para a própria
pasta temporária, e esse teste falha.
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

def real_bases():
    """As pastas de dados da pessoa: a padrão e a da configuração dela, lidas antes de a proteção trocar o caminho."""
    config = Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser()
    found = [Path.home() / ".local/share/yabook/tasks"]
    try:
        found.append(Path(json.loads(config.read_text(encoding="utf-8"))["tasks"]["root"]).expanduser())
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return os.pathsep.join(sorted({str(path.resolve()) for path in found}))


os.environ.setdefault("YABOOK_TESTE_BASE_REAL", real_bases())
GUARD = Path(tempfile.mkdtemp(prefix="yabook-config-padrao-"))
os.environ["YABOOK_TESTE_GUARDA"] = str(GUARD)
os.environ["YABOOK_CONFIG"] = str(GUARD / "config.json")
atexit.register(shutil.rmtree, GUARD, True)
# Rodando de dentro de um chat, o id dele viraria o autor de tudo que os testes gravam.
for name in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_HOST_SESSION_ID", "CODEX_THREAD_ID"):
    os.environ.pop(name, None)

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import yabook_hook

original_run = unittest.TestCase.run


def leaks():
    found = sorted(GUARD.iterdir())
    for path in found:
        shutil.rmtree(path) if path.is_dir() else path.unlink()
    return [path.name for path in found]


def guarded_run(self, result=None):
    result = original_run(self, result)
    found = leaks()
    if found:
        try:
            if "abriu-a-base-real" in found:
                raise AssertionError("tentou abrir a base real do Tasks: aponte YABOOK_CONFIG para uma pasta temporária "
                                     "do teste antes de abrir.")
            raise AssertionError("gravou na configuração padrão (" + ", ".join(found) + "): aponte YABOOK_CONFIG "
                                 "para uma pasta temporária do teste, como em test_hook_go.py.")
        except AssertionError:
            result.addFailure(self, sys.exc_info())
    return result


unittest.TestCase.run = guarded_run


class IsolationGuardTest(unittest.TestCase):
    def failures(self, body):
        class Inner(unittest.TestCase):
            def test(self):
                body()

        result = unittest.TestResult()
        Inner("test").run(result)
        self.assertEqual(leaks(), [])
        return [text for _, text in result.failures]

    def test_default_config_points_to_the_guard(self):
        self.assertEqual(yabook_hook.config_path().parent, GUARD)

    def test_forgotten_isolation_fails_in_process_and_in_subprocess(self):
        hook = ("import sys; sys.path.insert(0, sys.argv[1]); import yabook_hook; "
                "yabook_hook.record_stats('PreToolUse', 0, result='deny', reason='teste')")
        for body in (lambda: yabook_hook.record_stats("PreToolUse", 0, result="deny", reason="teste"),
                     lambda: subprocess.run([sys.executable, "-c", hook, str(SCRIPTS)], check=True)):
            with self.subTest(body=body):
                failures = self.failures(body)
                self.assertEqual(len(failures), 1)
                self.assertIn("hook-stats.jsonl", failures[0])

    def test_own_temporary_config_passes(self):
        def body():
            with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, YABOOK_CONFIG=tmp + "/config.json"):
                yabook_hook.record_stats("PreToolUse", 0, result="deny", reason="teste")
                self.assertTrue(Path(tmp, "hook-stats.jsonl").exists())
        self.assertEqual(self.failures(body), [])
