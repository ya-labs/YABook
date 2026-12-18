"""Confere se o PR que altera o pacote do plugin ou da extensão sobe a versão (#760).

As pastas de cada pacote vêm do próprio empacotamento. No CI, compara o merge do PR com a main (`HEAD^1`).
Antes do push, com a mudança já em commit: python3 .github/scripts/versao_do_pacote.py --base origin/main
"""
import argparse
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(ROOT / "skills/yabook/scripts")]
import publicar_plugin
from plugin_sync import ROOTS

EXTENSION = "apps/vscode/"


def extension_paths():
    spec = importlib.util.spec_from_file_location("vscode_package", ROOT / EXTENSION / "scripts/package.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return tuple(EXTENSION + name for name in module.INCLUDE if name != "README.md")  # documentação não conta


# nome, caminhos do pacote e manifestos que levam a versão
PACKAGES = (
    ("plugin", (*ROOTS, publicar_plugin.MEMORY), (".claude-plugin/plugin.json", ".codex-plugin/plugin.json")),
    ("extensão do VS Code", extension_paths(), (EXTENSION + "package.json",)),
)


def packaged(name, paths):
    return "tests" not in name.split("/") and any(name == path or name.startswith(path + "/") for path in paths)


def version(ref, manifest, root):
    """Versão em números, para comparar 0.10.0 com 0.9.0; None se o manifesto não existe na referência."""
    shown = publicar_plugin.run("git", "show", "%s:%s" % (ref, manifest), cwd=root, check=False)
    if shown.returncode:
        return None
    value = str(json.loads(shown.stdout).get("version"))
    if not re.fullmatch(r"\d+\.\d+\.\d+", value):
        raise SystemExit("Versão fora do formato X.Y.Z em %s: %s" % (manifest, value))
    return tuple(map(int, value.split(".")))


def check(base, head="HEAD", root=ROOT):
    """Um problema por pacote alterado com manifesto que não subiu em relação à base."""
    names = publicar_plugin.run("git", "diff", "--name-only", "--no-renames", "-z", "%s...%s" % (base, head),
                                cwd=root).stdout.split("\0")
    problems = []
    for package, paths, manifests in PACKAGES:
        changed = [name for name in names if name and packaged(name, paths)]
        if not changed:
            continue
        stale = []
        for manifest in manifests:
            before, after = version(base, manifest, root), version(head, manifest, root)
            if after is None or before is not None and after <= before:
                stale.append("%s (%s)" % (manifest, ".".join(map(str, before)) if before else "ausente"))
        if stale:
            problems.append("O PR altera o pacote (%s), por exemplo %s, sem subir a versão da main em %s."
                            % (package, ", ".join(changed[:3]), " e ".join(stale)))
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="HEAD^1", help="referência da main; padrão: HEAD^1, no merge do PR")
    problems = check(parser.parse_args(argv).base)
    for problem in problems:
        print("::error title=Versão do pacote::%s Correção sobe o patch; função nova sobe o minor." % problem)
    if not problems:
        print("Versão em dia nos pacotes alterados.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
