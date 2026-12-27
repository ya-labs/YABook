"""Uma recusa só, com tudo o que falta e o modelo para preencher (#1000)."""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from tasks_runtime.commands import validate_task_details  # noqa: E402

PARTIAL = "Trocar a lâmpada da sala.\n\n## Resumo rápido\n\n- **Tarefa** — trocar a lâmpada\n- **Limite** —\n\n## Extra\n\n```\n## não é seção\n```"


def refusal(text):
    try:
        validate_task_details(dict(descricao=text, size=1), required=True)
    except ValueError as error:
        return str(error)
    return ""


def filled(message):
    return re.sub(r"<!--.*?-->", "preenchido", message.split("texto):\n\n", 1)[1])


class MissingTest(unittest.TestCase):
    def test_one_refusal_with_every_field_and_a_model_that_passes(self):
        sections = "## Resumo rápido\n\n## Escopo\n\n## Critérios de aceite\n\n## Informações para IA\n"
        for text in ("", sections, PARTIAL):
            message = refusal(text)
            for name in ("Entrega esperada", "Limite", "Riscos, dependências e pendências"):
                self.assertIn(name, message.split("Modelo para completar")[0] if text else message, repr(text))
            self.assertEqual(refusal(message.split("texto):\n\n", 1)[1]) != "", True, "sem preencher continua recusado")
            self.assertEqual(refusal(filled(message)), "", repr(text))

    def test_what_the_person_wrote_stays_in_place(self):
        model = filled(refusal(PARTIAL))
        summary, scope = model.split("## Escopo")
        self.assertIn("- **Tarefa** — trocar a lâmpada", summary)
        self.assertEqual(summary.count("**Limite**"), 1)
        self.assertIn("Trocar a lâmpada da sala.", scope)
        self.assertIn("## Extra\n\n```\n## não é seção\n```", model)

    def test_a_section_with_only_code_keeps_it_and_lowercase_fields_are_not_doubled(self):
        message = refusal("## Escopo\n\n```md\nexemplo\n```\n\n## Resumo rápido\n\n- **tarefa** —")
        self.assertIn("```md\nexemplo\n```", message)
        self.assertEqual(message.split("texto):\n\n")[1].casefold().count("**tarefa**"), 1)
        self.assertEqual(refusal(filled(message)), "")

    def test_a_long_text_gets_back_only_what_is_missing(self):
        complete = filled(refusal(""))
        long = complete.replace("- preenchido", "- " + "palavra " * 1200, 1).replace("- **Limite** — preenchido\n", "")
        message = refusal(long)
        self.assertLess(len(message), 700)
        self.assertIn("deve ser mantido", message)
        added = message.split("mantido:\n\n")[1].split("\n\n", 1)[1]
        self.assertEqual(refusal(long.replace("## Resumo rápido\n\n", "## Resumo rápido\n\n" + added.replace("<!--", "").replace("-->", "") + "\n")), "")

    def test_nothing_missing_says_nothing(self):
        self.assertEqual(refusal(filled(refusal(""))), "")


if __name__ == "__main__":
    unittest.main()
