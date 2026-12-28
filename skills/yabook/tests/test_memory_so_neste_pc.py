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
