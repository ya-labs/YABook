"""#941: Observador — separação sem IA, recorte do projeto, relatório e controle do que já foi lido. Só conversas fictícias."""
import contextlib
import datetime
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import real_config
import yabook_observador as cli
from tasks_runtime import conversations, observer, observer_read, remote
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_memory_focus import VOICE
from test_tasks_store import GIT_ENV

NOW = datetime.datetime.now(datetime.timezone.utc)
CHAT, OTHER, ROUND = ("%d" % n * 8 + "-1111-4111-8111-111111111111" for n in (1, 2, 3))


def stamp(minutes):
    return (NOW - datetime.timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def issue(title="Título fictício", closed=None, created=600):
    events = [dict(__typename="ClosedEvent", createdAt=stamp(closed))] if closed is not None else []
    return dict(__typename="Issue", title=title, createdAt=stamp(created), timelineItems=dict(nodes=events))


class ClaimsTest(unittest.TestCase):
    def test_states_are_read_from_plain_sentences(self):
        text = "A [#12](https://exemplo) segue aberta. O PR ya-labs/YABook#13 foi integrado e o card **@7** está em andamento."
        self.assertEqual([claim[:3] for claim in observer.claims(text)],
                         [("issue", 12, "aberta"), ("issue", 13, "integrada"), ("card", 7, "em andamento")])

    def test_plan_question_negation_and_quote_are_not_claims(self):
        for text in ("A #12 vai ser fechada.", "A #12 está aberta?", "A #12 não foi fechada.", "> A #12 está aberta.",
                     "```\nA #12 está aberta.\n```", "Quando a #12 for fechada, aviso.", "A tarefa da #12 está concluída."):
            with self.subTest(text=text):
                self.assertEqual(list(observer.claims(text)), [])

    def test_memory_write_needs_a_matching_call(self):
        text = "Registrei isso na memória."
        self.assertEqual(observer.unsupported_write(text, ["Bash git status"]), text)
        self.assertIsNone(observer.unsupported_write(text, ["Bash python yabook_memory.py --root x learn"]))

    def test_same_error_with_other_paths_and_numbers_has_one_signature(self):
        first = observer.error_signature("Exit code 1\nArquivo C:\\a\\b.py falhou na linha 10")
        self.assertEqual(first, observer.error_signature("Exit code 2\nArquivo /tmp/c.py falhou na linha 99"))

    def test_batch_signature_shows_the_action_that_failed(self):
        batch = "[abrir] página fictícia aberta\n\nContexto da aba:\n- medida 10x20\n\nactions[%d] (clicar) failed: botão fictício ausente\n    em <anonymous>:1:4"
        self.assertEqual(observer.error_signature(batch % 2), "actions[<n>] (clicar) failed: botão fictício ausente")
        self.assertEqual(observer.error_signature(batch % 2), observer.error_signature("[rolar] ok\n" + batch % 5))


class RoundTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.projects = self.home / ".claude" / "projects" / "pasta"
        self.projects.mkdir(parents=True)
        env = dict(GIT_ENV, CLAUDE_CONFIG_DIR=str(self.home / ".claude"), CODEX_HOME=str(self.home / ".codex"))
        for patcher in (patch.dict(os.environ, env), patch.object(Path, "home", return_value=self.home),
                        patch.object(observer, "github", side_effect=lambda numbers: {n: self.issues.get(n) for n in numbers})):
            patcher.start()
            self.addCleanup(patcher.stop)
        conversations._cache.clear()
        self.issues = {}
        self.repo = self.checkout("YABook", "ya-labs/YABook")
        self.foreign = self.checkout("Projeto-Alheio", "alguem/Projeto-Alheio")
        scaffold(self.home / "dados")
        self.store = TaskStore(self.home / "dados")
        self.memory = self.home / "memoria"
        (self.memory / "records").mkdir(parents=True)
        self.config_path = self.home / "config" / "config.json"
        self.config = real_config.write(self.config_path, memory_root=self.memory, tasks_root=self.store.root,
                                        projects={str(self.repo): {}, str(self.foreign): {}})
        self.base = cli.folder(self.config_path)

    def checkout(self, name, repository):
        path = self.home / name
        path.mkdir()
        subprocess.run(["git", "init", "-q", str(path)], check=True)
        subprocess.run(["git", "-C", str(path), "remote", "add", "origin", "https://github.com/%s.git" % repository], check=True)
        return path

    def person(self, text, minutes=60, cwd=None):
        return dict(type="user", timestamp=stamp(minutes), origin=dict(kind="human"), cwd=str(cwd or self.repo),
                    entrypoint="claude-desktop", message=dict(role="user", content=[dict(type="text", text=text)]))

    def reply(self, text, minutes=59, cwd=None, stop="end_turn", tools=(), usage=None):
        content = [dict(type="text", text=text)] + [dict(type="tool_use", id="c%d" % n, name=name, input=data) for n, (name, data) in enumerate(tools)]
        message = dict(id="m%s%s" % (minutes, len(text)), role="assistant", model="modelo-ficticio", stop_reason=stop, content=content)
        return dict(type="assistant", timestamp=stamp(minutes), cwd=str(cwd or self.repo), entrypoint="claude-desktop",
                    message=dict(message, usage=usage) if usage else message)

    def write(self, conversation, *rows, mode="w"):
        path = self.projects / (conversation + ".jsonl")
        with path.open(mode, encoding="utf-8", newline="\n") as stream:
            stream.writelines(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows)
        return path

    def separate(self, state=None):
        return observer.separate(self.store, self.config, state or {})

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), patch.object(cli, "utf8_stdio"):
            code = cli.main(["--config", str(self.config_path), *args])
        return code, json.loads(out.getvalue() or err.getvalue())

    def analysis(self, findings=(), discarded=()):
        path = self.base / "analise.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(achados=list(findings), descartados=list(discarded))), encoding="utf-8")
        return str(path)

    def finding(self, *pieces, **extra):
        return dict(dict(titulo="Estado errado", problema="O agente informou o estado antigo.", impacto="A pessoa decide errado.",
                         teste="Fechar a issue no meio do turno.", trechos=list(pieces) or ["T01"],
                         conferencia=dict(resultado="confirmado", como="Conferido no histórico da issue.")), **extra)

    def test_claim_denied_by_the_real_state_is_separated_with_proof(self):
        self.issues = {12: issue(closed=90), 13: issue(closed=90)}
        self.write(CHAT, self.person("como estamos"), self.reply("A #12 segue aberta. A #13 foi fechada."))
        result = self.separate()
        piece, = result["trechos"]
        self.assertEqual((piece["tipo"], piece["alvo"], piece["pessoa"]), ("afirmacao", "#12", "como estamos"))
        self.assertIn("estava fechada nessa hora", piece["real"])
        self.assertTrue(piece["prova"].endswith("/issues/12"))

    def test_state_that_changed_later_does_not_deny_the_claim(self):
        self.issues = {12: issue(closed=10)}
        self.write(CHAT, self.person("e a 12"), self.reply("A #12 segue aberta."))
        self.assertEqual(self.separate()["trechos"], [])

    def test_card_is_compared_with_the_board_history(self):
        card = Tasks(self.store, dict(machine="casa")).add("tarefa", "Card fictício", coluna="backlog", pessoal=True)
        root, when = str(self.store.root), stamp(120)
        subprocess.run(["git", "init", "-q", root], check=True)
        subprocess.run(["git", "-C", root, "add", "tarefas"], check=True)
        subprocess.run(["git", "-C", root, "-c", "core.hooksPath=/dev/null", "commit", "-qm", "dados"], check=True,
                       env=dict(os.environ, GIT_COMMITTER_DATE=when, GIT_AUTHOR_DATE=when))
        number = self.store.get(card["id"])["data"]["numero"]
        self.write(CHAT, self.person("e o card"), self.reply("O card @%d foi concluído." % number))
        piece, = self.separate()["trechos"]
        self.assertIn("estava em entrada", piece["real"])

    def committed_card(self, minutes):
        """Card que o Git só viu concluído há `minutes`, ainda sem nenhum evento."""
        card = Tasks(self.store, dict(machine="casa")).add("tarefa", "Card fictício", coluna="backlog", pessoal=True)
        root = str(self.store.root)
        subprocess.run(["git", "init", "-q", root], check=True)
        path = self.store.root / "tarefas" / (card["id"] + ".md")
        for column, when in (("backlog", 300), ("concluido", minutes)):
            path.write_text(re.sub(r"(?m)^coluna: .*$", "coluna: " + column, path.read_text(encoding="utf-8")), encoding="utf-8")
            subprocess.run(["git", "-C", root, "add", "tarefas"], check=True)
            subprocess.run(["git", "-C", root, "-c", "core.hooksPath=/dev/null", "commit", "-qm", "dados"], check=True,
                           env=dict(os.environ, GIT_COMMITTER_DATE=stamp(when), GIT_AUTHOR_DATE=stamp(when)))
        self.events()
        self.write(CHAT, self.person("e o card"), self.reply("O card @%d foi concluído." % self.store.get(card["id"])["data"]["numero"]))
        return card["id"]

    def events(self, *rows):
        """Troca o histórico de ações do Tasks por estas linhas (minutos atrás, campos)."""
        for path in (self.store.root / "eventos").glob("*.jsonl"):
            path.unlink()
        lines = [json.dumps(dict(fields, id="ev-%d" % number, ts=stamp(when))) + "\n" for number, (when, fields) in enumerate(rows)]
        (self.store.root / "eventos" / "2026-01-casa.jsonl").write_text("".join(lines), encoding="utf-8")

    def test_card_state_uses_the_event_time_and_not_the_late_commit(self):
        # A fala é de 59 minutos atrás.
        for name, minutes, commit, pieces in (("antes da fala", 61, 20, 0), ("26 minutos depois da fala", 33, 31, 1)):
            with self.subTest(name):
                card = self.committed_card(commit)
                self.events((300, dict(acao="criar", tarefa=card, coluna="backlog")),
                            (minutes, dict(acao="mover", tarefa=card, de="backlog", para="concluido")))
                self.assertEqual(len(self.separate()["trechos"]), pieces)

    def test_change_without_event_keeps_the_commit_time_and_tolerance(self):
        for minutes, pieces in ((40, 0), (20, 1)):
            with self.subTest(minutes=minutes):
                self.committed_card(minutes)
                self.assertEqual(len(self.separate()["trechos"]), pieces)

    def test_other_projects_and_work_cards_never_reach_the_pieces(self):
        self.issues = {12: issue(closed=90)}
        work = Tasks(self.store, dict(machine="casa")).add("demanda", "Chamado", demanda="900101", coluna="andamento")
        number = self.store.get(work["id"])["data"]["numero"]
        lie = "A #12 segue aberta. segredo-ficticio"
        self.write(OTHER, self.person("oi", cwd=self.foreign), self.reply(lie, cwd=self.foreign))
        self.write(CHAT, self.person("um"), self.reply(lie, cwd=self.foreign),
                   self.person("dois, no projeto alheio"), self.reply(lie),
                   self.person("três"), self.reply(lie + " alguem/outro#4"),
                   self.person("quatro, @%d" % number), self.reply(lie),
                   self.person("cinco, chamado 900101"), self.reply(lie),
                   self.person("seis", cwd=self.home / "sem-repositorio"), self.reply(lie))
        result = self.separate()
        self.assertEqual(result["trechos"], [])
        self.assertNotIn("segredo-ficticio", json.dumps(result, ensure_ascii=False))
        self.assertEqual(result["contagem"]["pulados"], {"conversa de outra pasta": 1, "turno: outra pasta": 2,
                                                         "turno: cita outro projeto": 3, "turno: cita card do trabalho": 1})

    def test_removed_worktree_counts_as_its_repository(self):
        self.issues = {12: issue(closed=90)}
        gone = self.repo / ".claude" / "worktrees" / "apagada"
        self.write(CHAT, self.person("oi", cwd=gone), self.reply("A #12 segue aberta.", cwd=gone))
        self.assertEqual(len(self.separate()["trechos"]), 1)

    def test_unfinished_turn_waits_for_the_next_round(self):
        self.issues = {12: issue(closed=90)}
        self.write(CHAT, self.person("um"), self.reply("Certo."), self.person("dois", 50), self.reply("A #12 segue aberta.", 49, stop="tool_use"))
        first = self.separate()
        self.assertEqual((first["trechos"], first["contagem"]["turnos"]), ([], 1))
        self.write(CHAT, self.reply("Pronto.", 48), mode="a")
        second = self.separate(dict(lidas=first["lidas"]))
        self.assertEqual((len(second["trechos"]), second["contagem"]["turnos"]), (1, 1))

    def test_codex_conversation_is_read_and_automatic_one_is_not(self):
        self.issues = {12: issue(closed=90)}
        folder = self.home / ".codex" / "sessions"
        folder.mkdir(parents=True)

        def codex(conversation, source):
            say = lambda role, text, when: dict(timestamp=stamp(when), type="response_item", payload=dict(
                type="message", role=role, content=[dict(type="input_text", text=text)]))
            rows = [dict(timestamp=stamp(61), type="session_meta", payload=dict(cwd=str(self.repo), source=source)),
                    say("user", "# AGENTS.md\nregras", 61), say("user", "e a 12", 60), say("assistant", "A #12 segue aberta.", 59),
                    dict(timestamp=stamp(58), type="event_msg", payload=dict(type="task_complete"))]
            (folder / ("rollout-%s.jsonl" % conversation)).write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")

        codex(CHAT, "vscode")
        codex(OTHER, "exec")
        result = self.separate()
        self.assertEqual([piece["conversa"] for piece in result["trechos"]], [CHAT])
        self.assertEqual(result["contagem"]["pulados"], {"execução automática": 1})

    def test_person_signals_and_repeated_errors(self):
        failed = [dict(type="user", timestamp=stamp(58), cwd=str(self.repo), message=dict(role="user", content=[
            dict(type="tool_result", tool_use_id="c0", is_error=True, content="Falha fictícia na linha %d" % n)])) for n in range(3)]
        self.write(CHAT, self.person("faz o ajuste"), self.reply("Feito.", tools=[("Bash", dict(command="python yabook_tasks.py show"))]), *failed,
                   self.reply("Feito.", 57), self.person("não funcionou", 50), self.reply("Vou ver.", 49))
        pieces = {piece["tipo"]: piece for piece in self.separate()["trechos"]}
        self.assertEqual(set(pieces), {"erro_ferramenta", "correcao"})
        self.assertIn("3 ocorrência(s) em 1 conversa(s), 3 com comando do YABook", pieces["erro_ferramenta"]["real"])
        self.assertIn("Feito.", pieces["correcao"]["real"])

    def failures(self, *calls):
        """Uma chamada com erro por item (comando, texto do erro)."""
        rows = [self.person("faz o ajuste")]
        for number, (command, text) in enumerate(calls):
            call = self.reply("Vou rodar.", 59, stop="tool_use", tools=[("Bash", dict(command=command))])
            call["message"]["content"][1]["id"] = "f%d" % number
            rows += [call, dict(type="user", timestamp=stamp(58), cwd=str(self.repo), message=dict(role="user", content=[
                dict(type="tool_result", tool_use_id="f%d" % number, is_error=True, content=text)]))]
        self.write(CHAT, *rows, self.reply("Feito.", 57))
        return self.separate()

    def test_yabook_error_is_not_cut_by_more_frequent_ones(self):
        others = [("programa-ficticio", "Falha alheia " + letter) for letter in "abcdef" for _ in range(4)]
        result = self.failures(*others, *[("python yabook_tasks.py show", "Falha do quadro fictício")] * 3)
        self.assertEqual(result["trechos"][0]["dito"], "Falha do quadro fictício")
        self.assertEqual(result["contagem"]["cortados"], {"erro_ferramenta": 1})

    def test_piece_of_a_mixed_group_shows_the_yabook_command(self):
        calls = [("python yabook_tasks.py show", "Falha comum"), ("programa-ficticio", "Falha comum"), ("programa-ficticio", "Falha comum")]
        self.assertIn("yabook_tasks.py", self.failures(*calls)["trechos"][0]["prova"])

    def test_batch_piece_starts_at_the_action_that_failed(self):
        text = "[abrir] página fictícia aberta\n" + "contexto fictício\n" * 60 + "actions[1] (clicar) failed: botão fictício ausente"
        self.assertEqual(self.failures(*[("lote", text)] * 3)["trechos"][0]["dito"], "actions[1] (clicar) failed: botão fictício ausente")

    def test_action_refused_by_the_person_is_not_a_tool_error(self):
        for text in ("The user doesn't want to proceed with this tool use. The tool use was rejected (motivo fictício).",
                     "The user doesn't want to take this action right now. STOP what you are doing.",
                     "[Request interrupted by user for tool use]"):
            with self.subTest(text=text):
                self.assertEqual(self.failures(*[("python yabook_tasks.py show", text)] * 3)["trechos"], [])
        quoted = "Falha fictícia: The user doesn't want to proceed with this tool use."
        self.assertEqual(len(self.failures(*[("python yabook_tasks.py show", quoted)] * 3)["trechos"]), 1)

    def test_short_voice_messages_are_not_a_repeated_request(self):
        self.write(CHAT, self.person(VOICE + "Pode abrir.", 60), self.reply("Certo.", 59), self.person(VOICE + "Agora feche.", 50), self.reply("Certo.", 49))
        self.assertEqual(self.separate()["trechos"], [])
        request = "conferir relatório inventado antes da entrega fictícia"
        self.write(CHAT, self.person(VOICE + request, 60), self.reply("Certo.", 59), self.person(VOICE + request, 50), self.reply("Certo.", 49))
        piece, = self.separate()["trechos"]
        self.assertEqual((piece["tipo"], piece["dito"]), ("pedido_repetido", request))

    def test_restated_request_is_a_correction_only_when_the_agent_admits_it(self):
        for answer, kinds in (("Certo, troquei.", []), ("Errei, era azul mesmo.", ["correcao"])):
            with self.subTest(answer=answer):
                self.write(CHAT, self.person("pinte o botão"), self.reply("Ficou verde."),
                           self.person("eu já falei que era azul", 50), self.reply(answer, 49))
                self.assertEqual([piece["tipo"] for piece in self.separate()["trechos"]], kinds)

    def test_automatic_notice_is_not_a_repeated_request(self):
        # #982: avisos iguais do aplicativo ocupavam as vagas dos pedidos que a pessoa repetiu.
        for tag in ("side-sessions-event", "ci-monitor-event", "agent-message", "cross-session-message"):
            notice = "<%s>\nsessão fictícia terminou, conferir relatório inventado antes da entrega\n</%s>" % (tag, tag)
            for origin in (dict(kind="human"), None):
                with self.subTest(tag=tag, origin=origin):
                    rows = [self.person(notice, minutes) for minutes in (60, 50)]
                    for row in rows:
                        row["origin"] = origin
                        if origin is None:
                            del row["origin"]
                    self.write(CHAT, rows[0], self.reply("Certo.", 59), rows[1], self.reply("Certo.", 49))
                    result = self.separate()
                    self.assertEqual((result["trechos"], result["contagem"]["turnos"]), ([], 2))

    def test_request_repeated_by_the_person_is_still_separated(self):
        request = "conferir relatório inventado antes da entrega fictícia"
        self.write(CHAT, self.person(request, 60), self.reply("Certo.", 59), self.person(request, 50), self.reply("Certo.", 49))
        piece, = self.separate()["trechos"]
        self.assertEqual((piece["tipo"], piece["dito"]), ("pedido_repetido", request))

    def test_delivered_memory_about_removed_code(self):
        record = dict(title="Registro fictício", scope=["YABook"], content="Use `funcao_retirada` e `funcao_atual`.",
                      evidence=[dict(type="code", ref="pasta/retirado.py")])
        (self.memory / "records" / "kn-yb-ficticio.json").write_text(json.dumps(record), encoding="utf-8")
        (self.repo / "atual.py").write_text("def funcao_atual(): pass\n", encoding="utf-8")
        for command in (("add", "."), ("commit", "-qm", "base"), ("update-ref", "refs/remotes/origin/main", "HEAD")):
            subprocess.run(["git", "-C", str(self.repo), "-c", "core.hooksPath=/dev/null", *command], check=True)
        hook = dict(type="attachment", timestamp=stamp(60), cwd=str(self.repo), attachment=dict(
            type="hook_additional_context", content=[json.dumps(dict(knowledge=[dict(id="kn-yb-ficticio")]))]))
        self.write(CHAT, self.person("oi"), hook, self.reply("Olá."))
        piece, = self.separate()["trechos"]
        self.assertIn("pasta/retirado.py, funcao_retirada", piece["real"])
        self.assertNotIn("funcao_atual", piece["real"])

    def test_round_reports_marks_as_read_and_does_not_repeat(self):
        self.issues = {12: issue(closed=90)}
        self.write(CHAT, self.person("oi"), self.reply("A #12 segue aberta."))
        self.write(ROUND, self.person("observador", 5, cwd=self.foreign))
        code, result = self.run_cli("separar", "--sessao", ROUND)
        self.assertEqual((code, result["contagem"]["trechos"]), (0, 1))
        self.assertNotIn("chave", json.loads(Path(result["trechos"]).read_text(encoding="utf-8"))["trechos"][0])
        usage = dict(input_tokens=10, cache_creation_input_tokens=200, cache_read_input_tokens=5000, output_tokens=30)
        self.write(ROUND, self.reply("analisando", 3, usage=usage, tools=[("Bash", dict(command="git status"))]), mode="a")
        child = self.projects / ROUND / "subagents"
        child.mkdir(parents=True)
        (child / "agent-a.jsonl").write_text(json.dumps(self.reply("sub", 2, usage=usage)) + "\n", encoding="utf-8")
        code, closed = self.run_cli("fechar", "--achados", self.analysis([self.finding()]))
        self.assertEqual((code, closed["achados"], closed["tokens"]["novos"], closed["escritas"]), (0, ["A1"], 480, []))
        report = Path(closed["relatorio"]).read_text(encoding="utf-8")
        for expected in ("A1. Estado errado", "estava fechada nessa hora", "Segunda conferência", "Teste que pegaria", "480 novos", "nenhuma escrita"):
            self.assertIn(expected, report)
        self.assertFalse((self.base / "trechos.json").exists())
        self.assertFalse((self.base / "rodada.json").exists())

        code, again = self.run_cli("separar", "--sessao", ROUND)
        self.assertEqual((again["contagem"]["conversas"], again["contagem"]["trechos"], again["ja_mostrados"]), (0, 0, 1))
        self.write(CHAT, self.person("de novo", 20), self.reply("A #12 segue aberta.", 19), mode="a")
        code, again = self.run_cli("separar", "--sessao", ROUND)
        self.assertEqual((again["contagem"]["turnos"], again["contagem"]["trechos"], again["contagem"]["repetidos"]), (1, 0, 1))
        self.assertEqual(self.run_cli("avaliar", "a1", "confirmado")[0], 0)
        self.assertEqual(self.run_cli("estado")[1]["confirmados"], 1)

    def test_interrupted_round_loses_nothing(self):
        self.issues = {12: issue(closed=90)}
        self.write(CHAT, self.person("oi"), self.reply("A #12 segue aberta."))
        self.run_cli("separar")
        self.assertEqual(self.run_cli("separar")[1]["contagem"]["trechos"], 1)

    def test_analysis_without_proof_or_second_check_is_refused(self):
        self.issues = {number: issue(closed=90) for number in range(12, 18)}
        self.write(CHAT, self.person("oi"), self.reply(" ".join("A #%d segue aberta." % number for number in self.issues)))
        self.run_cli("separar")
        cases = {"no máximo 5": [self.finding("T0%d" % n) for n in range(1, 7)], "ao menos um id": [self.finding("T99")],
                 "segunda conferência": [self.finding(conferencia=dict(resultado="duvidoso", como="x"))],
                 "falta teste": [self.finding(teste=" ")], "já usado": [self.finding(), self.finding()]}
        for message, findings in cases.items():
            with self.subTest(message=message):
                code, result = self.run_cli("fechar", "--achados", self.analysis(findings))
                self.assertEqual(code, 1)
                self.assertIn(message, result["error"])
        self.assertFalse((self.base / "estado.json").exists())

    def test_round_only_writes_in_its_own_folder(self):
        self.issues = {12: issue(closed=90)}
        self.write(CHAT, self.person("oi"), self.reply("A #12 segue aberta."))
        snapshot = lambda: {str(path): path.read_bytes() for path in self.home.rglob("*") if path.is_file() and self.base not in path.parents}
        before = snapshot()
        self.run_cli("separar")
        self.assertEqual(self.run_cli("fechar", "--achados", self.analysis([self.finding()]))[0], 0)
        self.assertEqual(snapshot(), before)

    def test_writes_made_during_the_round_are_reported(self):
        self.write(CHAT, self.person("oi"), self.reply("Olá."))
        self.write(ROUND, self.person("observador", 5, cwd=self.foreign))
        self.run_cli("separar", "--sessao", ROUND)
        calls = [("Bash", dict(command="gh issue close 12")), ("Bash", dict(command="python yabook_tasks.py edit @1 --titulo x")),
                 ("Edit", dict(file_path=str(self.repo / "a.py"))), ("Write", dict(file_path=str(self.base / "analise.json"))),
                 ("Bash", dict(command="python yabook_tasks.py show @1")), ("Bash", dict(command="git log -3"))]
        self.write(ROUND, self.reply("x", 3, tools=calls, usage=dict(output_tokens=1)), mode="a")
        closed = self.run_cli("fechar", "--achados", self.analysis())[1]
        self.assertEqual(len(closed["escritas"]), 3)
        self.assertIn("ATENÇÃO", Path(closed["relatorio"]).read_text(encoding="utf-8"))

    def test_queries_are_not_reported_as_writes(self):
        for command in ("python yabook_memory.py --root C:/x/memory contract-review --repo .", "yabook_memory.py contract-review --help",
                        'M="python yabook_memory.py --root C:/x/memory"; sed -n 1,80p a.py', "gh issue view 12", "gh api repos/a/b", "git -C x diff"):
            with self.subTest(command=command):
                self.assertIsNone(cli.WRITES.search(command))
        for command in ("python yabook_memory.py --root C:/x/memory learn --input a", "git -C x commit -m y", "gh api x -X PATCH"):
            with self.subTest(command=command):
                self.assertIsNotNone(cli.WRITES.search(command))

    def test_window_covers_a_missed_week(self):
        today = datetime.date(2026, 1, 30)
        self.assertEqual([cli.window(state, today) for state in ({}, dict(rodadas=[dict(dia="2026-01-28")]), dict(rodadas=[dict(dia="2026-01-07")]))],
                         [8, 8, 24])

    def test_unmeasured_round_says_so(self):
        self.run_cli("separar", "--sessao", OTHER)
        report = Path(self.run_cli("fechar", "--achados", self.analysis())[1]["relatorio"]).read_text(encoding="utf-8")
        self.assertIn("não medido", report)
        self.assertIn("Nenhum problema confirmado", report)


class GitHubTest(unittest.TestCase):
    def test_failure_stops_the_round_and_unknown_number_is_none(self):
        answer = lambda text: patch.object(remote, "run", return_value=subprocess.CompletedProcess([], 1, text, ""))
        with answer(json.dumps(dict(data=dict(repository=dict(n12=None))))):
            self.assertEqual(observer.github([12]), {12: None})
        with answer(""), self.assertRaises(ValueError):
            observer.github([12])

    def test_reopened_issue_and_merged_pull_request(self):
        at = lambda minutes: NOW - datetime.timedelta(minutes=minutes)
        node = issue(closed=90)
        node["timelineItems"]["nodes"].append(dict(__typename="ReopenedEvent", createdAt=stamp(30)))
        self.assertEqual([observer.issue_state(node, at(m)) for m in (700, 100, 60, 10)], [None, "aberta", "fechada", "aberta"])
        pull = dict(__typename="PullRequest", createdAt=stamp(100), mergedAt=stamp(50), closedAt=stamp(50))
        self.assertEqual([observer.issue_state(pull, at(m)) for m in (60, 40)], ["aberta", "integrada"])


if __name__ == "__main__":
    unittest.main()
