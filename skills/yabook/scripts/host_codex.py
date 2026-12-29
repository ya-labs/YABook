"""Adaptador Codex: comandos e caminhos específicos isolados do núcleo portátil."""
import json
import os
import re
import subprocess
from pathlib import Path
from memory_runtime.core import read_json, write_json
from plugin_sync import compare, prune, validate_package

def run_host(arguments):
    subprocess.run(["rtk", "proxy", "codex", "plugin", *arguments, "--json"], check=True,
                   capture_output=True, text=True, encoding="utf-8")


VERSION = re.compile(r"\d+(?:\.\d+)+")
ALIAS_LIMIT = 10


def _is_alias(path):
    """Link simbólico ou junção do Windows, que `is_symlink` não reconhece."""
    return path.is_symlink() or (path.exists() and path.resolve() != path.parent.resolve() / path.name)


def version_aliases(installed):
    """Versões cujo caminho uma sessão aberta ainda pode usar: a instalada e os atalhos de syncs anteriores."""
    names = {path.name for path in installed.parent.iterdir() if _is_alias(path)} if installed.parent.is_dir() else set()
    return {name for name in names | {installed.name} if VERSION.fullmatch(name)}


def _link_directory(target, link):
    try:
        os.symlink(target.name, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi  # sem privilégio de link simbólico, a junção serve
        _winapi.CreateJunction(str(target), str(link))


def keep_version_paths(target, names):
    """Aponta os caminhos das versões anteriores para a instalada (#808).

    O host apaga a pasta da versão antiga, e a sessão aberta perderia o hook até reiniciar. O atalho não pode ser
    cópia: o Codex escolhe a pasta real de maior versão como ativa e ignora atalhos.
    Ao voltar de versão, a mais nova fica sem atalho: por ele, a próxima atualização não conseguiria instalá-la.
    """
    kept, failed = [], []
    number = lambda name: [int(part) for part in name.split(".")] if VERSION.fullmatch(name) else [float("inf")]
    recent = sorted((name for name in names if number(name) < number(target.name)), key=number)[-ALIAS_LIMIT:]
    for name in names:
        link = target.with_name(name)
        if number(name) > number(target.name) and _is_alias(link):
            try:
                link.unlink()
            except OSError:
                failed.append(name)
    for name in recent:
        link = target.with_name(name)
        try:
            if _is_alias(link):
                link.unlink()
            _link_directory(target, link)
            kept.append(name)
        except OSError:
            failed.append(name)
    return dict(version_paths=kept, version_paths_failed=failed)


def sync_codex(source, installed, home, apply=False, runner=run_host):
    source, installed, home = map(lambda p: Path(p).expanduser().resolve(), (source, installed, home))
    report = compare(source, installed)
    if not apply or report["status"] == "synchronized":
        return report
    # O CLI usa a casa real. --home é útil para comparação/testes, não para redirecioná-lo.
    if runner is run_host and home != Path.home().resolve():
        raise ValueError("Atualização real exige a casa atual do host")
    registry = home / ".agents/plugins/marketplace.json"
    previous = read_json(registry) if registry.exists() else None
    marketplace = (previous or {}).get("name", "yabook-local")
    was_installed = installed.exists()
    target = installed
    if runner is run_host:
        cache = Path(os.environ.get("CODEX_HOME", str(home / ".codex"))) / "plugins/cache"
        version = json.loads((source / ".codex-plugin/plugin.json").read_text())["version"]
        listing = subprocess.run(
            ["rtk", "proxy", "codex", "plugin", "list", "--marketplace", marketplace, "--json"],
            check=True, capture_output=True, text=True, encoding="utf-8",
        )
        entries = json.loads(listing.stdout).get("installed", [])
        entry = next((p for p in entries if p.get("pluginId") == "yabook@" + marketplace), None)
        if entry and not entry.get("enabled"):
            raise ValueError("Plugin desativado: atualização preserva esse estado e exige habilitação prévia")
        current_version = entry["version"] if entry else version
        if installed != (cache / marketplace / "yabook" / current_version).resolve():
            raise ValueError("Destino não corresponde ao cache YABook do Codex")
        target = (cache / marketplace / "yabook").resolve() / version
    old_entry = next((p for p in (previous or {}).get("plugins", []) if p.get("name") == "yabook"), None)
    old_root = home / old_entry["source"]["path"] if old_entry and old_entry.get("source", {}).get("source") == "local" else None
    if installed.exists() and (old_root is None or not old_root.exists()):
        raise ValueError("Instalação existente sem origem local recuperável; não foi alterada")
    if old_root:
        validate_package(old_root, previous=True)
    from yabook_plugin import register_codex, fingerprint
    expected = fingerprint(source)
    registration = register_codex(home, source=source)
    candidate = Path(registration["path"])
    try:
        validate_package(candidate)
        if fingerprint(candidate) != expected or fingerprint(source) != expected:
            raise ValueError("Origem mudou durante a preparação; instalação preservada")
    except Exception:
        restore_registry(registry, previous, old_entry)
        raise
    selector = "yabook@" + registration["marketplace"]
    touched = False
    aliases = version_aliases(installed)
    try:
        if was_installed:
            touched = True
            if _is_alias(target):  # deixado por uma volta de versão antiga: a instalação cairia na pasta para onde ele aponta
                target.unlink()  # antes do `remove`: sem o destino, a junção do Windows não é mais reconhecida
            runner(["remove", selector])
        touched = True
        runner(["add", selector])
        final = compare(candidate, target)
        if final["status"] != "synchronized":
            raise ValueError("Host não instalou o pacote esperado")
    except Exception as error:
        restore_registry(registry, previous, old_entry)
        if touched and old_entry and was_installed:
            try:
                if target.exists() or installed.exists():
                    runner(["remove", selector])
                runner(["add", selector])
                if compare(old_root, installed, previous=True)["status"] != "synchronized":
                    raise ValueError("Pacote anterior não foi recuperado")
                keep_version_paths(installed, aliases)
            except Exception as rollback_error:
                raise RuntimeError("Atualização falhou e recuperação pelo host falhou; origem anterior preservada") from rollback_error
        raise RuntimeError("Atualização falhou; origem anterior restaurada" if old_entry else
                           "Instalação falhou; registro anterior restaurado") from error
    report = dict(status="updated", package=str(candidate), fingerprint=expected,
                  restart_required=True, comparison=final,
                  hook_review_notice=("Esta atualização pode exigir nova revisão dos hooks. "
                                      "Confira Configurações > Hooks no Desktop ou /hooks no CLI."))
    report.update(keep_version_paths(target, aliases))
    # Mantém o pacote ativo e o anterior imediato, usado na recuperação; os demais saem.
    keep = {candidate.name} | ({old_root.name} if old_root else set())
    report.update(prune(candidate.parent, keep, lambda name: re.fullmatch(r"[0-9a-f]{16}", name)))
    return report


def restore_registry(registry, previous, old_entry):
    current = read_json(registry)
    current["plugins"] = [p for p in current["plugins"] if p.get("name") != "yabook"]
    if old_entry:
        current["plugins"].append(old_entry)
    if previous is None and not current["plugins"]:
        registry.unlink()
    else:
        write_json(registry, current)

def register_codex(home, remove=False, source=None):
    from yabook_plugin import build, fingerprint
    home = Path(home).expanduser().resolve()
    registry = home / ".agents/plugins/marketplace.json"
    data = read_json(registry) if registry.exists() else dict(name="yabook-local",interface=dict(displayName="YABook local"),plugins=[])
    if not isinstance(data.get("plugins"), list) or not isinstance(data.get("name"), str):
        raise ValueError("Marketplace existente tem formato incompatível")
    existing = next((p for p in data["plugins"] if p.get("name") == "yabook"), None)
    if existing and not (existing.get("source", {}).get("source") == "local" and
                         existing["source"].get("path", "").startswith("./.local/share/yabook/plugins/")):
        raise ValueError("Entrada yabook existente não pertence a este instalador")
    if remove:
        if existing:
            data["plugins"].remove(existing); write_json(registry, data)
        return dict(status="unregistered",preserved="pacotes, configuração do host e memória")
    root = Path(source).resolve() if source else Path(__file__).resolve().parents[3]
    relative = ".local/share/yabook/plugins/" + fingerprint(root)
    destination = home / relative
    if destination.exists():
        if fingerprint(destination) != fingerprint(root): raise ValueError("Pacote instalado foi alterado")
    else: build(destination, source=root)
    entry = dict(name="yabook",source=dict(source="local",path="./"+relative),
                 policy=dict(installation="AVAILABLE",authentication="ON_INSTALL"),category="Productivity")
    if existing: data["plugins"][data["plugins"].index(existing)] = entry
    else: data["plugins"].append(entry)
    write_json(registry, data)
    return dict(status="registered",path=str(destination),marketplace=data["name"],
                enable=f'[plugins."yabook@{data["name"]}"]\nenabled = true')



def owns_destination(installed, home):
    cache = Path(os.environ.get("CODEX_HOME", str(Path(home).expanduser() / ".codex"))) / "plugins/cache"
    return cache.resolve() in Path(installed).expanduser().resolve().parents
