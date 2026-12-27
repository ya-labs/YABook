import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from memory_runtime import cases
from memory_runtime.core import Vault, write_json
from memory_runtime.gitstore import git, apply_and_publish, publish, inventory
from memory_runtime.sources import sync


class GitMemoryTest(unittest.TestCase):
    def test_local_remote_and_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); v=Vault(root / "vault"); v.bootstrap("demo")
            git(v.root,"init","-b","main"); git(v.root,"config","user.name","Demo"); git(v.root,"config","user.email","demo@example.invalid")
            git(v.root,"add","memory.json",".gitignore"); git(v.root,"commit","-m","docs: base")
            git(v.root,"remote","add","origin",str(root / "remote.git"))
            assessment=dict(verdict="add", reason="Contexto", utility="Investigar", application="Recebimento", evidence_status="Hipótese")
            entry=dict(id="R1",title="Retorno",scope=["Demo"],content="Pista",application="Investigar",state="hypothesis")
            p=v.prepare([dict(collection="records",id="R1",value=entry)],assessment,"test")
            result=apply_and_publish(v,p["id"],p["approval_hash"])
            self.assertEqual(result["publication"]["status"],"pending_push")
            commit=result["publication"]["commit"]
            git(root,"init","--bare",str(root / "remote.git"))
            self.assertEqual(publish(v)["status"],"published")
            self.assertEqual(git(v.root,"rev-parse","HEAD").stdout.strip(),commit)
            self.assertFalse(git(v.root,"status","--porcelain").stdout.strip())

    def machines(self, root):
        """Duas máquinas com clones da mesma base e um remoto comum."""
        seed = Vault(root / "seed"); seed.bootstrap("demo")
        git(seed.root, "init", "-b", "main")
        git(seed.root, "add", "-A"); git(seed.root, "-c", "user.name=D", "-c", "user.email=d@x.invalid", "commit", "-m", "docs: base")
        git(root, "clone", "--bare", "-q", str(seed.root), str(root / "remote.git"))
        vaults = []
        for name in ("a", "b"):
            git(root, "clone", "-q", str(root / "remote.git"), str(root / name))
            git(root / name, "config", "user.name", name); git(root / name, "config", "user.email", name + "@x.invalid")
            vaults.append(Vault(root / name))
        return vaults

    def learn(self, vault, identifier, content):
        assessment = dict(verdict="add", reason="r", utility="u", application="a", evidence_status="e")
        entry = dict(id=identifier, title="Registro " + identifier, scope=["Demo"], content=content,
                     application="Investigar", state="hypothesis")
        p = vault.prepare([dict(collection="records", id=identifier, value=entry)], assessment, "test")
        return apply_and_publish(vault, p["id"], p["approval_hash"])["publication"]

    def test_sync_reapplies_local_commits_over_other_machine(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = self.machines(Path(d))
            self.assertEqual(self.learn(a, "RA", "da máquina A")["status"], "published")
            self.assertEqual(self.learn(b, "RB", "da máquina B")["status"], "pending_push")
            result = sync(b)
            publication = result["publication"]
            self.assertEqual((publication["reconcile"]["status"], publication["status"]), ("rebased", "published"))
            self.assertFalse((b.local / "publication.json").exists())
            index = (b.root / "views/MEMORY.md").read_text(encoding="utf-8")
            self.assertIn("Registro RA", index); self.assertIn("Registro RB", index)
            self.assertEqual(sync(a)["own"]["status"], "updated")
            self.assertIn("Registro RB", (a.root / "views/MEMORY.md").read_text(encoding="utf-8"))

    def test_sync_keeps_local_base_on_record_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = self.machines(Path(d))
            self.learn(a, "R1", "versão A")
            self.learn(b, "R1", "versão B")
            head = git(b.root, "rev-parse", "HEAD").stdout.strip()
            result = sync(b)
            self.assertEqual((result["own"]["status"], result["own"]["records"]), ("conflict", ["R1"]))
            self.assertEqual(git(b.root, "rev-parse", "HEAD").stdout.strip(), head)
            self.assertIn("versão B", (b.root / "records/R1.json").read_text(encoding="utf-8"))

    def test_conflict_is_explained_and_ends_after_the_person_resolves_it(self):
        from memory_runtime import publish_worker
        from memory_runtime.gitstore import CONFLICT
        with tempfile.TemporaryDirectory() as d:
            a, b = self.machines(Path(d))
            self.learn(a, "R1", "versão A")
            self.learn(b, "R1", "versão B")
            publish_worker.work(b.root)
            entry = dict(title="Registro R2", scope=["Demo"], content="c", application="a", state="hypothesis")
            with patch("memory_runtime.publish_worker.launch"):
                publication = self.batch(b, [dict(collection="records", id="R2", value=entry)], background=Path(d) / "config.json")["publication"]
            self.assertEqual((publication["falha"], publication["aviso"]), ("conflict", CONFLICT))
            git(b.root, "pull", "--rebase", check=False)
            while (b.root / ".git/rebase-merge").exists():
                for path in git(b.root, "diff", "--name-only", "--diff-filter=U").stdout.split():
                    git(b.root, "checkout", "--theirs", "--", path)
                git(b.root, "add", "-A")
                git(b.root, "-c", "core.editor=true", "rebase", "--continue", check=False)
            git(b.root, "push")
            self.assertEqual(publish(b)["status"], "published")
            self.assertIsNone(publish_worker.pending(b))
            self.assertIn("versão B", (b.root / "records/R1.json").read_text(encoding="utf-8"))

    def single(self, root):
        """Uma máquina sem remoto: o commit conclui a publicação."""
        vault = Vault(root / "a"); vault.bootstrap("demo")
        git(root, "init", "-q", "-b", "main", str(vault.root))
        git(vault.root, "config", "user.name", "a"); git(vault.root, "config", "user.email", "a@x.invalid")
        git(vault.root, "add", "-A"); git(vault.root, "commit", "-q", "-m", "docs: base")
        return vault

    def dirty(self, vault):
        return git(vault.root, "status", "--porcelain", "-uall").stdout.strip()

    def batch(self, vault, changes, **options):
        """Lote automático, como o do hook."""
        assessment = dict(verdict="add", reason="r", utility="u", application="a", evidence_status="e",
                          learning=dict(execution="automatic"))
        p = vault.prepare(changes, assessment, "test")
        return apply_and_publish(vault, p["id"], p["approval_hash"], automatic=True, **options)

    def test_sync_keeps_local_base_when_merged_result_is_invalid(self):
        """A apaga R1 enquanto B cria relação para ele: o Git junta sem conflito, mas a base fica inválida."""
        with tempfile.TemporaryDirectory() as d:
            a, b = self.machines(Path(d))
            self.learn(a, "R1", "base")
            self.assertEqual(sync(b)["own"]["status"], "updated")
            assessment = dict(verdict="delete", reason="r", utility="u", application="a", evidence_status="e")
            p = a.prepare([dict(collection="records", id="R1", delete=True)], assessment, "test")
            self.assertEqual(apply_and_publish(a, p["id"], p["approval_hash"])["publication"]["status"], "published")
            entry = dict(title="Registro R2", scope=["Demo"], content="depende de R1", application="Investigar",
                         state="hypothesis", relations=[dict(type="related", target="R1")])
            self.batch(b, [dict(collection="records", id="R2", value=entry)])
            head = git(b.root, "rev-parse", "HEAD").stdout.strip()
            try:
                status = sync(b)["own"]["status"]
            except ValueError as error:
                status = str(error)
            self.assertEqual(git(b.root, "rev-parse", "HEAD").stdout.strip(), head, status)
            self.assertEqual(status, "conflict")
            self.assertEqual({e["id"] for e in b.entries()}, {"R1", "R2"})
            self.assertFalse(self.dirty(b))

    def candidate(self, vault):
        return cases.add_candidate(vault.root, "por que o relatório diverge?", "R1", "retrieve")

    def test_case_approval_with_pending_publication_does_not_dirty_base(self):
        with tempfile.TemporaryDirectory() as d:
            a = self.single(Path(d))
            entry = dict(title="Registro R1", scope=["Demo"], content="c", application="a", state="hypothesis")
            self.batch(a, [dict(collection="records", id="R1", value=entry)], publish_now=False)  # envio agendado pelo hook
            key = self.candidate(a)
            try:
                cases.approve(a, [key])
            except ValueError:  # recusar também serve, desde que nada mude
                self.assertEqual([row["id"] for row in cases.listing(a.root)["candidatos"]], [key])
                self.assertEqual(cases.cases(a.root), [])
            else:
                self.assertNotIn("casos.json", self.dirty(a))

    def test_case_approval_refused_by_publication_keeps_candidate(self):
        with tempfile.TemporaryDirectory() as d:
            a = self.single(Path(d))
            write_json(a.path("records", "R1"), dict(id="R1", title="Registro R1", scope=["Demo"], content="c", application="a"))
            git(a.root, "add", "-A"); git(a.root, "commit", "-q", "-m", "docs: registro")
            key = self.candidate(a)
            (a.root / "nota.txt").write_text("alheio", encoding="utf-8"); git(a.root, "add", "nota.txt")
            with self.assertRaisesRegex(ValueError, "independentes"):
                cases.approve(a, [key])
            self.assertEqual([row["id"] for row in cases.listing(a.root)["candidatos"]], [key])
            self.assertEqual(cases.cases(a.root), [])

    def test_recover_publishes_everything_written_before_the_crash(self):
        with tempfile.TemporaryDirectory() as d:
            a = self.single(Path(d))
            entry = dict(title="Registro R1", scope=["Demo"], content="c", application="a", state="hypothesis")
            with patch("memory_runtime.gitstore.publication_intent", side_effect=OSError("queda")):
                with self.assertRaises(OSError):
                    self.batch(a, [dict(collection="records", id="R1", value=entry)])
            a.recover()
            self.assertEqual(publish(a)["status"], "local_only")  # commit feito; sem remoto, nada mais a fazer
            self.assertEqual(self.dirty(a), "")

    def test_group_created_and_archived_before_commit_is_published(self):
        with tempfile.TemporaryDirectory() as d:
            a = self.single(Path(d))
            group = dict(title="Assunto", scope=["Demo"], kind="topic", members=[], state="confirmed")
            self.batch(a, [dict(collection="groups", id="G1", value=group)], publish_now=False)
            self.batch(a, [dict(collection="groups", id="G1", value=dict(group, state="archived"))], publish_now=False)
            self.assertEqual(publish(a)["status"], "local_only")  # commit feito; sem remoto, nada mais a fazer
            self.assertEqual(self.dirty(a), "")

    def test_inventory_reports_missing_and_sensitive(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(inventory("codex",Path(d)/"missing")["accessible"])
            (Path(d)/"memory.md").write_text("ghp_"+"a"*40, encoding="utf-8")
            result=inventory("claude",d)
            self.assertEqual(result["files"][0]["status"],"sensitive")
            self.assertEqual(result["files"][0]["excerpt"],"")


if __name__ == "__main__": unittest.main()
