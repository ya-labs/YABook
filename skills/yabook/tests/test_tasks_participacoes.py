"""Cargo do ajudante em cada card (#1108), pelos eventos reais do hook: abrir, terminar, retomar e base ocupada."""
import datetime
import hashlib
import io
import json
import os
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
        self.assertEqual(saida.getvalue(), "")  # nunca escreve na conversa

    def abrir(self, chamada, tipo="yabook:critico", pai=None):
        self.evento("--hook", {"session_id": "s1", "tool_name": "Agent", "tool_use_id": chamada, "agent_id": pai,
                               "tool_input": {"subagent_type": tipo, "description": "rotulo-secreto", "prompt": "pedido-secreto"}})

    def registro(self, agente, chamada, respostas, comeco="2026-12-10T12:00:00.000Z", pai=None, ultima=None, tipo="yabook:critico"):
        linhas = [{"type": "user", "timestamp": comeco, "message": {"content": "pedido-secreto"}}]
        linhas += [{"type": "assistant", "effort": "low", "message": {
            "id": "m%d" % n, "model": "claude-sonnet-5", "stop_reason": "end_turn", "content": [], "usage": USO}} for n in range(respostas)]
        path = self.pasta / ("agent-%s.jsonl" % agente)
        path.write_text("".join(json.dumps(item) + "\n" for item in linhas + ([ultima] if ultima else [])), encoding="utf-8")
        path.with_name("agent-%s.meta.json" % agente).write_text(
            json.dumps(dict(toolUseId=chamada, agentType=tipo, **({"parentAgentId": pai} if pai else {}))), encoding="utf-8")
        return path

    def terminar(self, agente, tipo="yabook:critico"):
        self.evento("--fim", {"session_id": "s1", "agent_id": agente, "agent_type": tipo,
                              "agent_transcript_path": str(self.pasta / ("agent-%s.jsonl" % agente))})

    def gravadas(self):
        return [json.loads(line) for path in sorted((self.root / "participacoes").glob("*.jsonl"))
                for line in path.read_text(encoding="utf-8").splitlines()]

    def test_fim_grava_o_cargo_no_card_da_abertura_sem_o_pedido(self):
        self.abrir("t1")
        self.escolher(None)  # trocar de card depois não muda a linha
        self.registro("a1", "t1", 2)
        self.terminar("a1")
        [row] = self.gravadas()
        self.assertEqual((row["tarefa"], row["cargo"], row["agent_type"], row["tool_use_id"], row["tool_use_id_pai"]),
                         (self.card, "Crítico", "yabook:critico", "t1", None))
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

    def test_virada_do_mes_continua_em_uma_linha(self):
        store, medido = self.store, dict(comeco="2026-11-15T12:00:00+00:00", respostas=1, entrada=1, saida=1,
                                         cache_leitura=1, cache_escrita=1)
        for fim, entrada in (("2026-11-15T13:00:00+00:00", 1), ("2026-12-02T13:00:00+00:00", 9)):
            participations.record(store, "casa", participations.build(store, "t1", "s1", None, None, {}, dict(medido, entrada=entrada), fim))
        [path] = (self.root / "participacoes").glob("*.jsonl")
        self.assertEqual((path.name, [row["entrada"] for row in self.gravadas()]), ("2026-11-casa.jsonl", [9]))

    def test_linha_do_filho_nao_se_confunde_com_a_do_pai(self):
        for chamada, pai, mes in (("t2", "t1", "10"), ("t1", None, "11"), ("t1", None, "11")):
            medido = dict(comeco="2026-%s-15T12:00:00+00:00" % mes)
            participations.record(self.store, "casa", participations.build(
                self.store, chamada, "s1", None, pai, {}, medido, "2026-12-01T12:00:00+00:00"))
        self.assertEqual([(row["tool_use_id"], row["comeco"][5:7]) for row in self.gravadas()], [("t2", "10"), ("t1", "11")])
        self.assertEqual(len(list((self.root / "participacoes").glob("*.jsonl"))), 2)

    def test_ajudante_de_ajudante_tem_linha_propria(self):
        self.abrir("t1"); self.registro("a1", "t1", 1)
        self.abrir("t2", "yabook:pesquisador", pai="a1"); self.registro("a2", "t2", 4, pai="a1")
        self.terminar("a2", "yabook:pesquisador"); self.terminar("a1")
        rows = {row["tool_use_id"]: row for row in self.gravadas()}
        self.assertEqual((rows["t2"]["tool_use_id_pai"], rows["t2"]["entrada"], rows["t1"]["entrada"]), ("t1", 40, 10))

    def test_cargo_so_da_tabela_fechada(self):
        agentes = {"yabook:" + path.stem for path in (ROOT / "skills/yabook/agents").glob("*.md")}
        self.assertLessEqual(agentes, set(participations.ROLES))
        for tipo in ("general-purpose", "claude", "fork", "Explore", "Plan", "outro:critico", "", None):
            row = participations.build(self.store, "t", "s1", tipo, None, {}, {})
            self.assertEqual(row["cargo"], "sem cargo", tipo)

    def test_sem_card_e_sem_dado_ficam_vazios(self):
        self.escolher(None)
        self.abrir("t1"); self.registro("a1", "t1", 0); self.terminar("a1")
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
        self.escolher(None); self.abrir("t4"); self.registro("a4", "t4", 1)  # de outro card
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
            self.registro(agente, chamada, 1); self.terminar(agente)
        self.assertEqual([row["tarefa"] for row in self.gravadas()], [self.card] * 2)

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
        self.assertEqual([rows["t1"][campo] for campo in participations.COUNTS], [None] * 4)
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
            self.terminar("a1")
        [row] = self.gravadas()
        for campo in participations.MEASURED:
            self.assertEqual(row[campo], antes[campo], campo)
        self.assertEqual((row["entrada"], row["saida"], row["como_terminou"], row["leitura_falhou"]), (20, 10, None, True))
        self.assertGreater(row["fim"], antes["fim"])
        self.registro("a1", "t1", 3)
        self.assertEqual([row["entrada"] for row in participations.of_task(self.store, self.card, "casa")], [30])
        self.terminar("a1")
        self.assertEqual([(row["entrada"], row["leitura_falhou"]) for row in self.gravadas()], [(30, False)])

    def test_juncao_mantem_os_numeros_quando_a_leitura_mais_nova_falhou(self):
        antiga = dict(tool_use_id="t1", fim="2026-12-10T10:00:00+00:00", entrada=20, saida=10, leitura_falhou=False)
        nova = dict(tool_use_id="t1", fim="2026-12-10T11:00:00+00:00", entrada=None, saida=None, leitura_falhou=True)
        for ours, theirs in ((antiga, nova), (nova, antiga)):
            [row] = map(json.loads, sync_data._merge_participations(None, json.dumps(ours) + "\n", json.dumps(theirs) + "\n").splitlines())
            self.assertEqual((row["entrada"], row["saida"], row["fim"]), (20, 10, nova["fim"]))

    def test_juncao_nao_troca_o_total_guardado_por_um_mais_antigo(self):
        antiga = dict(tool_use_id="t1", fim="2026-12-10T10:00:00+00:00", entrada=10, leitura_falhou=False)
        nova = dict(tool_use_id="t1", fim="2026-12-10T12:00:00+00:00", entrada=30, leitura_falhou=True)
        for ours, theirs in ((antiga, nova), (nova, antiga)):
            [row] = map(json.loads, sync_data._merge_participations(None, json.dumps(ours) + "\n", json.dumps(theirs) + "\n").splitlines())
            self.assertEqual((row["entrada"], row["fim"]), (30, nova["fim"]))

    def test_registro_acima_do_limite_nao_mantem_o_total_antigo(self):
        self.abrir("t1"); self.registro("a1", "t1", 2); self.terminar("a1")
        self.registro("a1", "t1", 5)
        with patch.object(sombra, "TRANSCRICAO_MAX", 10):
            self.terminar("a1")
        [row] = self.gravadas()
        self.assertEqual([row[campo] for campo in participations.COUNTS], [None] * 4)
        self.assertIs(row["leitura_falhou"], False)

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


if __name__ == "__main__":
    unittest.main()
