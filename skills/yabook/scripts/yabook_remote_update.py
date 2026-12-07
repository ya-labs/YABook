#!/usr/bin/env python3
"""Atualiza instalações gerenciadas usando um snapshot imutável da main pública."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
from pathlib import Path, PurePosixPath

from plugin_sync import package_files, sync_plugin, validate_package
from memory_runtime.core import read_json, write_json

MAX_ARCHIVE = 80 * 1024 * 1024
MAX_EXPANDED = 160 * 1024 * 1024
ROOTS = ('.codex-plugin', '.claude-plugin', 'hooks', 'assets', 'skills/yabook', 'plugin.json')


def package_digest(root):
    validate_package(root)
    digest = hashlib.sha256()
    for name, data in sorted(package_files(root).items()):
        encoded = name.encode('utf-8')
        digest.update(len(encoded).to_bytes(8, 'big'))
        digest.update(encoded)
        digest.update(len(data).to_bytes(8, 'big'))
        digest.update(data)
    return digest.hexdigest()


def extract_package(archive, destination):
    destination = Path(destination).resolve()
    total = 0
    root = None
    with tarfile.open(archive, 'r:gz') as tar:
        for count, member in enumerate(tar, start=1):
            if count > 10000:
                raise ValueError('Arquivo remoto contém entradas demais')
            name = member.name
            parts = PurePosixPath(name).parts
            if not parts or name.startswith('/') or any(p in ('..', '.') or '\\' in p or ':' in p for p in parts):
                raise ValueError('Caminho inseguro no pacote remoto')
            if root is None:
                root = parts[0]
            if parts[0] != root:
                raise ValueError('Pacote remoto tem múltiplas raízes')
            relative = '/'.join(parts[1:])
            if not any(relative == prefix or relative.startswith(prefix + '/') for prefix in ROOTS):
                continue
            if '__pycache__' in parts or 'tests' in parts or relative.endswith('.pyc'):
                continue
            if member.isdir():
                continue
            if not member.isfile() or member.size < 0:
                raise ValueError('Entrada não regular no pacote remoto')
            total += member.size
            if member.size > 30 * 1024 * 1024 or total > MAX_EXPANDED:
                raise ValueError('Pacote remoto excede o limite')
            target = destination.joinpath(*parts[1:])
            if destination not in target.resolve().parents:
                raise ValueError('Caminho fora do pacote temporário')
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as source, target.open('xb') as output:
                shutil.copyfileobj(source, output, length=1024 * 1024)
    validate_package(destination)


def gh(*args, **kwargs):
    return subprocess.run(['gh', 'api', '--hostname', 'github.com', *args], check=True,
                          timeout=120, stderr=subprocess.PIPE, **kwargs)


def download_archive(revision, output):
    command = ['gh', 'api', '--hostname', 'github.com', 'repos/ya-labs/YABook/tarball/' + revision]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    def stop():
        try:
            if process.poll() is None:
                process.kill()
        except ProcessLookupError:
            pass
    timer = threading.Timer(120, stop)
    timer.daemon = True
    timer.start()
    try:
        total = 0
        while True:
            chunk = process.stdout.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_ARCHIVE:
                raise ValueError('Arquivo remoto excede o limite')
            output.write(chunk)
        if process.wait() != 0:
            raise ValueError('Não foi possível baixar o pacote remoto')
    finally:
        timer.cancel()
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()


def update(home=None, apply=False):
    home = Path(home or Path.home()).expanduser().resolve()
    with tempfile.TemporaryDirectory(prefix='yabook-remote-') as temp:
        revision = gh('repos/ya-labs/YABook/commits/main', '--jq', '.sha', stdout=subprocess.PIPE).stdout.decode('utf-8').strip()
        if not re.fullmatch(r'[0-9a-f]{40}', revision):
            raise ValueError('Revisão remota inválida')
        listing = subprocess.run(['rtk', 'proxy', 'codex', 'plugin', 'list', '--json'], check=True,
                                 capture_output=True, encoding='utf-8', timeout=120)
        entries = json.loads(listing.stdout).get('installed', [])
        entry = next((item for item in entries if item.get('pluginId') == 'yabook@yabook-local'), None)
        if not entry or not entry.get('installed') or not entry.get('enabled'):
            raise ValueError('Plugin gerenciado do Codex ausente ou desativado')
        version = entry.get('version', '')
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]*', version):
            raise ValueError('Versão instalada inválida')
        cache = Path(os.environ.get('CODEX_HOME', home / '.codex')) / 'plugins/cache/yabook-local/yabook' / version
        claude = home / '.local/share/yabook/claude-marketplace/plugins/yabook'
        marker = home / '.local/share/yabook/plugin-sync-state.json'
        if apply and marker.is_file() and not claude.exists():
            try:
                state = read_json(marker)
                if isinstance(state, dict) and state.get('revision') == revision and state.get('digest') == package_digest(cache):
                    return {'revision': revision, 'components': {'codex': {'status': 'synchronized', 'cached': True}}}
            except (OSError, ValueError, KeyError, json.JSONDecodeError):
                pass
        archive = Path(temp) / 'source.tar.gz'
        with archive.open('wb') as output:
            download_archive(revision, output)
        source = Path(temp) / 'source'
        source.mkdir()
        extract_package(archive, source)
        reports = {'codex': sync_plugin(source, cache, home, apply=apply)}
        if claude.exists():
            reports['claude'] = sync_plugin(source, claude, home, apply=apply)
        if apply and all(report.get('status') in ('updated', 'synchronized') and
                         not report.get('registration', '').startswith('pending') for report in reports.values()):
            expected = package_digest(source)
            source_version = read_json(source / '.codex-plugin/plugin.json')['version']
            target = cache.parent / source_version
            if package_digest(target) != expected:
                raise ValueError('Conteúdo instalado não corresponde ao pacote remoto')
            if claude.exists():
                if package_digest(claude) != expected:
                    raise ValueError('Conteúdo Claude não corresponde ao pacote remoto')
            write_json(marker, {'revision': revision, 'digest': expected})
        return {'revision': revision, 'components': reports}


if __name__ == '__main__':
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    print(json.dumps(update(apply=args.apply), ensure_ascii=False))
