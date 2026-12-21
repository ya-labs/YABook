"""Publica o plugin depois do merge, com a versão calculada a partir da última publicada (#842, #959).

Monta os pacotes no branch `plugins`, que é o marketplace instalado por
`claude plugin marketplace add ya-labs/YABook#plugins`, e cria a release `v<versão>`. O PR não escreve a versão: a
`main` fica em 0.0.0, e o número nasce aqui. A release é a última etapa e marca a versão como publicada: se algo
falhar antes, rodar de novo calcula o mesmo número e completa a publicação.

Uso: python3 .github/scripts/publicar_plugin.py [--simular] [--montar <pasta> [--versao X.Y.Z]]
"""
import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "skills/yabook/scripts"))
from plugin_sync import ROOTS  # noqa: E402

BRANCH = "plugins"
MARKETPLACE = "ya-labs"
MEMORY = "plugins/yabook-memoria"
MANIFESTS = (".claude-plugin/plugin.json", ".codex-plugin/plugin.json")
# Versão fixa dos manifestos na main: o número real só existe no branch `plugins` e na release.
MAIN_VERSION = "0.0.0"
# Pastas que entram nos pacotes publicados; testes não contam.
PACKAGE_PATHS = (*ROOTS, MEMORY)
FEATURE = "feature"
# Código comum da memória, copiado da skill yabook na montagem: o Claude Code não lê fora da pasta do plugin.
COMMON = ("memory_runtime", "yabook_memory.py", "background.py", "stdio_utf8.py")
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "tests")
SEMVER = re.compile(r"\d+\.\d+\.\d+")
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


def number(value):
    return tuple(map(int, value.lstrip("v").split(".")))


def version(root=ROOT):
    """Versão dos manifestos da pasta; na main, 0.0.0."""
    found = {json.loads((root / path).read_text(encoding="utf-8"))["version"] for path in MANIFESTS}
    if len(found) != 1:
        raise SystemExit("Manifestos com versões diferentes: " + ", ".join(sorted(found)))
    value = found.pop()
    if not SEMVER.fullmatch(value):
        raise SystemExit("Versão fora do formato X.Y.Z: " + value)
    return value


def packaged(name):
    return "tests" not in name.split("/") and any(name == path or name.startswith(path + "/") for path in PACKAGE_PATHS)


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


def write_version(path, value):
    data = json.loads(path.read_text(encoding="utf-8"))
    manifest = dict(name=data.pop("name"), version=value, **{k: v for k, v in data.items() if k != "version"})
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_memory(destination, value, root=ROOT):
    """Plugin só da memória: fontes de `plugins/yabook-memoria` mais o código comum, na versão do yabook."""
    shutil.copytree(root / MEMORY, destination, ignore=IGNORE)
    scripts, common = destination / "skills/memoria/scripts", root / "skills/yabook/scripts"
    for name in COMMON:
        if (common / name).is_dir():
            shutil.copytree(common / name, scripts / name, ignore=IGNORE)
        else:
            shutil.copy2(common / name, scripts / name)
    write_version(destination / ".claude-plugin/plugin.json", value)
    missing = missing_imports(scripts)
    if missing:
        raise SystemExit("yabook-memoria importa módulo ausente do pacote: " + ", ".join(missing))
    return destination


def assemble(destination, root=ROOT, value=None):
    """Monta em `destination`, já existente, o conteúdo do branch com a versão `value`; preserva só o `.git`."""
    from yabook_plugin import build
    value = value or version(root)
    for item in destination.iterdir():
        if item.name != ".git":
            shutil.rmtree(item) if item.is_dir() else item.unlink()
    package = build(destination / "plugins/yabook", root)
    for manifest in MANIFESTS:
        write_version(package / manifest, value)
    memory = build_memory(destination / MEMORY, value, root)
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
        assemble(work, root, value)
        run("git", "add", "--all", "--force", cwd=work)
        if not run("git", "status", "--porcelain", cwd=work).stdout.strip():
            return False
        run("git", "commit", "-q", "-m", "Publicar a versão " + value, cwd=work)
        run("git", "push", "-q", remote, "HEAD:refs/heads/" + BRANCH, cwd=work)
        return True


def last_release():
    """Tag da versão do plugin mais alta já publicada; as da extensão (`vscode-v`) ficam de fora."""
    tags = run("gh", "release", "list", "--limit", "100", "--json", "tagName", "--jq", ".[].tagName").stdout.split()
    tags = [tag for tag in tags if re.fullmatch(r"v\d+\.\d+\.\d+", tag)]
    return max(tags, key=number, default=None)


