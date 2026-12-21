"""Os dois endereços do repositório do YABook valem como um só (#934). Só dados fictícios."""
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
import yabook_remote_update as update
from repo_identity import ADDRESSES, addresses, identity
from tasks_runtime import calibration, flow, fmt, issue_new, issueflow, reviews, rounds
from tasks_runtime.batch import Capture
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_flow_adherence import pr
from test_tasks_store import GIT_ENV

ROOT = Path(__file__).resolve().parents[3]
OLD, NEW = ADDRESSES
TODAY = date(2026, 12, 13)


class IdentityTest(unittest.TestCase):
    def test_only_the_two_addresses_are_the_same(self):
        self.assertEqual(identity(NEW + "#7"), identity(OLD.upper() + "#7"))
        self.assertNotEqual(identity(NEW + "#7"), identity(OLD + "#8"))
        for other in ("outra/YABook", "nicolasmacardoso/YABook-tarefas", "ya-labs/Outro"):
            self.assertEqual(identity(other), other.lower())
            self.assertEqual(addresses(other), (other,))

    def test_javascript_lists_match(self):
        for name in ("apps/vscode/lib/extension-host-updater.js", "skills/yabook/scripts/tasks_runtime/site/app.js"):
            text = (ROOT / name).read_text(encoding="utf-8")
            found = re.search(r"ADDRESSES = \[([^\]]+)\]", text)[1]
            self.assertEqual(tuple(re.findall(r"['\"]([^'\"]+)['\"]", found)), ADDRESSES, name)


