import calendar
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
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
        # primeiro plano: só com run_in_background falso escrito (booleano ou texto)
        for valor in (False, "false"):
            self.assertEqual(sombra.tipo_da_tarefa({"subagent_type": "general-purpose", "prompt": "implemente",
                                                    "run_in_background": valor}), ("leitura", "estrutural"), valor)
        # fork, remoto e sessão nunca contam como primeiro plano
        for extra in ({"subagent_type": "fork"}, {"isolation": "remote"}):
            self.assertEqual(sombra.tipo_da_tarefa(dict(extra, run_in_background=False)), (sombra.SEM_TIPO, None), extra)
        self.assertEqual(sombra.tipo_da_tarefa({"run_in_background": False}, "sessao"), (sombra.SEM_TIPO, None))
        item = sombra.linha("Agent", {"prompt": "ache os testes", "model": "opus", "run_in_background": False})
        self.assertEqual((item["tipo"], item["origem_tipo"], item["comparacao"]), ("leitura", "estrutural", "mais_barato"))
        # marca combinada da lista fechada, sem acento e em qualquer caixa
        for pedido in ("Só leitura: ache o defeito", "Trabalho somente leitura.", "NÃO EDITE nada", "read-only, por favor"):
            self.assertEqual(sombra.tipo_da_tarefa(dict(fundo, prompt=pedido)), ("leitura", "estrutural"), pedido)
        self.assertEqual(sombra.tipo_da_tarefa({"initiation": "user_asked", "background": "não edite"}, "sessao"),
                         ("leitura", "estrutural"))

    def test_sem_o_campo_o_padrao_e_segundo_plano_e_nao_ha_sinal(self):
        # o padrão do Agent aqui é segundo plano e o PreToolUse não traz o requestShape: sem o campo, sem sinal
        for entrada in ({"subagent_type": "general-purpose", "prompt": "implemente"}, {}, {"run_in_background": None}):
            self.assertEqual(sombra.tipo_da_tarefa(entrada), (sombra.SEM_TIPO, None), entrada)
            self.assertEqual(sombra.linha("Agent", entrada)["escolha"], "padrao")

    def test_sem_sinal_fica_sem_tipo_e_frase_livre_nao_conta(self):
        fundo = {"subagent_type": "general-purpose", "run_in_background": True}
        for pedido in ("", "leia o código e responda", "não editei nada", "evite editar", "apenas leia"):
            self.assertEqual(sombra.tipo_da_tarefa(dict(fundo, prompt=pedido)), (sombra.SEM_TIPO, None), pedido)
        self.assertEqual(sombra.linha("Agent", dict(fundo, prompt="x"))["comparacao"], "sem_tabela")

    def test_token_vence_a_regra_estrutural(self):
        self.assertEqual(sombra.tipo_da_tarefa({"prompt": "tipo_tarefa: codigo-aberto\nsó leitura do README",
                                                "run_in_background": False}), ("codigo-aberto", "token"))
        self.assertEqual(sombra.tipo_da_tarefa({"subagent_type": "Explore", "prompt": "não edite"}), ("leitura", "papel"))

    def test_valor_real_do_herdado_vem_da_conversa_ou_fica_null(self):
        conversa = self.transcricao()
        item = sombra.linha("Agent", {"subagent_type": "general-purpose"}, transcript_path=conversa)
        # esforço herdado fica null: não há prova de que o subagente herda o da conversa
        self.assertEqual((item["modelo"], item["esforco"], item["modelo_real"], item["esforco_real"]),
                         ("herdado", "herdado", "opus", None))
        explicito = sombra.linha("Agent", {"model": "sonnet", "effort": "low"}, transcript_path=conversa)
        self.assertEqual((explicito["modelo_real"], explicito["esforco_real"]), ("sonnet", "low"))
        # papel com modelo próprio, sessão e transcrição ausente: sem fonte, null
        for nome, entrada, caminho in (("Agent", {"subagent_type": "Explore"}, conversa),
                                       ("mcp__ccd_session__start_session", {"initiation": "user_asked"}, conversa),
                                       ("Agent", {}, str(self.home / "nao-existe.jsonl"))):
            item = sombra.linha(nome, entrada, transcript_path=caminho)
            self.assertEqual((item["modelo_real"], item["esforco_real"]), (None, None), entrada)
        with patch.dict(os.environ, CLAUDE_CODE_SUBAGENT_MODEL="claude-haiku-5-5", CLAUDE_EFFORT="low"):
            item = sombra.linha("Agent", {}, transcript_path=conversa)
            self.assertEqual((item["modelo_real"], item["esforco_real"]), ("haiku", None))
            # fork roda com o modelo do pai, mesmo com a variável
            fork = sombra.linha("Agent", {"subagent_type": "fork"}, transcript_path=conversa)
            self.assertEqual((fork["modelo"], fork["modelo_real"], fork["esforco_real"]), ("fork", "opus", None))

    def test_sessao_nao_le_a_transcricao(self):
        conversa = self.transcricao()
        with patch.object(sombra, "da_conversa", side_effect=AssertionError("leu a transcrição")) as lida:
            for entrada in ({"initiation": "user_asked"}, {"initiation": "user_asked", "context": "fork"}):
                item = sombra.linha("mcp__ccd_session__start_session", entrada, transcript_path=conversa)
                self.assertEqual((item["modelo_real"], item["esforco_real"]), (None, None))
            lida.assert_not_called()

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
        self.assertEqual(sombra.linha("Agent", {"run_in_background": False})["escolha"], "regra")  # regra estrutural
        self.assertEqual(sombra.linha("Agent", fundo)["escolha"], "padrao")
        # fork usa o modelo do pai: model ou effort na chamada não é escolha do agente
        self.assertEqual(sombra.linha("Agent", {"subagent_type": "fork", "model": "haiku", "effort": "low"})["escolha"],
                         "padrao")
        with patch.dict(os.environ, CLAUDE_CODE_SUBAGENT_MODEL="haiku"):
            self.assertEqual(sombra.linha("Agent", fundo)["escolha"], "pessoa")
            self.assertEqual(sombra.linha("Agent", {"subagent_type": "fork"})["escolha"], "padrao")
            sessao = sombra.linha("mcp__ccd_session__start_session", {"initiation": "user_asked"})
            self.assertEqual(sessao["escolha"], "padrao")  # a variável vale só para subagente
        # ANTHROPIC_MODEL e o model do settings valem para a conversa principal, não para o subagente
        (self.home / "settings.json").write_text(json.dumps({"model": "sonnet"}), encoding="utf-8")
        with patch.dict(os.environ, ANTHROPIC_MODEL="opus"):
            self.assertEqual(sombra.linha("Agent", fundo)["escolha"], "padrao")
            self.assertEqual(sombra.linha("mcp__ccd_session__start_session", {"initiation": "user_asked"})["escolha"],
                             "padrao")

    def sessao_gravada(self, raiz, chamadas):
        (raiz / "repo").mkdir(parents=True, exist_ok=True)
        linhas = [{"type": "assistant", "timestamp": utc, "message": {"content": [
            {"type": "tool_use", "id": ident, "name": "Agent", "input": entrada}]}} for utc, ident, entrada in chamadas]
        (raiz / "repo/s1.jsonl").write_text("\n".join(json.dumps(item) for item in linhas), encoding="utf-8")

    def foto(self):
        return sorted((str(caminho), caminho.stat().st_mtime_ns) for caminho in self.home.rglob("*"))

    def test_cobertura_reaplica_a_regra_ao_registro_sem_gravar(self):
        raiz = self.home / "projects"
        self.sessao_gravada(raiz, [
            ("2026-12-27T15:00:00.000Z", "t1", {"prompt": "ache", "run_in_background": False}),
            ("2026-12-27T15:10:00.000Z", "t2", {"prompt": "implemente"}),
            ("2026-12-27T15:20:00.000Z", "t3", {"prompt": "só leitura"})])
        hora = lambda utc: time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(calendar.timegm(
            time.strptime(utc, "%Y-%m-%dT%H:%M:%S")) + 20))
        registro = self.home / "modelo-sombra.jsonl"
        registro.write_text("\n".join(json.dumps(item) for item in (
            {"forma": "subagente", "tipo": "sem-tipo", "sessao": "s1", "ts": hora("2026-12-27T15:00:00")},
            {"forma": "subagente", "tipo": "sem-tipo", "sessao": "s1", "ts": hora("2026-12-27T15:10:00")},
            # o tool_use_id vence a hora: aponta para t3, que tem a marca
            {"forma": "subagente", "tipo": "sem-tipo", "sessao": "s1", "ts": hora("2026-12-27T15:10:00"),
             "tool_use_id": "t3"},
            {"forma": "subagente", "tipo": "sem-tipo", "sessao": "s2", "ts": hora("2026-12-27T15:10:00")},
            {"forma": "sessao", "tipo": "sem-tipo", "sessao": "s1"})) + "\nquebrado\n", encoding="utf-8")
        antes = self.foto()
        self.assertEqual(sombra.cobertura_do_registro(raiz=raiz), {
            "sem-tipo -> leitura (estrutural)": 2, "sem-tipo -> sem-tipo": 1, "sem-tipo -> sem chamada achada": 1})
        self.assertEqual(antes, self.foto())

    def test_retroativo_le_os_subagentes_gravados_sem_mudar_nada(self):
        raiz = self.home / ".claude/projects"
        pasta = raiz / "repo/s1/subagents"
        pasta.mkdir(parents=True)
        # a chamada da conversa é o que o hook via; o requestShape do meta não entra na regra
        self.sessao_gravada(raiz, [("2026-12-27T15:00:00.000Z", "ta", {"subagent_type": "general-purpose",
                                                                       "prompt": "ache o bug", "run_in_background": False}),
                                   ("2026-12-27T15:01:00.000Z", "te", {"subagent_type": "general-purpose",
                                                                       "prompt": "ache o bug"})])
        opus = {"input_tokens": 1_000_000, "output_tokens": 0}
        def gravado(nome, meta, pedido, partes=()):
            (pasta / (nome + ".meta.json")).write_text(json.dumps(meta), encoding="utf-8")
            linhas = [{"type": "user", "message": {"content": [{"type": "text", "text": pedido}]}},
                      {"type": "assistant", "message": {"id": nome, "model": "claude-opus-5-5", "usage": opus,
                                                        "content": list(partes)}}, "quebrado"]
            (pasta / (nome + ".jsonl")).write_text("\n".join(json.dumps(item) for item in linhas), encoding="utf-8")
        editar = lambda caminho: {"type": "tool_use", "name": "Edit", "input": {"file_path": caminho}}
        gravado("a", {"agentType": "general-purpose", "requestShape": "foreground", "toolUseId": "ta"}, "ache o bug")
        gravado("e", {"agentType": "general-purpose", "requestShape": "foreground", "toolUseId": "te"}, "ache o bug")
        gravado("b", {"agentType": "general-purpose", "requestShape": "background"}, "Só leitura.",
                [editar("C:/repo/relatorio.md")])
        gravado("c", {"agentType": "general-purpose", "requestShape": "foreground"}, "implemente",
                [editar("C:/repo/app.py"), editar("C:/Temp/x.py")])
        gravado("d", {"agentType": "Explore", "requestShape": "background"}, "tipo_tarefa: mecanico")
        antes = self.foto()
        soma = sombra.retroativo(raiz)
        grupo = lambda total, achada, codigo, texto: {"total": total, "chamada_achada": achada, "editou_codigo": codigo,
                                                      "escreveu_texto": texto, "opus": total, "custo_opus_usd": 4.0 * total}
        self.assertEqual(soma, {"leitura (estrutural)": grupo(2, 1, 0, 1), "sem-tipo": grupo(2, 1, 1, 0),
                                "mecanico (token)": grupo(1, 0, 0, 0)})
        self.assertEqual(antes, self.foto())
        # main --retroativo também só lê: nada novo nem alterado na pasta, nenhum registro da sombra
        saida = io.StringIO()
        with patch.object(sombra.Path, "home", return_value=self.home), redirect_stdout(saida):
            self.assertEqual(sombra.main(["--retroativo"]), 0)
        self.assertIn("leitura (estrutural): 2 subagentes", saida.getvalue())
        self.assertEqual(antes, self.foto())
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
        # sem run_in_background na chamada, não há sinal de primeiro plano
        self.assertEqual((item["forma"], item["tipo"], item["origem_tipo"], item["modelo"], item["esforco"],
                          item["teria_modelo"], item["sessao"]),
                         ("subagente", "sem-tipo", None, "sonnet", "herdado", None, "s1"))
        self.assertEqual((item["modelo_real"], item["esforco_real"], item["escolha"], item["tool_use_id"], item["descricao"]),
                         ("sonnet", None, "agente", "toolu_9", "Achar testes"))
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


    def test_tipo_tarefa_por_regra_fixa(self):
        self.assertEqual(sombra.tipo_tarefa({"subagent_type": "Explore", "description": "Corrigir o bug"}), ("leitura", "papel"))
        self.assertEqual(sombra.tipo_tarefa({"prompt": "tipo_tarefa: codigo-aberto"}), ("edicao", "token"))
        casos = {"Revisar o plano do Quadro": "revisao", "Decidir o formato": "decisao", "Implementar a busca": "edicao",
                 "Renomear arquivos": "mecanico", "Buscar SubagentStart nos hooks": "leitura",
                 "Fetch hooks docs fields": "leitura", "Olá": "desconhecido",
                 # a primeira raiz da descrição vale, não a primeira da lista (revisão do #1073)
                 "Implementar validação do campo": "edicao", "Corrigir bug crítico no hook": "edicao",
                 "Atualizar a planilha de custos": "edicao", "Revisar o plano": "revisao",
                 "Atualizar versão do pacote": "mecanico", "Fixing the parser": "edicao", "Fixed tests": "edicao",
                 "Alterar o hook": "edicao", "Mudança no cadastro": "edicao",
                 "Listar alternativas": "leitura", "Mudo de ideia": "desconhecido"}
        for descricao, tipo in casos.items():
            self.assertEqual(sombra.tipo_tarefa({"subagent_type": "general-purpose", "description": descricao})[0], tipo,
                             descricao)

    def test_medidas_so_numeros(self):
        texto = ("Veja skills/yabook/scripts/x.py, C:/Users/a/b.md e hooks/claude.json; o #974, o PR 1043 e "
                 "https://github.com/ya-labs/YABook/pull/1043. Leia README.md, sem contar prompt/description.")
        self.assertEqual(sombra.medidas(texto), dict(pedido_chars=len(texto), pedido_tokens=(len(texto) + 3) // 4,
                                                     caminhos=4, prs_issues=2))
        self.assertEqual(sombra.medidas(None)["pedido_chars"], 0)

    def test_abertura_grava_tamanho_e_card_sem_texto(self):
        import hashlib
        raiz = self.home / "tasks"
        (raiz / "local/sessoes").mkdir(parents=True); (raiz / "tarefas").mkdir()
        (self.home / "config.json").write_text(json.dumps({"tasks": {"root": str(raiz)}}), encoding="utf-8")
        (raiz / "local/sessoes" / (hashlib.sha256(b"s1").hexdigest() + ".json")).write_text(
            json.dumps({"ativa": "issue-x"}), encoding="utf-8")
        (raiz / "tarefas/issue-x.md").write_text("---\nid: issue-x\nnumero: 1061\nsize: 3\n---\n", encoding="utf-8")
        pedido = "Leia skills/a.py e diga o que faz o segredo-unico"
        item = sombra.gravar("Agent", {"subagent_type": "general-purpose", "description": "Ler o script",
                                       "prompt": pedido, "model": "sonnet"}, "s1", tool_use_id="t1")
        self.assertEqual((item["tipo_tarefa"], item["tarefa"], item["card"], item["size"], item["caminhos"], item["modelo_pedido"]),
                         ("leitura", "issue-x", 1061, 3, 1, "sonnet"))
        self.assertEqual(item["pedido_chars"], len(pedido))
        self.assertNotIn("segredo-unico", (self.home / "modelo-sombra.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(sombra.card_ativo("outra"), (None, None, None))

    def test_fim_soma_tokens_e_liga_pela_chamada(self):
        pasta = self.home / "subagents"; pasta.mkdir()
        transcricao = pasta / "agent-a1.jsonl"
        uso = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 20}
        linhas = [{"type": "user", "message": {"content": "pedido secreto"}},
                  {"type": "assistant", "effort": "low", "message": {"id": "m1", "model": "claude-sonnet-5", "usage": uso}},
                  {"type": "assistant", "effort": "low", "message": {"id": "m1", "model": "claude-sonnet-5", "usage": uso}},
                  {"type": "assistant", "message": {"id": "m2", "model": "claude-sonnet-5", "usage": uso}}]
        transcricao.write_text("\n".join(map(json.dumps, linhas)) + "\n", encoding="utf-8")
        (pasta / "agent-a1.meta.json").write_text(json.dumps({"toolUseId": "t1", "model": "claude-sonnet-5"}), encoding="utf-8")
        evento = {"session_id": "s1", "agent_id": "a1", "agent_type": "general-purpose",
                  "agent_transcript_path": str(transcricao), "last_assistant_message": "resposta secreta"}
        with patch("sys.stdin", io.TextIOWrapper(io.BytesIO(json.dumps(evento).encode()))):
            self.assertEqual(sombra.main(["--fim"]), 0)
        [item] = [json.loads(l) for l in (self.home / "modelo-sombra-fim.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual((item["tool_use_id"], item["respostas"], item["entrada"], item["saida"], item["cache_leitura"],
                          item["modelo"], item["esforco"]), ("t1", 2, 20, 10, 200, "sonnet", "low"))
        self.assertGreater(item["custo_usd"], 0)
        self.assertNotIn("secret", json.dumps(item))
        with patch.object(sombra, "TRANSCRICAO_MAX", 10):
            grande = sombra.fim(evento)
        self.assertEqual((grande["transcricao_grande"], grande["saida"], grande["tool_use_id"]), (True, None, "t1"))

    def test_fim_sem_transcricao_grava_a_linha_com_nulos(self):
        for caminho in ("", str(self.home)):
            item = sombra.fim({"session_id": "s1", "agent_id": "a1", "agent_transcript_path": caminho})
            self.assertEqual((item["agent_id"], item["saida"], item["custo_usd"], item["transcricao_grande"]),
                             ("a1", None, None, False))
        self.assertEqual(len((self.home / "modelo-sombra-fim.jsonl").read_text(encoding="utf-8").splitlines()), 2)

    def test_escrita_em_paralelo_nao_perde_nem_mistura_linhas(self):
        path, vezes = self.home / "paralelo.jsonl", 300
        codigo = ("import sys; sys.path.insert(0, sys.argv[1]); import modelo_sombra as s; from pathlib import Path\n"
                  "for i in range(%d): s._anexar(Path(sys.argv[2]), {'p': sys.argv[3], 'i': i, 'x': 'y' * 200})" % vezes)
        processos = [subprocess.Popen([sys.executable, "-c", codigo, str(SCRIPT.parent), str(path), str(n)])
                     for n in range(3)]
        self.assertEqual([processo.wait(60) for processo in processos], [0, 0, 0])
        linhas = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(linhas), 3 * vezes)
        self.assertEqual(len({(item["p"], item["i"]) for item in map(json.loads, linhas)}), 3 * vezes)

    def test_fim_registrado_no_subagentstop_sem_bloquear(self):
        [grupo] = json.loads((ROOT / "hooks/claude.json").read_text(encoding="utf-8"))["hooks"]["SubagentStop"]
        comando = grupo["hooks"][0]
        self.assertEqual(comando["args"][-1], "--fim")
        self.assertTrue(comando["async"])

if __name__ == "__main__":
    unittest.main()
