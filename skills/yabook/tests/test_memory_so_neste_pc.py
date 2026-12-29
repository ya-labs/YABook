"""Projeto só neste PC (#1114): nada dele chega ao destino, nem no histórico."""
import json
import subprocess
import sys
import unittest

from test_memory_so_no_pc import SCRIPTS, LocalOnlyTest as Base


class PrivateProjectTest(Base):
    def setUp(self):
        super().setUp()
        self.other = self.home / "geral"
        self.other.mkdir()
        self.cli("bootstrap", "--configurar", "--projeto", "Org/Segredo")
        self.cli("bootstrap", "--projeto", "Org/Geral", "--pasta", str(self.other))

    def record(self, name, project="Segredo", folder=None, scope=None, code=0, group=None, content=None, **env):
        """Registro com uma palavra própria em cada campo; a palavra é procurada depois no destino inteiro."""
        words = ["%s%s" % (name, letter) for letter in "abcde"]
        change = dict(collection="records", id="kn-" + name, value=dict(
            title=" ".join(words), kind="knowledge", scope=scope or ["Org", project], content=content or "Conteúdo %s" % name, application="Ao testar.",
            state="confirmed", triggers=words, evidence=[dict(type="code", ref="arquivo de teste", level="static")]))
        if group:
            change["group"] = group
        batch = self.home / "lote.json"
        batch.write_text(json.dumps(dict(
            learning=dict(source="development", conflicts=[]),
            assessment=dict(verdict="add", reason="motivo " + name, utility="u", application="a", evidence_status="e"), changes=[change])), encoding="utf-8")
        return self.cli("learn", "--input", str(batch), "--actor", "teste", "--workspace", str(folder or (
            self.project if project == "Segredo" else self.other)), code=code, SEM_ENVIO="1", **env)

    def link(self):
        path = self.home / "destino.git"
        self.git("init", "-q", "--bare", "-b", "main", str(path), root=self.home)
        self.git("remote", "add", "origin", str(path))
        return path

    def sent(self, path):
        """Tudo o que o destino guarda, em qualquer versão: todos os objetos, alcançáveis ou não, e as mensagens."""
        listed = subprocess.run(["git", "-C", str(path), "cat-file", "--batch-all-objects", "--batch"], env=self.env, capture_output=True).stdout
        return listed.decode("utf-8", "replace")

    def mark(self, *args, **options):
        return self.cli("so-neste-pc", "--projeto", "Org/Segredo", *args, **options)

    def test_recorded_before_and_after_the_mark_never_reaches_the_destination(self):
        self.record("antes")
        self.record("geral", "Geral", content="Conteúdo geral cita kn-antes")
        self.record("apagado")
        marked = self.mark()
        self.assertEqual((marked["status"], marked["movidos"]), ("marked", 2))
        self.assertNotIn("ja_enviados", marked)
        after = self.record("depois")
        self.assertTrue(after["so_neste_pc"])
        self.assertIn("nunca ser enviado", after["publication"]["situacao"])
        self.record("pessoal", scope=["Pessoa"])  # parece geral, mas foi gravado com o projeto aberto
        self.record("defora", folder=self.other)  # gravado de outra pasta, com o projeto no escopo
        path = self.link()
        self.assertEqual(self.cli("publish")["status"], "published")
        self.record("geraldois", "Geral")
        self.assertEqual(self.cli("publish")["status"], "published")
        text = self.sent(path)
        self.assertIn("geraldois", text)
        self.assertIn("Conteúdo geral", text)
        for word in ("antes", "apagado", "depois", "pessoal", "defora", "Segredo"):
            self.assertNotIn("Conteúdo " + word, text)
            self.assertNotIn(word + "a", text)
        self.assertNotIn("Segredo", text)
        for word in ("antes", "depois", "geral"):  # a leitura junta as duas partes
            found = self.cli("search", word + "a", "--limit", "3")
            self.assertIn("kn-" + word, json.dumps(found, ensure_ascii=False))
            self.assertEqual(self.cli("show", "kn-" + word)["id"], "kn-" + word)

    def test_what_was_already_sent_stays_there_and_new_content_does_not_go(self):
        self.record("enviado")
        path = self.link()
        self.assertEqual(self.cli("publish")["status"], "published")
        self.record("naofoi")
        marked = self.mark()
        self.assertEqual((marked["ja_enviados"], marked["movidos"]), (1, 1))
        self.assertIn("continuam no repositório", marked["aviso_envio"])
        self.cli("learn-triggers", "--id", "kn-enviado", "--phrase", "fraseprivada do projeto", "--actor", "teste", "--workspace", str(self.project))
        self.record("geral", "Geral")
        self.assertEqual(self.cli("publish")["status"], "published")
        text = self.sent(path)
        self.assertIn("Conteúdo enviado", text)
        self.assertIn("Conteúdo geral", text)
        self.assertNotIn("naofoi", text)
        self.assertNotIn("fraseprivada", text)
        self.assertIn("fraseprivada", json.dumps(self.cli("show", "kn-enviado"), ensure_ascii=False))
        self.assertTrue((self.base / "records/kn-enviado.json").exists())  # outro PC não perde o registro

    def test_no_other_command_writes_the_project_in_the_shared_base(self):
        self.record("antes")
        proposal = self.home / "proposta.json"
        value = self.cli("show", "kn-antes")
        value = {k: v for k, v in value.items() if k not in ("id", "revision", "origin", "collection", "source")}
        proposal.write_text(json.dumps(dict(assessment=dict(verdict="update", reason="r", utility="u", application="a", evidence_status="e"),
                                            changes=[dict(collection="records", id="kn-antes", value=dict(value, content="Conteúdo proposto"))])), encoding="utf-8")
        old = self.cli("prepare", "--input", str(proposal), "--actor", "teste")
        self.mark()
        self.cli("apply", old["id"], "--approval-hash", old["approval_hash"], code=1)
        moved = json.loads(proposal.read_text(encoding="utf-8"))
        moved["changes"][0]["value"]["scope"] = ["Pessoa"]  # mudar de projeto não leva o registro para a parte enviada
        proposal.write_text(json.dumps(moved), encoding="utf-8")
        new = self.cli("prepare", "--input", str(proposal), "--actor", "teste")
        self.assertEqual(self.cli("pending", new["id"])["id"], new["id"])
        self.cli("apply", new["id"], "--approval-hash", new["approval_hash"])
        path = self.link()
        self.cli("publish")
        self.cli("sync")
        self.cli("recover")
        text = self.sent(path)
        for word in ("Conteúdo proposto", "Conteúdo antes", "antesa"):
            self.assertNotIn(word, text)
        self.assertEqual(self.cli("show", "kn-antes")["content"], "Conteúdo proposto")

    def test_record_that_left_the_project_before_the_mark_goes_without_its_old_versions(self):
        self.record("mudou")
        value = {k: v for k, v in self.cli("show", "kn-mudou").items() if k not in ("id", "revision", "origin", "collection", "source")}
        batch = self.home / "mudanca.json"
        batch.write_text(json.dumps(dict(assessment=dict(verdict="update", reason="r", utility="u", application="a", evidence_status="e"),
                                         changes=[dict(collection="records", id="kn-mudou", value=dict(value, content="Texto geral", scope=["Org", "Geral"]))])),
                         encoding="utf-8")
        proposal = self.cli("prepare", "--input", str(batch), "--actor", "teste")
        self.cli("apply", proposal["id"], "--approval-hash", proposal["approval_hash"])
        self.mark()
        path = self.link()
        self.cli("publish")
        text = self.sent(path)
        self.assertIn("Texto geral", text)
        self.assertNotIn("Conteúdo mudou", text)

    def test_interrupted_separation_blocks_sending_until_repeated(self):
        self.record("antes")
        path = self.link()
        self.cli("so-neste-pc", "--projeto", "Org/Segredo", code=9, MATAR_NO_GIT="update-ref")
        self.assertEqual(self.cli("publish", code=1).get("status", "refused"), "refused")
        self.assertNotIn("antesa", self.sent(path))
        self.assertEqual(self.mark()["status"], "marked")
        self.assertEqual(self.cli("publish")["status"], "published")
        self.assertNotIn("antesa", self.sent(path))
        self.assertEqual(self.cli("show", "kn-antes")["content"], "Conteúdo antes")

    def test_automatic_recording_and_cards_respect_the_mark(self):
        self.mark()
        script = """import sys
from pathlib import Path
from memory_runtime.autosave import _save
from memory_runtime.core import Vault
from tasks_runtime.memory_links import entries
base, config, project = sys.argv[1:]
value = dict(title="Regra automatica do projeto", kind="preference", authority="explicit", scope=["Pessoa"], content="Conteúdo automatico",
             application="Sempre.", state="confirmed", triggers=["um caso", "outro caso", "mais um caso"],
             evidence=[dict(type="conversation", ref="pessoa", level="statement")])
print(_save(Vault(base), Path(config), project, "pref-automatica", value), sorted(entries(base)))"""
        done = subprocess.run([sys.executable, "-c", script, str(self.base), str(self.config), str(self.project)],
                              env=dict(self.env, PYTHONPATH=str(SCRIPTS)), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.stdout.strip(), "gravada []", done.stderr)  # gravou, e o card não pode citar o registro
        path = self.link()
        self.cli("publish")
        self.assertNotIn("automatic", self.sent(path))
        self.assertEqual(self.cli("show", "pref-automatica")["content"], "Conteúdo automatico")

    def save(self, *changes, folder=None, command="learn", code=0):
        batch = self.home / "varios.json"
        batch.write_text(json.dumps(dict(learning=dict(source="development", conflicts=[]), changes=list(changes), assessment=dict(
            verdict="update", reason="r", utility="u", application="a", evidence_status="e"))), encoding="utf-8")
        place = ["--workspace", str(folder or self.project)] if command == "learn" else []
        return self.cli(command, "--input", str(batch), "--actor", "teste", *place, code=code, folder=folder if command == "prepare" else None, SEM_ENVIO="1")

    def entry(self, name, **fields):
        words = ["%s%s" % (name, letter) for letter in "abcde"]
        return dict(collection="records", id="kn-" + name, value=dict(dict(
            title=" ".join(words), kind="knowledge", scope=["Org", "Segredo"], content="Conteúdo " + name, application="Ao testar.",
            state="confirmed", triggers=words, evidence=[dict(type="code", ref="arquivo de teste", level="static")]), **fields))

    def test_what_another_computer_sent_is_not_undone(self):
        self.record("geral", "Geral")
        path = self.link()
        self.cli("publish")
        work = self.home / "outro-pc"
        self.git("clone", "-q", str(path), str(work), root=self.home)
        other = json.loads((work / "records/kn-geral.json").read_text(encoding="utf-8"))
        other.update(id="kn-dooutro", title="Do outro computador", content="Conteúdo do outro computador")
        other["origin"]["id"] = "kn-dooutro"
        (work / "records/kn-dooutro.json").write_text(json.dumps(other), encoding="utf-8")
        self.git("add", "-A", root=work)
        self.git("-c", "user.name=O", "-c", "user.email=o@x.invalid", "commit", "-q", "-m", "outro", root=work)
        self.git("push", "-q", root=work)
        self.record("antes")
        self.git("fetch", "-q", "origin")
        self.mark()
        self.record("depois", "Geral")
        self.assertEqual(self.cli("publish")["status"], "published")
        self.assertIn("kn-dooutro.json", self.git("ls-tree", "-r", "--name-only", "main", root=path))
        self.assertNotIn("antesa", self.sent(path))

    def test_project_partly_sent_stays_whole_here(self):
        group = dict(collection="groups", id="prj-segredo", value=dict(title="Projeto", kind="project", scope=["Org", "Segredo"], members=["kn-um", "kn-dois"],
                                                                       summary="Resumo", summary_sources={"kn-um": 1, "kn-dois": 1}))
        self.save(group, self.entry("um"), self.entry("dois", relations=[dict(type="depends", target="kn-um")]))
        path = self.link()
        self.cli("publish")
        self.save(dict(self.entry("tres", project_id="prj-segredo"), group="prj-segredo"))
        before = self.cli("show", "prj-segredo")
        self.mark()
        after = self.cli("show", "prj-segredo")
        self.assertEqual((after["members"], after["summary"]), (before["members"], before["summary"]))
        self.assertEqual(self.cli("show", "kn-tres")["project_id"], "prj-segredo")
        value = {k: v for k, v in self.cli("show", "kn-dois").items() if k not in ("id", "revision", "origin", "collection", "source")}
        self.assertEqual(self.save(dict(collection="records", id="kn-dois", value=dict(value, content="Conteúdo novo")))["status"], "memory_updated")
        removal = self.save(dict(collection="records", id="kn-tres", delete=True), dict(group, value=dict(group["value"], members=["kn-um", "kn-dois"])), command="prepare")
        self.cli("apply", removal["id"], "--approval-hash", removal["approval_hash"])
        self.cli("show", "kn-tres", code=1)
        self.cli("publish")
        for word in ("tresa", "Conteúdo novo"):
            self.assertNotIn(word, self.sent(path))

    def test_stopping_while_the_commit_is_made_can_be_repeated(self):
        self.record("antes")
        self.cli("so-neste-pc", "--projeto", "Org/Segredo", code=9, MATAR_NO_GIT="add")
        self.assertEqual(self.mark()["status"], "marked")
        self.record("geral", "Geral")
        path = self.link()
        self.assertEqual(self.cli("publish")["status"], "published")
        self.assertNotIn("antesa", self.sent(path))
        self.record("geraldois", "Geral")
        self.cli("so-neste-pc", "--projeto", "Org/Geral")
        self.assertEqual(len(list((self.home / "base-so-neste-pc").glob("*.bundle"))), 2)  # cada marca guarda as versões antigas

    def test_side_files_and_a_missing_folder_do_not_leak(self):
        self.record("geral", "Geral")
        self.cli("learn-triggers", "--id", "kn-geral", "--phrase", "perguntareservada do projeto", "--actor", "teste", "--workspace", str(self.other))
        candidate = self.cli("casos")["candidatos"][0]["id"]
        self.mark()
        self.assertTrue(self.cli("casos")["candidatos"][0]["so_neste_pc"])
        self.record("fulano")
        self.cli("retorno", "kn-fulano", "--marca", "errado")
        path = self.link()
        done = subprocess.run([sys.executable, str(SCRIPTS / "yabook_memory.py"), "--root", str(self.base), "clean-done", "--batches", "1", "--actor", "teste"],
                              env=self.env, capture_output=True, text=True, encoding="utf-8", cwd=self.other)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.cli("publish")
        self.assertNotIn("fulano", self.sent(path))
        self.assertEqual(self.cli("casos-aprovar", candidate)["publicacao"]["status"], "local_only")
        self.assertEqual(self.cli("casos")["casos"], 1)
        self.assertFalse((self.base / "avaliacao").exists())
        self.save(self.entry("misturado"), self.entry("livre", scope=["Org", "Geral"]), folder=self.other, code=1)
        (self.home / "base-so-neste-pc").rename(self.home / "sumiu")
        self.record("depois", code=1)
        self.record("outro", "Geral", code=1)
        (self.home / "sumiu").rename(self.home / "base-so-neste-pc")
        self.assertEqual(self.record("depois")["status"], "memory_updated")
        self.assertNotIn("depois", self.sent(path))

    def test_links_with_general_knowledge_stay(self):
        self.save(self.entry("vizinho", scope=["Org", "Geral"]), folder=self.other)
        link = [dict(type="depends", target="kn-vizinho")]
        self.save(self.entry("antes", relations=link))
        self.save(dict(collection="groups", id="top-geral", value=dict(title="Assunto geral", scope=["Org"], members=["kn-vizinho", "kn-antes"])), command="prepare")
        pending = self.cli("pending")
        self.cli("apply", pending["id"], "--approval-hash", pending["approval_hash"])
        self.assertEqual(self.mark()["ligacoes_cortadas"], 1)
        self.save(self.entry("depois", relations=link))
        for name in ("antes", "depois"):
            self.assertEqual(self.cli("show", "kn-" + name)["relations"], link)
        self.save(self.entry("errado", relations=[dict(type="depends", target="kn-inexistente")]), code=1)
        self.assertEqual(self.cli("show", "top-geral")["members"], ["kn-vizinho"])
        path = self.link()
        self.cli("publish")
        self.assertNotIn("kn-antes", self.sent(path))

    def test_general_record_deleted_later_does_not_block_the_project(self):
        self.save(self.entry("vizinho", scope=["Org", "Geral"]), folder=self.other)
        self.mark()
        self.save(self.entry("cita", relations=[dict(type="depends", target="kn-vizinho")]))
        removal = self.save(dict(collection="records", id="kn-vizinho", delete=True), folder=self.other, command="prepare")
        self.cli("apply", removal["id"], "--approval-hash", removal["approval_hash"])
        self.assertEqual(self.record("novo")["status"], "memory_updated")
        self.save(self.entry("errado", relations=[dict(type="depends", target="kn-vizinho")]), code=1)
        self.save(dict(collection="groups", id="kn-novo", value=dict(title="Mesmo id", scope=["Org", "Geral"], members=[])),
                  folder=self.other, command="prepare", code=1)

    def test_case_of_a_private_record_is_never_sent(self):
        path = self.link()
        self.mark()
        self.record("privado")
        script = "import sys; from memory_runtime import cases; print(cases.from_retrieve(sys.argv[1], 'perguntasigilosa do projeto', dict(knowledge=[dict(id='kn-privado')]), []))"
        candidate = subprocess.run([sys.executable, "-c", script, str(self.base)], env=dict(self.env, PYTHONPATH=str(SCRIPTS)),
                                   capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(self.cli("casos-aprovar", candidate)["publicacao"]["status"], "local_only")
        self.cli("publish")
        self.assertNotIn("perguntasigilosa", self.sent(path))

    def test_writing_in_both_bases_at_once_does_not_lock_up(self):
        self.record("x")
        self.mark()
        code = """import sys; sys.path.insert(0, sys.argv[1])
from memory_runtime.core import Vault
entry = dict(title="Título", content="Conteúdo", application="Sempre", scope=["Org", sys.argv[3]], state="hypothesis", kind="knowledge", triggers=["pergunta"])
for turn in range(25):
    vault = Vault(sys.argv[2])
    vault.discard(vault.prepare([dict(collection="records", id="kn-laco", value=entry)], dict(verdict="add", reason="r", utility="u", application="a", evidence_status="e"), "teste")["id"])"""
        busy = [subprocess.Popen([sys.executable, "-c", code, str(SCRIPTS), str(base), project], env=self.env, stderr=subprocess.PIPE)
                for base, project in ((self.base, "Geral"), (self.home / "base-so-neste-pc", "Segredo"))]
        try:
            self.assertEqual([(process.communicate(timeout=60)[1][-300:], process.returncode) for process in busy], [(b"", 0)] * 2)
        finally:
            for process in busy:
                process.kill()

    def test_deleted_id_stays_deleted_and_can_be_used_again(self):
        self.record("some")
        path = self.link()
        self.cli("publish")
        self.mark()
        self.record("nunca")
        self.cli("retorno", "kn-nunca", "--marca", "errado")
        removal = self.save(*(dict(collection="records", id="kn-" + name, delete=True) for name in ("some", "nunca")), command="prepare")
        self.cli("apply", removal["id"], "--approval-hash", removal["approval_hash"])
        self.mark("--desfazer", "--confirmado")
        self.mark()
        self.cli("show", "kn-some", code=1)
        done = subprocess.run([sys.executable, str(SCRIPTS / "yabook_memory.py"), "--root", str(self.base), "clean-done", "--batches", "1", "--actor", "teste"],
                              env=self.env, capture_output=True, text=True, encoding="utf-8", cwd=self.other)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.cli("publish")
        self.assertNotIn("nunca", self.sent(path))
        self.save(self.entry("nunca", scope=["Org", "Geral"], content="Outro assunto"), folder=self.other)
        self.assertEqual(self.cli("show", "kn-nunca")["content"], "Outro assunto")

    def test_undo_needs_confirmation_and_keeps_what_was_private(self):
        self.mark()
        self.record("guardado")
        self.assertIn("--confirmado", json.dumps(self.mark("--desfazer", code=1), ensure_ascii=False))
        self.mark("--desfazer", "--confirmado")
        self.record("liberado")
        path = self.link()
        self.assertEqual(self.cli("publish")["status"], "published")
        text = self.sent(path)
        self.assertIn("Conteúdo liberado", text)
        self.assertNotIn("guardado", text)
        self.assertEqual(self.cli("so-neste-pc")["projetos"], [])


for name in [name for name in dir(Base) if name.startswith("test_")]:  # só a preparação é herdada
    setattr(PrivateProjectTest, name, None)
del Base

if __name__ == "__main__":
    unittest.main()
