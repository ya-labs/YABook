"""Adaptador Claude Code: marketplace local gerenciado e comandos oficiais `claude plugin`."""
import glob
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import python_direto
from memory_runtime.core import read_json, write_json
from plugin_sync import compare, validate_package

MARKETPLACE = "yabook-local"
SELECTOR = "yabook@" + MARKETPLACE
# Estilo copiado para a pasta pessoal leva esta linha; arquivo sem ela é da pessoa e não é tocado.
STYLE_MARK = "# Gerenciado pelo YABook: o sync do plugin substitui este arquivo."
# A extensão do VS Code traz claude.exe no Windows e claude nos demais sistemas.
EXTENSION_BINARY = "claude.exe" if os.name == "nt" else "claude"


def marketplace_root(home):
    return Path(home).expanduser().resolve() / ".local/share/yabook/claude-marketplace"


def owns_destination(installed, home):
    return Path(installed).expanduser().resolve() == marketplace_root(home) / "plugins/yabook"


def inside_cache(installed, home):
    """O cache é do Claude: escrever nele deixa o marketplace antigo (#780)."""
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path(home).expanduser() / ".claude")
    return (base / "plugins/cache").resolve() in Path(installed).expanduser().resolve().parents


def active_folder(runner):
    """Pasta de onde o Claude carrega o plugin: o marketplace (readFromFolder) ou, em versões sem o campo, o cache."""
    try:
        entries = json.loads(runner(["list", "--json"]))
        entry = next(p for p in entries if p.get("id") == SELECTOR)
        return entry.get("readFromFolder") or entry.get("installPath")
    except (OSError, ValueError, TypeError, AttributeError, StopIteration, subprocess.SubprocessError):
        return None  # sem resposta não há o que conferir; o pacote do marketplace já foi validado


def extension_version(path):
    """Versão numérica da pasta da extensão: 2.1.337 vem depois de 2.1.99."""
    match = re.search(r"anthropic\.claude-code-(\d+(?:\.\d+)*)", Path(path).as_posix())
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def find_claude(home=None):
    """Executável no PATH ou o binário da extensão do VS Code (versão mais recente)."""
    found = shutil.which("claude")
    if found:
        return found
    pattern = Path(home or Path.home()).expanduser() / ".vscode/extensions/anthropic.claude-code-*/resources/native-binary"
    candidates = [path for path in glob.glob(str(pattern / EXTENSION_BINARY)) if Path(path).is_file()]
    return max(candidates, key=extension_version) if candidates else None


def run_claude(arguments):
    binary = find_claude()
    if not binary:
        raise FileNotFoundError("Claude Code não encontrado")
    result = subprocess.run([binary, "plugin", *arguments], capture_output=True, text=True, encoding="utf-8", timeout=120,
                            stdin=subprocess.DEVNULL)
    if result.returncode:
        raise ValueError("claude plugin " + " ".join(arguments[:2]) + " falhou: " + (result.stderr or result.stdout)[-300:])
    return result.stdout


def write_marketplace(root):
    manifest = root / ".claude-plugin/marketplace.json"
    if manifest.exists():
        data = read_json(manifest)
        if data.get("name") != MARKETPLACE:
            raise ValueError("Marketplace local pertence a outro instalador")
        return False
    write_json(manifest, {"name": MARKETPLACE, "owner": {"name": "Nícolas Machado Cardoso"},
                          "description": "Marketplace local do plugin YABook (Método YABook e memória própria).",
                          "plugins": [{"name": "yabook", "source": "./plugins/yabook",
                                       "description": "Método YABook e memória própria rastreável para agentes de desenvolvimento."}]})
    return True


def adopt(installed):
    """Instalação feita antes do adaptador: só adota se for pacote YABook válido sem arquivos alheios."""
    from host_directory import MARKER
    if not installed.exists() or (installed / MARKER).exists():
        return False
    validate_package(installed, previous=True)
    write_json(installed / MARKER, dict(manager="yabook-directory-v1"))
    return True


def install_styles(installed, home):
    """Copia os estilos do pacote para ~/.claude/output-styles: o menu do app só lista os nativos e os dessa pasta."""
    target = Path(home).expanduser().resolve() / ".claude/output-styles"
    result = dict(instalados=[], preservados=[])
    for style in sorted((Path(installed) / "output-styles").glob("*.md")):
        text = style.read_text(encoding="utf-8").replace("\r\n", "\n")
        if not text.startswith("---\n"):
            continue
        text = "---\n" + STYLE_MARK + "\n" + text[4:]
        destination = target / style.name
        current = destination.read_text(encoding="utf-8").replace("\r\n", "\n") if destination.is_file() else None
        if current is not None and STYLE_MARK not in current:
            result["preservados"].append(style.name)
        elif current != text:
            target.mkdir(parents=True, exist_ok=True)
            destination.write_text(text, encoding="utf-8", newline="\n")
            result["instalados"].append(style.name)
    return result


def sync_claude(source, installed, home, apply=False, runner=run_claude):
    from host_directory import sync_directory
    root = marketplace_root(home)
    installed = Path(installed).expanduser().resolve()
    if installed != root / "plugins/yabook":
        raise ValueError("Destino não corresponde ao marketplace local YABook do Claude")
    if not apply:
        if not installed.exists():
            return dict(status="not_installed", adapter="claude", path=str(installed))
        return dict(compare(source, installed), adapter="claude")
    created = write_marketplace(root)
    adopted = adopt(installed)
    fresh = not installed.exists()
    report = sync_directory(source, installed, apply=True)
    report.update(adapter="claude", adopted=adopted)
    if report["status"] == "blocked":
        report["restart_required"] = False
        return report
    try:  # a cada sincronização, também com o pacote em dia: o Python pode ter mudado de lugar
        report["python"] = python_direto.apply(installed)
    except OSError as error:
        report["python"] = "erro: " + str(error)[-200:]
    try:
        report["estilos"] = install_styles(installed, home)
    except OSError as error:
        report["estilos"] = dict(erro=str(error)[-200:])
    # Registro no Claude Code pelos comandos oficiais; sem o executável, vale na próxima sessão.
    pending = root / ".registro-pendente"  # o registro que falhou é refeito na próxima sincronização
    try:
        if created or fresh or pending.exists():
            pending.touch()
            runner(["marketplace", "add", str(root)])
            runner(["install", SELECTOR, "--scope", "user"])
            pending.unlink()
            report["registration"] = "installed"
        elif report["status"] != "synchronized":
            runner(["marketplace", "update", MARKETPLACE])
            runner(["update", SELECTOR, "--scope", "user"])
            report["registration"] = "updated"
        active = active_folder(runner)
        if active:
            report["active"] = str(active)
            # `claude plugin update` não renova o cache quando a versão não muda.
            if compare(source, active)["status"] != "synchronized":
                report["registration"] = (
                    "pending: o Claude carrega o plugin de " + str(active) + ", que continua antigo; reinstale com "
                    f"`claude plugin uninstall {SELECTOR} --scope user --keep-data` e "
                    f"`claude plugin install {SELECTOR} --scope user`")
    except FileNotFoundError:
        report["registration"] = "pending: Claude Code não encontrado; o pacote vale em nova sessão"
    report["restart_required"] = report["status"] != "synchronized"
    return report
