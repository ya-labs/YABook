import calendar
import json
import os
import re
import subprocess
import sys
import tempfile
import time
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
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"), CLAUDE_CONFIG_DIR=str(self.home))
        env.start(); self.addCleanup(env.stop)
        for nome in ("ANTHROPIC_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL", "CLAUDE_EFFORT"):
            os.environ.pop(nome, None)

    def transcricao(self, modelo="claude-opus-5-6", esforco="high"):
        path = self.home / "conversa.jsonl"
        linhas = [{"type": "assistant", "effort": esforco, "message": {"model": modelo}},
                  {"type": "assistant", "message": {"model": "<synthetic>"}}, {"type": "user"}]
        path.write_text("\n".join(json.dumps(item) for item in linhas) + "\nquebrado\n", encoding="utf-8")
        return str(path)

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
        self.assertEqual(sombra.tipo_da_tarefa({"subagent_type": "general-purpose", "prompt": "revise o código",
                                                "run_in_background": True}), (sombra.SEM_TIPO, None))

    def test_regra_estrutural_marca_leitura(self):
        fundo = {"subagent_type": "general-purpose", "run_in_background": True}
        # papel de pesquisa ou de plano
        self.assertEqual(sombra.tipo_da_tarefa(dict(fundo, subagent_type="Explore")), ("leitura", "papel"))
        self.assertEqual(sombra.tipo_da_tarefa(dict(fundo, subagent_type="Plan")), ("decisao", "papel"))
        # primeiro plano: sem run_in_background; fork, remoto e sessão nunca contam
        self.assertEqual(sombra.tipo_da_tarefa({"subagent_type": "general-purpose", "prompt": "implemente"}),
                         ("leitura", "estrutural"))
        for extra in ({"subagent_type": "fork"}, {"isolation": "remote"}):
            self.assertEqual(sombra.tipo_da_tarefa(extra), (sombra.SEM_TIPO, None), extra)
        self.assertEqual(sombra.tipo_da_tarefa({}, "sessao"), (sombra.SEM_TIPO, None))
        item = sombra.linha("Agent", {"prompt": "ache os testes", "model": "opus"})
        self.assertEqual((item["tipo"], item["origem_tipo"], item["comparacao"]), ("leitura", "estrutural", "mais_barato"))
        # marca combinada da lista fechada, sem acento e em qualquer caixa
        for pedido in ("Só leitura: ache o defeito", "Trabalho somente leitura.", "NÃO EDITE nada", "read-only, por favor"):
            self.assertEqual(sombra.tipo_da_tarefa(dict(fundo, prompt=pedido)), ("leitura", "estrutural"), pedido)
        self.assertEqual(sombra.tipo_da_tarefa({"initiation": "user_asked", "background": "não edite"}, "sessao"),
                         ("leitura", "estrutural"))

    def test_sem_sinal_fica_sem_tipo_e_frase_livre_nao_conta(self):
        fundo = {"subagent_type": "general-purpose", "run_in_background": True}
        for pedido in ("", "leia o código e responda", "não editei nada", "evite editar", "apenas leia"):
            self.assertEqual(sombra.tipo_da_tarefa(dict(fundo, prompt=pedido)), (sombra.SEM_TIPO, None), pedido)
        self.assertEqual(sombra.linha("Agent", dict(fundo, prompt="x"))["comparacao"], "sem_tabela")

    def test_token_vence_a_regra_estrutural(self):
        self.assertEqual(sombra.tipo_da_tarefa({"prompt": "tipo_tarefa: codigo-aberto\nsó leitura do README"}),
                         ("codigo-aberto", "token"))
        self.assertEqual(sombra.tipo_da_tarefa({"subagent_type": "Explore", "prompt": "não edite"}), ("leitura", "papel"))

    def test_valor_real_do_herdado_vem_da_conversa_ou_fica_null(self):
        conversa = self.transcricao()
        item = sombra.linha("Agent", {"subagent_type": "general-purpose"}, transcript_path=conversa)
        self.assertEqual((item["modelo"], item["esforco"], item["modelo_real"], item["esforco_real"]),
                         ("herdado", "herdado", "opus", "high"))
        fork = sombra.linha("Agent", {"subagent_type": "fork"}, transcript_path=conversa)
        self.assertEqual((fork["modelo_real"], fork["esforco_real"]), ("opus", "high"))
        explicito = sombra.linha("Agent", {"model": "sonnet", "effort": "low"}, transcript_path=conversa)
        self.assertEqual((explicito["modelo_real"], explicito["esforco_real"]), ("sonnet", "low"))
        # papel com modelo próprio, sessão e transcrição ausente: sem fonte, null
        for nome, entrada, caminho in (("Agent", {"subagent_type": "Explore"}, conversa),
                                       ("mcp__ccd_session__start_session", {"initiation": "user_asked"}, conversa),
                                       ("Agent", {}, str(self.home / "nao-existe.jsonl"))):
            item = sombra.linha(nome, entrada, transcript_path=caminho)
            self.assertEqual((item["modelo_real"], item["esforco_real"]), (None, None), entrada)
        with patch.dict(os.environ, CLAUDE_CODE_SUBAGENT_MODEL="claude-haiku-5-5", CLAUDE_EFFORT="low"):
            item = sombra.linha("Agent", {}, transcript_path=str(self.home / "nao-existe.jsonl"))
            self.assertEqual((item["modelo_real"], item["esforco_real"]), ("haiku", "low"))

    def test_identifica_o_agente_sem_gravar_o_pedido(self):
        item = sombra.linha("Agent", {"description": "x" * 80, "prompt": "segredo do pedido"}, tool_use_id="toolu_1")
        self.assertEqual((item["tool_use_id"], item["descricao"]), ("toolu_1", "x" * 60))
        self.assertNotIn("segredo", json.dumps(item))
        sessao = sombra.linha("mcp__ccd_session__start_session", {"initiation": "user_asked", "title": "Revisar PR"})
        self.assertEqual((sessao["tool_use_id"], sessao["descricao"]), (None, "Revisar PR"))

    def test_escolha_diz_quem_escolheu(self):
        fundo = {"subagent_type": "general-purpose", "run_in_background": True}
        self.assertEqual(sombra.linha("Agent", dict(fundo, model="opus"))["escolha"], "agente")
        self.assertEqual(sombra.linha("Agent", dict(fundo, effort="low", subagent_type="Explore"))["escolha"], "agente")
        self.assertEqual(sombra.linha("Agent", {"subagent_type": "Explore"})["escolha"], "regra")
        self.assertEqual(sombra.linha("Agent", {})["escolha"], "regra")  # primeiro plano: regra estrutural
        self.assertEqual(sombra.linha("Agent", fundo)["escolha"], "padrao")
        with patch.dict(os.environ, CLAUDE_CODE_SUBAGENT_MODEL="haiku"):
            self.assertEqual(sombra.linha("Agent", fundo)["escolha"], "pessoa")
            sessao = sombra.linha("mcp__ccd_session__start_session", {"initiation": "user_asked"})
            self.assertEqual(sessao["escolha"], "padrao")  # a variável vale só para subagente
        (self.home / "settings.json").write_text(json.dumps({"model": "sonnet"}), encoding="utf-8")
        self.assertEqual(sombra.linha("Agent", fundo)["escolha"], "pessoa")
        self.assertEqual(sombra.linha("Agent", dict(fundo, model="opus"))["escolha"], "agente")

    def test_cobertura_reaplica_a_regra_ao_registro(self):
        raiz = self.home / "projects"
        (raiz / "repo").mkdir(parents=True)
        def chamada(utc, entrada):
            return {"type": "assistant", "timestamp": utc, "message": {"content": [
                {"type": "tool_use", "name": "Agent", "input": entrada}]}}
        linhas = [chamada("2026-12-27T15:00:00.000Z", {"subagent_type": "general-purpose", "prompt": "ache"}),
                  chamada("2026-12-27T15:10:00.000Z", {"subagent_type": "general-purpose", "run_in_background": True,
                                                       "prompt": "implemente"})]
        (raiz / "repo/s1.jsonl").write_text("\n".join(json.dumps(item) for item in linhas), encoding="utf-8")
        hora = lambda utc: time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(calendar.timegm(
            time.strptime(utc, "%Y-%m-%dT%H:%M:%S")) + 20))
        registro = self.home / "modelo-sombra.jsonl"
        registro.write_text("\n".join(json.dumps(item) for item in (
            {"forma": "subagente", "tipo": "sem-tipo", "sessao": "s1", "ts": hora("2026-12-27T15:00:00")},
            {"forma": "subagente", "tipo": "sem-tipo", "sessao": "s1", "ts": hora("2026-12-27T15:10:00")},
            {"forma": "subagente", "tipo": "sem-tipo", "sessao": "s2", "ts": hora("2026-12-27T15:10:00")},
            {"forma": "sessao", "tipo": "sem-tipo", "sessao": "s1"})) + "\nquebrado\n", encoding="utf-8")
        self.assertEqual(sombra.cobertura_do_registro(raiz=raiz), {
            "sem-tipo -> leitura (estrutural)": 1, "sem-tipo -> sem-tipo": 1, "sem-tipo -> sem chamada achada": 1})

    def test_retroativo_le_os_subagentes_gravados_sem_mudar_nada(self):
        pasta = self.home / "projects/repo/sessao/subagents"
        pasta.mkdir(parents=True)
        opus = {"input_tokens": 1_000_000, "output_tokens": 0}
        def gravado(nome, meta, pedido, partes=()):
            (pasta / (nome + ".meta.json")).write_text(json.dumps(meta), encoding="utf-8")
            linhas = [{"type": "user", "message": {"content": [{"type": "text", "text": pedido}]}},
                      {"type": "assistant", "message": {"id": nome, "model": "claude-opus-5-5", "usage": opus,
                                                        "content": list(partes)}}, "quebrado"]
            (pasta / (nome + ".jsonl")).write_text("\n".join(json.dumps(item) for item in linhas), encoding="utf-8")
        editar = lambda caminho: {"type": "tool_use", "name": "Edit", "input": {"file_path": caminho}}
        gravado("a", {"agentType": "general-purpose", "requestShape": "foreground"}, "ache o bug")
        gravado("b", {"agentType": "general-purpose", "requestShape": "background"}, "Só leitura.",
                [editar("C:/repo/relatorio.md")])
        gravado("c", {"agentType": "general-purpose", "requestShape": "background"}, "implemente",
                [editar("C:/repo/app.py"), editar("C:/Temp/x.py")])
        gravado("d", {"agentType": "Explore", "requestShape": "background"}, "tipo_tarefa: mecanico")
        antes = sorted((caminho.name, caminho.stat().st_mtime_ns) for caminho in pasta.iterdir())
        soma = sombra.retroativo(self.home / "projects")
        self.assertEqual(antes, sorted((caminho.name, caminho.stat().st_mtime_ns) for caminho in pasta.iterdir()))
        self.assertEqual(soma, {
            "leitura (estrutural)": {"total": 2, "editou_codigo": 0, "escreveu_texto": 1, "opus": 2, "custo_opus_usd": 8.0},
            "sem-tipo": {"total": 1, "editou_codigo": 1, "escreveu_texto": 0, "opus": 1, "custo_opus_usd": 4.0},
            "mecanico (token)": {"total": 1, "editou_codigo": 0, "escreveu_texto": 0, "opus": 1, "custo_opus_usd": 4.0}})
        self.assertFalse((self.home / "modelo-sombra.jsonl").exists())

    def test_compara_o_usado_com_a_tabela(self):
        item = sombra.linha("Agent", {"subagent_type": "Explore", "model": "opus", "effort": "high"})
        self.assertEqual((item["teria_modelo"], item["teria_esforco"], item["comparacao"]), ("sonnet", "low", "mais_barato"))
        self.assertNotIn("prompt", item)
        self.assertEqual(sombra.linha("Agent", {"prompt": "tipo_tarefa: decisao", "model": "claude-opus-5-5",
                                                "effort": "high"})["comparacao"], "igual")
        self.assertEqual(sombra.linha("Agent", {"subagent_type": "Plan"})["comparacao"], "sem_dado")
        self.assertEqual(sombra.linha("Agent", {"subagent_type": "Explore", "model": "opus"})["comparacao"], "mais_barato")
        self.assertEqual(sombra.linha("Agent", {"subagent_type": "Explore", "model": "sonnet"})["comparacao"], "igual_modelo")
        self.assertEqual(sombra.linha("Agent", {"prompt": "x", "run_in_background": True})["comparacao"], "sem_tabela")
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
        evento = dict(hook_event_name="PreToolUse", session_id="s1", tool_name="Agent", tool_use_id="toolu_9",
                      transcript_path=self.transcricao(), tool_input={"subagent_type": "general-purpose",
                                                                       "model": "sonnet", "prompt": "ache os testes ç",
                                                                       "description": "Achar testes"})
        for entrada in (json.dumps(evento, ensure_ascii=False), "não é json"):
            feito = subprocess.run([sys.executable, str(SCRIPT), "--hook"], input=entrada.encode("utf-8"),
                                   capture_output=True, env=dict(os.environ), timeout=30)
            self.assertEqual((feito.returncode, feito.stdout, feito.stderr), (0, b"", b""))
        [item] = self.linhas()
        self.assertEqual((item["forma"], item["tipo"], item["origem_tipo"], item["modelo"], item["esforco"],
                          item["teria_modelo"], item["sessao"]),
                         ("subagente", "leitura", "estrutural", "sonnet", "herdado", "sonnet", "s1"))
        self.assertEqual((item["modelo_real"], item["esforco_real"], item["escolha"], item["tool_use_id"], item["descricao"]),
                         ("sonnet", "high", "agente", "toolu_9", "Achar testes"))
        self.assertNotIn("ache os testes", json.dumps(item, ensure_ascii=False))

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
