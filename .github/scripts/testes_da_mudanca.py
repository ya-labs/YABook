"""Escolhe e roda só os testes da parte alterada, antes do PR (#916). A suíte inteira roda no CI, depois do merge.

O teste de um arquivo é o que o importa ou cita pelo nome. Sem nenhum, vale o teste de quem importa o arquivo.
Módulo muito usado (mais de HUB testes) fica com os testes que levam o nome dele; os outros ficam para a suíte.
Arquivo sem teste conhecido aparece na saída, e o comando termina com 3 em vez de passar em silêncio.

Uso: python .github/scripts/testes_da_mudanca.py [--listar] [--base origin/main] [arquivo ...]
"""
import argparse
import ast
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TESTS = "skills/yabook/tests/"
SCRIPTS = ("skills/yabook/scripts/", ".github/scripts/", "apps/vscode/scripts/", "apps/vscode/lib/",
           "plugins/yabook-memoria/skills/memoria/scripts/", TESTS)
GUARD = "test_0_isolamento"  # vem primeiro em cada processo: impede gravar na configuração real
HUB, JOBS = 8, 4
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


def commands(tests, extras):
    """Um processo por arquivo de teste; cada um começa pela proteção da configuração real."""
    names = [Path(test).stem for test in tests]
    found = [([sys.executable, "-m", "unittest", *dict.fromkeys((GUARD, name))], TESTS) for name in names]
    if BUDGET in extras:
        found.append(([sys.executable, "tests/check_context_budget.py", "--verbose"], "skills/yabook"))
    if SCREENS in extras:
        found.append(([sys.executable, "-m", "unittest", "discover", "-s", "."], SCREEN_TESTS))
    if EXTENSION in extras:
        found.append((["node", "apps/vscode/scripts/test.js"], "."))
    return found


def run(command, root=ROOT):
    args, folder = command
    result = subprocess.run(args, cwd=Path(root) / folder, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")
    return result.returncode, result.stdout


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("arquivos", nargs="*", help="arquivos a considerar; padrão: os alterados na branch")
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--listar", action="store_true", help="só mostra a escolha, sem rodar")
    args = parser.parse_args(argv)
    files = [name.replace("\\", "/") for name in args.arquivos] or changed_files(args.base, root)
    tests, extras, unknown, docs, later = plan(files, Selector(root))
    print("%d arquivo(s) alterado(s); %d arquivo(s) de teste escolhido(s)." % (len(files), len(tests)))
    for item in [Path(test).stem for test in tests] + extras:
        print("  - " + item)
    for name, count in later.items():
        print("Só na suíte depois do merge: outros %d testes que usam %s." % (count, name))
    if any(name.startswith(SITE) for name in files) and SCREENS not in extras:
        print("A tela mudou. Para usá-la num navegador, cerca de 1 minuto: python -m unittest discover -s " + SCREEN_TESTS)
    if docs:
        print("Sem teste a rodar (documentação ou teste removido): " + ", ".join(docs))
    failed = 0
    if not args.listar:
        jobs = commands(tests, extras)
        with ThreadPoolExecutor(JOBS) as pool:
            for (command, _), (code, output) in zip(jobs, pool.map(lambda job: run(job, root), jobs)):
                failed += code != 0
                summary = re.search(r"^Ran .*$", output, re.M)
                print("%s: %s%s" % ("FALHOU" if code else "ok", command[-1] if summary else " ".join(command[1:]),
                                    " (%s)" % summary.group() if summary else ""))
                if code:
                    print(output)
    if unknown:
        print("\nATENÇÃO: sem teste conhecido para: %s.\nEscolha e rode um teste à mão, ou diga no PR que não há."
              % ", ".join(unknown))
    return 1 if failed else UNKNOWN if unknown else 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "skills/yabook/scripts"))
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    sys.exit(main())