class TransferTest(unittest.TestCase):
    """Cards gravados com o dono antigo e o GitHub respondendo com o novo."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        env = patch.dict(os.environ, dict(GIT_ENV, YABOOK_CONFIG=str(self.base / "config.json"),
                                          YABOOK_STATE=str(self.base / "sessions"), YABOOK_QUEUE=str(self.base / "queue")))
        env.start(); self.addCleanup(env.stop)
        self.root = self.base / "dados"
        scaffold(self.root)
        self.cfg = dict(root=str(self.root), machine="casa")
        hook.write_json(hook.config_path(), dict(tasks=self.cfg))
        self.store = TaskStore(self.root)
        self.tasks = Tasks(self.store, self.cfg)
        self.card = self.tasks.add("issue", "Aberta", issue=[OLD + "#10"])["id"]
        self.tasks.add("issue", "Arquivada", issue=[OLD + "#11"], coluna="arquivado")

    def save_flow(self, repos):
        (self.root / "metricas").mkdir(exist_ok=True)
        (self.root / "metricas" / "fluxo.json").write_text(json.dumps(dict(repos=repos)), encoding="utf-8")

    def open_issues(self, *numbers):
        nodes = [dict(number=n, createdAt="2026-12-01T10:00:00Z", author=dict(login="eu"), assignees=dict(nodes=[]),
                      projectItems=dict(nodes=[dict(isArchived=False, project=dict(id="P1"))])) for n in numbers]
        return dict(viewer=dict(login="eu"), repository=dict(
            nameWithOwner=NEW, object=dict(text='{"project_id":"P1"}'),
            issues=dict(pageInfo=dict(hasNextPage=False, endCursor=None), nodes=nodes)))

    def test_reconciliation_creates_no_card_for_known_issues_even_archived(self):
        answer = self.open_issues(10, 11)
        with patch.object(issueflow, "register_issue") as register:
            self.assertEqual(issueflow.create_missing_cards(self.store, self.cfg, query=lambda *a, **k: answer), [])
        register.assert_not_called()
        # A issue que não tem card continua sendo encontrada, uma vez só, com cards nos dois endereços.
        self.tasks.add("issue", "Nova", issue=[NEW + "#12"])
        answer = self.open_issues(10, 11, 12, 13)
        self.assertEqual(issueflow.missing_cards(self.store, lambda *a, **k: answer), [NEW + "#13"])

    def test_find_links_without_asking_github(self):
        with patch.object(issueflow, "_gh_json", side_effect=AssertionError("não deve consultar")):
            self.assertEqual(issueflow.find(self.store, NEW + "#10")["data"]["id"], self.card)
            self.assertIsNone(issueflow.create_from_issue(self.store, self.cfg, NEW + "#10"))
        self.assertEqual(self.store.get(self.card)["data"]["issue"], [OLD + "#10"])  # o dado gravado não muda
        self.assertNotEqual(rounds.issue_status(self.store, NEW + "#10", machine="casa").get("motivo"),
                            rounds.issue_status(self.store, NEW + "#99", machine="casa").get("motivo"))

    def test_merge_concludes_the_card_once(self):
        self.assertEqual(issueflow._branch_first([NEW + "#9", NEW + "#10", OLD + "#9"], OLD + "#10"), [NEW + "#10", NEW + "#9"])
        info = dict(state="CLOSED", closedByPullRequestsReferences=dict(nodes=[
            dict(number=20, url="https://github.com/%s/pull/20" % NEW, title="Entrega", body="", mergedAt="2099-01-01T10:00:00Z")]))
        with patch.object(issueflow, "_gh_json", return_value=dict(data=dict(repository=dict(i10=info)))):
            self.assertTrue(issueflow.reconcile_merges(self.store, self.cfg))
        self.assertEqual(self.store.get(self.card)["data"]["coluna"], "concluido")

    def test_hook_accepts_the_pr_url_of_either_address(self):
        repo = self.base / "app"
        repo.mkdir()
        for args in (["init", "-q", "-b", "10-aberta"], ["remote", "add", "origin", "https://github.com/%s.git" % OLD],
                     ["commit", "-q", "--allow-empty", "-m", "inicio"]):
            subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
        for owner, column in (("outra/YABook", "backlog"), (NEW, "testes")):
            event = dict(cwd=str(repo), tool_name="Bash", tool_input=dict(command="gh pr create --title X"),
                         tool_response=dict(stdout="https://github.com/%s/pull/30\n" % owner))
            with patch.object(hook, "spawn_background"):
                hook.tasks_issue_flow(event, "s1")
            self.assertEqual(self.store.get(self.card)["data"]["coluna"], column, owner)

    def test_pr_in_both_snapshots_counts_once(self):
        row = dict(numero=20, mergeado="2026-12-12", size=True, branch=True, merge=True)
        self.save_flow({OLD: dict(consultado="2026-12-12", diretos=[], prs=[dict(row, issues=[OLD + "#10"])]),
                        NEW: dict(consultado="2026-12-13", diretos=[], prs=[dict(row, issues=[NEW + "#10"])])})
        result = flow.summarize(self.store, today=TODAY)
        self.assertEqual((result["entregas"], result["completas"]), (1, 1))
        self.write_review()
        state = reviews.trigger(self.store, today=TODAY)
        self.assertEqual((state["entregas"], state["atualizado"]), (1, "2026-12-13"))

    def test_refresh_continues_the_saved_snapshot_and_searches_the_current_address(self):
        self.tasks.add("issue", "Nova", issue=[NEW + "#12"])
        self.save_flow({OLD: dict(consultado="2026-12-12", prs=[], diretos=[])})
        searches = []

        def query(text, **variables):
            page = dict(pageInfo=dict(hasNextPage=False, endCursor=None))
            if "search" in text:
                searches.append(variables["q"])
                return dict(search=dict(page, nodes=[pr(20, "10-x", [10])]))
            return dict(repository=dict(nameWithOwner=NEW, defaultBranchRef=dict(target=dict(history=dict(page, nodes=[])))))
        flow.refresh(self.store, query=query, today=TODAY)
        self.assertEqual(len(searches), 1)
        self.assertIn("repo:%s is:pr" % NEW, searches[0])
        repos = flow.load(self.root)["repos"]
        self.assertEqual((list(repos), len(repos[OLD]["prs"])), ([OLD], 1))

    def write_review(self):
        meta = dict(data="2026-12-10", cobertura=dict(de_pr=1, ate_pr=2),
                    avaliadas=[dict(entrega="Entrega", avaliacao="funciona", issues=[OLD + "#12"])],
                    propostas=[dict(titulo="Proposta", issue=NEW + "#10")])
        (self.base / "r.json").write_text(json.dumps(meta), encoding="utf-8")
        (self.base / "r.md").write_text("# Revisão\n", encoding="utf-8")
        return reviews.save(self.store, self.base / "r.md", self.base / "r.json", lookup=lambda ref: None)

    def test_old_review_stays_linked(self):
        self.tasks.add("issue", "Nova", issue=[NEW + "#12"])
        self.assertNotIn("aviso", self.write_review())
        record = reviews.detail(self.store, "2026-12-10-retro")["registro"]
        self.assertTrue(record["avaliadas"][0]["issues"][0]["tarefa"])
        self.assertEqual(record["propostas"][0]["tarefa"]["id"], self.card)

    def test_calibration_rule_and_sample_are_kept(self):
        factors = ["escopo-claro"]
        calibration.update_rule(self.store, "definir", OLD, factors, size=2, reason="Ajuste")
        sample = [dict(id=str(n), comparavel=True, size=1, size_pelas_horas=1, horas=0.2,
                       estimativa=dict(escopo=OLD.lower(), fatores=factors)) for n in range(5)]
        result = calibration.suggest(self.store, NEW, factors, rows=sample)
        self.assertEqual((result["em_uso"], result["amostra"]), (2, 5))
        calibration.update_rule(self.store, "definir", NEW, factors, size=3, reason="Outro")
        self.assertEqual(len(calibration.rules(self.store)), 1)
        self.assertEqual(calibration.scope_for(dict(issue=[NEW + "#12"])), OLD.lower())
        self.assertEqual(calibration.suggest(self.store, "outra/yabook", factors, rows=sample)["amostra"], 0)

    def test_split_reuses_the_card_of_the_other_address(self):
        data = dict(id="mae", tipo="issue", titulo="Mãe", coluna="testes", issue=[NEW + "#10", NEW + "#14"], maquina="casa",
                    criada="2026-11-01T10:00:00-03:00", atualizada="2026-11-01T10:00:00-03:00")
        (self.root / "tarefas" / "mae.md").write_text(fmt.join_frontmatter(data, "", ()), encoding="utf-8")
        plan = self.tasks.split_issues(issue_info=lambda ref: ("Título", 1))["previa"]
        self.assertEqual([child.get("existente") for child in plan[0]["filhas"]], [self.card, None])

    def test_captured_batch_reuses_the_card_and_keeps_the_saved_address(self):
        item = dict(tipo="issue", titulo="Aberta", issue=[NEW + "#10"], proximo_passo="Revisar")
        operation = Capture(self.store, self.cfg).plan(dict(itens=[item]))["operacoes"][0]
        self.assertEqual((operation["id"], operation["campos"]), (self.card, ["proximo_passo"]))

    def test_issue_command_completes_the_linked_task(self):
        # Passa da conferência "tarefa sem issue" e só para na consulta ao GitHub.
        with patch.object(issue_new.mirror, "gh_graphql", side_effect=OSError("sem rede")), \
                self.assertRaisesRegex(ValueError, "sem rede"):
            issue_new.create(self.store, self.cfg, self.base, size=1, ref=NEW + "#10", task=self.card, project="P1")


class UpdateTest(unittest.TestCase):
    def revision(self, available, failure=b"gh: Not Found (HTTP 404)"):
        calls = []

        def gh(path, *args, **kwargs):
            calls.append(path)
            if not path.startswith("repos/%s/" % available):
                raise subprocess.CalledProcessError(1, "gh", stderr=failure)
            return subprocess.CompletedProcess([], 0, b"a" * 40 + b"\n")
        with patch.object(update, "gh", side_effect=gh):
            try:
                return update.published_revision(), calls
            except subprocess.CalledProcessError:
                return None, calls

    def test_uses_the_address_that_exists_and_no_other(self):
        self.assertEqual(self.revision(OLD), ((OLD, "a" * 40), ["repos/%s/commits/plugins" % OLD]))
        self.assertEqual(self.revision(NEW)[0], (NEW, "a" * 40))
        result, calls = self.revision("outra/YABook")
        self.assertIsNone(result)
        self.assertEqual(calls, ["repos/%s/commits/plugins" % address for address in ADDRESSES])

    def test_other_failures_do_not_change_the_address(self):
        result, calls = self.revision(NEW, b"gh: HTTP 503")
        self.assertIsNone(result)
        self.assertEqual(len(calls), 1)

    def test_downloads_from_the_address_that_answered(self):
        with patch.object(update, "download_attempt") as attempt:
            update.download_archive("a" * 40, io.BytesIO(), NEW)
        self.assertEqual(attempt.call_args.args[0][-1], "repos/%s/tarball/%s" % (NEW, "a" * 40))


if __name__ == "__main__":
    unittest.main()
