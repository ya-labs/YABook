"""Publica o plugin quando a versão dos manifestos ainda não tem release (#842).

Monta os pacotes no branch `plugins`, que é o marketplace instalado por
`claude plugin marketplace add ya-labs/YABook#plugins`, e cria a release `v<versão>`. A release é a última etapa e
marca a versão como publicada: se algo falhar antes, rodar de novo completa a publicação.

Uso: python3 .github/scripts/publicar_plugin.py [--montar <pasta>]
"""
import argparse
import ast
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "skills/yabook/scripts"))
BRANCH = "plugins"
MARKETPLACE = "ya-labs"
MEMORY = "plugins/yabook-memoria"
# Código comum da memória, copiado da skill yabook na montagem: o Claude Code não lê fora da pasta do plugin.
COMMON = ("memory_runtime", "yabook_memory.py", "background.py", "stdio_utf8.py")
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "tests")
README = """# Plugins do YABook

Branch gerado a cada versão; não edite aqui. O código fica na `main`.

```bash
claude plugin marketplace add ya-labs/YABook#plugins
claude plugin install yabook@ya-labs           # método, Tasks e memória
claude plugin install yabook-memoria@ya-labs   # só a memória
```
"""


def run(*command, cwd=ROOT, check=True):
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, encoding="utf-8")
    if check and result.returncode:
        raise SystemExit("%s falhou: %s" % (" ".join(command[:3]), (result.stderr or result.stdout).strip()[-400:]))
    return result


def version(root=ROOT):
    found = {json.loads((root / path).read_text(encoding="utf-8"))["version"]
             for path in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json")}
    if len(found) != 1:
        raise SystemExit("Manifestos com versões diferentes: " + ", ".join(sorted(found)))
    value = found.pop()
    if not re.fullmatch(r"\d+\.\d+\.\d+", value):
        raise SystemExit("Versão fora do formato X.Y.Z: " + value)
    return value


def missing_imports(folder):
    """Módulos importados pelos scripts que não existem na pasta nem na biblioteca padrão.

    Import dentro de `try` que trata ImportError é opcional (ex.: o Tasks, ausente no plugin da memória)."""
    missing = set()
    for path in folder.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        optional = {id(node) for handler in ast.walk(tree) if isinstance(handler, ast.Try)
                    and any(isinstance(h.type, ast.Name) and h.type.id in ("ImportError", "ModuleNotFoundError")
                            for h in handler.handlers)
                    for statement in handler.body for node in ast.walk(statement)}
        for node in ast.walk(tree):
            if id(node) in optional:
                continue
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module] if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module else []
            for name in (n.split(".")[0] for n in names):
                if name not in sys.stdlib_module_names and not (folder / name).is_dir() \
                        and not (folder / (name + ".py")).is_file():
                    missing.add("%s em %s" % (name, path.relative_to(folder)))
    return sorted(missing)


def build_memory(destination, value, root=ROOT):
    """Plugin só da memória: fontes de `plugins/yabook-memoria` mais o código comum, na versão do yabook."""
    shutil.copytree(root / MEMORY, destination, ignore=IGNORE)
    scripts, common = destination / "skills/memoria/scripts", root / "skills/yabook/scripts"
    for name in COMMON:
        if (common / name).is_dir():
            shutil.copytree(common / name, scripts / name, ignore=IGNORE)
        else:
            shutil.copy2(common / name, scripts / name)
    path = destination / ".claude-plugin/plugin.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    manifest = dict(name=data.pop("name"), version=value, **data)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    missing = missing_imports(scripts)
    if missing:
        raise SystemExit("yabook-memoria importa módulo ausente do pacote: " + ", ".join(missing))
    return destination


