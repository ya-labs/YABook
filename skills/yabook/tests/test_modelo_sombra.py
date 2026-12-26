import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import modelo_sombra as sombra
import yabook_hook as hook


class ModeloSombraTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"),
                         YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue"))
        env.start(); self.addCleanup(env.stop)

    def linhas(self):
        path = self.home / "modelo-sombra.jsonl"
        return [json.loads(item) for item in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def test_tipo_vem_do_token_ou_do_papel_nunca_do_texto(self):
        self.assertEqual(sombra.tipo_da_tarefa({"prompt": "tipo_tarefa: mecanico\nAjuste o README"}), ("mecanico", "token"))
        self.assertEqual(sombra.tipo_da_tarefa({"subagent_type": "Explore", "prompt": "revise o plano"}), ("leitura", "papel"))
        self.assertEqual(sombra.tipo_da_tarefa({"subagent_type": "general-purpose", "prompt": "revise o código"}),
                         (sombra.SEM_TIPO, None))

    def test_compara_o_usado_com_a_tabela(self):
        item = sombra.linha("Agent", {"subagent_type": "Explore", "model": "opus", "effort": "high"})
        self.assertEqual((item["teria_modelo"], item["teria_esforco"], item["comparacao"]), ("sonnet", "low", "mais_barato"))
        self.assertEqual(sombra.linha("Agent", {"prompt": "tipo_tarefa: decisao", "model": "claude-opus-5-5",
                                                "effort": "high"})["comparacao"], "igual")
        self.assertEqual(sombra.linha("Agent", {"subagent_type": "Plan"})["comparacao"], "sem_dado")
        self.assertEqual(sombra.linha("Agent", {"subagent_type": "Explore", "model": "opus"})["comparacao"], "mais_barato")
        self.assertEqual(sombra.linha("Agent", {"subagent_type": "Explore", "model": "sonnet"})["comparacao"], "igual_modelo")
        self.assertEqual(sombra.linha("Agent", {"prompt": "x"})["comparacao"], "sem_tabela")
        self.assertIsNone(sombra.linha("Bash", {"command": "ls"}))
        self.assertIsNone(sombra.linha("mcp__ccd_session__start_session", {"proposal_id": "p1"}))

    def test_hook_grava_sem_mudar_a_ferramenta(self):
        hook.write_json(hook.config_path(), {})
        entrada = {"subagent_type": "Explore", "model": "sonnet", "prompt": "ache os testes"}
        event = dict(hook_event_name="PreToolUse", session_id="s1", cwd=str(self.home), tool_name="Agent",
                     tool_input=dict(entrada))
        saida = io.StringIO()
        with patch.object(hook, "git", return_value=""), patch("sys.stdout", new=saida):
            self.assertEqual(hook.main([], io.StringIO(json.dumps(event))), 0)
        self.assertNotIn("updatedInput", saida.getvalue())
        [item] = self.linhas()
        self.assertEqual((item["forma"], item["tipo"], item["modelo"], item["esforco"], item["teria_modelo"], item["sessao"]),
                         ("subagente", "leitura", "sonnet", "herdado", "sonnet", "s1"))

    def test_soma_por_tipo_e_comparacao(self):
        sombra.gravar("Agent", {"subagent_type": "Explore", "model": "opus", "effort": "low"})
        sombra.gravar("Agent", {"subagent_type": "Explore", "model": "sonnet", "effort": "low"})
        sombra.gravar("mcp__ccd_session__start_session", {"brief": "tipo_tarefa: revisao", "model": "opus", "effort": "medium"})
        self.assertEqual(sombra.somar(), {"leitura": {"total": 2, "mais_barato": 1, "igual": 1},
                                          "revisao": {"total": 1, "igual": 1}})


if __name__ == "__main__":
    unittest.main()
