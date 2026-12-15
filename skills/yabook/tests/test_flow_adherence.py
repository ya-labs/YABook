"""Aderência ao fluxo issue → branch → PR → merge (#595)."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import flow, panel
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV

TODAY = date(2026, 12, 13)


def pr(number, head, issues=(), size="1", message=None, parents=1, merged="2026-12-12T10:00:00Z"):
    return dict(number=number, headRefName=head, mergedAt=merged,
                mergeCommit=dict(message=message or "Título (#%d)\n\ncorpo" % number, parents=dict(totalCount=parents)),
                closingIssuesReferences=dict(nodes=[dict(number=n, repository=dict(nameWithOwner="org/app"),
                                                         projectItems=dict(nodes=[dict(fieldValueByName=dict(name=size) if size else None)]))
                                                    for n in issues]))


class FlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, GIT_ENV); env.start(); self.addCleanup(env.stop)
        scaffold(Path(self.tmp.name))
        self.store = TaskStore(self.tmp.name)
        tasks = Tasks(self.store, dict(machine="casa"))
        for n in (10, 11, 12, 14):
            tasks.add("issue", "Issue %d" % n, issue=["org/app#%d" % n])
        self.calls = []

    def query(self, prs, commits=()):
        def run(text, **variables):
            self.calls.append(variables)
            page = dict(pageInfo=dict(hasNextPage=False, endCursor=None))
            if "search" in text:
                return dict(search=dict(page, nodes=prs))
            nodes = [dict(oid=oid * 10, committedDate=day + "T10:00:00Z", associatedPullRequests=dict(totalCount=n))
                     for oid, day, n in commits]
            return dict(repository=dict(defaultBranchRef=dict(target=dict(history=dict(page, nodes=nodes)))))
        return run

    def test_excludes_pr_linked_only_to_a_handoff(self):
        tasks = Tasks(self.store)
        handoff = next(item["data"]["id"] for item in self.store.list() if item["data"]["issue"] == ["org/app#10"])
        tasks.edit(handoff, dict(coluna="concluido", motivo_conclusao="repassada", repassada_para="Colega"))
        prs = [pr(20, "10-ajuste", [10]), pr(21, "11-entrega", [11])]
        flow.refresh(self.store, query=self.query(prs), today=TODAY)
        self.assertEqual(flow.summarize(self.store, today=TODAY)["entregas"], 1)

    def test_counts_complete_flow_and_skipped_steps(self):
        prs = [pr(20, "10-feito", [10]), pr(21, "outra-branch", [11]), pr(22, "12-x", [12], size=None),
               pr(23, "ajuste"), pr(24, "13-sem-card", [13]), pr(25, "14-y", [14], message="Merge manual"),
               pr(26, "14-pacote", [14], message="Merge pull request #26", parents=2)]
        flow.refresh(self.store, query=self.query(prs, [("a", "2026-12-12", 0), ("b", "2026-12-12", 1)]), today=TODAY)
        result = flow.summarize(self.store, 7, bypass=3, today=TODAY)
        self.assertEqual((result["entregas"], result["completas"], result["completas_pct"], result["bypass"]),
                         (7, 2, 0.29, 3))
        self.assertEqual({row["nome"]: row["total"] for row in result["pulados"]},
                         {"PR sem issue": 1, "issue sem Size": 1, "issue sem card": 1,
                          "branch sem o número da issue": 1, "merge fora do padrão": 1,
                          "commit direto na branch principal": 1})
        self.assertIn("2 de 7 PRs", "\n".join(panel.flow_lines(result)))
        text = (Path(self.tmp.name) / "metricas" / "fluxo.json").read_text(encoding="utf-8")
        self.assertNotIn("Título", text)  # retrato sem títulos nem mensagens

    def test_refresh_is_incremental_and_keeps_previous_rows(self):
        flow.refresh(self.store, query=self.query([pr(20, "10-a", [10])]), today=date(2026, 12, 12))
        flow.refresh(self.store, query=self.query([pr(21, "11-b", [11], merged="2026-12-13T09:00:00Z")]), today=TODAY)
        self.assertIn("merged:>=2026-12-11", self.calls[-2]["q"])
        rows = flow.load(self.store.root)["repos"]["org/app"]["prs"]
        self.assertEqual([row["numero"] for row in rows], [20, 21])

    def test_failure_keeps_snapshot_and_reports_error(self):
        def broken(text, **variables):
            raise OSError("sem rede")
        result = flow.refresh(self.store, query=broken, today=TODAY)
        self.assertEqual(result["erros"], {"org/app": "sem rede"})
        self.assertIsNone(flow.summarize(TaskStore(self.tmp.name), 7, today=TODAY)["completas_pct"])


if __name__ == "__main__":
    unittest.main()
