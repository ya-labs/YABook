"""Trabalho pronto e não publicado, em um repositório de verdade."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import unpublished  # noqa: E402


class UnpublishedTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.work = self.home / "loja"
        self.now = int(time.time())
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.home / "remoto")], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.work)], check=True)
        self.git("remote", "add", "origin", str(self.home / "remoto"))
        self.commit("feat: começar")
        self.git("push", "-q", "-u", "origin", "main")

    def git(self, *args, hours=2):
        moment = "%d +0000" % (self.now - hours * 3600)
        env = dict(os.environ, GIT_COMMITTER_DATE=moment, GIT_AUTHOR_DATE=moment)
        subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
                       cwd=self.work, env=env, check=True, capture_output=True)

    def commit(self, subject, hours=2):
        self.git("commit", "-q", "--allow-empty", "-m", subject, hours=hours)

    def branch(self, name, start="main", hours=2):
        self.git("switch", "-q", "-c", name, start)
        (self.work / (name + ".txt")).write_text(name, encoding="utf-8")
        self.git("add", name + ".txt")
        self.commit("feat: " + name, hours)

    def found(self):
        return sorted(name for item in unpublished.branches(str(self.work / ".git"), self.now) for name in item["nomes"])

    def test_finished_work_missing_from_main_stays_even_when_pushed(self):
        self.branch("pronta")
        self.branch("agora", hours=0)
        self.branch("velha", hours=24 * 20)
        self.branch("publicada")
        self.git("push", "-q", "-u", "origin", "publicada")
        self.git("switch", "-q", "-c", "vazia", "main")
        self.assertEqual(self.found(), ["pronta", "publicada"])
        self.git("switch", "-q", "publicada")  # publicada um dia: o remoto apaga a branch depois do squash
        self.git("push", "-q", "origin", "--delete", "publicada")
        self.git("fetch", "-q", "--prune")
        self.assertEqual(self.found(), ["pronta"])

    def change(self, file, text, subject):
        (self.work / file).write_text(text, encoding="utf-8")
        self.git("add", file)
        self.commit(subject)

    def test_squash_on_main_takes_the_branch_out(self):
        self.git("switch", "-q", "-c", "vitrine", "main")
        self.change("vitrine.txt", "um\n", "feat: um")
        self.change("vitrine.txt", "um\ndois\n", "feat: dois")
        self.git("push", "-q", "-u", "origin", "vitrine")
        self.assertEqual(self.found(), ["vitrine"])
        self.git("switch", "-q", "main")
        self.git("merge", "-q", "--squash", "vitrine")
        self.commit("feat: vitrine (#1)")
        self.change("vitrine.txt", "um\ndois\ntrês\n", "feat: depois, no mesmo arquivo")  # juntar de novo daria conflito
        self.git("push", "-q", "origin", "main")
        self.assertEqual(self.found(), [])

    def test_main_branch_is_the_one_of_the_remote(self):
        self.git("switch", "-q", "-c", "dev", "main")
        self.commit("feat: base")
        self.git("push", "-q", "-u", "origin", "dev")
        self.git("remote", "set-head", "origin", "dev")
        self.branch("pronta", "dev")
        self.assertEqual(self.found(), ["pronta"])

    def test_merged_branch_leaves_and_the_base_of_another_stays(self):
        self.branch("pacote")
        self.branch("juntada", "main")
        self.git("switch", "-q", "pacote")
        self.git("merge", "-q", "--no-ff", "-m", "Merge", "juntada")
        self.branch("pacote-pedaco", "pacote")
        self.branch("seguinte", "pacote")
        self.assertEqual(self.found(), ["pacote", "seguinte"])

    def test_uncommitted_file_means_still_working(self):
        self.branch("pronta")
        (self.work / "novo.txt").write_text("x", encoding="utf-8")
        self.assertEqual(self.found(), [])

    def test_without_remote_or_repository(self):
        self.branch("pronta")
        self.git("remote", "remove", "origin")
        self.assertEqual(self.found(), [])
        self.assertEqual(unpublished.overview([str(self.home / "nada")]), [])


if __name__ == "__main__":
    unittest.main()
