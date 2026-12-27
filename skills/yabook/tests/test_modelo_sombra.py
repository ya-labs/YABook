import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "skills/yabook/scripts/modelo_sombra.py"
sys.path.insert(0, str(SCRIPT.parent))
import modelo_sombra as sombra


class ModeloSombraTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"))
        env.start(); self.addCleanup(env.stop)

    def linhas(self):
        path = self.home / "modelo-sombra.jsonl"
        return [json.loads(item) for item in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def test_hook_registrado_so_para_quem_abre_agente(self):
        [grupo] = json.loads((ROOT / "hooks/claude.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
        filtro = re.compile("^(%s)$" % grupo["matcher"])
        for nome in ("Agent", "Task", "mcp__ccd_session__start_session"):
            self.assertTrue(filtro.match(nome), nome)
        for nome in ("Bash", "Edit", "mcp__ccd_session__dismiss_task"):
            self.assertFalse(filtro.match(nome), nome)
        self.assertIn("modelo_sombra.py", " ".join(grupo["hooks"][0]["args"]))

    def test_tipo_vem_do_token_ou_do_papel_nunca_do_texto(self):
        self.assertEqual(sombra.tipo_da_tarefa({"prompt": "Tipo_tarefa: Mecânico\nAjuste o README"}), ("mecanico", "token"))
        self.assertEqual(sombra.tipo_da_tarefa({"background": "tipo_tarefa: decisão"}), ("decisao", "token"))
        self.assertEqual(sombra.tipo_da_tarefa({"subagent_type": "Explore", "prompt": "revise o plano"}), ("leitura", "papel"))
        self.assertEqual(sombra.tipo_da_tarefa({"subagent_type": "general-purpose", "prompt": "revise o código"}),
                         (sombra.SEM_TIPO, None))

    def test_compara_o_usado_com_a_tabela(self):
        item = sombra.linha("Agent", {"subagent_type": "Explore", "model": "opus", "effort": "high"})
        self.assertEqual((item["teria_modelo"], item["teria_esforco"], item["comparacao"]), ("sonnet", "low", "mais_barato"))
        self.assertNotIn("prompt", item)
        self.assertEqual(sombra.linha("Agent", {"prompt": "tipo_tarefa: decisao", "model": "claude-opus-5-5",
                                                "effort": "high"})["comparacao"], "igual")
        self.assertEqual(sombra.linha("Agent", {"subagent_type": "Plan"})["comparacao"], "sem_dado")
        self.assertEqual(sombra.linha("Agent", {"subagent_type": "Explore", "model": "opus"})["comparacao"], "mais_barato")
        self.assertEqual(sombra.linha("Agent", {"subagent_type": "Explore", "model": "sonnet"})["comparacao"], "igual_modelo")
        self.assertEqual(sombra.linha("Agent", {"prompt": "x"})["comparacao"], "sem_tabela")
        self.assertIsNone(sombra.linha("Bash", {"command": "ls"}))

    def test_sessao_so_quando_abre_e_com_o_modelo_que_vale(self):
        abrir = "mcp__ccd_session__start_session"
        for initiation in ("offer", "own_initiative"):
            self.assertIsNone(sombra.linha(abrir, {"initiation": initiation, "context": "fresh", "model": "opus"}))
        self.assertIsNone(sombra.linha(abrir, {"proposal_id": "p1"}))
        fresh = sombra.linha(abrir, {"initiation": "user_asked", "context": "fresh", "model": "opus", "effort": "low"})
        self.assertEqual((fresh["forma"], fresh["modelo"], fresh["esforco"]), ("sessao", "opus", "low"))
        sem_context = sombra.linha(abrir, {"initiation": "user_asked", "model": "claude-sonnet-5-6", "effort": "low",
                                           "prompt": "tipo_tarefa: leitura"})
        self.assertEqual((sem_context["modelo"], sem_context["esforco"], sem_context["comparacao"]), ("sonnet", "low", "igual"))
        for extra in ({"context": "fork"}, {"context": "fresh", "target": "cloud"}, {"preset": "staging"}):
            item = sombra.linha(abrir, dict(extra, initiation="user_asked", effort="high",
                                            **({} if "preset" in extra else {"model": "opus"})))
            self.assertEqual((item["modelo"], item["esforco"]), ("herdado", "herdado"), extra)

    def test_hook_grava_sem_responder_nada(self):
        evento = dict(hook_event_name="PreToolUse", session_id="s1", tool_name="Agent",
                      tool_input={"subagent_type": "Explore", "model": "sonnet", "prompt": "ache os testes ç"})
        for entrada in (json.dumps(evento, ensure_ascii=False), "não é json"):
            feito = subprocess.run([sys.executable, str(SCRIPT), "--hook"], input=entrada.encode("utf-8"),
                                   capture_output=True, env=dict(os.environ), timeout=30)
            self.assertEqual((feito.returncode, feito.stdout, feito.stderr), (0, b"", b""))
        [item] = self.linhas()
        self.assertEqual((item["forma"], item["tipo"], item["modelo"], item["esforco"], item["teria_modelo"], item["sessao"]),
                         ("subagente", "leitura", "sonnet", "herdado", "sonnet", "s1"))

    def test_soma_por_tipo_le_a_rotacao_e_ignora_lixo(self):
        sombra.gravar("Agent", {"subagent_type": "Explore", "model": "opus", "effort": "low"})
        path = self.home / "modelo-sombra.jsonl"
        path.replace(path.with_suffix(".jsonl.1"))
        sombra.gravar("Agent", {"subagent_type": "Explore", "model": "sonnet", "effort": "low"})
        sombra.gravar("mcp__ccd_session__start_session", {"initiation": "user_asked", "context": "fresh",
                                                          "background": "tipo_tarefa: revisao", "model": "opus",
                                                          "effort": "medium"})
        with path.open("a", encoding="utf-8") as stream:
            stream.write("1\n[]\nquebrado\n")
        self.assertEqual(sombra.somar(), {"leitura": {"total": 2, "mais_barato": 1, "igual": 1},
                                          "revisao": {"total": 1, "igual": 1}})


if __name__ == "__main__":
    unittest.main()