def commit_of(tag, root=ROOT):
    """Commit da main que a tag publicou; busca a tag se o checkout ainda não a tem."""
    run("git", "fetch", "-q", "--force", "origin", "+refs/tags/%s:refs/tags/%s" % (tag, tag), cwd=root, check=False)
    return run("git", "rev-parse", tag + "^{commit}", cwd=root).stdout.strip()


def package_commits(base, head, root=ROOT):
    """Commits da main em `base..head` que alteram o pacote, do mais antigo ao mais novo.

    Só a linha da main: cada commit é um merge ou squash de PR, comparado com o commit anterior da main."""
    commits = run("git", "rev-list", "--reverse", "--first-parent", "%s..%s" % (base, head), cwd=root).stdout.split()
    changed = []
    for sha in commits:
        names = run("git", "diff", "--name-only", "--no-renames", sha + "^", sha, cwd=root).stdout.splitlines()
        if any(packaged(name) for name in names):
            changed.append(sha)
    return changed


def repository():
    return os.environ.get("GITHUB_REPOSITORY") or run(
        "gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner").stdout.strip()


def labels_of(sha, repo):
    """Etiquetas do PR que levou o commit e das issues que ele fecha; commit sem PR não tem etiqueta."""
    found = set()
    prs = run("gh", "api", "repos/%s/commits/%s/pulls" % (repo, sha), "--jq", ".[].number").stdout.split()
    for pr in prs:
        data = json.loads(run("gh", "pr", "view", pr, "-R", repo, "--json", "labels,closingIssuesReferences").stdout)
        found |= {label["name"] for label in data.get("labels", [])}
        for issue in data.get("closingIssuesReferences", []):
            shown = json.loads(run("gh", "issue", "view", issue["url"], "--json", "labels").stdout)
            found |= {label["name"] for label in shown.get("labels", [])}
    return found


def next_version(last, feature):
    major, minor, patch = number(last)
    return "%d.%d.%d" % ((major, minor + 1, 0) if feature else (major, minor, patch + 1))


def plan(root=ROOT, labels=labels_of):
    """O que publicar em HEAD: dict com `acao` (publicar, publicada, mais_nova, sem_mudanca) e o motivo."""
    head = run("git", "rev-parse", "HEAD", cwd=root).stdout.strip()
    last = last_release()
    if not last:
        raise SystemExit("Nenhuma versão do plugin publicada; não há de onde calcular a próxima.")
    base = commit_of(last, root)
    if base == head:
        return dict(acao="publicada", versao=last[1:], motivo="Este commit já foi publicado como %s." % last)
    if run("git", "merge-base", "--is-ancestor", head, base, cwd=root, check=False).returncode == 0:
        # a suíte de um merge anterior pode terminar depois da de um mais novo (#916)
        return dict(acao="mais_nova", versao=last[1:],
                    motivo="A %s já publica um commit mais novo; este não será publicado." % last)
    commits = package_commits(base, head, root)
    if not commits:
        return dict(acao="sem_mudanca", versao=last[1:], motivo="Nada no pacote mudou desde a %s." % last)
    repo = repository() if labels is labels_of else None
    feature = [sha[:7] for sha in commits if FEATURE in labels(sha, repo)]
    value = next_version(last, bool(feature))
    return dict(acao="publicar", versao=value, anterior=last, commits=[sha[:7] for sha in commits],
                feature=feature, motivo="%s -> %s: %d commit(s) no pacote%s." % (
                    last, value, len(commits), ", com função nova em " + ", ".join(feature) if feature else ""))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--montar", metavar="PASTA", help="só monta o conteúdo do branch numa pasta nova, sem publicar")
    parser.add_argument("--versao", help="versão gravada nos manifestos com --montar; padrão: a da main")
    parser.add_argument("--simular", action="store_true", help="só mostra o que seria publicado, sem publicar")
    args = parser.parse_args(argv)
    if args.montar:
        if args.versao and not SEMVER.fullmatch(args.versao):
            raise SystemExit("Versão fora do formato X.Y.Z: " + args.versao)
        destination = Path(args.montar).resolve()
        destination.mkdir(parents=True)
        assemble(destination, value=args.versao)
        print("Versão %s montada em %s" % (args.versao or version(), destination))
        return 0
    decision = plan()
    if args.simular or decision["acao"] != "publicar":
        print(json.dumps(decision, ensure_ascii=False) if args.simular else decision["motivo"])
        return 0
    value, older = decision["versao"], decision["anterior"]
    changed = push_branch(value, run("git", "remote", "get-url", "origin").stdout.strip())
    run("gh", "release", "create", "v" + value, "--target", run("git", "rev-parse", "HEAD").stdout.strip(),
        "--title", "YABook " + value, "--generate-notes", "--notes-start-tag", older)
    print("Versão %s publicada (%s); branch %s %s." % (value, decision["motivo"], BRANCH,
                                                      "atualizado" if changed else "já estava em dia"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
