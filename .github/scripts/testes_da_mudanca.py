"""Escolhe os testes da parte alterada (#916); quem roda é `testar.py`. A suíte inteira roda no CI, depois do merge.

O teste de um arquivo é o que o importa ou cita pelo nome. Sem nenhum, vale o teste de quem importa o arquivo.
Módulo muito usado (mais de HUB testes) fica com os testes que levam o nome dele; os outros ficam para a suíte.
Arquivo sem teste conhecido volta separado, para o comando avisar em vez de passar em silêncio.
"""
import ast
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TESTS = "skills/yabook/tests/"
SCRIPTS = ("skills/yabook/scripts/", ".github/scripts/", "apps/vscode/scripts/", "apps/vscode/lib/",
           "plugins/yabook-memoria/skills/memoria/scripts/", TESTS)
GUARD = "test_0_isolamento"  # vem primeiro em cada processo: impede gravar na configuração real
HUB = 8
EXTENSION, BUDGET, SCREENS = "extensão do VS Code", "orçamento de contexto", "telas do Tasks no navegador"
SCREEN_TESTS, SITE = TESTS + "telas/", "skills/yabook/scripts/tasks_runtime/site/"
UNKNOWN = 3


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout


def changed_files(base, root=ROOT):
    """Commits da branch, alterações sem commit e arquivos novos; arquivo removido também conta."""
    start = git(root, "merge-base", base, "HEAD").strip()
    return sorted(set(filter(None, (git(root, "diff", "--name-only", "--no-renames", "-z", start)
                                    + git(root, "ls-files", "--others", "--exclude-standard", "-z")).split("\0"))))


def module_name(path):
    """Nome de import de um script (`tasks_runtime.store`), ou None."""
    folder = next((item for item in SCRIPTS if path.startswith(item)), None)
    if not folder or not path.endswith(".py"):
        return None
    return path[len(folder):-3].replace("/", ".").removesuffix(".__init__")


def imports(source, module):
    """Módulos importados, com os relativos resolvidos a partir de `module`."""
    found, package = set(), (module or "").split(".")[:-1]
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = ".".join([*(package if node.level else []), *([node.module] if node.module else [])])
            found.add(base)
            found.update((base + "." if base else "") + alias.name for alias in node.names)
    return found


class Selector:
    def __init__(self, root=ROOT):
        self.sources = {}
        for folder in SCRIPTS:
            for path in sorted((Path(root) / folder).rglob("*.py")):
                name = path.relative_to(root).as_posix()
                source = path.read_text(encoding="utf-8")
                cited = {word.strip(".") for word in re.findall(r"[\w.-]+", source)}  # nomes de arquivo citados
                self.sources[name] = (cited, imports(source, module_name(name)))
        self.tests = [name for name in self.sources if self.is_test(name)]

    @staticmethod
    def is_test(name):
        return re.fullmatch(re.escape(TESTS) + r"test_\w+\.py", name) is not None

    def users(self, name):
        """Arquivos Python que importam ou citam `name`."""
        module = module_name(name)
        label = name.rsplit("/", 1)[-1].lstrip(".")
        return [other for other, (cited, used) in self.sources.items()
                if other != name and (module in used or label in cited)]

    def choose(self, name):
        """Testes de um arquivo e quantos outros o usam mas ficam para a suíte."""
        if self.is_test(name):
            return ([name] if name in self.sources else []), 0
        seen, level = {name}, [name]
        while level:
            users = sorted({user for item in level for user in self.users(item)} - seen)
            tests = [user for user in users if user in self.tests]
            if tests:
                stem = name.rsplit("/", 1)[-1].rsplit(".", 1)[0].removeprefix("yabook_").strip("_")
                named = [test for test in tests if re.search(r"_%s(_|\.py)" % re.escape(stem), test)]
                kept = named if named and len(tests) > HUB else tests
                return kept, len(tests) - len(kept)
            seen.update(users)
            level = users
        return [], 0


def plan(files, selector):
    """Testes, verificações extras, arquivos sem teste conhecido, documentação e os adiados por arquivo."""
    tests, extras, unknown, docs, later = set(), set(), [], [], {}
    for name in files:
        chosen, others = selector.choose(name)
        tests.update(chosen)
        if others:
            later[name] = others
        extra = EXTENSION if name.startswith("apps/vscode/") else \
            SCREENS if name.startswith(SCREEN_TESTS) else \
            BUDGET if name.startswith("skills/yabook/") and name.endswith((".md", "/check_context_budget.py")) else None
        if extra:
            extras.add(extra)
        if chosen or extra:
            continue
        removed_test = selector.is_test(name)
        (docs if removed_test or name.endswith(".md") and not name.startswith(("skills/", "plugins/"))
         else unknown).append(name)
    return sorted(tests), sorted(extras), unknown, docs, later


if __name__ == "__main__":  # endereço antigo do comando
    import testar
    testar.utf8_stdio()
    sys.exit(testar.main())
