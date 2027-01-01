"""Cargo do ajudante em cada card (#1108), pelos eventos reais do hook: abrir, terminar, retomar e base ocupada."""
import datetime
import hashlib
import io
import itertools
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import modelo_sombra as sombra
from memory_runtime.file_lock import file_lock
from tasks_runtime import capture, events, fronts, participations, sync_data
from tasks_runtime.batch import Capture
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

SCRIPT = Path(sombra.__file__)
ROOT = SCRIPT.parents[3]
USO = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 20}


class ParticipacoesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"), CLAUDE_CONFIG_DIR=str(self.home / "claude"))
        env.start(); self.addCleanup(env.stop)
        self.root = self.home / "tasks"
        scaffold(self.root)
        self.cfg = dict(tasks=dict(root=str(self.root), machine="casa"))
        (self.home / "config.json").write_text(json.dumps(self.cfg), encoding="utf-8")
        self.store = TaskStore(self.root)
        self.card = Tasks(self.store, self.cfg["tasks"]).add("tarefa", "Card de exemplo")["id"]
        self.numero = self.store.get(self.card)["data"]["numero"]
        self.titulo = "Revisar o card %d" % self.numero  # o que o ajudante recebe como título, salvo aviso em contrário
        self.pasta = self.home / "claude/projects/p/s1/subagents"; self.pasta.mkdir(parents=True)
        self.escolher(self.card)

    def escolher(self, card):
        path = self.root / "local/sessoes" / (hashlib.sha256(b"s1").hexdigest() + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"ativa": card} if card else {}), encoding="utf-8")

    def evento(self, modo, dados):
        saida = io.StringIO()
        with patch("sys.stdin", io.TextIOWrapper(io.BytesIO(json.dumps(dados).encode()))), redirect_stdout(saida):
            self.assertEqual(sombra.main([modo]), 0)
        papel = (dados.get("tool_input") or {}).get("subagent_type") or "general-purpose"
        if modo != "--hook" or papel not in ("general-purpose", "claude", "fork"):
            self.assertEqual(saida.getvalue(), "")  # nunca escreve na conversa
        elif saida.getvalue():  # quem desenvolve ouve só do card que falta no pedido (@1369)
            self.assertIn("ajudante de desenvolvimento sem card", json.loads(saida.getvalue())["hookSpecificOutput"]["additionalContext"])

    def abrir(self, chamada, tipo="yabook:critico", pai=None):
        self.evento("--hook", {"session_id": "s1", "transcript_path": str(self.pasta.parent) + ".jsonl", "tool_name": "Agent", "tool_use_id": chamada, "agent_id": pai,
                               "tool_input": {"subagent_type": tipo, "description": "rotulo-secreto", "prompt": "pedido-secreto"}})

    def registro(self, agente, chamada, respostas, comeco="2026-12-10T12:00:00.000Z", pai=None, ultima=None, tipo="yabook:critico"):
        linhas = [{"type": "user", "timestamp": comeco, "message": {"content": "pedido-secreto"}}]
        linhas += [{"type": "assistant", "effort": "low", "message": {
            "id": "m%d" % n, "model": "claude-sonnet-5", "stop_reason": "end_turn", "content": [], "usage": USO}} for n in range(respostas)]
        path = self.pasta / ("agent-%s.jsonl" % agente)
        path.write_text("".join(json.dumps(item) + "\n" for item in linhas + ([ultima] if ultima else [])), encoding="utf-8")
        path.with_name("agent-%s.meta.json" % agente).write_text(
            json.dumps(dict(toolUseId=chamada, agentType=tipo, description=self.titulo, **({"parentAgentId": pai} if pai else {}))), encoding="utf-8")
        return path

    def terminar(self, agente, tipo="yabook:critico"):
        self.evento("--fim", {"session_id": "s1", "agent_id": agente, "agent_type": tipo,
                              "agent_transcript_path": str(self.pasta / ("agent-%s.jsonl" % agente))})

    def gravadas(self):
        return [json.loads(line) for path in sorted((self.root / "participacoes").glob("*.jsonl"))
                for line in path.read_text(encoding="utf-8").splitlines()]

    def test_fim_grava_o_cargo_no_card_do_titulo_sem_o_pedido(self):
        outro = Tasks(self.store, self.cfg["tasks"]).add("tarefa", "Card ativo no chat")["id"]
        self.escolher(outro)
        self.abrir("t1")
        self.escolher(None)  # trocar de card depois não muda a linha
        self.registro("a1", "t1", 2)
        self.terminar("a1")
        [row] = self.gravadas()
        self.assertEqual((row["tarefa"], row["cargo"], row["agent_type"], row["tool_use_id"], row["tool_use_id_pai"]),
                         (self.card, "Crítico", "yabook:critico", "t1", None))
        self.assertEqual((row["origem_card"], row["card_do_chat"], row["pr"], row["papel"], row["motivo"], row["prova_do_motivo"]),
                         ("titulo", outro, None, "yabook:critico", None, None))
        self.assertEqual((row["entrada"], row["saida"], row["cache_leitura"], row["cache_escrita"], row["modelo"], row["esforco"]),
                         (20, 10, 200, 40, "claude-sonnet-5", "low"))
        self.assertEqual(row["sessao"], hashlib.sha256(b"s1").hexdigest())
        self.assertEqual(datetime.datetime.fromisoformat(row["comeco"]),
                         datetime.datetime.fromisoformat("2026-12-10T12:00:00+00:00"))
        self.assertNotIn("secreto", json.dumps(row))

    def test_frente_do_card_igual_a_da_tela(self):
        pasta = self.root / "frentes"; pasta.mkdir()
        for nome, cards in (("Outra", ["x"]), ("Exemplo", [self.card])):
            (pasta / (nome.lower() + ".json")).write_text(json.dumps(dict(nome=nome, cards=[dict(tarefa=c) for c in cards])), encoding="utf-8")
        self.abrir("t1"); self.registro("a1", "t1", 1); self.terminar("a1")
        self.assertEqual([row["frente"] for row in self.gravadas()], ["Exemplo"])
        self.assertEqual(fronts.identities(self.store)[1][self.card]["nome"], "Exemplo")

    def test_retomado_troca_o_total_e_mantem_a_abertura(self):
        self.abrir("t1")
        self.registro("a1", "t1", 1); self.terminar("a1")
        self.registro("a1", "t1", 3)
        with patch.dict(participations.ROLES, {"yabook:critico": "Outro"}):  # mudar o cargo não altera o que foi gravado
            self.terminar("a1")
        [row] = self.gravadas()
        self.assertEqual((row["entrada"], row["cargo"]), (30, "Crítico"))

    def test_acao_da_abertura_nao_muda_nem_some_com_a_versao_anterior(self):
        self.abrir("t1", "yabook:revisor-as-cegas"); self.registro("a1", "t1", 1); self.terminar("a1", "yabook:revisor-as-cegas")
        acao = lambda: [(row["acao"], row["origem_acao"], row["regra"], row["tipo_tarefa"], row["entrada"]) for row in self.gravadas()]
        self.assertEqual(acao(), [("revisar", "cargo", sombra.REGRA, "revisao", 10)])
        with patch.dict(sombra.CARGOS, {"yabook:revisor-as-cegas": "ler"}):  # a tabela mudou depois da abertura
            self.registro("a1", "t1", 2); self.terminar("a1", "yabook:revisor-as-cegas")
        self.assertEqual(acao(), [("revisar", "cargo", sombra.REGRA, "revisao", 20)])
        [path] = (self.root / "participacoes").glob("*.jsonl")  # a versão anterior regrava sem os campos novos
        path.write_text("".join(json.dumps({k: v for k, v in row.items() if k not in participations.ACTION}, separators=(",", ":")) + "\n" for row in self.gravadas()), encoding="utf-8")
        self.registro("a1", "t1", 3); self.terminar("a1", "yabook:revisor-as-cegas")
        self.assertEqual(acao(), [("revisar", "cargo", sombra.REGRA, "revisao", 30)])

    def test_virada_do_mes_continua_em_uma_linha(self):
        store, medido = self.store, dict(comeco="2026-11-15T12:00:00+00:00", respostas=1, entrada=1, saida=1,
                                         cache_leitura=1, cache_escrita=1)
        for fim, entrada in (("2026-11-15T13:00:00+00:00", 1), ("2026-12-02T13:00:00+00:00", 9)):
            participations.record(store, "casa", participations.build_turns(store, "t1", "s1", None, None, {}, dict(medido, entrada=entrada), fim))
        [path] = (self.root / "participacoes").glob("*.jsonl")
        self.assertEqual((path.name, [row["entrada"] for row in self.gravadas()]), ("2026-11-casa.jsonl", [9]))

    def test_linha_do_filho_nao_se_confunde_com_a_do_pai(self):
        for chamada, pai, mes in (("t2", "t1", "10"), ("t1", None, "11"), ("t1", None, "11")):
            medido = dict(comeco="2026-%s-15T12:00:00+00:00" % mes)
            participations.record(self.store, "casa", participations.build_turns(
                self.store, chamada, "s1", None, pai, {}, medido, "2026-12-01T12:00:00+00:00"))
        self.assertEqual([(row["tool_use_id"], row["comeco"][5:7]) for row in self.gravadas()], [("t2", "10"), ("t1", "11")])
        self.assertEqual(len(list((self.root / "participacoes").glob("*.jsonl"))), 2)

    def test_ajudante_de_ajudante_tem_linha_propria(self):
        self.abrir("t1"); self.registro("a1", "t1", 1)
        self.abrir("t2", "yabook:pesquisador", pai="a1"); self.registro("a2", "t2", 4, pai="a1")
        self.terminar("a2", "yabook:pesquisador"); self.terminar("a1")
        rows = {row["tool_use_id"]: row for row in self.gravadas()}
        self.assertEqual((rows["t2"]["tool_use_id_pai"], rows["t2"]["entrada"], rows["t1"]["entrada"]), ("t1", 40, 10))

    def test_ajudante_de_ajudante_fica_com_o_card_de_quem_o_abriu(self):
        outro = Tasks(self.store, self.cfg["tasks"]).add("tarefa", "Card escolhido depois")["id"]
        self.abrir("t1"); self.registro("a1", "t1", 1)
        self.escolher(outro)  # a conversa troca de card com o ajudante trabalhando
        self.abrir("t2", "", pai="a1"); self.registro("a2", "t2", 1, pai="a1")
        self.abrir("t3", pai="a2")
        self.abrir("t4")
        self.abrir("t5", pai="sem-ficha")  # quem abriu não foi achado: vazio, não o card de agora
        self.escolher(None); self.abrir("t6")
        abertas = sombra.aberturas()
        self.assertEqual([abertas["t%d" % n]["tarefa"] for n in range(1, 7)], [self.card, self.card, self.card, outro, None, None])
        self.assertEqual((abertas["t2"]["card"], abertas["t2"]["modelo_real"]), (self.numero, "sonnet"))  # o modelo também é o dele

    def test_cargo_so_da_tabela_fechada(self):
        agentes = {"yabook:" + path.stem for path in (ROOT / "skills/yabook/agents").glob("*.md")}
        self.assertLessEqual(agentes, set(participations.ROLES))
        for tipo in ("general-purpose", "claude", "fork", "Explore", "Plan", "outro:critico", "", None):
            row = participations.build(self.store, "t", "s1", tipo, None, {}, {})
            self.assertEqual(row["cargo"], "sem cargo", tipo)

    def test_sem_card_e_sem_dado_ficam_vazios(self):
        self.escolher(None); self.titulo = "Sem card"
        self.abrir("t1", "claude"); self.registro("a1", "t1", 0, tipo="claude"); self.terminar("a1", "claude")
        [row] = self.gravadas()
        for campo in ("tarefa", "frente", "size", "modelo", "esforco", "entrada", "saida", "cache_leitura", "cache_escrita", "como_terminou"):
            self.assertIsNone(row[campo], campo)

    def test_como_terminou_so_com_certeza(self):
        interrompido = {"type": "user", "message": {"content": [{"type": "text", "text": "[Request interrupted by user]"}]}}
        falha = {"type": "assistant", "isApiErrorMessage": True, "message": {"content": []}}
        entrega = {"type": "assistant", "message": {"stop_reason": "tool_use", "content": [{"type": "tool_use", "name": "SubagentHandback"}]}}
        aceita = {"type": "user", "toolEndsTurn": True, "message": {"content": [{"type": "tool_result"}]}}
        recusada = {"type": "user", "toolEndsTurn": True, "message": {"content": [{"type": "tool_result", "is_error": True}]}}
        meio = {"type": "assistant", "message": {"stop_reason": "tool_use", "content": [{"type": "tool_use", "name": "Bash"}]}}
        for ultima, parou, esperado in ((None, False, "ok"), (interrompido, False, "interrompido"), (falha, False, "falhou"),
                                        (entrega, False, None), (entrega, True, "ok"), (aceita, False, "ok"),
                                        (recusada, False, None), (meio, True, None)):
            path = self.registro("a1", "t1", 1, ultima=ultima)
            self.assertEqual(sombra.medir(path, {}, parou)["como_terminou"], esperado, ultima)

    def test_base_ocupada_nao_espera_e_grava_depois(self):
        self.abrir("t1"); self.registro("a1", "t1", 1)
        codigo = ("import sys; sys.path.insert(0, sys.argv[1])\nfrom tasks_runtime.store import data_lock\n"
                  "with data_lock(sys.argv[2]):\n    print('ok', flush=True); sys.stdin.read()")
        with subprocess.Popen([sys.executable, "-c", codigo, str(SCRIPT.parent), str(self.root)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as outro:
            outro.stdout.readline()
            with patch.object(participations, "drain") as drain:
                antes = time.monotonic()
                self.terminar("a1")
                self.assertLess(time.monotonic() - antes, 2.5)
            drain.assert_not_called()
            self.assertEqual(self.gravadas(), [])
            [row] = participations.of_task(self.store, self.card, "casa")  # a leitura já mostra a que espera
            self.assertEqual((row["entrada"], row["maquina"], bool(row["fim"])), (10, "casa", True))
            outro.stdin.close()
        capture.catch_up(self.cfg, "s1", 5)  # o próximo hook da conversa grava
        self.assertEqual([row["tool_use_id"] for row in self.gravadas()], ["t1"])
        self.assertEqual(list((self.root / "local/participacoes").iterdir()), [])

    def test_sem_o_tasks_nao_faz_nada(self):
        self.registro("a1", "t1", 1)
        for config in (None, {}, {"tasks": {"root": str(self.home / "nao-existe")}}):
            path = self.home / "config.json"
            path.unlink(missing_ok=True)
            if config is not None:
                path.write_text(json.dumps(config), encoding="utf-8")
            self.terminar("a1")
        self.assertEqual(self.gravadas(), [])
        self.assertFalse((self.home / "nao-existe").exists())

    def test_leitura_mostra_o_sem_fim_e_nao_soma_de_novo(self):
        self.abrir("t1"); self.registro("a1", "t1", 1); self.terminar("a1")
        self.registro("a1", "t1", 5)  # o que já tem linha não é lido de novo
        self.abrir("t2"); self.registro("a2", "t2", 2, comeco="2026-12-11T12:00:00.000Z")
        self.abrir("t3")  # chamada recusada: sem registro do ajudante, não aparece
        self.titulo = "Outro assunto"; self.abrir("t4"); self.registro("a4", "t4", 1)  # de outro card
        rows = participations.of_task(self.store, self.card, "casa")
        self.assertEqual([(row["tool_use_id"], row["entrada"], bool(row["fim"])) for row in rows], [("t1", 10, True), ("t2", 20, False)])
        self.assertEqual(len(self.gravadas()), 1)  # ler não grava

    def test_registro_local_preso_nao_perde_a_participacao(self):
        self.abrir("t1"); self.registro("a1", "t1", 1)
        with open(self.home / "modelo-sombra-fim.jsonl.lock", "a+b") as trava, file_lock(trava):
            self.terminar("a1")
        self.assertFalse((self.home / "modelo-sombra-fim.jsonl").exists())
        self.assertEqual([row["tool_use_id"] for row in self.gravadas()], ["t1"])

    def test_tipo_de_token_que_nao_veio_fica_vazio(self):
        self.abrir("t1")
        with patch.dict(USO):
            del USO["cache_creation_input_tokens"]
            USO["cache_read_input_tokens"] = 0  # zero informado continua zero
            self.registro("a1", "t1", 2)
        self.terminar("a1")
        [row] = self.gravadas()
        self.assertEqual((row["entrada"], row["cache_leitura"], row["cache_escrita"]), (20, 0, None))

    def test_descricao_com_quebra_unicode_mantem_o_card(self):
        for numero, quebra in enumerate(("\u2028", "\u0085")):
            chamada, agente = "t%d" % numero, "a%d" % numero
            self.evento("--hook", {"session_id": "s1", "tool_name": "Agent", "tool_use_id": chamada, "tool_input": {
                "subagent_type": "yabook:critico", "description": "um%sdois" % quebra}})
            self.titulo = "@%d%sdois" % (self.numero, quebra)
            self.registro(agente, chamada, 1); self.terminar(agente)
        self.assertEqual([row["tarefa"] for row in self.gravadas()], [self.card] * 2)
        self.assertEqual([row["card_do_chat"] for row in self.gravadas()], [self.card] * 2)

    def test_uso_malformado_so_perde_o_trecho_ruim(self):
        for numero, uso in enumerate(([1], {"iterations": 3}, {"input_tokens": "x"})):
            self.abrir("t%d" % numero)
            self.registro("a%d" % numero, "t%d" % numero, 1, ultima={"type": "assistant", "message": {
                "id": "ruim", "content": [], "stop_reason": "end_turn", "usage": uso}})
        self.abrir("t9"); self.registro("a9", "t9", 2)
        rows = {row["tool_use_id"]: row["entrada"] for row in participations.of_task(self.store, self.card, "casa")}
        self.assertEqual(rows, {"t0": 10, "t1": 10, "t2": 10, "t9": 20})

    def test_registro_ilegivel_aparece_com_tokens_vazios(self):
        for numero in (1, 2, 3):
            self.abrir("t%d" % numero); self.registro("a%d" % numero, "t%d" % numero, 1)
        aberto = Path.open

        def preso(path, *args, **kwargs):
            if path.name in ("agent-a1.jsonl", "agent-a3.jsonl"):
                raise PermissionError("em uso por outro programa")
            return aberto(path, *args, **kwargs)
        with patch.object(Path, "open", preso):
            self.terminar("a3")
            rows = {row["tool_use_id"]: row for row in participations.of_task(self.store, self.card, "casa")}
        self.assertEqual({key: (row["entrada"], row["saida"], bool(row["fim"])) for key, row in rows.items()},
                         {"t1": (None, None, False), "t2": (10, 5, False), "t3": (None, None, True)})
        self.assertEqual([(row["tool_use_id"], row["cargo"], row["entrada"]) for row in self.gravadas()], [("t3", "Crítico", None)])

    def test_fork_fica_marcado_e_sem_tokens(self):
        self.abrir("t1", "fork"); self.registro("a1", "t1", 2, comeco="2020-06-15T12:00:00.000Z", tipo="fork"); self.terminar("a1", "fork")
        self.abrir("t2"); self.registro("a2", "t2", 2); self.terminar("a2")
        rows = {row["tool_use_id"]: row for row in self.gravadas()}
        self.assertEqual((rows["t1"]["fork"], rows["t2"]["fork"], rows["t2"]["entrada"]), (True, False, 20))
        self.assertEqual([rows["t1"][campo] for campo in participations.COUNTS], [None] * 5)
        self.assertNotIn("2020", rows["t1"]["comeco"])  # o começo do pai também não vale

    def preso(self, *agentes):
        """O registro desses ajudantes não abre, como quando outro programa o segura."""
        aberto = Path.open

        def abrir(path, *args, **kwargs):
            if path.name in ["agent-%s.jsonl" % agente for agente in agentes]:
                raise PermissionError("em uso por outro programa")
            return aberto(path, *args, **kwargs)
        return patch.object(Path, "open", abrir)

    def test_retomado_ilegivel_mantem_os_numeros(self):
        self.abrir("t1"); self.registro("a1", "t1", 2); self.terminar("a1")
        [antes] = self.gravadas()
        with self.preso("a1"):
            self.terminar("a1"); self.terminar("a1")
        row, aberta = self.gravadas()  # o turno lido fica como estava; a tentativa que falhou espera ao lado, sem tokens
        self.assertEqual(row, antes)
        self.assertEqual((aberta["turno"], aberta["entrada"], aberta["leitura_falhou"]), (None, None, True))
        self.registro("a1", "t1", 3)
        self.assertEqual([row["entrada"] for row in participations.of_task(self.store, self.card, "casa")], [30])
        self.terminar("a1")
        self.assertEqual([(row["entrada"], row["leitura_falhou"]) for row in self.gravadas()], [(30, False)])

    def test_juncao_mantem_os_numeros_quando_a_leitura_mais_nova_falhou(self):
        antiga = dict(tool_use_id="t1", fim="2026-12-10T10:00:00+00:00", entrada=20, saida=10, leitura_falhou=False)
        nova = dict(tool_use_id="t1", fim="2026-12-10T11:00:00+00:00", entrada=None, saida=None, leitura_falhou=True)
        for ours, theirs in ((antiga, nova), (nova, antiga)):
            [row] = map(json.loads, sync_data._merge_participations(None, json.dumps(ours) + "\n", json.dumps(theirs) + "\n").splitlines())
            self.assertEqual((row["entrada"], row["saida"], row["fim"]), (20, 10, antiga["fim"]))

    def test_juncao_nao_troca_o_total_guardado_por_um_mais_antigo(self):
        antiga = dict(tool_use_id="t1", fim="2026-12-10T10:00:00+00:00", entrada=10, leitura_falhou=False)
        nova = dict(tool_use_id="t1", fim="2026-12-10T12:00:00+00:00", entrada=30, leitura_falhou=True)
        for ours, theirs in ((antiga, nova), (nova, antiga)):
            [row] = map(json.loads, sync_data._merge_participations(None, json.dumps(ours) + "\n", json.dumps(theirs) + "\n").splitlines())
            self.assertEqual((row["entrada"], row["fim"]), (30, nova["fim"]))

    def test_registro_acima_do_limite_mantem_so_os_turnos_ja_lidos(self):
        self.abrir("t1"); self.registro("a1", "t1", 2); self.terminar("a1")
        self.registro("a1", "t1", 5)
        with patch.object(sombra, "TRANSCRICAO_MAX", 10):
            self.terminar("a1")
        lida, grande = self.gravadas()
        self.assertEqual((lida["turno"], lida["entrada"], grande["turno"]), (1, 20, None))
        self.assertEqual([grande[campo] for campo in participations.COUNTS], [None] * 5)
        self.assertIs(grande["leitura_falhou"], False)

    def test_leitura_que_falhou_e_refeita_quando_o_registro_abre(self):
        self.abrir("t1"); self.registro("a1", "t1", 2)
        self.abrir("t2", "fork"); self.registro("a2", "t2", 2, tipo="fork")
        with self.preso("a1", "a2"):
            self.terminar("a1"); self.terminar("a2", "fork")
        self.assertEqual([row["entrada"] for row in self.gravadas()], [None, None])
        rows = {row["tool_use_id"]: row for row in participations.of_task(self.store, self.card, "casa")}
        self.assertEqual((rows["t1"]["entrada"], rows["t1"]["saida"], rows["t1"]["como_terminou"], bool(rows["t1"]["fim"])), (20, 10, "ok", True))
        self.assertIsNone(rows["t2"]["entrada"])

    def test_ficha_estragada_so_esconde_o_proprio_ajudante(self):
        for estrago in ({"parentAgentId": "a/b"}, {"agentType": ["x"]}):
            with self.subTest(estrago):
                self.abrir("t1"); ficha = self.registro("a1", "t1", 1).with_name("agent-a1.meta.json")
                ficha.write_text(json.dumps(dict(json.loads(ficha.read_text(encoding="utf-8")), **estrago)), encoding="utf-8")
                self.abrir("t2"); self.registro("a2", "t2", 1)
                self.assertEqual([row["tool_use_id"] for row in participations.of_task(self.store, self.card, "casa")], ["t2"])

    def test_juncao_aceita_fim_invalido_sem_ajudante_repetido(self):
        linha = lambda chamada, fim, entrada=1: json.dumps(dict(tool_use_id=chamada, fim=fim, entrada=entrada)) + "\n"
        junto = sync_data._merge_participations(linha("t0", "ontem"), linha("t0", "ontem") + linha("t1", "x"), linha("t0", "ontem") + linha("t2", None))
        self.assertEqual([row["tool_use_id"] for row in map(json.loads, junto.splitlines())], ["t0", "t1", "t2"])
        with self.assertRaises(ValueError):  # o mesmo ajudante com horário inválido continua com a pessoa
            sync_data._merge_participations(None, linha("t1", "x"), linha("t1", "2026-12-10T10:00:00+00:00", 2))

    def test_juncao_de_duas_maquinas_mantem_uma_linha_por_ajudante(self):
        linha = lambda chamada, fim, entrada: json.dumps(dict(tool_use_id=chamada, fim=fim, entrada=entrada)) + "\n"
        antes, depois = "2026-12-10T10:00:00-03:00", "2026-12-10T14:00:00+00:00"  # 11h em -03:00
        base = linha("t1", antes, 1)
        junto = sync_data._merge_participations(base, linha("t1", depois, 9) + linha("t2", antes, 2), base + linha("t3", antes, 3))
        self.assertEqual([(row["tool_use_id"], row["entrada"]) for row in map(json.loads, junto.splitlines())], [("t1", 9), ("t2", 2), ("t3", 3)])

    def colocar(self, etapa):
        """O card na etapa em que o histórico o deixou, sem registrar outro movimento."""
        if etapa in self.store.column_ids():
            task = self.store.get(self.card)
            self.store.save(dict(task["data"], coluna=etapa), task["body"], task["revision"])

    def historico(self, *etapas):
        """[(etapa, dia)]: cada passo sai da etapa anterior."""
        antes = "backlog"
        for etapa, dia in etapas:
            events._append(self.root / "eventos/2026-12-casa.jsonl", dict(
                id=str(dia), ts="2026-12-%02dT10:00:00-03:00" % dia, acao="mover", tarefa=self.card, de=antes, para=etapa,
                **({"motivo_conclusao": "entregue"} if (antes, etapa) == ("concluido", "arquivado") else {})))
            antes = etapa
        self.colocar(antes)
        return participations.outcome(self.store, self.card, datetime.datetime.fromisoformat("2026-12-20T10:00:00-03:00"))

    def voltas(self, *etapas):
        """Dias das voltas, num quadro com nomes próprios: só o papel decide."""
        (self.root / "quadro.yml").write_text("colunas:\n" + "".join(
            "  - {id: %s, nome: Etapa %s, papel: %s}\n" % (nome, nome, papel) for nome, papel in (
                ("backlog", "entrada"), ("pronto", "pronto"), ("andamento", "ativo"), ("ajustes", "ativo"), ("testes", "validacao"),
                ("qa", "validacao"), ("cliente", "validacao"), ("concluido", "concluido"), ("arquivado", "arquivado"))), encoding="utf-8")
        found = self.historico(*etapas)
        self.assertEqual(found["refeito"], bool(found["voltas"]))
        return [int(volta[8:10]) for volta in found["voltas"]]

    def test_refeito_da_revisao_para_o_trabalho(self):
        self.assertEqual(self.voltas(("andamento", 1), ("testes", 2), ("andamento", 3), ("qa", 4), ("ajustes", 5),
                                     ("cliente", 6), ("ajustes", 7)), [3, 5, 7])

    def test_refeito_de_concluido_para_o_trabalho(self):
        self.assertEqual(self.voltas(("andamento", 1), ("concluido", 2), ("andamento", 3), ("concluido", 4), ("ajustes", 5)), [3, 5])

    def test_concluido_para_a_fila_so_conta_quando_o_trabalho_recomeca(self):
        self.assertEqual(self.voltas(("andamento", 1), ("concluido", 2), ("backlog", 3), ("pronto", 4), ("andamento", 6)), [6])

    def test_concluido_que_fica_na_fila_nao_e_refeito(self):
        self.assertEqual(self.voltas(("andamento", 1), ("concluido", 2), ("backlog", 3), ("pronto", 4)), [])

    def test_mudar_entre_etapas_do_mesmo_papel_ou_pausar_nao_e_refeito(self):
        self.assertEqual(self.voltas(("andamento", 1), ("pronto", 2), ("andamento", 3), ("ajustes", 4), ("testes", 5), ("qa", 6),
                                     ("testes", 7), ("concluido", 8)), [])

    def test_aprovado_depois_de_sete_dias_em_concluido(self):
        self.assertIs(self.historico(("andamento", 1), ("concluido", 14))["aprovado"], False)
        self.assertIs(participations.outcome(self.store, self.card, datetime.datetime.fromisoformat("2026-12-21T10:00:00-03:00"))["aprovado"], True)

    def test_aprovado_continua_arquivado_e_cai_se_voltar(self):
        self.assertIs(self.historico(("andamento", 1), ("concluido", 13), ("arquivado", 14))["aprovado"], True)
        self.assertIs(self.historico(("andamento", 15))["aprovado"], False)

    def test_movimentos_do_mesmo_segundo_seguem_o_numero_do_id(self):
        etapas = ["backlog", "andamento", "testes", "andamento", "testes", "andamento", "testes", "qa", "testes", "concluido"]
        (self.root / "quadro.yml").write_text((self.root / "quadro.yml").read_text(encoding="utf-8")
                                              + "  - {id: qa, nome: QA, papel: validacao}\n", encoding="utf-8")
        for numero, (de, para) in enumerate(zip(etapas, etapas[1:]), 5):  # do 5 ao 13: como texto, o 10 viria antes do 5
            events._append(self.root / "eventos/2026-12-casa.jsonl", dict(
                id="ev-20261201-100000-casa-%d" % numero, ts="2026-12-01T10:00:00-03:00", acao="mover", tarefa=self.card, de=de, para=para))
        antes = [item["id"] for item in events.read_all(self.root) if item.get("tarefa") == self.card and item["acao"] == "mover"]
        self.assertEqual(antes, sorted(antes))  # os outros leitores continuam com a ordem de sempre
        self.colocar("concluido")
        found = participations.outcome(self.store, self.card, datetime.datetime.fromisoformat("2026-12-20T10:00:00-03:00"))
        self.assertEqual((len(found["voltas"]), found["aprovado"]), (2, True))

    def test_etapa_que_saiu_do_quadro_fica_vazia(self):
        self.assertEqual(self.historico(("andamento", 1), ("extinta", 2)), dict(refeito=None, voltas=[], concluido_em=None, aprovado=None))
        self.assertIsNone(self.historico(("extinta", 3), ("arquivado", 4))["aprovado"])

    def test_etapa_extinta_no_meio_nao_apaga_o_que_se_sabe(self):
        found = self.historico(("andamento", 1), ("testes", 2), ("andamento", 3), ("extinta", 4), ("concluido", 5))
        self.assertEqual((found["refeito"], found["aprovado"]), (True, True))

    def depois(self, dias):
        return participations.outcome(self.store, self.card, datetime.datetime.now().astimezone() + datetime.timedelta(days=dias))

    def test_cancelado_nao_conta_como_aprovado_nem_depois_de_arquivar(self):
        tasks = Tasks(self.store, self.cfg["tasks"])
        tasks.edit(self.card, dict(coluna="concluido", motivo_conclusao="cancelada"))
        self.assertIs(self.depois(8)["aprovado"], False)
        tasks.forget(self.card)
        self.assertNotIn("motivo_conclusao", self.store.get(self.card)["data"])  # some do card; o histórico guarda
        self.assertIs(self.depois(8)["aprovado"], False)

    def test_cancelado_reaberto_e_entregue_volta_a_contar(self):
        tasks = Tasks(self.store, self.cfg["tasks"])
        for passo in (dict(coluna="concluido", motivo_conclusao="cancelada"), dict(coluna="andamento"), dict(coluna="concluido")):
            tasks.edit(self.card, passo)
        self.assertIs(self.depois(8)["aprovado"], True)
        tasks.forget(self.card)
        self.assertIs(self.depois(8)["aprovado"], True)

    def test_repassado_continua_contando(self):
        tasks = Tasks(self.store, self.cfg["tasks"])
        tasks.edit(self.card, dict(coluna="concluido", motivo_conclusao="repassada", repassada_para="outra equipe"))
        self.assertIs(self.depois(8)["aprovado"], True)
        tasks.forget(self.card)
        self.assertIs(self.depois(8)["aprovado"], True)

    def capturar(self, estado, **campos):
        Capture(self.store, self.cfg["tasks"]).apply(dict(itens=[dict(id=self.card, tipo="tarefa", estado=estado, **campos)]))
        return [(item["de"], item["para"], item.get("motivo_conclusao")) for item in events.read_all(self.root) if item["acao"] == "mover"]

    def test_captura_registra_o_movimento_uma_vez_com_o_motivo(self):
        tasks = Tasks(self.store, self.cfg["tasks"])
        tasks.edit(self.card, dict(coluna="concluido", motivo_conclusao="cancelada"))
        self.assertEqual(len(self.capturar("concluido", prioridade=2)), 1)  # o card mudou, a coluna não
        self.assertEqual(self.store.get(self.card)["data"]["prioridade"], 2)
        self.assertEqual(self.capturar("arquivado")[1:], [("concluido", "arquivado", "cancelada")])
        self.assertIs(self.depois(8)["aprovado"], False)

    def test_captura_que_reabre_tira_o_aprovado(self):
        Tasks(self.store, self.cfg["tasks"]).edit(self.card, dict(coluna="concluido"))
        self.assertIs(self.depois(8)["aprovado"], True)
        self.assertEqual(self.capturar("ativo")[1:], [("concluido", "andamento", None)])
        found = self.depois(8)
        self.assertEqual((found["aprovado"], found["refeito"]), (False, True))

    def test_card_que_saiu_de_concluido_sem_historico_fica_vazio(self):
        Tasks(self.store, self.cfg["tasks"]).edit(self.card, dict(coluna="concluido", motivo_conclusao="cancelada"))
        self.colocar("arquivado")  # como a captura das versões antigas
        self.assertIsNone(self.depois(8)["aprovado"])

    def movimentos(self, *passos):
        for numero, (ts, de, para) in enumerate(passos, 1):
            events._append(self.root / "eventos/2026-12-casa.jsonl", dict(
                id="ev-x-casa-%d" % numero, ts=ts, acao="mover", tarefa=self.card, de=de, para=para))
        return participations.outcome(self.store, self.card, datetime.datetime.fromisoformat("2026-12-20T10:00:00-03:00"))

    def test_arquivado_antigo_sem_motivo_no_historico_fica_vazio(self):
        found = self.movimentos(("2026-12-01T10:00:00-03:00", "andamento", "concluido"), ("2026-12-02T10:00:00-03:00", "concluido", "arquivado"))
        self.assertIsNone(found["aprovado"])

    def test_ordem_pelo_instante_com_fusos_diferentes(self):
        # como texto, a volta ao trabalho (11h em -03:00, 14h UTC) viria antes da conclusão (13h UTC)
        found = self.movimentos(("2026-12-01T13:00:00+00:00", "andamento", "concluido"), ("2026-12-01T11:00:00-03:00", "concluido", "andamento"))
        self.assertEqual((len(found["voltas"]), found["aprovado"]), (1, False))

    def test_horario_invalido_ou_sem_fuso_nao_derruba_a_leitura(self):
        for ruim in ("ontem", "2026-12-01T10:00:00", None, 5):
            with self.subTest(ruim), patch.object(self, "card", "card-%s" % str(ruim)[:4].lower()):
                found = self.movimentos((ruim, "testes", "andamento"), ("2026-12-02T10:00:00-03:00", "andamento", "concluido"))
                self.assertEqual((found["refeito"], found["voltas"], found["aprovado"]), (True, [None], None))

    def test_linha_com_horario_invalido_nao_derruba_as_outras(self):
        self.abrir("t1"); self.registro("a1", "t1", 1); self.terminar("a1")
        with open(next((self.root / "participacoes").glob("*.jsonl")), "a", encoding="utf-8") as stream:
            for fim in ("ontem", "2026-12-01T10:00:00"):
                stream.write(json.dumps(dict(self.gravadas()[0], tool_use_id=fim, comeco=None, fim=fim)) + "\n" + json.dumps(
                    dict(self.gravadas()[0], tool_use_id=fim, comeco=None, fim=fim)) + "\n")
        self.assertEqual(len(participations.of_task(self.store, self.card, "casa")), 3)

    def test_sem_historico_fica_vazio(self):
        self.assertEqual(self.historico(), dict(refeito=None, voltas=[], concluido_em=None, aprovado=None))

    # --- card do ajudante (#1273) ---

    def card_da(self, issue, *notas):
        """Card ligado à issue, com as linhas do registro que o fluxo grava."""
        feito = Tasks(self.store, self.cfg["tasks"]).add("tarefa", "Card da %s" % issue, issue=[issue])
        task = self.store.get(feito["id"])
        corpo = "## Registro\n\n" + "".join("- 2026-12-10 10:00 — %s.\n" % nota for nota in notas)
        self.store.save(task["data"], corpo, task["revision"])
        return feito["id"]

    def gravacao(self, agente, titulo="Trabalho", pedido="faça", passos=(), tipo="yabook:critico", pai=None):
        """Gravação com comandos e resultados: passos = (comando, saída[, erro])."""
        chamada = "t-" + agente
        path = self.registro(agente, chamada, 1, tipo=tipo, pai=pai)
        repo = self.home / "repo"
        if not repo.exists():
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "https://github.com/o/app.git"], check=True)
        linhas = [dict(type="user", cwd=str(repo), timestamp="2026-12-10T12:00:00.000Z", message=dict(content=pedido))]
        for n, passo in enumerate(passos):
            if isinstance(passo, dict):  # linha pronta: pedido novo, recado, aviso
                linhas.append(passo)
                continue
            comando, saida, *erro = passo
            linhas.append(dict(type="assistant", message=dict(id="c%d" % n, model="claude-sonnet-5", usage=USO, content=[
                dict(type="tool_use", id="u%d" % n, name="Bash", input=dict(command=comando))])))
            linhas.append(dict(type="user", timestamp="2026-12-10T12:10:00.000Z", message=dict(content=[
                dict(type="tool_result", tool_use_id="u%d" % n, is_error=bool(erro), content=saida)])))
        linhas.append(dict(type="assistant", message=dict(id="fim", model="claude-sonnet-5", usage=USO, content=[], stop_reason="end_turn")))
        path.write_text("".join(json.dumps(linha) + "\n" for linha in linhas), encoding="utf-8")
        ficha = path.with_name("agent-%s.meta.json" % agente)
        ficha.write_text(json.dumps(dict(json.loads(ficha.read_text(encoding="utf-8")), description=titulo)), encoding="utf-8")
        return path

    PAROU = dict(type="assistant", timestamp="2026-12-10T12:30:00.000Z", message=dict(id="parou", model="claude-sonnet-5", content=[], stop_reason="end_turn"))

    PAROU_USO = dict(PAROU, message=dict(PAROU["message"], usage=USO))

    def recado(self, texto, tipo="coordinator", hora="13:00", **campos):
        return dict(type="user", isMeta=True, origin=dict(kind=tipo), timestamp="2026-12-10T%s:00.000Z" % hora, message=dict(
            content="The coordinator sent a message while you were working:\n" + texto), **campos)

    def turnos(self, agente="a1"):
        return [(row["turno"], row["tarefa"], row["origem_card"], row["entrada"]) for row in self.gravadas() if row["tool_use_id"] == "t-" + agente]

    def decidido(self, agente="a1", **campos):
        """Cada chamada é outra história: a linha que o ajudante já tinha sai antes."""
        for path in (self.root / "participacoes").glob("*.jsonl"):
            linhas = path.read_text(encoding="utf-8").splitlines(True)
            path.write_text("".join(linha for linha in linhas if '"tool_use_id":"t-%s"' % agente not in linha), encoding="utf-8")
        self.gravacao(agente, **campos); self.terminar(agente, campos.get("tipo", "yabook:critico"))
        row = next(row for row in self.gravadas() if row["tool_use_id"] == "t-" + agente)
        return row["tarefa"], row["origem_card"], row["pr"]

    def test_pr_criado_vence_o_titulo_e_o_pedido(self):
        feito = self.card_da("o/app#40", "PR aberto: https://github.com/o/app/pull/41")
        for comando, saida, *erro in (
                ("gh pr create --base dev --title x --body-file c.md", "https://github.com/o/app/pull/41\n"),
                ("git push && gh pr create --title \"a; b\" --body \"$(cat <<'EOF'\nVeja o PR de antes\nEOF\n)\" 2>&1 | tail -1",
                 "https://github.com/o/app/pull/41"),
                ("url=$(gh pr create --fill); echo \"PR: $url\"", "PR: https://github.com/o/app/pull/41"),
                ("gh pr create --fill; gh pr checks", "https://github.com/o/app/pull/41\nSuíte\tfail", True),  # o que falhou veio depois
                ("gh pr create --fill; git diff | cut -c1-80", "https://github.com/o/app/pull/41\n+ linha"),
                ("python3 \"C:/x/yabook_entregar.py\" --base dev", "PR aberto em dev: https://github.com/o/app/pull/41\nChecks: 3")):
            with self.subTest(comando):
                self.assertEqual(self.decidido(titulo="Fazer o @%d" % self.numero, pedido="card @%d" % self.numero,
                                               passos=[(comando, saida, *erro)]), (feito, "pr_criado", ["o/app#41"]))

    def test_pr_que_ele_nao_criou_nao_vale(self):
        self.card_da("o/app#40", "PR aberto: https://github.com/o/app/pull/41")
        url = "https://github.com/o/app/pull/41"
        for comando, saida, *erro in (
                ("gh pr view 41 --json url", url), ("gh pr edit 41 --add-label x", url), ("gh pr comment 41 -b oi", url + "#issuecomment-1"),
                ("grep -rn 'gh pr create' docs; gh pr view --json url", url), ("git commit -m \"gh pr create\"; gh pr edit --title x", url),
                ("cat > c.md <<'EOF'\ngh pr create --fill\nEOF\ngh pr edit --body-file c.md", url),
                ("gh pr create --fill", "a pull request for branch \"x\" into branch \"dev\" already exists:\n" + url, True),
                ("gh pr create --fill || true", "a pull request for branch \"x\" into branch \"dev\" already exists:\n" + url),
                ("gh pr create --fill 2>/dev/null || gh pr view --json url", url), ("gh pr create --fill; gh pr view --json url", url, True),
                ("gh pr create --fill", "GraphQL: No commits between dev and x", True), ("gh pr create --dry-run", url),
                ("gh pr create --fill >/dev/null; gh pr view 41 --json url", url),
                ("gh pr create --fill", "https://github.com/o/app/pull/40\n" + url),  # dois endereços, uma criação
                ("python abrir_pr.py", url), ("python yabook_entregar.py", "PR #41 integrado em dev: abc " + url),
                ("gh pr create --fill | tail -c 12", "o/app/pull/41"), ("gh pr create --fill | cut -c1-31", "https://github.com/o/app/pull/4"),
                ("gh pr create --fill", "https://github.com/o/app/pull/4…")):
            with self.subTest(comando=comando, saida=saida):
                self.assertEqual(self.decidido(passos=[(comando, saida, *erro)]), (None, "nenhum", None))

    def test_hora_em_que_o_pr_apareceu_fica_gravada(self):
        """Quem prova a criação é a hora do PR no GitHub, no relatório: o endereço de outro PR pode ligar aqui."""
        depois = dict(type="user", timestamp="2026-12-10T12:20:00.5Z", message=dict(content=[
            dict(type="tool_result", tool_use_id="z", content="https://github.com/o/app/pull/42")]))
        criar = dict(type="assistant", message=dict(id="z", content=[dict(type="tool_use", id="z", name="Bash", input=dict(command="gh pr create --fill"))]))
        for comando in ("gh pr create --fill || cat url.txt", "gh pr create --fill 2>/dev/null; git log -1 --format=%b"):
            with self.subTest(comando):
                self.gravacao("a1", passos=[(comando, "https://github.com/o/app/pull/41"), criar, depois, self.PAROU, self.recado("siga"), ("ls", "x")])
                self.terminar("a1")
                self.assertEqual([(row["pr"], row["pr_visto_em"]) for row in self.gravadas()], [
                    (["o/app#41", "o/app#42"], ["2026-12-10T12:10:00.000000+00:00", "2026-12-10T12:20:00.500000+00:00"]), (None, None)])

    def test_numero_so_vale_no_repositorio_certo(self):
        certo = self.card_da("o/app#40", "PR aberto: https://github.com/o/app/pull/41", "Integrado no PR #42")
        outro = self.card_da("o/outro#40", "PR aberto: https://github.com/o/outro/pull/41")
        interno = self.card_da("http://10.0.0.1:3000/o/app/issues/40", "PR aberto: http://10.0.0.1:3000/o/app/pulls/41")
        for texto, esperado in (("Revisar o PR 41", certo), ("Ver #40", certo), ("Ver a issue 40", certo), ("Revisar PR 42", certo),
                                ("o/outro#40", outro), ("https://github.com/o/outro/pull/41/files", outro),
                                ("http://10.0.0.1:3000/o/app/pulls/41", interno), ("https://github.com/o/terceiro/pull/41", None),
                                ("o/terceiro#40", None), ("Revisar o PR 4", None)):
            with self.subTest(texto):
                self.assertEqual(self.decidido(titulo=texto)[0], esperado)
        self.assertEqual(self.decidido(passos=[("gh pr create -R o/terceiro --fill", "https://github.com/o/terceiro/pull/41")]),
                         (None, "nenhum", ["o/terceiro#41"]))

    def test_repositorio_da_conversa_vale_na_worktree_e_na_pasta_apagada(self):
        lugar = participations.helper_card.place_of
        self.gravacao("a1")  # cria o repositório
        repo, ligada = self.home / "repo", self.home / "ligada"
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", str(ligada), "-b", "outra"], check=True)
        for pasta in (repo, ligada, ligada / "sub", repo / ".claude/worktrees/apagada"):
            self.assertEqual(lugar(str(pasta)), "o/app", pasta)
        self.assertIsNone(lugar(str(self.home)))
        self.assertIsNone(lugar(None))

    def test_issue_e_card_de_mesmo_numero_nao_se_misturam(self):
        for n in range(9):
            Tasks(self.store, self.cfg["tasks"]).add("tarefa", "Enchimento %d" % n)
        do_numero = next(task["data"] for task in self.store.list() if task["data"]["numero"] == 10)["id"]
        da_issue = self.card_da("o/app#10")
        for texto, esperado in (("Fazer o @10", do_numero), ("Fazer o card 10", do_numero), ("Fazer #10", da_issue), ("PR 10", da_issue),
                                ("Fazer 10 telas", None), ("Fazer #11", None)):  # 11 é número de card, não de issue
            with self.subTest(texto):
                self.assertEqual(self.decidido(titulo=texto)[0], esperado)

    def test_arroba_que_nao_e_card(self):
        for n in range(12):
            Tasks(self.store, self.cfg["tasks"]).add("tarefa", "Enchimento %d" % n)
        for texto in ("card 1 de 3", "falar com ana@10.com", "usuário @10-ana", "@10ana", "pacote@10.2", "a/@10", "versão @10.2", "@@10"):
            with self.subTest(texto):
                self.assertEqual(self.decidido(titulo=texto, pedido=texto), (None, "nenhum", None))
        self.assertEqual(self.decidido(titulo="ana@x.com e @10")[1], "titulo")

    def test_dois_cards_no_mesmo_passo_nao_ligam_nem_descem(self):
        um = self.card_da("o/app#40", "PR aberto: https://github.com/o/app/pull/41")
        self.card_da("o/app#50", "PR aberto: https://github.com/o/app/pull/51")
        pedido = "card @%d" % self.numero
        for titulo in ("PRs 41 e 51", "#40 e #50", "PR 41 do @%d" % self.numero):
            with self.subTest(titulo):
                self.assertEqual(self.decidido(titulo=titulo, pedido=pedido), (None, "ambiguo", None))
        self.assertEqual(self.decidido(titulo="PR 41 da issue #40", pedido=pedido)[:2], (um, "titulo"))  # dois sinais, um card
        self.assertEqual(self.decidido(titulo="Revisar", pedido="#40 e #50")[:2], (None, "ambiguo"))

    def test_sinal_sem_card_conhecido_desce_e_o_segundo_pr_desconhecido_nao(self):
        um = self.card_da("o/app#40", "PR aberto: https://github.com/o/app/pull/41")
        criar = lambda n: ("gh pr create --fill", "https://github.com/o/app/pull/%d" % n)
        self.assertEqual(self.decidido(titulo="PR 41", passos=[criar(99)]), (um, "titulo", ["o/app#99"]))
        self.assertEqual(self.decidido(titulo="PR 98", pedido="PR 41")[:2], (um, "pedido"))
        # criou dois e só se sabe o card de um: o gasto não é todo dele
        self.assertEqual(self.decidido(titulo="PR 41", passos=[criar(41), criar(99)]), (None, "ambiguo", ["o/app#41", "o/app#99"]))

    def dois_cards(self):
        return (self.card_da("o/app#40", "PR aberto: https://github.com/o/app/pull/41"),
                self.card_da("o/app#50", "PR aberto: https://github.com/o/app/pull/51"))

    CRIAR = staticmethod(lambda n: ("gh pr create --fill", "https://github.com/o/app/pull/%d" % n))

    def test_dois_prs_em_dois_turnos_cada_gasto_no_seu_card(self):
        um, dois = self.dois_cards()
        primeiro = [self.CRIAR(41), ("ls", "x"), self.PAROU_USO]
        self.gravacao("a1", titulo="Fazer #40", passos=primeiro[:-1]); self.terminar("a1")
        self.assertEqual(self.turnos(), [(1, um, "pr_criado", 30)])
        self.gravacao("a1", titulo="Fazer #40", passos=[*primeiro, self.recado("Agora o outro"), self.CRIAR(51)]); self.terminar("a1")
        self.assertEqual(self.turnos(), [(1, um, "pr_criado", 30), (2, dois, "pr_criado", 20)])
        self.assertEqual([[row["entrada"] for row in participations.of_task(self.store, card, "casa")] for card in (um, dois)], [[30], [20]])
        self.assertEqual([row["pr"] for row in self.gravadas()], [["o/app#41"], ["o/app#51"]])
        self.assertEqual(participations.uses(self.store, "casa"), {"Crítico": 1})  # dois turnos, um ajudante

    def test_soma_dos_turnos_e_o_total_do_ajudante(self):
        self.dois_cards()
        repetida = dict(type="assistant", message=dict(id="c0", model="claude-sonnet-5", usage=USO, content=[]))
        path = self.gravacao("a1", passos=[("ls", "x"), self.PAROU, self.recado("PR 41"), repetida, ("ls", "x"), self.PAROU, self.recado("PR 51"), ("ls", "x")])
        medido = sombra.medir(path, {}, True)
        for campo in participations.COUNTS:
            self.assertEqual(sum(turno[campo] or 0 for turno in medido["turnos"]), medido[campo], campo)
        self.assertEqual([turno["entrada"] for turno in medido["turnos"]], [10, 10, 20])  # a parte repetida fica no turno dela
        self.terminar("a1")  # um fim só: os turnos que pararam sem avisar entram junto
        self.assertEqual([linha[3] for linha in self.turnos()], [10, 10, 20])

    def test_comeco_fim_e_como_terminou_sao_do_turno(self):
        self.gravacao("a1", passos=[("ls", "x"), self.PAROU, self.recado("Siga", hora="14:00"), ("ls", "x")]); self.terminar("a1")
        um, dois = self.gravadas()
        instante = lambda hora: datetime.datetime.fromisoformat("2026-12-10T%s:00+00:00" % hora)
        self.assertEqual([participations.instant(valor) for valor in (um["comeco"], um["fim"], dois["comeco"])],
                         [instante("12:00"), instante("12:30"), instante("14:00")])
        self.assertEqual((um["como_terminou"], dois["como_terminou"]), ("ok", "ok"))

    def test_hora_da_gravacao_vale_no_python_3_10(self):
        class Antigo(datetime.datetime):  # o 3.10 recusa "Z" e fração que não tenha 3 ou 6 dígitos
            @classmethod
            def fromisoformat(cls, valor):
                if not re.fullmatch(r"[\d-]{10}T[\d:]{8}(\.(\d{3}|\d{6}))?([+-]\d\d:\d\d)?", valor):
                    raise ValueError("Invalid isoformat string: %r" % valor)
                return super().fromisoformat(valor)

        for n, fracao in enumerate(("", ".5", ".123", ".1234567")):
            with self.subTest(fracao=fracao), patch.object(participations.datetime, "datetime", Antigo):
                agente, hora = "a%d" % n, "2026-12-10T%s:00" + fracao + "Z"
                path = self.gravacao(agente, passos=[dict(self.PAROU, timestamp=hora % "12:30"),
                                                     dict(self.recado("Siga"), timestamp=hora % "14:00")])
                path.write_text(path.read_text(encoding="utf-8").replace("2026-12-10T12:00:00.000Z", hora % "12:00"), encoding="utf-8")
                turnos = sombra.medir(path, {})["turnos"]
                self.assertEqual([valor[-6:] for valor in (turnos[0]["comeco"], turnos[0]["fim"], turnos[1]["comeco"])], ["+00:00"] * 3)
                self.terminar(agente)
                self.assertEqual(len(self.turnos(agente)), 2)

    def test_recado_no_meio_e_aviso_nao_abrem_turno(self):
        aviso = dict(self.recado("[SYSTEM NOTIFICATION] acabou", "task-notification"))
        imagem = dict(type="user", isMeta=True, message=dict(content="[Image: x]"))
        resumo = dict(type="user", isCompactSummary=True, message=dict(content="This session is being continued"))
        for nome, passos in (("no meio", [("ls", "x"), self.recado("PR 51"), ("ls", "x")]), ("aviso", [self.PAROU, aviso, ("ls", "x")]),
                             ("imagem", [self.PAROU, imagem, ("ls", "x")]), ("resumo", [self.PAROU, resumo, ("ls", "x")]),
                             ("dois juntos", [("ls", "x")])):
            with self.subTest(nome):
                self.assertEqual(len(sombra.medir(self.gravacao("a1", passos=passos), {}, True)["turnos"]), 1)
        juntos = self.gravacao("a1", passos=[self.PAROU, self.recado("um"), self.recado("dois"), ("ls", "x")])
        self.assertEqual(len(sombra.medir(juntos, {}, True)["turnos"]), 2)
        entrega = [dict(type="assistant", message=dict(id="h", content=[dict(type="tool_use", id="h1", name="SubagentHandback", input={})])),
                   dict(type="user", toolEndsTurn=True, message=dict(content=[dict(type="tool_result", tool_use_id="h1", content="ok")]))]
        parou = dict(type="user", message=dict(content=[dict(type="text", text="[Request interrupted by user]")]))
        for fim in (entrega, [parou]):
            self.assertEqual(len(sombra.medir(self.gravacao("a1", passos=[*fim, self.recado("mais"), ("ls", "x")]), {}, True)["turnos"]), 2)

    def test_fim_repetido_atualiza_o_turno_sem_duplicar(self):
        for respostas in (1, 1, 3):
            self.gravacao("a1", titulo="@%d" % self.numero, passos=[("ls", "x")] * respostas); self.terminar("a1")
        self.assertEqual(self.turnos(), [(1, self.card, "titulo", 40)])

    def test_turno_retomado_sem_sinal_herda_e_o_titulo_so_vale_no_primeiro(self):
        um, dois = self.dois_cards()
        def decidir(*recados, titulo="PR 41"):
            for path in (self.root / "participacoes").glob("*"):
                path.unlink()
            self.gravacao("a1", titulo=titulo, passos=[passo for texto in recados for passo in (("ls", "x"), self.PAROU, self.recado(texto))])
            self.terminar("a1")
            return [linha[1:3] for linha in self.turnos()][1:]
        herdou, nada = (um, "turno_anterior"), (None, "nenhum")
        self.assertEqual(decidir("corrija", "de novo"), [herdou, herdou])
        self.assertEqual(decidir("PR 51", "corrija"), [(dois, "pedido"), (dois, "turno_anterior")])
        self.assertEqual(decidir("corrija " + "x " * 200 + "PR 41"), [herdou])  # cita o mesmo card
        self.assertEqual(decidir("corrija " + "x " * 200 + "PR 51"), [nada])  # cita outro card depois do começo
        self.assertEqual(decidir("corrija o PR 99"), [nada])  # pode ser de outro card
        tres = self.card_da("o/app#1218")
        for solto in ("o 1218 entrou", "branch 1218-mapa", "confira 1218."):  # número solto de outro card não liga, mas impede herdar
            self.assertEqual(decidir(solto), [nada], solto)
        self.assertEqual(decidir("largura 1440, 12.218 linhas"), [herdou])
        self.assertEqual(decidir("o 1218 entrou", titulo="#1218"), [(tres, "turno_anterior")])
        self.assertEqual(decidir("PRs 41 e 51", "corrija"), [(None, "ambiguo"), nada])
        self.assertEqual(decidir("corrija", titulo="Trabalho"), [nada])

    def test_turno_que_criou_pr_sem_card_nao_herda(self):
        self.dois_cards()
        self.gravacao("a1", titulo="PR 41", passos=[self.PAROU, self.recado("mais um"), self.CRIAR(99)]); self.terminar("a1")
        self.assertEqual([linha[2] for linha in self.turnos()], ["titulo", "nenhum"])

    def test_dois_prs_no_mesmo_turno_sao_ambiguos(self):
        self.dois_cards()
        self.assertEqual(self.decidido(titulo="PR 41", passos=[self.CRIAR(41), self.CRIAR(51)]), (None, "ambiguo", ["o/app#41", "o/app#51"]))

    def test_commit_revisado_so_com_um_sha_completo_no_pedido_do_revisor(self):
        a, b = "a1" * 20, "b2" * 20
        for tipo, pedido, esperado in (("yabook:revisor-as-cegas", "Revise %s e %s" % (a, a), a), ("yabook:revisor-as-cegas", a + " " + b, None),
                                       ("yabook:revisor-as-cegas", "Revise " + a[:10], None), ("yabook:revisor-as-cegas", a + "ff", None),
                                       ("yabook:critico", a, None)):
            with self.subTest(tipo=tipo, pedido=pedido):
                self.gravacao("a1", tipo=tipo, pedido=pedido); self.terminar("a1", tipo)
                [row] = self.gravadas()
                self.assertEqual((row["commit_revisado"], row["resultado"]), (esperado, None))
                next((self.root / "participacoes").glob("*")).unlink()
        self.gravacao("a1", tipo="yabook:revisor-as-cegas", pedido=a, passos=[self.PAROU, self.recado("agora " + b)])
        self.terminar("a1", "yabook:revisor-as-cegas")
        self.assertEqual([row["commit_revisado"] for row in self.gravadas()], [a, b])

    SHA = "a1" * 20

    def linha(self, resultado="passou", pr=41, sha=SHA, barram=0):
        return "VEREDITO: %s | PR %s | commit %s | barram %s" % (resultado, pr, sha, barram)

    def disse(self, texto, n=0, parada="end_turn"):
        return dict(type="assistant", timestamp="2026-12-10T12:30:00.000Z", message=dict(
            id="d%d" % n, model="claude-sonnet-5", usage=USO, stop_reason=parada, content=[dict(type="text", text=texto)]))

    def entregou(self, texto, n=0, erro=False):
        return [dict(type="assistant", message=dict(id="e%d" % n, model="claude-sonnet-5", usage=USO, stop_reason="tool_use", content=[
                    dict(type="tool_use", id="h%d" % n, name="SubagentHandback", input=dict(message=texto))])),
                dict(type="user", timestamp="2026-12-10T12:31:00.000Z", message=dict(content=[
                    dict(type="tool_result", tool_use_id="h%d" % n, is_error=erro, content="ok")]))]

    def veredito(self, *passos, tipo="yabook:revisor-as-cegas", pedido="Revise o PR 41", titulo="Trabalho"):
        for path in (self.root / "participacoes").glob("*.jsonl"):
            path.unlink()
        self.gravacao("a1", titulo=titulo, tipo=tipo, pedido=pedido, passos=passos); self.terminar("a1", tipo)
        return [(row["resultado"], row["barram"], row["pr_revisado"], row["origem_resultado"]) for row in self.gravadas()]

    PASSOU, NADA, NAO_VALEU = ("passou", 0, "o/app#41", "hook"), (None,) * 4, (None, None, None, "hook")

    def test_veredito_na_mensagem_ou_na_entrega(self):
        relatorio = "Nada grave.\n\n" + self.linha()
        self.assertEqual(self.veredito(self.disse(relatorio)), [self.PASSOU])
        self.assertEqual(self.gravadas()[0]["commit_revisado"], self.SHA)
        self.assertEqual(self.veredito(*self.entregou(relatorio)), [self.PASSOU])
        self.assertEqual(self.veredito(*self.entregou(relatorio), self.disse(self.linha() + "\n")), [self.PASSOU])  # duas iguais
        self.assertEqual(self.veredito(self.disse(self.linha("barrou", barram=2))), [("barrou", 2, "o/app#41", "hook")])
        self.assertEqual(self.veredito(*self.entregou(self.linha("barrou", barram=2), erro=True), *self.entregou(relatorio, 1)), [self.PASSOU])
        partes = self.disse("Nada grave."), self.disse(self.linha())  # a mesma resposta gravada em duas linhas
        self.assertEqual(self.veredito(*partes), [self.PASSOU])
        self.assertNotIn("Nada grave", json.dumps(self.gravadas()) + (self.home / "modelo-sombra-fim.jsonl").read_text(encoding="utf-8"))

    def test_veredito_fora_do_formato_fica_vazio(self):
        boa = self.linha()
        for texto in ("```\n%s\n```" % boa, "```text\n" + boa, "~~~\n```\n%s" % boa, "- ```\n  x\n" + boa, "> " + boa, "> exemplo:\n" + boa, "**%s**" % boa, "`%s`" % boa,
                      "    " + boa, "- " + boa, "Fim. " + boa, boa + ".", self.linha(sha="a1b2c3d"), self.linha(sha=self.SHA + "a"),
                      self.linha(pr="#41"), self.linha(pr="041"), self.linha(barram="nenhum"), self.linha("aprovado"), boa.lower(),
                      "VEREDITO: passou | PR <n> | commit <40 hexadecimais> | barram 0", "Dá para juntar o PR 41."):
            with self.subTest(texto):
                self.assertEqual(self.veredito(self.disse(texto)), [self.NADA])
        outra = self.linha("barrou", barram=1)
        for texto in (boa + "\n" + outra, boa + "\n" + self.linha(pr=42), "**%s**\n\n%s" % (outra, boa), "O pedido traz:\n\n%s\n\nNão deu para rodar." % boa,
                      self.linha(barram=1), self.linha("barrou")):
            with self.subTest(texto):
                self.assertEqual(self.veredito(self.disse(texto)), [self.NAO_VALEU])
        self.assertEqual(self.veredito(self.disse(boa), *self.entregou(outra)), [self.NAO_VALEU])

    def test_veredito_com_o_exemplo_citado_vale_o_do_fim(self):
        for citado in ("```\n%s\n```", "> %s", "A linha pedida é `%s`."):
            with self.subTest(citado):
                self.assertEqual(self.veredito(self.disse(citado % self.linha("barrou", 1278, barram=3) + "\n\n" + self.linha())), [self.PASSOU])

    def test_veredito_precisa_ser_do_pr_e_do_commit_do_pedido(self):
        boa, outro = self.disse(self.linha()), "b2" * 20
        for pedido, esperado in (("Revise o PR 42", self.NAO_VALEU), ("Revise os PRs 40, 41 e 42", self.PASSOU), ("commit " + outro, self.NAO_VALEU),
                                 ("commit %s, base %s" % (self.SHA, outro), self.PASSOU), ("Revise o PR da issue #40", self.PASSOU),
                                 ("https://github.com/o/app/pull/42", self.NAO_VALEU), ("o PR 41 de https://github.com/x/y/pull/41", ("passou", 0, "x/y#41", "hook")),
                                 ("https://github.com/x/y/pull/41 e https://github.com/x/z/pull/41", self.NAO_VALEU),
                                 ("Revise o PR x/y2#41", ("passou", 0, "x/y2#41", "hook"))):
            with self.subTest(pedido):
                self.assertEqual(self.veredito(boa, pedido=pedido), [esperado])
        self.assertEqual(self.veredito(boa, titulo="Revisar PR 42", pedido="veja"), [self.NAO_VALEU])

    def test_veredito_so_de_revisor(self):
        boa = self.disse(self.linha())
        self.assertEqual(self.veredito(boa, tipo="yabook:desenvolvedor"), [self.NADA])
        for descricao, esperado in (("Implementar a linha", self.NADA), ("Revisar o PR 41", self.PASSOU)):
            self.evento("--hook", {"session_id": "s1", "tool_name": "Agent", "tool_use_id": "t-a1", "tool_input": {
                "subagent_type": "general-purpose", "description": descricao, "prompt": "x"}})
            self.assertEqual(self.veredito(boa, tipo="general-purpose"), [esperado])
            self.assertEqual(self.gravadas()[0]["acao"], "não sei")  # a palavra do rótulo não diz a ação

    def test_veredito_e_do_turno_que_trouxe_a_linha(self):
        passos = self.disse("Faltou rodar."), self.recado("Rode o PR 41"), self.disse(self.linha(), 1)
        self.assertEqual(self.veredito(*passos), [self.NADA, self.PASSOU])
        passos = self.disse(self.linha("barrou", barram=1)), self.recado("Veja o conserto"), self.disse(self.linha(), 1)
        self.assertEqual([linha[0] for linha in self.veredito(*passos)], ["barrou", "passou"])

    def test_veredito_e_o_do_fim_do_turno(self):
        linha, trabalho = self.linha(), ("rtk ls", "ok")
        entrega = self.entregou("Nada grave.\n\n" + linha)
        for nome, passos, esperado in (
                ("mensagem sem a linha", (self.disse(linha), self.disse("Faltou rodar um teste.", 1)), self.NAO_VALEU),
                ("mensagem cortada", (self.disse(linha), self.disse("Faltou rodar", 1, "max_tokens")), self.NAO_VALEU),
                ("voltou a trabalhar e não concluiu", (self.disse(linha), trabalho), self.NAO_VALEU),
                ("entrega sem a linha", (self.disse(linha), *self.entregou("Faltou rodar um teste.")), self.NAO_VALEU),
                ("segunda entrega sem a linha", (*entrega, *self.entregou("Faltou rodar um teste.", 1)), self.NAO_VALEU),
                ("entrega, trabalho e mensagem", (*entrega, trabalho, self.disse("O teste falhou.")), self.NAO_VALEU),
                ("entrega e encerramento", (*entrega, self.disse("Relatório entregue.")), self.PASSOU),
                ("entrega sem a linha e a linha na mensagem", (*self.entregou("Faltou."), self.disse(linha)), self.NAO_VALEU),
                ("o mesmo, com trabalho no meio", (*self.entregou("Faltou."), trabalho, self.disse(linha)), self.NAO_VALEU),
                ("entrega recusada sem a linha", (self.disse(linha), *self.entregou("Faltou.", erro=True)), self.PASSOU),
                ("a linha repetida no fim", (self.disse(linha), trabalho, self.disse("Rodei.\n\n" + linha, 1)), self.PASSOU)):
            with self.subTest(nome):
                self.assertEqual(self.veredito(*passos), [esperado])

    def test_veredito_anulado_depois_troca_o_que_ja_estava_gravado(self):
        self.assertEqual(self.veredito(self.disse(self.linha())), [self.PASSOU])
        self.gravacao("a1", tipo="yabook:revisor-as-cegas", pedido="Revise o PR 41", passos=[self.disse(self.linha()), self.disse("Faltou rodar.", 1)])
        self.terminar("a1", "yabook:revisor-as-cegas")
        [row] = self.gravadas()
        self.assertEqual((row["resultado"], row["origem_resultado"]), (None, "hook"))

    def test_veredito_de_relatorio_cortado_nao_vale(self):
        for parada in ("max_tokens", "stop_sequence", "refusal", None):
            with self.subTest(parada):
                self.assertEqual(self.veredito(self.disse("Nada grave.\n\n" + self.linha(), parada=parada)), [self.NADA])

    def test_turno_retomado_usa_o_repositorio_do_anterior(self):
        def revisados(*pedidos, titulo="Trabalho", linhas=(41, 41, 41)):
            disse = lambda n: self.disse(self.linha(pr=linhas[n]) if linhas[n] else "Faltou rodar.", n)
            passos = [disse(0)]
            for n, pedido in enumerate(pedidos[1:], 1):
                passos += [self.recado(pedido, hora="1%d:00" % (2 + n)), disse(n)]
            return [linha[2] for linha in self.veredito(*passos, pedido=pedidos[0], titulo=titulo)]
        endereco = "Revise https://github.com/x/y/pull/41"
        for esperado, pedidos, campos in (
                (["x/y#41", "x/y#41", "x/y#41"], (endereco, "Veja o conserto", "E agora o PR 41"), {}),
                (["x/y#41", "x/y#50"], (endereco, "Agora o PR 50"), dict(linhas=(41, 50))),
                (["x/y#41", "x/y#41"], ("Revise", "Veja o conserto"), dict(titulo="Revisar x/y#41")),
                ([None, "x/y#41"], (endereco, "Veja o conserto"), dict(linhas=(None, 41))),
                (["x/y#41", "x/z#41", "x/z#41"], (endereco, "Agora x/z#41", "Veja o conserto"), {}),
                (["o/app#41", "o/app#41"], ("Revise o PR 41, igual a x/z#30", "Veja o conserto"), {}),
                ([None, "o/app#41"], ("Revise o PR 41, igual a x/z#30", "Veja o conserto"), dict(linhas=(None, 41))),
                # issue não troca o repositório, no pedido, no título nem com o mesmo número
                ([None, "o/app#41"], ("Revise a mudança; contexto em https://github.com/x/z/issues/30", "Agora o PR 41"), dict(linhas=(None, 41))),
                ([None, "o/app#41"], ("Revise", "Agora o PR 41"), dict(linhas=(None, 41), titulo="Revisar a issue x/z#30")),
                ([None, "o/app#41"], ("Revise", "Agora o PR 41"), dict(linhas=(None, 41), titulo="https://github.com/x/z/issues/41")),
                (["o/app#41"], ("Revise o PR 41 de https://github.com/x/z/issues/41",), {}),
                (["o/app#41", None, "o/app#41"], ("Revise o PR 41", "Veja a issue x/z#30", "Repita o veredito do PR 41"), dict(linhas=(41, None, 41))),
                (["o/app#41", None, "o/app#50"], ("Revise o PR 41", "Veja x/z#30", "Agora o PR 50"), dict(linhas=(41, None, 50))),
                # PR de comparação: o número já visto mantém o dele; o novo pode ser de qualquer um dos dois
                (["o/app#41", None, "o/app#41"], ("Revise o PR 41", "Compare com https://github.com/x/z/pull/30", "Repita"), dict(linhas=(41, None, 41))),
                (["o/app#41", None, "x/z#30"], ("Revise o PR 41", "Agora https://github.com/x/z/pull/30", "Repita"), dict(linhas=(41, None, 30))),
                (["o/app#41", None, "#50"], ("Revise o PR 41", "Compare com https://github.com/x/z/pull/30", "Agora o PR 50"), dict(linhas=(41, None, 50))),
                (["o/app#41", "x/z#30"], ("Revise o PR 41, como em https://github.com/x/z/pull/30", "Agora o outro"), dict(linhas=(41, 30))),
                # o da pasta também é possível no primeiro turno; o número já citado com o PR de fora continua com o dele
                ([None, "#50"], (endereco, "Agora o PR 50"), dict(linhas=(None, 50))),
                ([None, "#41"], ("Revise a mudança desta pasta, ainda sem PR; como referência, o PR https://github.com/x/z/pull/30", "Agora o PR 41"),
                 dict(linhas=(None, 41))),
                ([None, "#41"], ("Revise", "Agora o PR 41"), dict(linhas=(None, 41), titulo="Compare com o PR x/z#30")),
                ([None, None, "#50"], (endereco, "Veja o conserto", "Agora o PR 50"), dict(linhas=(None, None, 50))),
                ([None, "x/y#41", "x/y#50"], (endereco, "Repita o 41", "Agora o PR 50"), dict(linhas=(None, 41, 50))),
                ([None, "#50", "x/y#41"], (endereco, "Agora o PR 50", "Repita o 41"), dict(linhas=(None, 50, 41))),
                (["x/y#41", "x/y#41"], (endereco, "Repita o 41"), {}),
                ([None, "#41"], ("Revise x/z#41", "Veja o conserto"), dict(linhas=(None, 41))),  # PR ou issue? não dá para saber
                (["o/app#41", "o/app#41"], ("Revise o PR 41", "Veja o conserto"), {})):
            with self.subTest(pedidos, **campos):
                self.assertEqual(revisados(*pedidos, **campos), esperado)
        with patch.object(participations.helper_card, "place_of", return_value=None):  # pasta sem repositório: só há o do PR
            self.assertEqual(revisados(endereco, "Agora o PR 50", linhas=(None, 50)), [None, "x/y#50"])
            self.assertEqual(revisados("Revise o PR 41, como em https://github.com/x/z/pull/30", "Agora o PR 50", linhas=(None, 50)), [None, "#50"])

    def test_releitura_nao_apaga_o_veredito(self):
        self.veredito(self.disse(self.linha()))
        self.gravacao("a1", tipo="yabook:revisor-as-cegas", pedido="Revise o PR 41", passos=[self.disse("sem a linha"), self.disse("de novo", 1)])
        self.terminar("a1", "yabook:revisor-as-cegas")
        [row] = self.gravadas()
        self.assertEqual((row["resultado"], row["commit_revisado"], row["respostas"]), ("passou", self.SHA, 3))

    def test_termo_restrito_no_repositorio_revisado_nao_e_gravado(self):
        (self.home / "termos.txt").write_text("segredo\n", encoding="utf-8")
        self.cfg["tasks"]["terms"] = str(self.home / "termos.txt")
        (self.home / "config.json").write_text(json.dumps(self.cfg), encoding="utf-8")
        self.assertEqual(self.veredito(self.disse(self.linha()), pedido="https://github.com/segredo/x/pull/41"), [("passou", 0, "#41", "hook")])

    def test_juncao_do_veredito_nao_depende_da_ordem(self):
        def linha(hora, respostas, resultado=None, origem=None):
            lido = "2026-12-10T%d:00:00+00:00" % hora
            return dict(tool_use_id="t1", turno=1, fim=lido, lido=lido, respostas=respostas, commit_revisado=resultado, resultado=resultado,
                        origem_resultado=origem, resultado_lido=lido if origem else None)
        antiga = dict(tool_use_id="t1", turno=1, fim="2026-12-10T09:00:00+00:00", respostas=9, resultado=None)
        for linhas, esperado in (((linha(10, 5, "passou", "hook"), linha(11, 9), linha(12, 7)), "passou"),
                                 ((linha(10, 5, "passou", "hook"), antiga, linha(11, 3, "barrou", "hook")), "barrou"),
                                 ((linha(10, 5, "passou", "hook"), linha(11, 6, None, "hook"), linha(12, 9)), None)):
            for ordem in itertools.permutations(linhas):
                junto = ""
                for item in ordem:
                    junto = sync_data._merge_participations(None, junto, json.dumps(item) + "\n")
                row = json.loads(junto)
                self.assertEqual((row["resultado"], row["commit_revisado"], row["respostas"]), (esperado, esperado, 9))

    def test_juncao_de_duas_maquinas_nao_mistura_os_turnos(self):
        linha = lambda turno, entrada: json.dumps(dict(tool_use_id="t1", turno=turno, fim="2026-12-10T10:00:00+00:00", entrada=entrada)) + "\n"
        junto = sync_data._merge_participations("", linha(1, 1), linha(1, 1) + linha(2, 5))
        self.assertEqual([json.loads(texto)["entrada"] for texto in junto.splitlines()], [1, 5])

    def test_gravacao_ausente_ou_cortada(self):
        self.gravacao("a1", titulo="@%d" % self.numero).unlink(); self.terminar("a1")
        self.assertEqual([(row["tarefa"], row["origem_card"], row["entrada"]) for row in self.gravadas()], [(self.card, "titulo", None)])
        self.card_da("o/app#40", "PR aberto: https://github.com/o/app/pull/41")
        path = self.gravacao("a2", passos=[("gh pr create --fill", "https://github.com/o/app/pull/41")])
        inteiro = path.read_text(encoding="utf-8")
        path.write_text(inteiro[:inteiro.index("pull/41") + 6], encoding="utf-8")  # a linha do resultado ainda sendo escrita
        self.terminar("a2")
        # Sem gravação, a hora de a1 é a de agora: noutro mês, a linha dele vai para outro arquivo, depois do de a2.
        self.assertEqual([(row["origem_card"], row["entrada"]) for row in self.gravadas() if row["tool_use_id"] == "t-a2"], [("nenhum", 10)])

    def test_ajudante_de_ajudante_decide_o_proprio_card(self):
        um = self.card_da("o/app#40", "PR aberto: https://github.com/o/app/pull/41")
        self.assertEqual(self.decidido("filho", titulo="Abrir", pai="a1", passos=[("gh pr create --fill", "https://github.com/o/app/pull/41")])[0], um)
        self.assertEqual(self.decidido("a1", titulo="@%d" % self.numero, passos=[("echo feito", "o filho abriu https://github.com/o/app/pull/41")])[:2],
                         (self.card, "titulo"))
        self.assertEqual(self.decidido("neto", titulo="Ler", pai="a1")[:2], (None, "nenhum"))  # não herda de quem abriu

    def test_pedido_conta_so_o_comeco_e_sem_numero_pela_metade(self):
        um = self.card_da("o/app#40"); self.card_da("o/app#401")
        aviso = "<system-reminder>veja o @%d</system-reminder>\n" % self.numero
        for pedido, esperado in ((aviso + "issue #40", um), ("x" * 296 + " #40", um), ("x" * 296 + " #401", None),
                                 ("x" * 300 + " #40", None)):
            with self.subTest(pedido[-8:]):
                self.assertEqual(self.decidido(pedido=pedido)[0], esperado)

    def test_fork_nao_usa_o_historico_do_pai(self):
        self.card_da("o/app#40", "PR aberto: https://github.com/o/app/pull/41")
        self.assertEqual(self.decidido(tipo="fork", pedido="#40", passos=[("gh pr create --fill", "https://github.com/o/app/pull/41")]),
                         (None, "nenhum", None))

    def relogio(self, segundos):
        class Outro(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return super().now(tz) + datetime.timedelta(seconds=segundos)
        return patch.object(datetime, "datetime", Outro)

    def test_releitura_nao_apaga_a_decisao_boa(self):
        cards = participations.helper_card
        ler, lugar = cards._card, self.home / "repo"
        notas = "PR aberto: https://github.com/o/app/pull/%d"
        um, dois, tres = (self.card_da("o/app#%d" % n, notas % (n + 1)) for n in (40, 50, 60))

        def preso(path):
            if um in str(path):
                raise PermissionError("em uso por outro programa")
            return ler(path)
        for agente, card, estrago, campos, passos in (
                ("a1", um, lambda: patch.object(cards, "_card", preso), {}, [self.CRIAR(41)]),
                ("a2", dois, lambda: self.card_da("o/app#50") and patch.dict({}), dict(titulo="Fazer #50"), []),
                ("a3", tres, lambda: lugar.rename(self.home / "apagada") and cards.place_of.cache_clear() or patch.dict({}), dict(titulo="Fazer #60"), [])):
            with self.subTest(agente):
                self.gravacao(agente, passos=passos, **campos); self.terminar(agente)
                antes = self.turnos(agente)
                self.assertEqual(antes[0][1], card)
                self.gravacao(agente, passos=[*passos, self.PAROU_USO, self.recado("siga"), ("ls", "x")], **campos)
                with estrago():
                    self.terminar(agente)
                self.assertEqual(self.turnos(agente), [*antes, (2, card, "turno_anterior", 20)])

    def test_ambiguo_so_vence_com_mais_respostas(self):
        self.dois_cards()
        self.gravacao("a1", passos=[self.CRIAR(41)]); self.terminar("a1")
        self.gravacao("a1", passos=[self.CRIAR(41), self.CRIAR(51)]); self.terminar("a1")
        self.assertEqual([linha[1:3] for linha in self.turnos()], [(None, "ambiguo")])

    def test_fim_incompleto_e_retomada_somam_o_total(self):
        parou = self.PAROU_USO
        path = self.gravacao("a1", passos=[("ls", "x"), parou])
        path.write_text("".join(path.read_text(encoding="utf-8").splitlines(True)[:-2]), encoding="utf-8")
        self.terminar("a1")  # a última resposta ainda não estava na gravação
        self.assertEqual([linha[3] for linha in self.turnos()], [10])
        path = self.gravacao("a1", passos=[("ls", "x"), parou, self.recado("siga"), ("ls", "x")])
        with self.relogio(-3600):
            self.terminar("a1")  # o relógio do PC voltou: a leitura com mais respostas vale assim mesmo
        total = sombra.medir(path, {}, True)["entrada"]
        self.assertEqual((sum(linha[3] for linha in self.turnos()), total), (40, 40))
        with self.preso("a1"):
            self.terminar("a1")
        self.assertEqual([linha[3] for linha in self.turnos()], [20, 20, None])  # a que falhou não vence

    def test_card_ligado_ao_pr_depois_do_fim_entra_no_turno_regravado(self):
        self.gravacao("a1", passos=[self.CRIAR(41)]); self.terminar("a1")
        self.assertEqual([linha[1:3] for linha in self.turnos()], [(None, "nenhum")])
        um = self.card_da("o/app#40", "PR aberto: https://github.com/o/app/pull/41")
        self.gravacao("a1", passos=[self.CRIAR(41), self.PAROU, self.recado("siga")]); self.terminar("a1")
        self.assertEqual([linha[1:3] for linha in self.turnos()], [(um, "pr_criado"), (um, "turno_anterior")])
        with patch.object(participations.helper_card, "decide", side_effect=OSError):  # sem decisão agora, fica a que havia
            self.terminar("a1")
        self.assertEqual([linha[1:3] for linha in self.turnos()], [(um, "pr_criado"), (um, "turno_anterior")])

    def test_juncao_nao_depende_da_ordem(self):
        hora = lambda n: "2026-12-10T%d:00:00+00:00" % n
        def linha(fim, lido, respostas, origem="titulo", **campos):
            return dict(dict(tool_use_id="t1", turno=1, fim=hora(fim), lido=lido and hora(lido), respostas=respostas, entrada=respostas and respostas * 10,
                             origem_card=origem, tarefa=origem, leitura_falhou=respostas is None), **campos)
        falhou = linha(15, 15, None, None)
        for nome, linhas, esperado in (
                ("mais respostas, com o relógio voltando", (linha(13, 13, 1), linha(12, 11, 2), falhou), (20, hora(12), "titulo")),
                ("empate pela leitura", (linha(13, 13, 2), linha(12, 14, 2, "pr_criado"), falhou), (20, hora(12), "pr_criado")),
                ("sem lido", (linha(10, None, None, None, entrada=1), linha(11, None, None, None, entrada=2), linha(12, None, None, None)), (2, hora(11), None)),
                ("decisão que falhou", (linha(10, 11, 1, "pr_criado"), linha(10, 12, 1, "nenhum"), linha(10, 13, 1, None)), (10, hora(10), "pr_criado")),
                ("ambíguo sem resposta nova", (linha(10, 11, 1), linha(10, 12, 1, "ambiguo"), linha(10, 13, 1, "nenhum")), (10, hora(10), "titulo"))):
            for ordem in itertools.permutations(linhas):
                junto = ""
                for item in ordem:
                    junto = sync_data._merge_participations(None, junto, json.dumps(item) + "\n")
                with self.subTest(nome):
                    row = json.loads(junto)
                    self.assertEqual((row["entrada"], row["fim"], row["origem_card"]), esperado)

    def test_linha_antiga_sem_numeros_nao_cobre_turno(self):
        antiga = json.dumps(dict(tarefa="card-do-chat", tool_use_id="t-a1", agent_type="yabook:critico", comeco="2026-12-10T12:00:00+00:00", fim=
                                 "2026-12-10T15:00:00+00:00", entrada=None, saida=None, cache_leitura=None, cache_escrita=None, leitura_falhou=True))
        path = self.root / "participacoes/2026-12-casa.jsonl"; path.parent.mkdir()
        path.write_text(antiga + "\n", encoding="utf-8")
        self.evento("--hook", {"session_id": "s1", "tool_name": "Agent", "tool_use_id": "t-a1", "tool_input": {"description": "x"}})
        self.gravacao("a1", titulo="@%d" % self.numero, passos=[("ls", "x")])
        lidos = lambda: [row["entrada"] for row in participations.of_task(self.store, self.card, "casa")]
        self.assertEqual(lidos(), [20])  # lido agora
        self.terminar("a1")
        self.assertEqual(path.read_text(encoding="utf-8").split("\n")[0], antiga)
        self.assertEqual([row["entrada"] for row in self.gravadas()], [None, 20])
        with patch.object(sombra, "medir", side_effect=AssertionError("leu de novo")):
            self.assertEqual(lidos(), [20])

    def test_parada_sem_end_turn_separa_o_pedido_novo(self):
        def turnos(*passos):
            return [turno["entrada"] for turno in sombra.medir(self.gravacao("a1", passos=passos), {}, True)["turnos"]]
        texto = [dict(type="text", text="pronto")]
        fala = lambda motivo, partes=texto, id="f": dict(type="assistant", message=dict(
            id=id, model="claude-sonnet-5", usage=USO, content=partes, stop_reason=motivo))
        ferramenta, aviso = [dict(type="tool_use", id="z", name="Read", input={})], self.recado("acabou", "task-notification")
        for motivo in (None, "max_tokens", "stop_sequence", "refusal"):
            with self.subTest(motivo):
                self.assertEqual(turnos(fala(motivo), self.recado("outro"), ("ls", "x")), [10, 20])
                self.assertEqual(len(turnos(fala(motivo), aviso, ("ls", "x"))), 1)
                self.assertEqual(len(turnos(fala(motivo), ("ls", "x"), self.recado("no meio"), ("ls", "x"))), 1)
        # a mesma resposta continua depois do recado, ou ainda ia chamar a ferramenta: é o meio do turno
        self.assertEqual(turnos(fala(None), self.recado("no meio"), fala(None, ferramenta), ("ls", "x")), [30])
        for passos in ([fala(None, ferramenta), fala(None)], [fala("tool_use")], [fala("pause_turn")], [fala(None, [dict(type="thinking")])]):
            self.assertEqual(len(turnos(*passos, self.recado("no meio"), ("ls", "x"))), 1)
        self.gravacao("a1", passos=[fala("refusal"), self.recado("outro")]); self.terminar("a1")
        self.assertEqual([row["como_terminou"] for row in self.gravadas()], [None, "ok"])

    def test_gasto_herdado_fica_gravado_mas_fora_da_conta_do_card(self):
        self.gravacao("a1", titulo="@%d" % self.numero, passos=[self.PAROU, self.recado("corrija"), ("ls", "x")]); self.terminar("a1")
        self.assertEqual([linha[1:3] for linha in self.turnos()], [(self.card, "titulo"), (self.card, "turno_anterior")])
        contar = lambda **campos: [row["turno"] for row in participations.of_task(self.store, self.card, "casa", **campos)]
        self.assertEqual((contar(), contar(inherited=True)), ([1], [1, 2]))

    def test_dois_fins_ao_mesmo_tempo_vale_o_que_leu_depois(self):
        um = self.card_da("o/app#40", "PR aberto: https://github.com/o/app/pull/41")
        original, dentro = sombra.medir, []

        def medir(*args, **kwargs):
            lido = original(*args, **kwargs)
            if not dentro:  # o primeiro leu antes; o segundo começa e grava inteiro no meio dele
                dentro.append(1); time.sleep(.01)
                self.gravacao("a1", titulo="@%d" % self.numero, passos=[("gh pr create --fill", "https://github.com/o/app/pull/41")])
                self.terminar("a1")
            return lido
        self.gravacao("a1", titulo="@%d" % self.numero)
        with patch.object(sombra, "medir", medir):
            self.terminar("a1")
        self.assertEqual([(row["tarefa"], row["entrada"]) for row in self.gravadas()], [(um, 20)])

    def test_registro_antigo_fica_sem_prova_e_nao_e_reescrito(self):
        antiga = json.dumps(dict(tarefa=self.card, sessao="x", tool_use_id="velho", agent_type="yabook:critico", comeco="2026-12-09T10:00:00-03:00",
                                 fim="2026-12-09T11:00:00-03:00", entrada=7, saida=1, cache_leitura=1, cache_escrita=1), separators=(",", ":"))
        path = self.root / "participacoes/2026-12-casa.jsonl"; path.parent.mkdir()
        path.write_text(antiga + "\n", encoding="utf-8")
        self.assertEqual(participations.of_task(self.store, self.card, "casa"), [])
        self.assertEqual(participations.uses(self.store, "casa"), {"sem cargo": 1})  # continua contando no cargo
        self.decidido(titulo="@%d" % self.numero)
        self.assertEqual(path.read_text(encoding="utf-8").split("\n")[0], antiga)
        [row] = participations.of_task(self.store, self.card, "casa")
        self.assertEqual((row["tool_use_id"], row["entrada"]), ("t-a1", 10))

    def test_antigo_retomado_ganha_so_os_turnos_que_ele_nao_cobre(self):
        antiga = json.dumps(dict(tarefa="card-do-chat", tool_use_id="t-a1", agent_type="yabook:critico", comeco="2026-12-10T12:00:00+00:00",
                                 fim="2026-12-10T12:30:01+00:00", entrada=10), separators=(",", ":"))
        path = self.root / "participacoes/2026-12-casa.jsonl"; path.parent.mkdir()
        path.write_text(antiga + "\n", encoding="utf-8")
        self.gravacao("a1", titulo="@%d" % self.numero, passos=[("ls", "x")]); self.terminar("a1")
        self.assertEqual(path.read_text(encoding="utf-8"), antiga + "\n")  # já tem o gasto desse turno
        self.gravacao("a1", titulo="@%d" % self.numero, passos=[("ls", "x"), self.PAROU, self.recado("card %d" % self.numero)]); self.terminar("a1")
        self.assertEqual(path.read_text(encoding="utf-8").split("\n")[0], antiga)
        self.assertEqual([(row["turno"], row["tarefa"], row["entrada"]) for row in self.gravadas()[1:]], [(2, self.card, 10)])

    def test_decisao_que_falha_nao_perde_a_participacao(self):
        with patch.object(participations.helper_card, "decide", side_effect=OSError):
            self.assertEqual(self.decidido(titulo="@%d" % self.numero), (None, None, None))

    def test_registro_nao_leva_texto_e_o_pedido_nao_vai_para_o_fim(self):
        self.gravacao("a1", titulo="titulo-secreto", pedido="pedido-secreto", passos=[("echo comando-secreto", "saida-secreta")])
        self.terminar("a1")
        for path in (self.home / "modelo-sombra-fim.jsonl", *(self.root / "participacoes").glob("*.jsonl")):
            self.assertNotIn("secret", path.read_text(encoding="utf-8"))

    def test_sem_sinal_nao_le_os_cards(self):
        with patch.object(participations.helper_card, "links", side_effect=AssertionError("leu os cards")):
            self.assertEqual(self.decidido()[1], "nenhum")


if __name__ == "__main__":
    unittest.main()
