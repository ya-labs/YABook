import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from memory_runtime.core import Vault, write_json
from memory_runtime.gitstore import git
from memory_runtime.learning import learn, recent, set_policy


class LearningTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.vault = Vault(self.root / "memory")
        self.vault.bootstrap("demo")
        self.cfg = self.root / "config.json"
        self.config = {"memory_root": str(self.vault.root), "projects": {str(self.root): ["Demo"]}, "learning": {"mode": "automatic"}}
        write_json(self.cfg, self.config)
        self.payload = {
            "learning": {"source": "development", "conflicts": []},
            "assessment": dict(verdict="add", reason="Responsabilidade rastreada", utility="Evitar investigação repetida",
                               application="Investigar sincronização", evidence_status="Código examinado"),
            "changes": [dict(collection="records", id="R-sync", value=dict(
                title="Responsabilidade", kind="knowledge", scope=["Demo"], content="Operação recebe dados",
                application="Investigar recebimento", state="confirmed", evidence=[dict(type="code", ref="fixture:source@revision", level="static")],
                triggers=["dados não chegam na sincronização"]))]}

    def run_learning(self, payload=None):
        return learn(self.vault, payload or self.payload, "test-agent", self.cfg, self.root)

    def test_project_key_written_another_way_keeps_automatic_learning(self):
        # Nome curto do Windows, barras ou ".." na chave não podem tirar o workspace do projeto.
        write_json(self.cfg, dict(self.config, projects={str(self.root / "outra" / ".."): ["Demo"]}))
        self.assertEqual(self.run_learning()["status"], "memory_updated")

    def test_worktree_uses_the_project_of_the_main_repository(self):
        # #904: a pasta da worktree não está cadastrada; vale o projeto do repositório principal.
        import subprocess
        from memory_runtime.core import project_scope
        main = self.root / "principal"; main.mkdir()
        def git(*args, cwd=main):
            subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)
        git("init", "-q"); git("commit", "-q", "--allow-empty", "-m", "início")
        tree = self.root / "ramo" / "principal"
        git("worktree", "add", "-q", "-b", "ramo", str(tree))
        outro = self.root / "outro"; outro.mkdir(); git("init", "-q", cwd=outro)
        cfg = dict(self.config, projects={str(main): ["Demo"]})
        write_json(self.cfg, cfg)
        self.assertEqual(project_scope(cfg, str(tree)), ["Demo"])
        self.assertEqual(project_scope(cfg, str(main)), ["Demo"])
        self.assertIsNone(project_scope(cfg, str(outro)))
        self.assertIsNone(project_scope(cfg, str(self.root / "sem-git")))
        submodule = self.root / "submodulo"; submodule.mkdir()
        (submodule / ".git").write_text("gitdir: " + str(main / ".git" / "modules" / "x"), encoding="utf-8")
        self.assertIsNone(project_scope(cfg, str(submodule)))
        self.assertEqual(learn(self.vault, self.payload, "test-agent", self.cfg, tree)["status"], "memory_updated")

    def test_confirmed_learning_history_views_and_idempotence(self):
        result = self.run_learning()
        self.assertEqual(result["status"], "memory_updated")
        self.assertEqual(result["publication"]["status"], "local_only")
        self.assertTrue((self.vault.root / "views/MEMORY.md").exists())
        history = recent(self.vault)
        self.assertEqual(history[0]["assessment"]["learning"]["mode"], "automatic")
        self.assertNotIn("snapshot", history[0])
        self.assertEqual(self.run_learning()["status"], "unchanged")
        self.assertEqual(len(recent(self.vault)), 1)

    def test_development_can_enrich_an_incorporated_record_without_losing_origin(self):
        from memory_runtime.core import digest
        from memory_runtime.sources import source_add, curation_plan, sync_apply
        origin = dict(vault_id="colleague-vault", id="R-sync")
        source = source_add(self.vault, dict(id="colleague", remote="https://github.com/demo/memory",
                                           includes=[["Demo"]], incorporate=True))
        remote = dict(self.payload["changes"][0]["value"], id="R-sync", revision=1,
                      origin=origin, collection="records")
        write_json(self.vault.local / "sources/colleague/receipt.json", dict(
            vault_id="colleague-vault", revision="a" * 40, entries=[remote],
            policy_hash=digest({k: v for k, v in source.items() if k != "publication"})))
        plan = curation_plan(self.vault)
        sync_apply(self.vault, dict(base_hash=plan["base_hash"], candidates_hash=plan["candidates_hash"],
            assessment=self.payload["assessment"], decisions=[dict(candidate=plan["candidates"][0]["candidate"],
            action="add", reason="Descoberta comprovada aplicável ao projeto.")]), "test-agent")
        value = {k: v for k, v in self.vault.snapshot()["records"]["R-sync"].items()
                 if k not in ("id", "revision", "origin")}
        value["content"] += "; o desenvolvimento local comprovou também a validação do checklist."
        payload = copy.deepcopy(self.payload)
        payload["changes"][0]["value"] = value
        self.assertEqual(self.run_learning(payload)["status"], "memory_updated")
        self.assertEqual(self.vault.snapshot()["records"]["R-sync"]["origin"], origin)
        payload["changes"][0]["value"] = dict(value, content="Outro conteúdo", origin=dict(
            vault_id="unreviewed-vault", id="other-origin"))
        self.assertEqual(self.run_learning(payload)["status"], "pending_review")
        payload["changes"][0]["value"]["origin"] = dict(
            vault_id=self.vault.snapshot()["metadata"]["vault_id"], id="R-sync")
        self.assertEqual(self.run_learning(payload)["status"], "pending_review")

    def test_learn_triggers_enriches_hypothesis_without_review(self):
        from memory_runtime.learning import learn_triggers
        payload = copy.deepcopy(self.payload)
        payload["changes"][0]["value"]["state"] = "hypothesis"
        proposal = self.vault.prepare(payload["changes"], payload["assessment"], "test")
        self.vault.apply(proposal["id"], proposal["approval_hash"])
        result = learn_triggers(self.vault, "R-sync", ["checklist não chega no supervisor"], "test", self.cfg, self.root)
        self.assertEqual(result["status"], "memory_updated")
        record = self.vault.snapshot()["records"]["R-sync"]
        self.assertIn("checklist não chega no supervisor", record["triggers"])
        self.assertEqual(record["state"], "hypothesis")
        self.assertEqual(recent(self.vault)[0]["trigger"], "retrieval")
        with self.assertRaisesRegex(ValueError, "1 a 3"):
            learn_triggers(self.vault, "R-sync", [], "test", self.cfg, self.root)
        other = copy.deepcopy(self.payload)
        other["changes"][0].update(id="R-fora"); other["changes"][0]["value"]["scope"] = ["Outro"]
        proposal = self.vault.prepare(other["changes"], other["assessment"], "test")
        self.vault.apply(proposal["id"], proposal["approval_hash"])
        self.assertEqual(learn_triggers(self.vault, "R-fora", ["algo sumiu"], "test", self.cfg, self.root)["status"], "pending_review")

    def test_knowledge_requires_symptom_triggers(self):
        payload = copy.deepcopy(self.payload)
        payload["changes"][0]["value"].pop("triggers")
        with self.assertRaisesRegex(ValueError, "sintoma"):
            self.run_learning(payload)
        self.assertEqual(self.vault.snapshot()["records"], {})

    def test_trigger_is_recorded_and_validated(self):
        payload = copy.deepcopy(self.payload)
        payload["learning"]["trigger"] = "pr"
        self.assertEqual(self.run_learning(payload)["status"], "memory_updated")
        self.assertEqual(recent(self.vault)[0]["trigger"], "pr")
        payload["learning"]["trigger"] = "outro"
        with self.assertRaisesRegex(ValueError, "trigger"):
            self.run_learning(payload)

    def test_hypothesis_conflict_and_wrong_scope_do_not_change_base(self):
        baseline = self.vault.snapshot()
        for field, value in (("state", "hypothesis"), ("scope", ["Another"])):
            payload = copy.deepcopy(self.payload)
            payload["changes"][0]["value"][field] = value
            result = self.run_learning(payload)
            self.assertEqual(result["status"], "pending_review")
            self.assertEqual(self.vault.snapshot(), baseline)
        payload = copy.deepcopy(self.payload)
        payload["changes"][0]["value"]["evidence"] = []
        with self.assertRaisesRegex(ValueError, "evidência"):
            self.run_learning(payload)
        self.assertEqual(self.vault.snapshot(), baseline)
        payload = copy.deepcopy(self.payload)
        payload["learning"]["conflicts"] = ["Diverge do contrato atual"]
        self.assertEqual(self.run_learning(payload)["status"], "pending_review")
        self.assertEqual(self.vault.snapshot(), baseline)
        self.assertTrue(any(item["kind"] == "pending_proposal" for item in self.vault.review()))

    def test_duplicate_and_external_origin_remain_pending(self):
        self.run_learning()
        payload = copy.deepcopy(self.payload)
        payload["changes"][0]["id"] = "R-duplicate"
        self.assertEqual(self.run_learning(payload)["status"], "similar_found")
        payload["learning"]["distinct"] = ["R-sync"]
        self.assertEqual(self.run_learning(payload)["status"], "pending_review")
        payload["changes"][0]["value"]["content"] = "Conhecimento externo"
        payload["changes"][0]["value"]["origin"] = dict(vault_id="other-vault", id="external", revision=1)
        self.assertEqual(self.run_learning(payload)["status"], "pending_review")
        self.assertNotIn("R-duplicate", self.vault.snapshot()["records"])

    def record(self, identifier, title, triggers, keywords, content="Arquivo gerado sem marca de ordem de bytes."):
        payload = copy.deepcopy(self.payload)
        payload["changes"][0]["id"] = identifier
        payload["changes"][0]["value"].update(title=title, triggers=triggers, keywords=keywords, content=content)
        return payload

    def export_record(self):
        self.assertEqual(self.run_learning(self.record(
            "R-csv-acentos", "Exportação CSV de vendas grava acentos quebrados: arquivo sai em UTF-8 sem BOM",
            ["planilha abre com acentos quebrados", "csv de vendas com caracteres estranhos"],
            ["exporta_vendas.py", "CSV", "UTF-8", "BOM", "planilha"]))["status"], "memory_updated")

    def test_same_subject_in_other_words_points_to_existing_without_writing(self):
        self.export_record()
        baseline = self.vault.snapshot()
        repeated = self.record("R-csv-bom", "exporta_vendas.py: planilha mostra acentos quebrados porque o CSV não tem BOM",
                               ["acentos quebrados ao abrir o csv na planilha"], ["exporta_vendas.py", "CSV", "BOM", "UTF-8"],
                               content="O CSV de vendas precisa de BOM para a planilha reconhecer UTF-8.")
        result = self.run_learning(repeated)
        self.assertEqual((result["status"], result["changed"]), ("similar_found", False))
        match = result["similar"][0]
        self.assertEqual((match["id"], match["matches"][0]["id"]), ("R-csv-bom", "R-csv-acentos"))
        self.assertTrue(match["matches"][0]["title"].startswith("Exportação CSV de vendas"))
        self.assertIn("learning.distinct", result["next"])
        self.assertEqual(self.vault.snapshot(), baseline)
        self.assertFalse(any(item["kind"] == "pending_proposal" for item in self.vault.review()))
        # Atualizar o existente é o caminho do mesmo assunto: registro já gravado não é comparado.
        update = self.record("R-csv-acentos", baseline["records"]["R-csv-acentos"]["title"],
                             baseline["records"]["R-csv-acentos"]["triggers"] + ["acentos quebrados ao abrir o csv na planilha"],
                             baseline["records"]["R-csv-acentos"]["keywords"],
                             content="Arquivo gerado sem BOM; a planilha só reconhece UTF-8 com a marca.")
        self.assertEqual(self.run_learning(update)["status"], "memory_updated")
        self.assertEqual(sorted(self.vault.snapshot()["records"]), ["R-csv-acentos"])

    def test_other_subject_with_common_terms_is_written(self):
        self.export_record()
        other = self.record("R-csv-filtro", "Exportação CSV de vendas ignora o filtro de data",
                            ["csv de vendas traz meses fora do período"], ["exporta_vendas.py", "filtro de data"],
                            content="A consulta da exportação não aplica a data final.")
        self.assertEqual(self.run_learning(other)["status"], "memory_updated")

    def test_distinct_confirms_other_subject_and_stays_in_history(self):
        self.export_record()
        other = self.record("R-csv-importa", "Importação CSV de vendas recusa acentos: arquivo precisa vir em UTF-8 sem BOM",
                            ["importar planilha com acentos dá erro"], ["importa_vendas.py", "CSV", "UTF-8", "BOM", "planilha"],
                            content="O importador lê UTF-8 e recusa o BOM no início do arquivo.")
        self.assertEqual(self.run_learning(other)["status"], "similar_found")
        other["learning"]["distinct"] = ["R-csv-acentos"]
        self.assertEqual(self.run_learning(other)["status"], "memory_updated")
        self.assertEqual(recent(self.vault)[0]["assessment"]["learning"]["distinct"], ["R-csv-acentos"])
        other["learning"]["distinct"] = "R-csv-acentos"
        with self.assertRaisesRegex(ValueError, "distinct"):
            self.run_learning(other)

    def test_record_superseded_in_the_same_batch_is_not_similar(self):
        self.export_record()
        replacement = self.record("R-csv-bom", "exporta_vendas.py: planilha mostra acentos quebrados porque o CSV não tem BOM",
                                  ["acentos quebrados ao abrir o csv na planilha"], ["exporta_vendas.py", "CSV", "BOM", "UTF-8"],
                                  content="O CSV de vendas precisa de BOM para a planilha reconhecer UTF-8.")
        old = {k: v for k, v in self.vault.snapshot()["records"]["R-csv-acentos"].items() if k not in ("id", "revision", "origin")}
        replacement["changes"].append(dict(collection="records", id="R-csv-acentos", value=dict(old, state="superseded")))
        self.assertEqual(self.run_learning(replacement)["status"], "memory_updated")

    def test_preferences_require_user_statement_and_explicit_authority(self):
        payload = copy.deepcopy(self.payload)
        entry = payload["changes"][0]["value"]
        entry.update(kind="preference", scope=["Pessoa"], authority="inferred", activation="conditional")
        payload["learning"]["source"] = "user_statement"
        self.assertEqual(self.run_learning(payload)["status"], "pending_review")
        entry.update(authority="explicit", activation="always")
        self.assertEqual(self.run_learning(payload)["status"], "memory_updated")

    def preference(self, identifier="P1", scope=("Demo",), title="Revisar textos em voz alta", source="user_statement", **value):
        payload = copy.deepcopy(self.payload)
        payload["learning"]["source"] = source
        payload["changes"][0]["id"] = identifier
        payload["changes"][0]["value"].update(dict(kind="preference", scope=list(scope), title=title, triggers=[], keywords=[],
                                                   content=title + ".", authority="explicit", activation="always"), **value)
        return payload

    def two_projects(self):
        self.other = self.root / "app-vendas"
        self.other.mkdir()
        write_json(self.cfg, dict(self.config, projects={str(self.root): ["Demo"], str(self.other): ["Org", "app-vendas"]}))

    def test_explicit_preference_of_the_workspace_project_needs_no_review(self):
        self.two_projects()
        self.assertEqual(self.run_learning(self.preference())["status"], "memory_updated")
        self.assertEqual(self.run_learning(self.preference("P2", ("Demo", "Telas"), "Botões sempre à direita"))["status"],
                         "memory_updated")
        for payload in (self.preference("P3", ("Org", "app-vendas"), "Mensagens curtas"),
                        self.preference("P3", title="Mensagens curtas", source="development"),
                        self.preference("P3", title="Mensagens curtas", authority="inferred", activation="conditional"),
                        self.preference("P3", title="Mensagens curtas", kind="profile")):
            self.assertEqual(self.run_learning(payload)["status"], "pending_review")
        self.assertEqual(sorted(self.vault.snapshot()["records"]), ["P1", "P2"])

    def test_preference_of_another_project_cannot_be_taken_without_review(self):
        self.two_projects()
        self.assertEqual(learn(self.vault, self.preference(scope=("Org", "app-vendas")), "t", self.cfg, self.other)["status"],
                         "memory_updated")
        self.assertEqual(self.run_learning(self.preference())["status"], "pending_review")

    def test_personal_preference_that_cites_a_project_is_saved_with_the_suggested_scope(self):
        self.two_projects()
        result = self.run_learning(self.preference(scope=("Pessoa",), title="No App-Vendas, usar textos curtos"))
        self.assertEqual(result["status"], "memory_updated")
        self.assertEqual([(n["id"], n["projeto"], n["escopo_sugerido"]) for n in result["aviso_escopo"]],
                         [("P1", "app-vendas", ["Org", "app-vendas"])])
        moved = learn(self.vault, self.preference(scope=("Org", "app-vendas"), title="No App-Vendas, usar textos curtos"),
                      "t", self.cfg, self.other)
        self.assertEqual(moved["status"], "memory_updated")
        self.assertNotIn("aviso_escopo", moved)
        self.assertEqual(self.vault.snapshot()["records"]["P1"]["scope"], ["Org", "app-vendas"])

    def test_common_word_and_part_of_a_name_give_no_scope_notice(self):
        write_json(self.cfg, dict(self.config, projects={str(self.root): ["Demo"], str(self.root / "fontes"): ["Org", "Estudos"],
                                                         str(self.root / "app-vendas"): ["Org", "app-vendas"]}))
        result = self.run_learning(self.preference(
            scope=("Pessoa",), title="Nos estudos, citar as fontes; vale também para app-vendas-novo e no comando $app-vendas"))
        self.assertEqual(result["status"], "memory_updated")
        self.assertNotIn("aviso_escopo", result)

    def test_search_terms_only_do_not_repeat_the_scope_notice(self):
        self.two_projects()
        payload = self.preference(scope=("Pessoa",), title="No app-vendas, usar textos curtos")
        self.assertIn("aviso_escopo", self.run_learning(payload))
        payload["changes"][0]["value"]["triggers"] = ["texto longo demais"]
        result = self.run_learning(payload)
        self.assertEqual(result["status"], "memory_updated")
        self.assertNotIn("aviso_escopo", result)

    def test_repeated_correction_points_to_triggers_or_scope_of_the_existing_record(self):
        self.export_record()
        repeated = self.preference("P1", ("Pessoa",), "Exportação CSV de vendas grava acentos quebrados: usar BOM")
        result = self.run_learning(repeated)
        self.assertEqual(result["status"], "similar_found")
        self.assertIn("learn-triggers", result["next"])
        self.assertEqual(result["similar"][0]["matches"][0]["scope"], ["Demo"])

    def test_project_preferences_open_the_context_only_in_their_project(self):
        from memory_runtime.views import PROJECT_PREFERENCES, session_context
        self.two_projects()
        titles = ["Zelar pelo contraste", "Revisar ortografia", "Nomear telas por verbo", "Testar no celular", "Omitir siglas",
                  "Preferir tabelas"]
        for number, title in enumerate(titles[:PROJECT_PREFERENCES + 1]):
            self.assertEqual(self.run_learning(self.preference("PD%d" % number, title=title))["status"], "memory_updated")
        self.assertEqual(self.run_learning(self.preference("PP", ("Pessoa",), "Avisar antes de apagar"))["status"], "memory_updated")
        here = [item["id"] for item in session_context(self.vault, ["Demo"])["preferences"]]
        self.assertEqual((here.index("PP"), len(here)), (PROJECT_PREFERENCES, PROJECT_PREFERENCES + 2))
        there = session_context(self.vault, ["Org", "app-vendas"])
        self.assertEqual([item["id"] for item in there["preferences"]], ["PP"])
        self.assertNotIn("Omitir siglas", str(there))

    def test_delete_is_pending_and_legacy_policy_is_manual(self):
        self.run_learning()
        payload = copy.deepcopy(self.payload)
        payload["assessment"]["verdict"] = "delete"
        payload["changes"] = [dict(collection="records", id="R-sync", delete=True)]
        self.assertEqual(self.run_learning(payload)["status"], "pending_review")
        self.assertIn("R-sync", self.vault.snapshot()["records"])
        self.config.pop("learning")
        write_json(self.cfg, self.config)
        payload = copy.deepcopy(self.payload)
        payload["changes"][0]["value"]["content"] = "Complemento comprovado"
        self.assertEqual(self.run_learning(payload)["status"], "pending_review")
        set_policy(self.cfg, self.vault.root, "automatic")
        self.assertEqual(self.run_learning(payload)["status"], "memory_updated")

    def test_git_checkpoint_one_commit_for_batch_and_dirty_blocks(self):
        git(self.vault.root, "init", "-b", "main")
        git(self.vault.root, "config", "user.name", "Demo")
        git(self.vault.root, "config", "user.email", "demo@example.invalid")
        git(self.vault.root, "add", ".")
        git(self.vault.root, "commit", "-m", "docs: base")
        remote = self.root / "remote.git"
        git(self.root, "init", "--bare", str(remote))
        git(self.vault.root, "remote", "add", "origin", str(remote))
        second = copy.deepcopy(self.payload["changes"][0])
        second["id"] = "R-second"
        second["value"]["content"] = "Outra responsabilidade comprovada"
        self.payload["changes"].append(second)
        result = self.run_learning()
        self.assertEqual(result["publication"]["status"], "published")
        self.assertEqual(git(self.vault.root, "rev-list", "--count", "HEAD").stdout.strip(), "2")
        self.assertFalse(git(self.vault.root, "status", "--porcelain").stdout.strip())
        (self.vault.root / "unrelated.txt").write_text("preservar", encoding="utf-8")
        self.payload["changes"][0]["value"]["content"] = "Novo complemento"
        with self.assertRaisesRegex(ValueError, "Alterações independentes"):
            self.run_learning()

    def test_sandbox_batches_accumulate_until_publication_outside(self):
        from memory_runtime.gitstore import publish
        git(self.vault.root, "init", "-b", "main")
        git(self.vault.root, "config", "user.name", "Demo")
        git(self.vault.root, "config", "user.email", "demo@example.invalid")
        git(self.vault.root, "add", ".")
        git(self.vault.root, "commit", "-m", "docs: base")
        remote = self.root / "remote.git"
        git(self.root, "init", "--bare", str(remote))
        git(self.vault.root, "remote", "add", "origin", str(remote))
        lock = self.vault.root / ".git/index.lock"
        lock.write_text("", encoding="utf-8")  # .git protegido como no sandbox do agente
        first = self.run_learning()
        self.assertEqual((first["status"], first["publication"]["status"]), ("memory_updated", "pending_commit"))
        payload = copy.deepcopy(self.payload)
        payload["changes"][0]["id"] = "R-second"
        payload["changes"][0]["value"].update(title="Fila de envio", content="Outra responsabilidade comprovada",
                                              triggers=["pedido fica parado na fila de envio"])
        second = self.run_learning(payload)
        self.assertEqual(second["publication"]["status"], "pending_commit")
        lock.unlink()
        self.assertEqual(publish(self.vault)["status"], "published")
        self.assertEqual(git(self.vault.root, "rev-list", "--count", "HEAD").stdout.strip(), "2")
        self.assertFalse(git(self.vault.root, "status", "--porcelain").stdout.strip())
        self.assertIn("R-second", self.vault.snapshot()["records"])


if __name__ == "__main__":
    unittest.main()
