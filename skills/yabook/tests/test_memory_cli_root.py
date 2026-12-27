"""Consultar a memória sem informar a pasta; gravar continua pedindo --root (#750)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from memory_runtime.core import Vault, write_json

RECORD = {"title": "Trava da fila", "scope": ["Demo", "App"], "kind": "knowledge", "state": "confirmed",
          "content": "A fila trava quando o arquivo de reserva fica aberto.", "application": "Ao mexer na fila.",
          "evidence": [{"type": "test", "ref": "exemplo", "level": "automated"}]}
ASSESSMENT = {key: "test" for key in ("reason", "utility", "application", "evidence_status")} | {"verdict": "add"}


class MemoryCliRootTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.memory, self.work = self.home / "memory", self.home / "projeto"
        self.work.mkdir()
        self.vault = Vault(self.memory)
        self.vault.bootstrap("test")
        proposal = self.vault.prepare([{"collection": "records", "id": "R", "value": RECORD}], ASSESSMENT, "test")
        self.vault.apply(proposal["id"], proposal["approval_hash"])
        self.config = self.home / "config.json"
        write_json(self.config, {"memory_root": str(self.memory)})

    def cli(self, *args):
        result = subprocess.run([sys.executable, "-B", str(SCRIPTS / "yabook_memory.py"), *map(str, args)], cwd=self.work,
                                capture_output=True, text=True, encoding="utf-8",
                                env=dict(os.environ, YABOOK_CONFIG=str(self.config)))
        return result.returncode, result.stdout, result.stderr

    def refused(self, *args):
        """Erro de uma linha, saída diferente de zero e nenhuma pasta criada; devolve a mensagem."""
        before = sorted(self.home.rglob("*"))
        code, _, error = self.cli(*args)
        self.assertNotEqual(code, 0, args)
        self.assertEqual(len(error.strip().splitlines()), 1, error)
        self.assertEqual(sorted(self.home.rglob("*")), before, args)
        return json.loads(error)["error"]

    def found(self, *args):
        code, out, error = self.cli(*args)
        self.assertEqual(code, 0, error)
        self.assertIn("Trava da fila", out)

    def test_reads_find_the_configured_base(self):
        for args in (["show", "R"], ["search", "fila trava"], ["retrieve", "fila trava"], ["index"]):
            with self.subTest(args=args):
                self.found(*args)
        for args in (["review"], ["recent"], ["clean-check"], ["context"]):
            with self.subTest(args=args):
                self.assertEqual(self.cli(*args)[0], 0)

    def test_forms_agents_already_use(self):
        for args in (["retrieve", "--query", "fila trava"], ["search", "--query=fila trava"],
                     ["retrieve", "fila trava", "--scope", "Demo / App"], ["index", "--scope", "Demo / App"],
                     ["--root", self.memory, "retrieve", "--budget", "2500", "--query", "fila trava"]):
            with self.subTest(args=args):
                self.found(*args)

    def test_explicit_root_wins(self):
        other = Vault(self.home / "outra")
        other.bootstrap("test")
        code, out, _ = self.cli("--root", other.root, "list")
        self.assertEqual((code, json.loads(out)), (0, []))

    def test_writes_still_need_the_root(self):
        batch = self.home / "lote.json"
        write_json(batch, {})
        for args in (["publish"], ["apply", "P-1a", "--approval-hash", "x"], ["prepare", "--input", batch, "--actor", "a"],
                     ["learn", "--input", batch, "--actor", "a"], ["clean-check", "--save-before"],
                     ["retorno", "R", "--marca", "util"], ["bootstrap", "--owner", "test"], ["gravacao", "desligar"]):
            with self.subTest(args=args):
                message = self.refused(*args)
                self.assertIn("--root <memory_root> " + args[0], message)

    def test_without_configured_base(self):
        for value in (None, {}, {"memory_root": str(self.home / "sumiu")}):
            with self.subTest(config=value):
                self.config.unlink(missing_ok=True)
                if value is not None:
                    write_json(self.config, value)
                self.assertIn("--root <memory_root>", self.refused("retrieve", "fila"))

    def test_wrong_root_creates_no_folder(self):
        # Um agente passou a lista de chaves da configuração como pasta, e o `show` a criava no projeto.
        keys = "['memory_root', 'repository', 'learning']"
        for args in (["show", "R"], ["retrieve", "fila"], ["review"]):
            with self.subTest(args=args):
                self.assertIn("não é uma base", self.refused("--root", keys, *args))
        write_json(self.config, {"memory_root": str(self.home / "sumiu")})
        self.assertIn("não é uma base", self.refused("--root", self.home / "sumiu", "recover"))

    def test_empty_root_is_refused(self):
        for args in (["--root", "", "retrieve", "fila"], ["--root=", "show", "R"], ["--root", " ", "list"],
                     ["--root=", "publish"]):
            with self.subTest(args=args):
                self.assertIn("--root está vazio", self.refused(*args))

    def test_broken_config_is_one_line_with_the_file(self):
        batch = self.home / "lote.json"
        write_json(batch, {})
        for text in ("[]", "null", "{quebrado", '{"memory_root": 7}', '{"memory_root": ["a"]}'):
            with self.subTest(config=text):
                self.config.write_text(text, encoding="utf-8")
                self.assertIn(str(self.config), self.refused("retrieve", "fila"))
        self.assertEqual(self.cli("--root", self.memory, "show", "R")[0], 0)  # a pasta informada basta para ler
        for args in (["publish"], ["learn", "--input", batch, "--actor", "a"], ["clean-check"],
                     ["bootstrap", "--configurar"]):
            with self.subTest(args=args):
                self.config.write_text("[]", encoding="utf-8")
                self.assertIn(str(self.config), self.refused("--root", self.memory, *args))
        self.config.unlink()
        self.config.mkdir()
        self.assertIn(str(self.config), self.refused("retrieve", "fila"))

    def test_model_writes_vectors_and_needs_the_root(self):
        for command in ("search", "retrieve"):
            with self.subTest(command=command):
                message = self.refused(command, "fila", "--model", "exemplo")
                self.assertIn("--root <memory_root> %s ... --model" % command, message)


if __name__ == "__main__":
    unittest.main()
