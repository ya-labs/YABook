import base64
import contextlib
import datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks
from tasks_runtime import commands, materials, subjects
from tasks_runtime.commands import Tasks, parse_date, sync
from tasks_runtime.description import description_model
from tasks_runtime.store import Conflict, TaskStore, scaffold
from test_tasks_store import GIT_ENV

BASE = datetime.date(2026, 11, 11)  # quarta-feira


class DateTest(unittest.TestCase):
    def test_relative_and_absolute(self):
        cases = {"2026-11-14": "2026-11-14", "14/11": "2026-11-14", "05/01": "2027-01-05", "14/11/27": "2027-11-14",
                 "hoje": "2026-11-11", "amanhã": "2026-11-12", "+3d": "2026-11-14", "sexta": "2026-11-13",
                 "sexta-feira": "2026-11-13", "próxima quarta": "2026-11-18", "Segunda": "2026-11-16"}
        for text, expected in cases.items():
            self.assertEqual(parse_date(text, BASE), expected, text)
        for text in ("semana que vem", "31/02", "ontem"):
            with self.assertRaises(ValueError, msg=text):
                parse_date(text, BASE)


class CommandsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.confidential = Path(self.tmp.name) / "confidencial"
        self.tasks = Tasks(TaskStore(self.root), dict(machine="trabalho", confidential=str(self.confidential)))
        self.today = patch.object(commands, "today", lambda: BASE)
        self.today.start()

    def tearDown(self):
        self.today.stop()
        self.tmp.cleanup()

    def test_add_edit_move_and_forget(self):
        first = self.tasks.add("demanda", "Ajustar limite", demanda="1001", projeto="2001", prazo="sexta",
                               issue=["org/repo#3"])
        self.assertEqual(first["id"], "demanda-1001")
        self.assertEqual(first["coluna"], "backlog")
        second = self.tasks.add("tarefa", "Revisar documentação")
        self.assertEqual(self.tasks.store.get(second["id"])["data"]["ordem"], 2)
        self.tasks.edit("demanda-1001", dict(proximo_passo="Validar no aparelho", coluna="testes"),
                        append="ajuste aplicado")
        data = self.tasks.store.get("demanda-1001")
        self.assertEqual((data["data"]["coluna"], data["data"]["ordem"], data["data"]["prazo"]), ("testes", 1, "2026-11-13"))
        self.assertIn("## Registro", data["body"])
        self.assertIn("ajuste aplicado", data["body"])
        self.tasks.edit("demanda-1001", unset=("prazo",))
        self.assertNotIn("prazo", self.tasks.store.get("demanda-1001")["data"])
        with self.assertRaises(Conflict):
            self.tasks.edit("demanda-1001", dict(titulo="x"), expected_revision=first["revision"])
        with self.assertRaises(ValueError):
            self.tasks.edit("demanda-1001", dict(criada="x"))
        self.tasks.forget("demanda-1001", "duplicada")
        archived = self.tasks.store.get("demanda-1001")
        self.assertEqual(archived["data"]["coluna"], "arquivado")
        self.assertIn("Arquivada: duplicada", archived["body"])

    def test_start_moves_to_active_and_rejects_closed(self):
        self.tasks.add("tarefa", "Implementar", coluna="pronto")
        state = self.root / "local" / "ativa.json"
        result = self.tasks.start("tarefa-implementar", state)
        self.assertEqual(result["movida_para"], "andamento")
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["id"], "tarefa-implementar")
        self.assertIsNone(self.tasks.start("tarefa-implementar", state)["movida_para"])
        self.tasks.add("tarefa", "Antiga", coluna="concluido")
        with self.assertRaises(ValueError):
            self.tasks.start("tarefa-antiga", state)

    def test_questions_and_review(self):
        self.tasks.add("demanda", "Atrasada", demanda="1", prazo="2026-11-10", coluna="andamento")
        self.tasks.add("demanda", "Próxima", demanda="2", prazo="2026-11-13")
        self.tasks.add("demanda", "Distante", demanda="3", prazo="2026-12-30")
        self.tasks.add("tarefa", "Sem prazo")
        self.tasks.add("tarefa", "Feita", coluna="concluido")
        question = self.tasks.ask("Qual coluna usar para revisão?", about="demanda-1")
        review = self.tasks.review()
        self.assertEqual([t["id"] for t in review["atrasadas"]], ["demanda-1"])
        self.assertEqual([t["id"] for t in review["proximas"]], ["demanda-2"])
        self.assertEqual([t["id"] for t in review["sem_prazo"]], ["tarefa-sem-prazo"])
        self.assertEqual([t["id"] for t in review["perguntas"]], [question["id"]])
        with self.assertRaises(ValueError):
            self.tasks.answer("demanda-1", "x")
        self.tasks.answer(question["id"], "Testes")
        self.assertEqual(self.tasks.review()["perguntas"], [])
        summary = self.tasks.summary()
        self.assertEqual([t["id"] for t in summary["ativas"]], ["demanda-1"])
        self.assertEqual(summary["colunas"]["concluido"]["total"], 1)

    def test_answer_updates_confirmed_next_step_and_preserves_other_questions(self):
        task = self.tasks.add("tarefa", "Preparar fonte", numero=59,
                              proximo_passo="Reservar o fonte")["id"]
        solved = self.tasks.ask("A reserva do fonte foi confirmada?", about=task)["id"]
        other = self.tasks.ask("Qual janela a Infra vai usar?", about=task)["id"]
        self.tasks.answer(solved, "Reserva confirmada. Fonte alterado, compilado e testado.",
                          next_step="Preparar a distribuição")
        self.assertEqual(self.tasks.show("@59")["data"]["proximo_passo"], "Preparar a distribuição")
        self.assertEqual([q["id"] for q in self.tasks.review()["perguntas"]], [other])
        self.tasks.answer(other, "Janela da Infra confirmada.")
        self.assertEqual(self.tasks.show(task)["data"]["proximo_passo"], "Preparar a distribuição")

    def test_answer_rejects_stale_revision(self):
        identifier = self.tasks.ask("Qual resposta?")["id"]
        revision = self.tasks.show(identifier)["revision"]
        self.tasks.edit(identifier, {"titulo": "Pergunta atualizada"})
        with self.assertRaisesRegex(ValueError, "alterada"):
            self.tasks.answer(identifier, "Resposta antiga", expected_revision=revision)
        self.assertFalse(self.tasks.show(identifier)["data"].get("resposta"))

    def test_stale_tasks_are_reported(self):
        with patch("tasks_runtime.store.now", lambda: BASE.isoformat() + "T10:00:00-03:00"):
            self.tasks.add("tarefa", "Parada", coluna="andamento")
        later = patch.object(commands, "today", lambda: BASE + datetime.timedelta(days=10))
        with later:
            self.assertEqual([t["id"] for t in self.tasks.review()["paradas"]], ["tarefa-parada"])

    def test_search_show_and_complement(self):
        stamps = iter(["2026-11-11T10:00:00-03:00", "2026-11-11T11:00:00-03:00"])
        with patch("tasks_runtime.store.now", lambda: next(stamps)):
            self.tasks.add("demanda", "Limite de desconto", demanda="1001", projeto="2001")
            self.tasks.add("tarefa", "Outra coisa")
        self.assertEqual(self.tasks.search("desconto")["total"], 1)
        self.assertEqual(self.tasks.search(projeto="2001")["tarefas"][0]["id"], "demanda-1001")
        self.assertNotIn("complemento", self.tasks.show("demanda-1001"))
        (self.confidential / "tarefas").mkdir(parents=True)
        (self.confidential / "tarefas" / "demanda-1001.md").write_text("dado sensível", encoding="utf-8")
        self.assertEqual(self.tasks.show("demanda-1001")["complemento"], "dado sensível")
        self.assertEqual(self.tasks.recent(1)[0]["id"], "tarefa-outra-coisa")

    def test_manual_hours(self):
        self.tasks.add("tarefa", "Reunião")
        entry = self.tasks.log("tarefa-reuniao", "1,5h", "alinhamento", day="hoje")
        self.assertEqual(entry["horas"], 1.5)
        lines = (self.root / "horas" / "2026-11-trabalho.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(lines[0])["data"], "2026-11-11")
        for hours in ("0", "25", "x"):
            with self.assertRaises(ValueError):
                self.tasks.log("tarefa-reuniao", hours)

    def test_terms_also_block_log_and_append(self):
        tasks = Tasks(TaskStore(self.root, terms=["Segredo"]), {})
        tasks.add("tarefa", "Genérica")
        with self.assertRaises(ValueError):
            tasks.log("tarefa-generica", 1, "visita ao segredo")
        with self.assertRaises(ValueError):
            tasks.edit("tarefa-generica", append="falar com SEGREDO")

    def test_clean_reports_duplicates_and_archives_old(self):
        self.tasks.add("tarefa", "Revisar fluxo", coluna="concluido")
        self.tasks.add("tarefa", "Revisar  Fluxo", id="tarefa-revisar-fluxo-b")
        # A gravação usa o relógio real: data fixa deixava de ser "antiga" com o passar dos dias.
        updated = datetime.datetime.fromisoformat(self.tasks.store.get("tarefa-revisar-fluxo")["data"]["atualizada"]).date()
        with patch.object(commands, "today", lambda: updated + datetime.timedelta(days=40)):
            preview = self.tasks.clean()
            self.assertEqual(preview["concluidas_antigas"], ["tarefa-revisar-fluxo"])
            self.assertEqual(preview["arquivadas"], [])
            self.assertEqual(len(preview["duplicatas"]), 1)
            self.assertEqual(self.tasks.clean(apply=True)["arquivadas"], ["tarefa-revisar-fluxo"])
        self.assertEqual(self.tasks.store.get("tarefa-revisar-fluxo")["data"]["coluna"], "arquivado")


class CliAndSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.env = patch.dict(os.environ, GIT_ENV)
        self.env.start()
        self.bare = self.base / "remoto.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.bare)], check=True)
        self.work = self.clone("trabalho")
        scaffold(self.work)
        self.git(self.work, "add", "-A")
        self.git(self.work, "commit", "-q", "-m", "inicio")
        self.git(self.work, "push", "-q", "-u", "origin", "main")
        self.home = self.clone("casa")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def git(self, root, *args):
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True, encoding="utf-8")

    def clone(self, name):
        path = self.base / name
        subprocess.run(["git", "clone", "-q", str(self.bare), str(path)], check=True, capture_output=True)
        return path

    def cli(self, root, *argv):
        config = self.base / ("cfg-" + root.name + ".json")
        config.write_text(json.dumps(dict(tasks=dict(root=str(root), machine=root.name))), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = yabook_tasks.main(["--config", str(config), *argv])
        return code, json.loads(out.getvalue())

    def test_sync_protects_round_and_publishes_independent_changes(self):
        terms = self.base / "terms.txt"
        terms.write_text("TermoReservado\n", encoding="utf-8")
        self.git(self.work, "config", "yabook.terms", str(terms))
        confidential = self.base / "confidential"
        confidential.mkdir()
        log = self.work / "rodadas" / "tarefa-exemplo" / "trabalho.jsonl"
        log.parent.mkdir(parents=True)
        round_data = dict(ts="2026-12-15T11:00:00-03:00", resultado="TermoReservado no resultado",
                          proxima_etapa="Aguardar validação")
        log.write_text(json.dumps(round_data) + "\n", encoding="utf-8")
        (self.work / "independente.txt").write_text("Alteração independente\n", encoding="utf-8")
        self.assertTrue(sync(self.work, confidential=str(confidential))["pushed"])
        self.git(self.home, "pull", "--ff-only")
        shared = json.loads((self.home / log.relative_to(self.work)).read_text(encoding="utf-8"))
        self.assertTrue(shared["resultado"].startswith("confidencial:rodada-"))
        self.assertEqual(shared["proxima_etapa"], round_data["proxima_etapa"])
        self.assertTrue((self.home / "independente.txt").is_file())
        retained, = (confidential / "tarefas" / "rodadas").glob("*.json")
        self.assertEqual(json.loads(retained.read_text(encoding="utf-8"))["resultado"], round_data["resultado"])

    def test_sync_combines_concurrent_round_appends_on_same_log(self):
        relative = Path("rodadas") / "tarefa-exemplo" / "trabalho.jsonl"
        for root, conversation in ((self.work, "a"), (self.home, "b")):
            path = root / relative
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(dict(ts="2026-12-15T11:00:00-03:00", agente="codex",
                                            conversa=conversation, maquina="trabalho")) + "\n", encoding="utf-8")
            self.assertTrue(sync(root)["pushed"])
        rows = (self.home / relative).read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(line)["conversa"] for line in rows], ["a", "b"])

    def test_sync_renumbers_cards_created_apart(self):
        sync(self.work)
        for root, title, stamp in ((self.work, "Do trabalho", "16:29"), (self.home, "De casa", "22:04")):
            with patch("tasks_runtime.store.now", lambda s=stamp: "2026-12-14T" + s + ":00-03:00"):
                Tasks(TaskStore(root), dict(machine=root.name)).add("tarefa", title, nivel="epico")
        home = TaskStore(self.home)
        epic = home.get("tarefa-de-casa")
        fields, blobs = materials.prepare(home, {}, epic, [], [dict(
            nome="contexto-1.md", base64=base64.b64encode(b"# Contexto\n").decode(), local=False)])
        materials.write_blobs(blobs)
        home.save(dict(epic["data"], **fields), epic["body"], epic["revision"])
        self.assertNotIn("renumeradas", sync(self.work))
        self.assertEqual(sync(self.home)["renumeradas"], [dict(id="tarefa-de-casa", numero=2, anterior=1)])
        self.assertNotIn("renumeradas", sync(self.work))
        for root in (self.work, self.home):
            store = TaskStore(root)
            self.assertEqual((store.resolve("@1"), store.resolve("@2")), ("tarefa-do-trabalho", "tarefa-de-casa"))
            item = store.get("@2")["data"]["anexos"][0]
            self.assertEqual(item["nome"], "contexto-2.md")
            self.assertEqual(materials.read_attachment(store, {}, "@2", item["id"])[1], b"# Contexto\n")
            self.assertEqual(self.git(root, "status", "--porcelain").stdout, "")

    def test_cli_flow_and_sync_between_machines(self):
        code, added = self.cli(self.work, "add", "--tipo", "demanda", "--titulo", "Ajustar limite",
                               "--descricao", description_model(), "--size", "1",
                               "--demanda", "1001", "--prazo", "2026-11-14", "--issue", "org/repo#1")
        self.assertEqual((code, added["id"]), (0, "demanda-1001"))
        code, refused = self.cli(self.work, "edit", "demanda-1001", "--issue", "org/repo#2")
        self.assertEqual(code, 1)  # uma issue por tarefa: a segunda vai para tarefa própria
        self.assertIn("Uma issue por tarefa", refused["error"])
        code, edited = self.cli(self.work, "edit", "demanda-1001", "--append", "nota")
        self.assertEqual(code, 0)
        self.assertEqual(self.cli(self.work, "show", "demanda-1001")[1]["data"]["issue"], ["org/repo#1"])
        code, error = self.cli(self.work, "edit", "demanda-1001", "--prazo", "ontem")
        self.assertEqual(code, 1)
        self.assertIn("Prazo", error["error"])
        self.cli(self.work, "log", "demanda-1001", "2")
        self.assertTrue(sync(self.work)["pushed"])
        code, result = self.cli(self.home, "ask", "Qual o prazo?")
        self.assertEqual(code, 0)
        synced = sync(self.home)
        self.assertTrue(synced["pulled"] and synced["pushed"])
        self.assertEqual(self.cli(self.home, "show", "demanda-1001")[1]["data"]["demanda"], "1001")
        sync(self.work)
        review = self.cli(self.work, "review")[1]
        self.assertEqual((len(review["perguntas"]), review["eventos_pendentes"]), (1, []))
        from tasks_runtime import events
        moved = events.record(self.work, "casa", "quadro", "mover", tarefa="demanda-1001")
        self.assertEqual([e["id"] for e in self.cli(self.work, "events", "--pending")[1]["eventos"]], [moved["id"]])
        self.assertEqual(self.cli(self.work, "analyze", "--id", moved["id"], "--resultado", "ok")[0], 0)
        self.assertEqual(self.cli(self.work, "review")[1]["eventos_pendentes"], [])
        self.assertEqual(self.cli(self.work, "validate")[1]["ok"], True)

    def test_cli_show_returns_only_requested_fields(self):
        root = self.base / "dados-campos"
        scaffold(root)
        tasks = Tasks(TaskStore(root))
        subject = subjects.define(tasks.store, "Leitura")["id"]
        epic = tasks.add("tarefa", "Épico", nivel="epico", assunto=subject)["id"]
        card = tasks.add("tarefa", "Base", pai=epic)["id"]
        other = tasks.add("tarefa", "Dependente")["id"]
        tasks.edit(other, dict(dependencias=[card]))
        full = tasks.show(card)
        code, whole = self.cli(root, "show", card)
        self.assertEqual((code, whole), (0, full))
        code, result = self.cli(root, "show", "@%d" % full["data"]["numero"], "--campos", "titulo, revision,prazo,assunto,bloqueia")
        self.assertEqual((code, list(result)), (0, ["titulo", "revision", "prazo", "assunto", "bloqueia"]))
        self.assertEqual((result["titulo"], result["revision"], result["prazo"]), ("Base", full["revision"], None))
        self.assertEqual(result["assunto"], dict(id=subject, nome="Leitura", herdado_de=epic))
        self.assertEqual(result["bloqueia"][0]["id"], other)
        # Existem só em parte dos cards: vazios voltam null, e não "Campo desconhecido".
        optional = ["motivo_conclusao", "repassada_para", "memorias", "memorias_proposito", "contexto_epico_decisao", "complemento"]
        code, result = self.cli(root, "show", card, "--campos", ",".join(optional))
        self.assertEqual((code, result), (0, dict.fromkeys(optional)))
        for names, message in (("titulo,status", "Campo desconhecido: status."), (" ,", "Informe ao menos um campo.")):
            code, result = self.cli(root, "show", card, "--campos", names)
            self.assertEqual(code, 1, result)
            self.assertIn(message + " Válidos: id, numero", result["error"])
            self.assertIn("revision", result["error"])

    def test_cli_show_fields_come_in_one_line_and_help_has_example(self):
        root = self.base / "dados-linha"
        scaffold(root)
        card = Tasks(TaskStore(root)).add("tarefa", "Base")["id"]
        config = self.base / "linha.json"
        config.write_text(json.dumps(dict(tasks=dict(root=str(root)))), encoding="utf-8")
        for extra, lines in (((), None), (("--campos", "titulo,coluna,refs"), 1)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(yabook_tasks.main(["--config", str(config), "show", card, *extra]), 0)
            if lines:
                self.assertEqual(len(out.getvalue().splitlines()), lines)
            else:
                self.assertEqual(out.getvalue(), json.dumps(json.loads(out.getvalue()), ensure_ascii=False, indent=2) + "\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            yabook_tasks.main(["show", "--help"])
        self.assertIn('show "@12" --campos numero,titulo', out.getvalue())  # sem aspas, o PowerShell descarta @12

    def test_cli_dependencies_resolve_numbers_and_review_pending(self):
        root = self.base / "dados-dependencias"
        scaffold(root)
        tasks = Tasks(TaskStore(root))
        base = tasks.add("tarefa", "Base")["id"]
        child = tasks.add("tarefa", "Dependente", coluna="andamento")["id"]
        base_number = tasks.show(base)["data"]["numero"]
        code, added = self.cli(root, "edit", child, "--depende-de", f"@{base_number}")
        self.assertEqual(code, 0, added)
        self.assertEqual(tasks.show(child)["dependencias"][0]["id"], base)
        self.assertEqual(tasks.show(base)["bloqueia"][0]["id"], child)
        self.assertEqual(tasks.review()["dependencias_pendentes"][0]["id"], child)
        for ref, message in [("inexistente", "inexistente"), (base, "si mesma"), (child, "ciclo")]:
            code, result = self.cli(root, "edit", base, "--depende-de", ref)
            self.assertEqual(code, 1, result)
            self.assertIn(message, result["error"])
        tasks.move(base, "concluido")
        self.assertEqual(tasks.review()["dependencias_pendentes"], [])
        tasks.forget(base)
        self.assertTrue(tasks.show(child)["dependencias"][0]["indisponivel"])
        tasks.store.path(base).unlink()
        self.assertTrue(tasks.show(child)["dependencias"][0]["indisponivel"])
        code, result = self.cli(root, "edit", child, "--remover-dependencia", base)
        self.assertEqual(code, 0, result)
        self.assertEqual(tasks.show(child)["dependencias"], [])

    def test_cli_question_recipient_sent_date_review_and_answer(self):
        root = self.base / "dados-perguntas"
        scaffold(root)
        tasks = Tasks(TaskStore(root))
        epic = tasks.add("projeto", "Épico", projeto="1001", nivel="epico")["id"]
        story = tasks.add("tarefa", "História", pai=epic)["id"]
        legacy = tasks.add("pergunta", "Pergunta antiga", sobre=story)["id"]
        status, question = self.cli(root, "ask", "Confirmar janela", "--sobre", story, "--destinatario", "Infra")
        self.assertEqual(status, 0, question)
        question_id = question["id"]
        self.assertEqual(self.cli(root, "edit", question_id, "--enviada-em", "2026-11-08")[0], 0)
        shown = self.cli(root, "show", question_id)[1]["data"]
        self.assertEqual((shown["destinatario"], shown["enviada_em"]), ("Infra", "2026-11-08"))
        tasks.ask("Pergunta em outra tarefa", about=tasks.add("tarefa", "Outra")["id"], recipient="QA")
        with patch.object(commands, "today", return_value=BASE):
            status, review = self.cli(root, "review", "--sobre", epic)
        groups = {group["destinatario"]: group["perguntas"] for group in review["perguntas_por_destinatario"]}
        self.assertEqual(set(groups), {"Infra", "Você"})
        self.assertEqual((groups["Infra"][0]["id"], groups["Infra"][0]["dias"]), (question_id, 3))
        self.assertEqual(groups["Você"][0]["id"], legacy)
        self.assertEqual(self.cli(root, "answer", question_id, " ")[0], 1)
        self.assertEqual(len(self.cli(root, "review", "--sobre", epic)[1]["perguntas"]), 2)
        self.assertEqual(self.cli(root, "answer", question_id, "Janela confirmada")[0], 0)
        self.assertEqual([q["id"] for q in self.cli(root, "review", "--sobre", epic)[1]["perguntas"]], [legacy])

    def test_policy_requires_configuration(self):
        config = self.base / "vazio.json"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = yabook_tasks.main(["--config", str(config), "policy", "manual"])
        self.assertEqual(code, 1)
        code, result = self.cli(self.work, "policy", "manual")
        self.assertEqual(result, dict(policy="manual"))


if __name__ == "__main__":
    unittest.main()
