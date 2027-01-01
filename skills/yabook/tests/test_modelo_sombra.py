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
        for nome in ("ANTHROPIC_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL", "CLAUDE_EFFORT", "CLAUDE_CODE_EFFORT_LEVEL",
                     "CLAUDE_CODE_SUBAGENT_MODEL_FORCE"):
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
        grupos = json.loads((ROOT / "hooks/claude.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
        [grupo] = [item for item in grupos if "modelo_sombra.py" in " ".join(item["hooks"][0]["args"])]
        filtro = re.compile("^(%s)$" % grupo["matcher"])
        for nome in ("Agent", "Task", "mcp__ccd_session__start_session"):
            self.assertTrue(filtro.match(nome), nome)
        for nome in ("Bash", "Edit", "AskUserQuestion", "mcp__ccd_session__dismiss_task"):
            self.assertFalse(filtro.match(nome), nome)
        self.assertIn("modelo_sombra.py", " ".join(grupo["hooks"][0]["args"]))

    def test_acao_vem_do_cargo_e_vence_o_campo(self):
        for papel, acao in (("yabook:revisor-as-cegas", "revisar"), ("yabook:critico", "criticar"), ("Plan", "planejar"),
                            ("yabook:provador-real", "provar"), ("yabook:pesquisador", "ler"), ("web-fetch", "ler")):
            for resto in ({}, {"prompt": "Só leitura, não edite nada."}, {"prompt": "tipo_tarefa: programar"},
                          {"description": "Implementar a tela", "run_in_background": False}):
                item = sombra.linha("Agent", dict(resto, subagent_type=papel))
                self.assertEqual((item["acao"], item["origem_acao"], item["regra"]), (acao, "cargo", sombra.REGRA), (papel, resto))

    def test_todo_cargo_do_plugin_tem_acao(self):
        for path in (ROOT / "skills/yabook/agents").glob("*.md"):
            self.assertIn("yabook:" + path.stem, sombra.CARGOS)

    def test_generico_so_tem_acao_pelo_campo_no_comeco(self):
        for papel in ("general-purpose", "claude", "fork", "", "outro:revisor-as-cegas"):
            campo = lambda pedido: sombra.acao_da_chamada({"subagent_type": papel, "prompt": pedido, "description": "Revisar o PR"})
            for pedido in ("tipo_tarefa: revisar", "\ntipo_tarefa: revisar\r\nVeja o PR"):
                self.assertEqual(campo(pedido), ("revisar", "campo"), (papel, pedido))
            # frase livre, campo citado no meio, com mais texto na linha ou com valor fora da lista
            for pedido in ("", "revise o código", "Só leitura: ache o defeito", "read-only", "Corrija `tipo_tarefa: ler`",
                           "Contexto\ntipo_tarefa: ler", "tipo_tarefa: ler ou programar", "tipo_tarefa: mecanico"):
                self.assertEqual(campo(pedido), ("não sei", None), (papel, pedido))
        for card in ("Card: @12", "Cards: @12, @13"):
            for pedido in (card + "\ntipo_tarefa: ler\nLeia.", "tipo_tarefa: ler\n%s\nLeia." % card, "\r\n%s\r\n\r\nTipo_tarefa: Ler.\r\nLeia." % card):
                item = sombra.linha("Agent", {"prompt": pedido})
                self.assertEqual((item["acao"], item["origem_acao"]), ("ler", "campo"), pedido)
            for meio in ("Leia.\ntipo_tarefa: ler", "> tipo_tarefa: ler", "```\ntipo_tarefa: ler\n```", "\n    tipo_tarefa: ler", "tipo_tarefa: leitura"):
                self.assertEqual(sombra.linha("Agent", {"prompt": card + "\n" + meio})["acao"], "não sei", meio)
        # esperar o ajudante terminar não diz o que ele faz
        self.assertEqual(sombra.acao_da_chamada({"run_in_background": False}), ("não sei", None))
        self.assertEqual(sombra.acao_da_chamada({"background": "tipo_tarefa: decidir"}), ("decidir", "campo"))

    def test_versao_anterior_do_plugin_ainda_le_o_tipo(self):
        for papel, tipo in (("yabook:revisor-as-cegas", "revisao"), ("Explore", "leitura"), ("general-purpose", "desconhecido")):
            self.assertEqual(sombra.linha("Agent", {"subagent_type": papel})["tipo_tarefa"], tipo)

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
            with patch.dict(os.environ, CLAUDE_CODE_EFFORT_LEVEL="high"):
                self.assertEqual(sombra.linha("Agent", {"subagent_type": "yabook:critico", "effort": "low"})["esforco_real"], "high")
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
        self.assertEqual(sombra.linha("Agent", {"subagent_type": "yabook:critico"})["escolha"], "cargo")
        self.assertEqual(sombra.linha("Agent", {"subagent_type": "Explore"})["escolha"], "padrao")
        self.assertEqual(sombra.linha("Agent", fundo)["escolha"], "padrao")
        # fork usa o modelo do pai: model ou effort na chamada não é escolha do agente
        self.assertEqual(sombra.linha("Agent", {"subagent_type": "fork", "model": "haiku", "effort": "low"})["escolha"],
                         "padrao")
        with patch.dict(os.environ, CLAUDE_CODE_SUBAGENT_MODEL="haiku"):
            self.assertEqual(sombra.linha("Agent", fundo)["escolha"], "pessoa")
            self.assertEqual(sombra.linha("Agent", {"subagent_type": "fork"})["escolha"], "padrao")
            self.assertEqual(sombra.linha("Agent", {"subagent_type": "yabook:critico"})["modelo_real"], "opus")  # o do cargo vence
            with patch.dict(os.environ, CLAUDE_CODE_SUBAGENT_MODEL_FORCE="1"):
                for entrada in (dict(fundo, model="opus"), {"subagent_type": "yabook:critico"}, {"subagent_type": "Explore"}):
                    item = sombra.linha("Agent", entrada)
                    self.assertEqual((item["escolha"], item["modelo_real"], item["teria_modelo"]), ("pessoa", "haiku", "haiku"))
            sessao = sombra.linha("mcp__ccd_session__start_session", {"initiation": "user_asked"})
            self.assertEqual(sessao["escolha"], "padrao")  # a variável vale só para subagente
        # ANTHROPIC_MODEL e o model do settings valem para a conversa principal, não para o subagente
        (self.home / "settings.json").write_text(json.dumps({"model": "sonnet"}), encoding="utf-8")
        with patch.dict(os.environ, ANTHROPIC_MODEL="opus"):
            self.assertEqual(sombra.linha("Agent", fundo)["escolha"], "padrao")
            self.assertEqual(sombra.linha("mcp__ccd_session__start_session", {"initiation": "user_asked"})["escolha"],
                             "padrao")

    def test_valor_que_a_documentacao_nao_lista_fica_desconhecido(self):
        def aberta(entrada, agente=None, **ambiente):
            with patch.dict(os.environ, ambiente):
                item = sombra.linha("Agent", entrada, transcript_path=conversa, agente=agente)
            return item["modelo_real"], item["escolha"], item["sem_modelo_real"]

        conversa, critico, generico = self.transcricao(), {"subagent_type": "yabook:critico"}, {"subagent_type": "general-purpose"}
        modelo, force = "CLAUDE_CODE_SUBAGENT_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL_FORCE"
        for valor, esperado in (("1", ("haiku", "pessoa", None)), ("TRUE", ("haiku", "pessoa", None)), ("on", ("haiku", "pessoa", None)),
                                ("0", ("opus", "cargo", None)), ("False", ("opus", "cargo", None)),
                                ("2", (None, None, "force_nao_listado")), ("", (None, None, "force_nao_listado"))):
            self.assertEqual(aberta(critico, **{modelo: "haiku", force: valor}), esperado, valor)
        # só o FORCE: todos com o modelo da conversa principal, menos o Explore; o web-fetch não é citado; o fork segue o pai
        self.assertEqual(aberta(dict(generico, model="haiku"), **{force: "1"}), ("opus", "pessoa", None))
        self.assertEqual(aberta(generico, agente="outro", **{force: "1"}), ("opus", "pessoa", None))
        for papel in ("Explore", "web-fetch"):
            self.assertEqual(aberta({"subagent_type": papel}, **{force: "1"}), (None, "pessoa", "papel_sem_modelo_conhecido"))
        self.assertEqual(aberta({"subagent_type": "fork"}, **{modelo: "haiku", force: "1"}), ("opus", "padrao", None))
        self.assertEqual(aberta(generico, **{modelo: "inherit"}), ("opus", "padrao", None))
        self.assertEqual(aberta(generico, **{modelo: "outro"}), (None, "pessoa", "modelo_nao_reconhecido"))
        self.assertEqual(aberta({"subagent_type": "Explore"}), (None, "padrao", "papel_sem_modelo_conhecido"))
        with patch.object(sombra, "do_cargo", return_value={"model": "inherit"}):  # o `inherit` do cargo vence a variável
            self.assertEqual(aberta(critico, **{modelo: "haiku"}), ("opus", "cargo", None))

    def test_esforco_desconhecido_leva_o_motivo(self):
        for entrada, nivel, esperado in (
                ({"subagent_type": "yabook:critico"}, None, ("medium", None)),
                ({"subagent_type": "yabook:critico", "effort": "low"}, None, ("low", None)),
                ({"subagent_type": "yabook:critico", "effort": "low"}, "max", ("max", None)),
                ({"subagent_type": "yabook:critico"}, "auto", (None, "nao_enviado")),
                ({"subagent_type": "yabook:critico"}, "unset", (None, "nao_enviado")),
                ({"subagent_type": "yabook:critico"}, "altissimo", (None, "esforco_nao_reconhecido")),
                ({"subagent_type": "fork"}, "max", (None, "nao_documentado")),
                ({}, None, (None, "herdado"))):
            with patch.dict(os.environ, {"CLAUDE_CODE_EFFORT_LEVEL": nivel} if nivel else {}):
                item = sombra.linha("Agent", entrada)
            self.assertEqual((item["esforco_real"], item["sem_esforco_real"]), esperado, (entrada, nivel))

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
            ("2026-12-27T15:00:00.000Z", "t1", {"prompt": "tipo_tarefa: ler"}),
            ("2026-12-27T15:10:00.000Z", "t2", {"prompt": "implemente"}),
            ("2026-12-27T15:20:00.000Z", "t3", {"subagent_type": "Plan"})])
        hora = lambda utc: time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(calendar.timegm(
            time.strptime(utc, "%Y-%m-%dT%H:%M:%S")) + 20))
        registro = self.home / "modelo-sombra.jsonl"
        registro.write_text("\n".join(json.dumps(item) for item in (
            {"forma": "subagente", "tipo": "sem-tipo", "sessao": "s1", "ts": hora("2026-12-27T15:00:00")},
            {"forma": "subagente", "tipo": "sem-tipo", "sessao": "s1", "ts": hora("2026-12-27T15:10:00")},
            # o tool_use_id vence a hora: aponta para t3, que tem cargo
            {"forma": "subagente", "tipo": "sem-tipo", "sessao": "s1", "ts": hora("2026-12-27T15:10:00"),
             "tool_use_id": "t3"},
            {"forma": "subagente", "tipo": "sem-tipo", "sessao": "s2", "ts": hora("2026-12-27T15:10:00")},
            {"forma": "subagente", "acao": "revisar", "regra": 2, "sessao": "s2", "papel": "yabook:revisor-as-cegas"},
            {"forma": "sessao", "tipo": "sem-tipo", "sessao": "s1"})) + "\nquebrado\n", encoding="utf-8")
        antes = self.foto()
        self.assertEqual(sombra.cobertura_do_registro(raiz=raiz), {
            "regra antiga: sem-tipo -> ler (campo)": 1, "regra antiga: sem-tipo -> planejar (cargo)": 1,
            "regra antiga: sem-tipo -> não sei": 1, "regra antiga: sem-tipo -> sem chamada achada": 1,
            "revisar -> revisar (cargo)": 1})
        self.assertEqual(antes, self.foto())

    def test_retroativo_le_os_subagentes_gravados_sem_mudar_nada(self):
        raiz = self.home / ".claude/projects"
        pasta = raiz / "repo/s1/subagents"
        pasta.mkdir(parents=True)
        # a chamada da conversa é o que o hook via; o requestShape do meta não entra na regra
        self.sessao_gravada(raiz, [("2026-12-27T15:00:00.000Z", "ta", {"subagent_type": "general-purpose",
                                                                       "prompt": "tipo_tarefa: ler"}),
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
        gravado("d", {"agentType": "yabook:critico", "requestShape": "background"}, "tipo_tarefa: ler")
        antes = self.foto()
        soma = sombra.retroativo(raiz)
        grupo = lambda total, achada, codigo, texto: {"total": total, "chamada_achada": achada, "editou_codigo": codigo,
                                                      "escreveu_texto": texto, "opus": total, "custo_opus_usd": 4.0 * total}
        self.assertEqual(soma, {"ler (campo)": grupo(1, 1, 0, 0), "não sei": grupo(3, 1, 1, 1),
                                "criticar (cargo)": grupo(1, 0, 0, 0)})
        self.assertEqual(antes, self.foto())
        # main --retroativo também só lê: nada novo nem alterado na pasta, nenhum registro da sombra
        saida = io.StringIO()
        with patch.object(sombra.Path, "home", return_value=self.home), redirect_stdout(saida):
            self.assertEqual(sombra.main(["--retroativo"]), 0)
        self.assertIn("não sei: 3 subagentes", saida.getvalue())
        self.assertEqual(antes, self.foto())
        self.assertFalse((self.home / "modelo-sombra.jsonl").exists())

    def test_sem_prova_vale_o_modelo_de_hoje(self):
        conversa = self.transcricao()
        for entrada, esperado in (
                ({"subagent_type": "yabook:revisor-as-cegas"}, ("opus", "medium", "nunca_desce", "igual")),
                ({"subagent_type": "yabook:pesquisador"}, ("opus", "medium", "sem_prova", "igual")),
                ({"subagent_type": "yabook:pesquisador", "model": "sonnet"}, ("sonnet", "medium", "sem_prova", "igual")),
                ({"subagent_type": "general-purpose", "prompt": "só leitura"}, ("opus", None, "sem_prova", "igual_modelo")),
                ({"subagent_type": "Explore"}, (None, None, "sem_prova", "sem_dado"))):  # o modelo dele não está na chamada
            item = sombra.linha("Agent", entrada, transcript_path=conversa)
            self.assertEqual((item["teria_modelo"], item["teria_esforco"], item["motivo_escolha"], item["comparacao"]), esperado, entrada)
        self.assertIsNone(sombra.linha("Bash", {"command": "ls"}))

    def test_revisar_e_decidir_nao_descem_nem_com_linha_provada(self):
        barato = dict.fromkeys(sombra.ACOES, ("haiku", "low"))
        with patch.dict(sombra.PROVADAS, barato):
            for acao in ("revisar", "decidir", "planejar", "criticar"):
                item = sombra.linha("Agent", {"prompt": "tipo_tarefa: " + acao, "model": "opus", "effort": "high"})
                self.assertEqual((item["teria_modelo"], item["teria_esforco"], item["motivo_escolha"]), ("opus", "high", "nunca_desce"), acao)
            item = sombra.linha("Agent", {"prompt": "tipo_tarefa: ler", "model": "opus", "effort": "high"})
            self.assertEqual((item["teria_modelo"], item["motivo_escolha"], item["comparacao"]), ("haiku", "provado", "mais_barato"))
            with patch.dict(os.environ, CLAUDE_CODE_SUBAGENT_MODEL="opus"):  # a escolha da pessoa ganha da linha provada
                item = sombra.linha("Agent", {"prompt": "tipo_tarefa: ler"})
            self.assertEqual((item["escolha"], item["teria_modelo"], item["motivo_escolha"]), ("pessoa", "opus", "pessoa"))

    def test_sessao_so_quando_abre_e_com_o_modelo_que_vale(self):
        abrir = "mcp__ccd_session__start_session"
        for initiation in ("offer", "own_initiative"):
            self.assertIsNone(sombra.linha(abrir, {"initiation": initiation, "context": "fresh", "model": "opus"}))
        self.assertIsNone(sombra.linha(abrir, {"proposal_id": "p1"}))
        fresh = sombra.linha(abrir, {"initiation": "user_asked", "context": "fresh", "model": "opus", "effort": "low"})
        self.assertEqual((fresh["forma"], fresh["modelo"], fresh["esforco"]), ("sessao", "opus", "low"))
        sem_context = sombra.linha(abrir, {"initiation": "user_asked", "model": "claude-sonnet-5-6", "effort": "low",
                                           "prompt": "tipo_tarefa: ler"})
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
        self.assertEqual((item["forma"], item["acao"], item["origem_acao"], item["modelo"], item["esforco"],
                          item["teria_modelo"], item["sessao"]),
                         ("subagente", "não sei", None, "sonnet", "herdado", "sonnet", "s1"))
        self.assertEqual((item["modelo_real"], item["esforco_real"], item["escolha"], item["tool_use_id"], item["descricao"]),
                         ("sonnet", None, "agente", "toolu_9", "Achar testes"))
        self.assertNotIn("ache os testes", json.dumps(item, ensure_ascii=False))

    def test_soma_por_tipo_le_a_rotacao_e_ignora_lixo(self):
        sombra.gravar("Agent", {"subagent_type": "Explore", "model": "opus", "effort": "low"})
        path = self.home / "modelo-sombra.jsonl"
        path.replace(path.with_suffix(".jsonl.1"))
        sombra.gravar("Agent", {"subagent_type": "Explore", "model": "sonnet", "effort": "low"})
        sombra.gravar("mcp__ccd_session__start_session", {"initiation": "user_asked", "context": "fresh",
                                                          "background": "tipo_tarefa: revisar", "model": "opus",
                                                          "effort": "medium"})
        with path.open("a", encoding="utf-8") as stream:
            stream.write("1\n[]\nquebrado\n" + json.dumps(dict(ts="9999", tipo="leitura", comparacao="mais_barato")) + "\n")
        self.assertEqual(sombra.somar(), {"ler": {"total": 2, "igual": 2}, "revisar": {"total": 1, "igual": 1},
                                          "regra antiga: leitura": {"total": 1, "mais_barato": 1}})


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
        self.assertEqual((item["acao"], item["tarefa"], item["card"], item["size"], item["caminhos"], item["modelo_pedido"]),
                         ("não sei", "issue-x", 1061, 3, 1, "sonnet"))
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
        (self.home / "modelo-sombra-fim.jsonl").unlink()
        with patch.object(sombra, "TRANSCRICAO_MAX", 10):
            grande = sombra.fim(evento)
        self.assertEqual((grande["transcricao_grande"], grande["saida"], grande["tool_use_id"]), (True, None, "t1"))

    def fins(self):
        return [json.loads(texto) for texto in (self.home / "modelo-sombra-fim.jsonl").read_text(encoding="utf-8").splitlines()]

    def ajudante(self, agente, chamada, respostas, tipo="general-purpose", **ficha):
        pasta = self.home / "s1/subagents"; pasta.mkdir(parents=True, exist_ok=True)
        uso = {"input_tokens": 1, "output_tokens": 2, "cache_read_input_tokens": 3, "cache_creation_input_tokens": 4}
        linhas = [{"type": "user", "timestamp": "2026-12-30T10:00:00.000Z", "message": {"content": "pedido"}}]
        linhas += [{"type": "assistant", "effort": "medium", "timestamp": "2026-12-30T10:0%d:00.000Z" % n, "message": {
            "id": "m%d" % n, "model": "claude-opus-5-6", "usage": uso, "content": [], "stop_reason": "end_turn"}}
            for n in range(1, respostas + 1)]
        path = pasta / ("agent-%s.jsonl" % agente)
        path.write_text("".join(json.dumps(linha) + "\n" for linha in linhas), encoding="utf-8")
        path.with_name("agent-%s.meta.json" % agente).write_text(json.dumps(dict(ficha, toolUseId=chamada, agentType=tipo)), encoding="utf-8")
        return {"session_id": "s1", "agent_id": agente, "agent_type": tipo, "transcript_path": str(self.home / "s1.jsonl"),
                "agent_transcript_path": str(path)}

    def test_retomado_tem_uma_linha_com_o_total_substituido(self):
        sombra.fim(self.ajudante("a1", "t1", 1)); sombra.fim(self.ajudante("a2", "t2", 1))
        fins = self.home / "modelo-sombra-fim.jsonl"
        with fins.open("a", encoding="utf-8") as stream:  # a versão anterior do plugin acrescenta em vez de trocar
            stream.write(json.dumps(dict(tool_use_id="t1", respostas=2, entrada=2)) + "\nquebrado\n")
        evento = self.ajudante("a1", "t1", 3)
        sombra.fim(evento)
        linhas = [texto for texto in fins.read_text(encoding="utf-8").splitlines()]
        self.assertEqual((len(linhas), linhas.count("quebrado")), (3, 1))
        item = json.loads(linhas[-1])
        self.assertEqual([item[campo] for campo in ("tool_use_id", "entrada", "saida", "cache_leitura", "cache_escrita", "modelo_completo",
                                                    "esforco", "comeco", "como_terminou", "regra")],
                         ["t1", 3, 6, 9, 12, "claude-opus-5-6", "medium", "2026-12-30T10:00:00+00:00", "ok", sombra.REGRA])
        self.assertTrue(item["fim"])
        with patch.object(sombra, "_ler", side_effect=PermissionError):  # leitura que falhou não apaga os números
            sombra.fim(evento)
        self.assertEqual([json.loads(t)["entrada"] for t in fins.read_text(encoding="utf-8").splitlines() if '"t1"' in t], [3])
        with patch.object(sombra, "TRANSCRICAO_MAX", 10):  # passou do limite: total velho, com o fim novo e a marca
            sombra.fim(evento)
        ultimo = json.loads(fins.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((ultimo["entrada"], ultimo["transcricao_grande"]), (3, True))
        self.assertGreater(ultimo["fim"], item["fim"])
        fins.replace(fins.with_suffix(".jsonl.1"))  # rodou para o arquivo antigo: sai de lá
        sombra.fim(self.ajudante("a1", "t1", 4))
        self.assertEqual([item["entrada"] for item in self.fins()], [4])
        self.assertNotIn('"t1"', fins.with_suffix(".jsonl.1").read_text(encoding="utf-8"))

    def test_fim_de_agente_interno_do_claude_nao_ganha_linha(self):
        self.assertIsNone(sombra.fim({"session_id": "s1", "agent_id": "a9", "agent_type": "", "agent_transcript_path": str(self.home / "nada.jsonl")}))
        self.assertFalse((self.home / "modelo-sombra-fim.jsonl").exists())

    def test_ajudante_que_terminou_sem_aviso_e_recolhido(self):
        for chamada in ("t1", "t2", "t3"):
            sombra.gravar("Agent", {"subagent_type": "web-fetch"}, "s1", tool_use_id=chamada)
        self.ajudante("a1", "t1", 2, "web-fetch", finished=True)
        self.ajudante("a2", "t2", 1, "web-fetch")  # ainda trabalhando
        self.ajudante("a4", "t4", 1, "web-fetch", finished=True)  # sem abertura gravada
        interno = {"session_id": "s1", "agent_id": "a9", "agent_type": "", "transcript_path": str(self.home / "s1.jsonl")}
        for _ in range(2):  # a segunda vez não repete
            sombra.hook_fim(io.StringIO(json.dumps(interno)))
        [item] = self.fins()
        self.assertEqual((item["tool_use_id"], item["agent_id"], item["agent_type"], item["entrada"], item["modelo"], item["fim"]),
                         ("t1", "a1", "web-fetch", 2, "opus", "2026-12-30T10:02:00+00:00"))

    def test_fim_sem_transcricao_grava_a_linha_com_nulos(self):
        for caminho in ("", str(self.home)):
            item = sombra.fim({"session_id": "s1", "agent_id": "a1", "agent_type": "Explore", "agent_transcript_path": caminho})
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
