"""O guia de telas não tem link quebrado nem arquivo solto, e leva a licença do texto adaptado (#1050)."""
import hashlib
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "skills/yabook/scripts"))
from plugin_sync import comparable, package_files  # noqa: E402

REFERENCES = ROOT / "skills/yabook/references"
LICENSE = "LICENSE-impeccable.txt"
OFFICIAL = "02bb8c3b4e70190e3986c0404ad2fd8d639b4f534252d82379cc1b502b6d1812"  # LICENSE do projeto original, em LF
CHANGED = "<!-- Adaptado da skill Impeccable (Apache 2.0) e modificado pela YA LABS. Ver %sNOTICE.md. -->"


def digest(path):
    return hashlib.sha256(comparable(path.read_bytes())).hexdigest()


def problems(references):
    """Um texto por defeito do guia em `references`."""
    index, folder = references / "design.md", references / "design"
    pages, cited, found = [index, *sorted(folder.glob("*.md"))], set(), []
    for page in pages:
        text = page.read_text(encoding="utf-8")
        for target in re.findall(r"\]\(([^)\s]+)\)", text):
            if "://" in target or target.startswith("#"):
                continue
            path = (page.parent / target.split("#")[0]).resolve()
            if not path.is_file():
                found.append("link quebrado: %s em %s" % (target, page.name))
            elif page.name in (index.name, "NOTICE.md"):  # citado só por outra peça não aparece para quem lê o índice
                cited.add(path)
        if page.name != "NOTICE.md" and text.splitlines()[0] != CHANGED % ("design/" if page == index else ""):
            found.append("sem a linha de alteração: " + page.name)
    found += ["fora do índice e do aviso: " + path.name for path in sorted(folder.rglob("*"))
              if path.is_file() and path.resolve() not in cited]
    if digest(folder / LICENSE) != OFFICIAL:
        found.append("licença diferente da oficial")
    return found


class GuiaDeTelasTest(unittest.TestCase):
    def test_guia_completo(self):
        self.assertEqual([], problems(REFERENCES))

    def test_skill_e_dev_levam_ao_guia(self):
        self.assertIn("[telas](references/design.md)", (REFERENCES.parent / "SKILL.md").read_text(encoding="utf-8"))
        self.assertIn("[telas](design.md)", (REFERENCES / "dev.md").read_text(encoding="utf-8"))

    def test_pacote_do_claude_e_do_codex_leva_o_guia_e_a_licenca(self):
        packed = package_files(ROOT)  # os dois hosts recebem esta mesma lista
        for path in (REFERENCES / "design.md", *(REFERENCES / "design").iterdir()):
            self.assertIn(path.relative_to(ROOT).as_posix(), packed)

    def test_acusa_cada_defeito(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp)
            shutil.copytree(REFERENCES / "design", copy / "design")
            for name in ("design.md", "memory.md"):
                shutil.copy2(REFERENCES / name, copy / name)
            self.assertEqual([], problems(copy))
            (copy / "design/solta.md").write_text("# Solta\n", encoding="utf-8")
            (copy / "design/espaco.md").unlink()
            with (copy / "design" / LICENSE).open("a", encoding="utf-8") as file:
                file.write("a mais\n")
            self.assertEqual(["link quebrado: design/espaco.md em design.md", "sem a linha de alteração: solta.md",
                              "fora do índice e do aviso: solta.md", "licença diferente da oficial"], problems(copy))


if __name__ == "__main__":
    unittest.main()
