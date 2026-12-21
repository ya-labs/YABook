import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from memory_runtime.contract import removed_terms, review
from memory_runtime.core import Vault

EVIDENCE = [dict(type="code", ref="fixture", level="static")]


class ContractReviewTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.repo / "regras.md").write_text("Commit exige `$yabook do commit`.\nForce usa `push --force-with-lease`.\n"
                                             "Exemplo: `$yabook do commit` cria o commit.\n", encoding="utf-8")
        self.git("add", "-A"); self.git("-c", "user.name=a", "-c", "user.email=a@x", "commit", "-q", "-m", "base")
        (self.repo / "regras.md").write_text("Commit segue o pedido da pessoa.\nExemplo: `$yabook do commit` cria o commit.\n", encoding="utf-8")
        self.git("-c", "user.name=a", "-c", "user.email=a@x", "commit", "-q", "-am", "muda contrato")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def test_terms_removed_from_contract_point_to_contradicting_records(self):
        terms = removed_terms(self.repo, "HEAD~1")
        self.assertEqual(terms, dict(gone=["push --force-with-lease"], changed=["$yabook do commit"]))
        vault = Vault(Path(self.temp.name) / "v"); vault.bootstrap("demo")
        base = dict(scope=["Org"], kind="knowledge", state="confirmed", evidence=EVIDENCE, application="Aplicar")
        changes = [dict(collection="records", id="OBSOLETO", value=dict(base, title="Commit exige comando",
                        content="Commit ainda exige `$yabook do commit`; force com `push --force-with-lease`.")),
                   dict(collection="records", id="ATUAL", value=dict(base, title="Pedido da pessoa", content="Commit pelo pedido."))]
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        proposal = vault.prepare(changes, assessment, "test"); vault.apply(proposal["id"], proposal["approval_hash"])
        result = review(vault, terms["gone"], terms["changed"])
        self.assertEqual([c["id"] for c in result["candidates"]], ["OBSOLETO"])
        self.assertEqual(result["candidates"][0]["gone"], ["push --force-with-lease"])

    def commit(self, **files):
        for name, content in files.items():
            (self.repo / (name + ".py")).write_text(content, encoding="utf-8")
        self.git("add", "-A"); self.git("-c", "user.name=a", "-c", "user.email=a@x", "commit", "-q", "-m", "código")

    def test_function_removed_from_code_points_to_the_record_and_moved_one_does_not(self):
        self.commit(regras="def free_access(text):\n    return text\n\n\ndef deny(reason):\n    return reason\n\n\n"
                           "def moved_rule():\n    pass\n\n\ndef old_name():\n    pass\n", outro="old_name = None\n")
        self.commit(regras="VALOR = 1\n", outro="old_name = None\n\n\nasync def moved_rule():\n    pass\n")
        terms = removed_terms(self.repo, "HEAD~1")
        self.assertEqual(terms, dict(gone=["free_access", "deny("], changed=["old_name"]))
        vault = Vault(Path(self.temp.name) / "v"); vault.bootstrap("demo")
        base = dict(scope=["Org"], kind="knowledge", evidence=EVIDENCE, application="Aplicar")
        contents = dict(CITA=("confirmed", "A função free_access libera o pedido."),
                        CHAMADA=("confirmed", "A recusa sai de deny(motivo)."),
                        MOVIDA=("confirmed", "A função moved_rule confere a regra."),
                        PARECIDA=("confirmed", "A função free_access_key monta a chave; deny é palavra comum."),
                        SUPERADA=("superseded", "Antes, free_access liberava o pedido."))
        changes = [dict(collection="records", id=key, value=dict(base, title="Registro " + key, state=state, content=content))
                   for key, (state, content) in contents.items()]
        assessment = dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t")
        proposal = vault.prepare(changes, assessment, "test"); vault.apply(proposal["id"], proposal["approval_hash"])
        result = review(vault, terms["gone"], terms["changed"])
        self.assertEqual([c["id"] for c in result["candidates"]], ["CHAMADA", "CITA"])

    def test_code_without_removed_function_adds_no_term(self):
        self.commit(regras="def kept():\n    return 1\n")
        self.commit(regras="def kept():\n    return 2\n")
        self.assertEqual(removed_terms(self.repo, "HEAD~1"), dict(gone=[], changed=[]))


if __name__ == "__main__":
    unittest.main()
