import unittest
from pathlib import Path


REFERENCES = Path(__file__).resolve().parents[1] / "references"


class IssueCreationContractTest(unittest.TestCase):
    def test_creation_checks_identity_project_and_task(self):
        contract = (REFERENCES / "github/issues-projects.md").read_text(encoding="utf-8")
        for requirement in (
            "pessoa que envia as\nmensagens",
            "identidade GitHub confirmada",
            "preserve escolha explícita",
            "Conta\nautenticada não prova identidade",
            "confirme responsável, Project, status e Size",
            "a tarefa pela issue e crie-a se ausente",
            "pendências explícitas",
        ):
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, contract)

    def test_creation_verifies_task_for_any_integration(self):
        issue = (REFERENCES / "artefatos/issue.md").read_text(encoding="utf-8")
        self.assertIn("independentemente da ferramenta", issue)
        self.assertIn("task issue --criar --ref dono/repo#n", issue)
        self.assertIn("reporte falhas como pendências", issue)


if __name__ == "__main__":
    unittest.main()
