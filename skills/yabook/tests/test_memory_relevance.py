import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from memory_runtime.core import Vault
from memory_runtime.retrieval import retrieve
from memory_runtime.search import search
from memory_runtime.views import session_context

EVIDENCE = [dict(type="code", ref="fixture", level="static")]


class RelevanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.v = Vault(Path(self.tmp.name) / "v")
        self.v.bootstrap("demo")
        changes = [dict(collection="groups", id="P", value=dict(title="Projeto", scope=["Org", "App"], kind="project")),
                   dict(collection="groups", id="F", value=dict(title="Ferramentas", scope=["Pessoa"], kind="topic"))]
        members = []
        for i in range(12):
            identifier = "K%d" % i
            members.append(identifier)
            changes.append(dict(collection="records", id=identifier, value=dict(
                title="Checklist do supervisor %d" % i, scope=["Org", "App"], kind="knowledge", state="confirmed",
                content="Checklist do supervisor não chega quando o envio %d falha. " % i + "detalhe " * 40,
                application="Investigar envio", evidence=EVIDENCE, keywords=["checklist", "supervisor"] * 10)))
        changes.append(dict(collection="groups", id="T", value=dict(
            title="Checklist do supervisor", scope=["Org", "App"], kind="topic", parent="P", members=members,
            keywords=["checklist", "supervisor"] * 20, summary="Envio e pendência do checklist.",
            summary_sources={m: 1 for m in members})))
        assessment = dict(verdict="add", reason="teste", utility="teste", application="teste", evidence_status="teste")
        p = self.v.prepare(changes, assessment, "test")
        self.v.apply(p["id"], p["approval_hash"])

    def test_single_shared_term_is_not_relevant(self):
        self.assertEqual(search(self.v, "exportação de relatórios em excel do supervisor")["results"], [])
        self.assertTrue(search(self.v, "envio do checklist do supervisor")["results"])

    def test_common_words_do_not_match(self):
        self.assertEqual(search(self.v, "não está pra isso")["results"], [])

    def test_knowledge_fills_budget_before_topics(self):
        result = retrieve(self.v, "checklist não está chegando pro supervisor", [["Org"]], budget=4500)
        self.assertGreaterEqual(len(result["knowledge"]), 3)
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), 4500)
        self.assertEqual(list(result).index("knowledge") < list(result).index("topics"), True)
        for topic in result["topics"]:
            self.assertNotIn("members", topic); self.assertNotIn("keywords", topic)

    def test_symptom_trigger_finds_technical_record(self):
        changes = [dict(collection="records", id="S1", value=dict(
            title="PRV_CODIGO_ERP divergente da visita local", scope=["Org", "App"], kind="knowledge",
            state="confirmed", content="Visita ERP 10 e local 12 não se vinculam.", application="Diagnóstico",
            evidence=EVIDENCE, triggers=["checklist sumiu da tela do gestor"]))]
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        p = self.v.prepare(changes, assessment, "test"); self.v.apply(p["id"], p["approval_hash"])
        ids = [r["id"] for r in search(self.v, "o checklist sumiu da tela do gestor", level="knowledge")["results"]]
        self.assertEqual(ids[0], "S1")

    def test_session_start_keeps_every_permanent_preference_and_filters_machine(self):
        statement = [dict(type="conversation", ref="fixture", level="statement")]
        personal = dict(scope=["Pessoa"], state="confirmed", evidence=statement)
        changes = [dict(collection="records", id="PW", value=dict(personal, title="Ambiente Windows", kind="profile",
                        platform="windows", content="C:\\Users\\x " * 200, application="Comandos"))]
        changes.append(dict(collection="records", id="PD", value=dict(personal, title="Perfil", kind="profile",
                            content="Desenvolvedor " * 200, application="Contexto")))
        for i in range(7):
            changes.append(dict(collection="records", id="PR%d" % i, value=dict(personal, title="Preferência %d" % i,
                                kind="preference", authority="explicit", activation="always",
                                content="Regra permanente %d " % i * 30, application="Sempre")))
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        p = self.v.prepare(changes, assessment, "test"); self.v.apply(p["id"], p["approval_hash"])
        context = session_context(self.v, ["Org", "App"], budget=4200, platform="linux")
        self.assertEqual(len(context["preferences"]), 7)
        self.assertEqual([e["id"] for e in context["profile"]], ["PD"])
        self.assertLessEqual(len(context["profile"][0]["content"]), 361)
        self.assertIn("PW", [e["id"] for e in session_context(self.v, ["Org", "App"], platform="windows")["profile"]])

    def test_retrieve_delivers_matches_without_alphabetical_filler(self):
        changes = [dict(collection="entities", id="ENT", value=dict(title="exemplo-envio.p", scope=["Org", "App"],
                        kind="fonte", aliases=["exemplo-envio.p"], evidence=EVIDENCE))]
        base = dict(scope=["Org", "App"], kind="knowledge", state="confirmed", evidence=EVIDENCE, application="Investigar")
        changes.append(dict(collection="records", id="CITA", value=dict(base, title="Fila do envio",
                            content="Fila grava antes do envio.", entities=["ENT"], triggers=["fila do envio"],
                            relations=[dict(target="VIZ", type="related")])))
        changes.append(dict(collection="records", id="VIZ", value=dict(base, title="Reenvio manual",
                            content="Reenvio depende da fila.", triggers=["reenvio manual"])))
        changes.append(dict(collection="records", id="AAA", value=dict(base, title="Agro modal sem relação",
                            content="Modal de busca.", triggers=["modal de busca"])))
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        p = self.v.prepare(changes, assessment, "test"); self.v.apply(p["id"], p["approval_hash"])
        ids = [k["id"] for k in retrieve(self.v, "exemplo-envio.p", [["Org"]], budget=3500, excerpt=300)["knowledge"]]
        self.assertEqual(ids[:2], ["CITA", "VIZ"])  # registro que cita a entidade e seu vizinho direto
        self.assertNotIn("ENT", ids); self.assertNotIn("AAA", ids)

    def test_other_projects_enter_with_strong_match_limit_and_origin(self):
        base = dict(kind="knowledge", state="confirmed", evidence=EVIDENCE, application="Aplicar")
        changes = [dict(collection="records", id="X%d" % i, value=dict(base, scope=["Org", "Outro%d" % i],
                        title="Expo SDK 57 quebra dependência nativa %d" % i,
                        content="Expo SDK 57 exige alinhar dependência nativa.", triggers=["expo sdk 57"])) for i in range(3)]
        changes.append(dict(collection="records", id="FRACO", value=dict(base, scope=["Org", "Outro"],
                            title="Checklist do expo", content="Tela de checklist.", triggers=["tela"])))
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        p = self.v.prepare(changes, assessment, "test"); self.v.apply(p["id"], p["approval_hash"])
        query = "dependência nativa do expo sdk 57"
        self.assertEqual(retrieve(self.v, query, [["Org", "App"]])["knowledge"], [])
        result = retrieve(self.v, query, [["Org", "App"]], other=2)["knowledge"]
        self.assertEqual(len(result), 2)
        self.assertTrue(all(k["project"].startswith("Org / Outro") for k in result))
        self.assertNotIn("FRACO", [k["id"] for k in result])

    def test_candidates_are_not_cut_by_hint_budget_before_selection(self):
        heavy = [dict(type="code", ref="fixture %d " % i + "x" * 200, level="static") for i in range(30)]
        base = dict(scope=["Org", "App"], kind="knowledge", state="confirmed", application="Aplicar")
        changes = [dict(collection="records", id="PESADO", value=dict(base, title="Migration remota sem Docker",
                        content="Aplicar migration remota.", evidence=heavy, triggers=["aplicar migration sem docker"],
                        application="Aplicar migration com cuidado. " * 120)),
                   dict(collection="records", id="LEVE", value=dict(base, title="Migration só com autorização",
                        content="Migration remota só com autorização.", evidence=EVIDENCE, triggers=["aplicar migration remota"]))]
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        p = self.v.prepare(changes, assessment, "test"); self.v.apply(p["id"], p["approval_hash"])
        ids = [k["id"] for k in retrieve(self.v, "aplicar migration remota sem docker", [["Org"]], budget=3500, excerpt=300)["knowledge"]]
        self.assertEqual(set(ids[:2]), {"PESADO", "LEVE"})

    def test_long_prompt_and_heavy_foreign_candidate(self):
        long_prompt = "checklist do supervisor não chega quando o envio falha. " + "contexto colado " * 400
        result = retrieve(self.v, long_prompt, [["Org", "App"]], budget=3500, excerpt=300)
        self.assertLessEqual(len(result["query"]), 201)
        self.assertTrue(result["knowledge"])
        heavy = [dict(type="code", ref="fixture %d " % i + "x" * 200, level="static") for i in range(30)]
        base = dict(kind="knowledge", state="confirmed", triggers=["fila sem retorno"])
        changes = [dict(collection="records", id="FORA%d" % i, value=dict(base, scope=["Org", "Outro"],
                        title="Fila de integração sem retorno %d" % i, content="Fila de integração sem retorno do ERP.",
                        application="Verificar a fila. " * 150, evidence=heavy)) for i in range(2)]
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        p = self.v.prepare(changes, assessment, "test"); self.v.apply(p["id"], p["approval_hash"])
        found = retrieve(self.v, "fila de integração sem retorno do ERP", [["Org", "App"]], budget=3500, excerpt=300, other=2)
        self.assertEqual(len([k for k in found["knowledge"] if k.get("project")]), 2)

    def test_technical_name_alone_finds_record_even_in_other_project(self):
        import yabook_hook
        for prompt in ("lnws_gvintegra.p", "wgv024c1", "src/app.js"):
            self.assertTrue(yabook_hook.needs_memory(prompt), prompt)
        for prompt in ("beleza", "prossiga", "2026-10-21", "procolpre"):
            self.assertFalse(yabook_hook.needs_memory(prompt), prompt)
        changes = [dict(collection="records", id="BOLETO", value=dict(
            scope=["Org", "Fontes"], kind="knowledge", state="confirmed", evidence=EVIDENCE, application="Abrir PDF",
            title="Boletos em PDF no wgv024c1", content="wgv024c1 gera o PDF do boleto.", triggers=["boleto em pdf"]))]
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        p = self.v.prepare(changes, assessment, "test"); self.v.apply(p["id"], p["approval_hash"])
        for query in ("wgv024c1", "explique wgv024c1", "quero entender wgv024c1"):
            found = retrieve(self.v, query, [["Org", "App"]], other=2)["knowledge"]
            self.assertEqual([(k["id"], k["project"]) for k in found], [("BOLETO", "Org / Fontes")], query)
        self.assertEqual([k["id"] for k in retrieve(self.v, "explique wgv024c1", [["Org", "Fontes"]])["knowledge"]], ["BOLETO"])
        self.assertEqual(retrieve(self.v, "xyz999q.p", [["Org", "App"]], other=2)["knowledge"], [])

    def test_symptom_match_ranks_first_and_weak_matches_are_cut(self):
        import yabook_hook
        self.assertFalse(yabook_hook.needs_memory("<task-notification>\n<task-id>x</task-id> tarefa concluída"))
        base = dict(scope=["Org", "App"], kind="knowledge", state="confirmed", evidence=EVIDENCE, application="Aplicar")
        changes = [dict(collection="records", id="SINTOMA", value=dict(base, title="Selo de pendência do envio",
                        content="O selo some quando o envio conclui.", triggers=["envio concluído continua pendente"])),
                   dict(collection="records", id="FRACO", value=dict(base, title="Câmera da tela",
                        content="A câmera trava; o envio continua depois e fica pendente na fila.", triggers=["câmera trava"])),
                   dict(collection="records", id="FORA", value=dict(base, scope=["Org", "Outro"], title="Fila de outro app",
                        content="Envio pendente em outro app.", triggers=["fila parada"]))]
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        p = self.v.prepare(changes, assessment, "test"); self.v.apply(p["id"], p["approval_hash"])
        ids = [k["id"] for k in retrieve(self.v, "envio concluído continua pendente", [["Org", "App"]], budget=3500,
                                         excerpt=300, other=2)["knowledge"]]
        self.assertEqual(ids[0], "SINTOMA")
        self.assertNotIn("FRACO", ids)  # só conteúdo, bem abaixo do gatilho
        self.assertNotIn("FORA", ids)   # outro projeto abaixo do piso

    def test_topic_members_pass_the_same_cut_as_direct_matches(self):
        base = dict(scope=["Org", "App"], kind="knowledge", state="confirmed", evidence=EVIDENCE, application="Aplicar")
        changes = [dict(collection="records", id="PDF", value=dict(base, title="PDF do gerencial online no navegador",
                        content="O PDF do gerencial online abre pelo navegador do app.", triggers=["pdf não abre no gerencial online"])),
                   dict(collection="records", id="AGENDA", value=dict(base, title="Agenda de visitas",
                        content="Agenda de visitas do vendedor.", triggers=["agenda vazia"])),
                   dict(collection="groups", id="GER", value=dict(title="Gerencial online", scope=["Org", "App"], kind="topic",
                        members=["AGENDA", "PDF"], keywords=["gerencial online"], summary="Telas do gerencial online.",
                        summary_sources={"AGENDA": 1, "PDF": 1}))]
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        p = self.v.prepare(changes, assessment, "test"); self.v.apply(p["id"], p["approval_hash"])
        ids = [k["id"] for k in retrieve(self.v, "pdf não abre no gerencial online", [["Org", "App"]], budget=3500, excerpt=300)["knowledge"]]
        self.assertEqual(ids, ["PDF"])

    def add_file_and_subject(self):
        base = dict(scope=["Org", "App"], kind="knowledge", state="confirmed", evidence=EVIDENCE, application="Aplicar")
        changes = [dict(collection="records", id="FONTE", value=dict(base, title="Quebra do Excel no rel123x.p",
                        content="rel123x.p chama rel123d.p; a quebra do Excel some no rel123d.p.")),
                   dict(collection="records", id="ASSUNTO", value=dict(base, title="Download do repositório de fontes",
                        content="A tela do repositório mudou e o download parou.", keywords=["download", "repositório de fontes"])),
                   dict(collection="records", id="RUIDO", value=dict(base, title="Limpeza de cache",
                        content="Apagar o download das fontes antigas da pasta temporária."))]
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        p = self.v.prepare(changes, assessment, "test"); self.v.apply(p["id"], p["approval_hash"])

    def test_file_name_keeps_a_slot_for_the_rest_of_the_question(self):
        from memory_runtime.retrieval import WEAK_SHARE, quality
        self.add_file_and_subject()
        query = "download rel123x.p e rel123d.p do repositório de fontes"
        records = {e["id"]: e for e in self.v.entries()}
        # Causa: os dois nomes somam tanto na nota que o assunto fica abaixo do corte relativo.
        self.assertLess(quality(records["ASSUNTO"], query), quality(records["FONTE"], query) * WEAK_SHARE)
        ids = [k["id"] for k in retrieve(self.v, query, [["Org", "App"]], budget=3500, excerpt=300, floor=3)["knowledge"]]
        self.assertEqual(ids[:2], ["FONTE", "ASSUNTO"])
        self.assertNotIn("RUIDO", ids)

    def test_file_name_with_unrelated_rest_is_not_filled_with_noise(self):
        self.add_file_and_subject()
        for query in ("olha o rel123x.p por favor", "rel123x.p fontes antigas"):
            ids = [k["id"] for k in retrieve(self.v, query, [["Org", "App"]], budget=3500, excerpt=300, floor=3)["knowledge"]]
            self.assertEqual(ids, ["FONTE"], query)

    def test_numbered_confirmation_does_not_match_by_numbers(self):
        base = dict(scope=["Org", "App"], kind="knowledge", state="confirmed", evidence=EVIDENCE, application="Aplicar")
        changes = [dict(collection="records", id="ETAPAS", value=dict(base, title="Etapa 1 e etapa 2 do envio",
                        content="Envio em 2 etapas: 1 grava, 2 publica.", keywords=["1", "2"])),
                   dict(collection="groups", id="FASES", value=dict(title="Fases 1 e 2", scope=["Org", "App"], kind="topic",
                        members=["ETAPAS"], keywords=["1", "2"], summary="Fases 1 e 2.", summary_sources={"ETAPAS": 1}))]
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        p = self.v.prepare(changes, assessment, "test"); self.v.apply(p["id"], p["approval_hash"])
        quiet = retrieve(self.v, "1 - pode. 2 - pode", [["Org", "App"]], budget=3500, excerpt=300, floor=3)
        self.assertEqual((quiet["knowledge"], quiet["topics"], quiet["strength"]), ([], [], 0))
        found = retrieve(self.v, "etapa 2 do envio", [["Org", "App"]], budget=3500, excerpt=300, floor=3)
        self.assertEqual(found["knowledge"][0]["id"], "ETAPAS")
        self.assertGreaterEqual(found["strength"], 4)

    def test_long_message_with_only_common_words_gets_nothing(self):
        options = dict(budget=3500, excerpt=300, floor=3, explain=True)
        # "detalhe", "chega" e "falha" estão em todos os registros da base.
        chat = ("olha esse detalhe da conversa: amanhã talvez alguém chega cedo, prepara café, arruma cadeira, "
                "abre janela, escolhe música, e quando falha a gente ri bastante")
        quiet = retrieve(self.v, chat, [["Org", "App"]], **options)
        self.assertEqual((quiet["knowledge"], quiet["topics"]), ([], []))
        self.assertEqual(quiet["match"]["motivo"], "abaixo_do_minimo")
        self.assertEqual(sorted(quiet["match"]["palavras"]), ["chega", "detalhe", "falha"])
        self.assertLess(quiet["match"]["nota"], quiet["match"]["minimo"])
        # As mesmas palavras numa mensagem curta são o assunto dela.
        short = retrieve(self.v, "detalhe chega falha", [["Org", "App"]], **options)
        self.assertTrue(short["knowledge"])
        self.assertEqual((short["match"]["nota"], short["match"]["motivo"]), (3, "nota"))
        self.assertNotIn("match", retrieve(self.v, chat, [["Org", "App"]]))

    def test_rare_words_deliver_even_in_a_long_message(self):
        changes = [dict(collection="records", id="RARO", value=dict(
            scope=["Org", "App"], kind="knowledge", state="confirmed", evidence=EVIDENCE, application="Aplicar",
            title="Etiqueta térmica borrada na impressora", content="Limpar o cabeçote.", triggers=["etiqueta borrada"]))]
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        p = self.v.prepare(changes, assessment, "test"); self.v.apply(p["id"], p["approval_hash"])
        chat = ("bom dia, ontem alguém comentou desse detalhe comigo: a impressora solta etiqueta térmica borrada, "
                "chega cliente reclamando, falha toda semana, preciso resolver hoje cedo antes da visita")
        found = retrieve(self.v, chat, [["Org", "App"]], budget=3500, excerpt=300, floor=3, explain=True)
        self.assertEqual([k["id"] for k in found["knowledge"]], ["RARO"])
        self.assertEqual(set(found["match"]["palavras"]), {"impressora", "etiqueta", "termica", "borrada"})

    def test_short_message_uses_recent_context_by_strength(self):
        from memory_runtime.retrieval import with_recent
        weak = dict(strength=3, knowledge=[dict(id="A"), dict(id="B"), dict(id="C")], already_delivered=0)
        strong = dict(strength=6, knowledge=[dict(id="A")], already_delivered=0)
        found = dict(strength=7, knowledge=[dict(id="CERTO")], already_delivered=0)
        empty = dict(strength=0, knowledge=[], already_delivered=0)
        calls = []
        def again(result):
            return lambda query: calls.append(query) or result
        # Três pistas fracas não barram mais a nova busca com o contexto.
        self.assertEqual(with_recent("1 - pode. 2 - pode", weak, "envio do relatório", again(found)), (found, True))
        self.assertEqual(calls, ["1 - pode. 2 - pode\nenvio do relatório"])
        calls.clear()
        self.assertEqual(with_recent("e o wgv024c1?", strong, "envio do relatório", again(found)), (strong, False))
        self.assertEqual(with_recent("pode " * 13, weak, "envio do relatório", again(found)), (weak, False))
        self.assertEqual(with_recent("1 - pode", weak, "", again(found)), (weak, False))
        self.assertEqual(calls, [])
        self.assertEqual(with_recent("1 - pode", weak, "envio", again(empty)), (weak, False))
        repeated = dict(empty, already_delivered=2)
        self.assertEqual(with_recent("1 - pode", empty, "envio", again(repeated)), (repeated, True))

    def test_session_context_lists_project_topics_first(self):
        context = session_context(self.v, ["Org", "App"], budget=4200)
        order = [t["id"] for t in context["topics"]]
        self.assertLess(max(order.index("P"), order.index("T")), order.index("F"))
        self.assertTrue(all("references" not in t for t in context["topics"] + context["index"]))


if __name__ == "__main__":
    unittest.main()