def assemble(destination, root=ROOT):
    """Monta em `destination`, já existente, o conteúdo do branch; preserva só o `.git`."""
    from yabook_plugin import build
    for item in destination.iterdir():
        if item.name != ".git":
            shutil.rmtree(item) if item.is_dir() else item.unlink()
    package = build(destination / "plugins/yabook", root)
    manifest = json.loads((package / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    memory = build_memory(destination / MEMORY, manifest["version"], root)
    entries = []
    for folder in (package, memory):
        data = json.loads((folder / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
        entries.append({"name": data["name"], "source": "./" + folder.relative_to(destination).as_posix(),
                        "description": data["description"]})
    (destination / ".claude-plugin").mkdir()
    (destination / ".claude-plugin/marketplace.json").write_text(json.dumps(
        {"name": MARKETPLACE, "owner": {"name": "Nícolas Machado Cardoso"},
         "description": "Plugins do YABook.", "plugins": entries}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    (destination / "README.md").write_text(README, encoding="utf-8")


def push_branch(value, remote, root=ROOT):
    """Um commit por versão no branch; sem diferença, não cria commit."""
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder) / "plugins"
        exists = run("git", "ls-remote", "--heads", remote, BRANCH, cwd=root).stdout.strip()
        run("git", "init", "-q", "-b", BRANCH, str(work), cwd=folder)
        for key in ("user.name", "user.email"):
            run("git", "config", key, run("git", "config", key, cwd=root).stdout.strip(), cwd=work)
        if exists:
            run("git", "fetch", "-q", "--depth", "1", remote, BRANCH, cwd=work)
            run("git", "reset", "-q", "--hard", "FETCH_HEAD", cwd=work)
        assemble(work, root)
        run("git", "add", "--all", "--force", cwd=work)
        if not run("git", "status", "--porcelain", cwd=work).stdout.strip():
            return False
        run("git", "commit", "-q", "-m", "Publicar a versão " + value, cwd=work)
        run("git", "push", "-q", remote, "HEAD:refs/heads/" + BRANCH, cwd=work)
        return True


def previous_tag(value):
    """Última tag do plugin antes desta; as da extensão (`vscode-v`) têm notas próprias."""
    number = lambda tag: tuple(map(int, tag[1:].split(".")))
    tags = [tag for tag in run("git", "tag", "--list", "v*").stdout.split() if re.fullmatch(r"v\d+\.\d+\.\d+", tag)]
    older = [tag for tag in tags if number(tag) < number("v" + value)]
    return max(older, key=number, default=None)


def newer_release(value):
    """Tag de versão mais nova já publicada, ou None."""
    tags = run("gh", "release", "list", "--limit", "50", "--json", "tagName", "--jq", ".[].tagName").stdout.split()
    number = lambda tag: tuple(map(int, tag[1:].split(".")))
    newer = [tag for tag in tags if re.fullmatch(r"v\d+\.\d+\.\d+", tag) and number(tag) > number("v" + value)]
    return max(newer, key=number, default=None)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--montar", metavar="PASTA", help="só monta o conteúdo do branch numa pasta nova, sem publicar")
    args = parser.parse_args(argv)
    value = version()
    if args.montar:
        destination = Path(args.montar).resolve()
        destination.mkdir(parents=True)
        assemble(destination)
        print("Versão %s montada em %s" % (value, destination))
        return 0
    tag = "v" + value
    if run("gh", "release", "view", tag, check=False).returncode == 0:
        print("A versão %s já está publicada." % value)
        return 0
    newer = newer_release(value)
    if newer:  # a suíte de um merge anterior pode terminar depois da de um mais novo (#916)
        print("A versão %s é mais nova e já está publicada; a %s não será publicada." % (newer, value))
        return 0
    changed = push_branch(value, run("git", "remote", "get-url", "origin").stdout.strip())
    older = previous_tag(value)
    notes = ["--generate-notes", "--notes-start-tag", older] if older else [
        "--notes", "Primeira versão publicada pelo branch `plugins`. Veja a instalação em "
                   "`manual/guias/instalacao-plugin-yabook.md`."]
    run("gh", "release", "create", tag, "--target", run("git", "rev-parse", "HEAD").stdout.strip(),
        "--title", "YABook " + value, *notes)
    print("Versão %s publicada; branch %s %s." % (value, BRANCH, "atualizado" if changed else "já estava em dia"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
