"""Custo e acerto de primeira por entrega, sobre um repositório e uma conversa de mentira."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_entregas as entregas  # noqa: E402


def pr(number, head, day, title, oid=""):
    return dict(number=number, headRefName=head, mergedAt="2026-12-%02dT12:00:00Z" % day, title=title,
                mergeCommit=dict(oid=oid))


def answer(ident, branch, command="", day=1, new=10):
    return dict(type="assistant", gitBranch=branch, timestamp="2026-12-%02dT10:00:00Z" % day,
                message=dict(id=ident, usage=dict(output_tokens=new, cache_read_input_tokens=100),
                             content=[dict(type="tool_use", input=dict(command=command))]))


class Temp(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)


class CostTest(Temp):
    def cost(self, prs, *rows):
        path = self.root / "c.jsonl"
        path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
        return entregas.cost(prs, [path, path])  # o mesmo arquivo duas vezes não conta em dobro

    def test_branch_cited_and_unowned_add_up(self):
        prs = [pr(1, "feat/a", 2, "A"), pr(2, "feat/b", 2, "B")]
        ask = dict(type="user", message=dict(content="outro pedido"))
        owned, total, unowned = self.cost(
            prs, answer("m1", "feat/a"), ask, answer("m2", "main", "git push origin feat/b"), ask,
            answer("m3", "main", "git status"), ask,
            answer("m4", "main", "git log feat/a feat/b", new=5))
        self.assertEqual((owned[1]["novos"], owned[2]["novos"]), (13, 12))
        self.assertEqual(owned[2]["novos_por_citada"], 12)
        self.assertEqual(unowned["novos"], 10)
        self.assertEqual(total["novos"], 35)
        self.assertEqual(owned[1]["novos"] + owned[2]["novos"] + unowned["novos"], total["novos"])

    def test_other_branch_and_old_branch_have_no_owner(self):
        owned, total, unowned = self.cost([pr(1, "feat/a", 2, "A")], answer("m1", "feat/x", "git push feat/a"),
                                          answer("m2", "feat/a", day=20))
        self.assertEqual(dict(owned), {})
        self.assertEqual(unowned["novos"], total["novos"])

    def test_pr_number_in_gh_command_counts_as_citation(self):
        owned, _, unowned = self.cost([pr(7, "feat/a", 2, "A")], answer("m1", "main", "gh pr merge 7 --squash"))
        self.assertEqual((owned[7]["novos"], unowned["novos"]), (10, 0))


class ReworkTest(Temp):
    def git(self, *args):
        return subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=a", "-c", "core.autocrlf=false",
                               *args], cwd=self.root, capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-qm", "c")
        return self.git("rev-parse", "HEAD")

    def test_later_pr_that_rewrites_lines_is_suggested(self):
        self.git("init", "-q")
        self.commit("app.py", "base\n")
        first = self.commit("app.py", "base\num\ndois\ntres\n")
        other = self.commit("novo.py", "x\n")
        fix = self.commit("app.py", "base\nUM\nDOIS\nTRES\n")
        prs = [pr(1, "feat/a", 1, "Criar", first), pr(2, "feat/b", 2, "Outra", other),
               pr(3, "fix/c", 3, "Corrigir", fix)]
        prs[1]["body"] = "Corrige o erro do #1."
        found = entregas.rework(self.root, prs)
        self.assertEqual(dict(found), {1: [dict(por=2, horas=24.0, linhas=0, provavel=True),
                                       dict(por=3, horas=48.0, linhas=3, provavel=True)]})

    def test_move_and_release_are_not_rework_and_dashes_are_not_a_header(self):
        self.git("init", "-q")
        first = self.commit("app.sql", "base\n-- um\n-- dois\n-- tres\nmeio\nquatro\ncinco\nseis\n")
        self.git("mv", "app.sql", "novo.sql")
        self.git("commit", "-qm", "c")
        moved = self.git("rev-parse", "HEAD")
        fix = self.commit("novo.sql", "base\nmeio\nQUATRO\nCINCO\nSEIS\n")
        again = self.commit("novo.sql", "outra coisa\n")
        prs = [pr(1, "feat/a", 1, "Criar", first), pr(2, "feat/b", 2, "Ajustar pasta", moved), pr(3, "fix/c", 3, "Corrigir", fix),
               pr(4, "dev", 4, "Publicar versão", again)]
        found = entregas.rework(self.root, prs)
        self.assertEqual(dict(found), {1: [dict(por=3, horas=48.0, linhas=6, provavel=True)]})


if __name__ == "__main__":
    unittest.main()
