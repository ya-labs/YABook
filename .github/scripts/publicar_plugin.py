"""Publica o plugin quando a versão dos manifestos ainda não tem release (#842).

Monta os pacotes no branch `plugins`, que é o marketplace instalado por
`claude plugin marketplace add ya-labs/YABook#plugins`, e cria a release `v<versão>`. A release é a última etapa e
marca a versão como publicada: se algo falhar antes, rodar de novo completa a publicação.

Uso: python3 .github/scripts/publicar_plugin.py [--montar <pasta>]
"""
import argparse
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
README = """# Plugins do YABook

Branch gerado a cada versão; não edite aqui. O código fica na `main`.

```bash
claude plugin marketplace add ya-labs/YABook#plugins
claude plugin install yabook@ya-labs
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


def assemble(destination, root=ROOT):
    """Monta em `destination`, já existente, o conteúdo do branch; preserva só o `.git`."""
    from yabook_plugin import build
    for item in destination.iterdir():
        if item.name != ".git":
            shutil.rmtree(item) if item.is_dir() else item.unlink()
    package = build(destination / "plugins/yabook", root)
    manifest = json.loads((package / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    entry = {"name": manifest["name"], "source": "./plugins/yabook", "description": manifest["description"]}
    (destination / ".claude-plugin").mkdir()
    (destination / ".claude-plugin/marketplace.json").write_text(json.dumps(
        {"name": MARKETPLACE, "owner": {"name": "YA LABS"},
         "description": "Plugins do Método YA LABS.", "plugins": [entry]}, ensure_ascii=False, indent=2) + "\n",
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
