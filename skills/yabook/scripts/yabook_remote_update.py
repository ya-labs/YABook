#!/usr/bin/env python3
"""Atualiza instalações gerenciadas com a versão publicada: um commit imutável do branch `plugins` (#959).

O branch só recebe commit depois da suíte verde, com o número da versão já calculado nos manifestos.
"""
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

from plugin_sync import PREVIOUS_MANIFEST, ROOTS as PACKAGE_ROOTS, package_files, sync_plugin, validate_package
from memory_runtime.core import read_json, write_json
from repo_identity import ADDRESSES

DOWNLOAD_TIMEOUT = 120
TRANSIENT_ERROR = re.compile(
    r"\b(?:HTTP(?:/\d(?:\.\d)?)?\s+(?:408|429|5\d\d)|timeout|timed out|TLS handshake timeout|"
    r"connection (?:reset|refused|aborted)|temporary failure|unexpected EOF|no such host|"
    r"network is unreachable|broken pipe)\b", re.IGNORECASE)
MAX_ARCHIVE = 80 * 1024 * 1024
MAX_EXPANDED = 160 * 1024 * 1024
# Extrai exatamente o que o empacotamento copia; o manifesto anterior entra só para a validação recusá-lo.
ROOTS = PACKAGE_ROOTS + (PREVIOUS_MANIFEST,)
BRANCH = 'plugins'
PACKAGE = 'plugins/yabook'  # pasta do pacote dentro do branch publicado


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


def extract_package(archive, destination, package=PACKAGE):
    destination = Path(destination).resolve()
    skip = len(PurePosixPath(package).parts) if package else 0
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
            if skip and parts[1:1 + skip] != PurePosixPath(package).parts:
                continue
            inner = parts[1 + skip:]
            relative = '/'.join(inner)
            if not any(relative == prefix or relative.startswith(prefix + '/') for prefix in ROOTS):
                continue
            if '__pycache__' in inner or 'tests' in inner or relative.endswith('.pyc'):
                continue
            if member.isdir():
                continue
            if not member.isfile() or member.size < 0:
                raise ValueError('Entrada não regular no pacote remoto')
            total += member.size
            if member.size > 30 * 1024 * 1024 or total > MAX_EXPANDED:
                raise ValueError('Pacote remoto excede o limite')
            target = destination.joinpath(*inner)
            if destination not in target.resolve().parents:
                raise ValueError('Caminho fora do pacote temporário')
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as source, target.open('xb') as output:
                shutil.copyfileobj(source, output, length=1024 * 1024)
    validate_package(destination)


def gh(*args, **kwargs):
    return subprocess.run(['gh', 'api', '--hostname', 'github.com', *args], check=True,
                          timeout=120, stderr=subprocess.PIPE, **kwargs)


class DownloadError(ValueError):
    def __init__(self, message, *, transient=False):
        super().__init__(message)
        self.transient = transient


def masked(text):
    """Em uma linha, sem endereço nem credencial. Cortar vem depois: o pedaço de uma credencial não seria reconhecido."""
    text = re.sub(r'https?://[^\s"<>]+', '[URL]', text)
    return ' '.join(re.sub(r'\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]+', '[credencial]', text).split())


def download_attempt(command, output):
    with tempfile.TemporaryFile() as stderr:
        env = dict(os.environ)
        env.pop('GH_DEBUG', None)
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=stderr, env=env)
        except OSError as error:
            raise DownloadError(f'Não foi possível executar o GitHub CLI: {error.strerror}') from error
        expired = threading.Event()

        def stop():
            if process.poll() is None:
                expired.set()
                try:
                    process.kill()
                except ProcessLookupError:
                    pass

        timer = threading.Timer(DOWNLOAD_TIMEOUT, stop)
        timer.daemon = True
        timer.start()
        try:
            total = 0
            while chunk := process.stdout.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_ARCHIVE:
                    raise DownloadError('Arquivo remoto excede o limite')
                output.write(chunk)
            code = process.wait()
            if expired.is_set():
                raise DownloadError(f'Download do pacote remoto excedeu {DOWNLOAD_TIMEOUT:g} segundos', transient=True)
            if code:
                stderr.seek(0)
                detail = masked(stderr.read(4096).decode('utf-8', errors='replace'))[:500]
                reason = detail or f'GitHub CLI saiu com código {code}'
                raise DownloadError(f'Não foi possível baixar o pacote remoto: {reason}',
                                    transient=bool(TRANSIENT_ERROR.search(detail)))
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()


def published_revision(version=None):
    """Endereço que responde e o commit publicado, o último ou o da `version`. O outro endereço só entra quando o primeiro não existe (404)."""
    for address in ADDRESSES:
        try:
            if not version:
                answer = gh(f'repos/{address}/commits/{BRANCH}', '--jq', '.sha', stdout=subprocess.PIPE)
                return address, answer.stdout.decode('utf-8').strip()
            answer = gh('--paginate', f'repos/{address}/commits?sha={BRANCH}&per_page=100', '--jq',
                        f'.[] | select(.commit.message == "Publicar a versão {version}") | .sha', stdout=subprocess.PIPE)
            found = answer.stdout.decode('utf-8').split()
            if not found:
                raise ValueError(f'A versão {version} não foi publicada')
            return address, found[0]
        except subprocess.CalledProcessError as error:
            if address == ADDRESSES[-1] or b'HTTP 404' not in (error.stderr or b''):
                raise


def download_archive(revision, output, address=ADDRESSES[0]):
    command = ['gh', 'api', '--hostname', 'github.com', f'repos/{address}/tarball/{revision}']
    try:
        download_attempt(command, output)
    except DownloadError as error:
        if not error.transient:
            raise
        output.seek(0)
        output.truncate()
        try:
            download_attempt(command, output)
        except DownloadError as retry_error:
            raise DownloadError(f'{retry_error} (2 tentativas)') from None


def update(home=None, apply=False, version=None):
    home = Path(home or Path.home()).expanduser().resolve()
    with tempfile.TemporaryDirectory(prefix='yabook-remote-') as temp:
        address, revision = published_revision(version)
        if not re.fullmatch(r'[0-9a-f]{40}', revision):
            raise ValueError('Revisão remota inválida')
        listing = subprocess.run(
            ['rtk', 'proxy', 'codex', 'plugin', 'list', '--marketplace', 'yabook-local', '--json'],
            check=True, capture_output=True, encoding='utf-8', timeout=120,
        )
        entries = json.loads(listing.stdout).get('installed', [])
        entry = next((item for item in entries if item.get('pluginId') == 'yabook@yabook-local'), None)
        if not entry or not entry.get('installed') or not entry.get('enabled'):
            raise ValueError('Plugin gerenciado do Codex ausente ou desativado')
        current = entry.get('version', '')
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]*', current):
            raise ValueError('Versão instalada inválida')
        cache = Path(os.environ.get('CODEX_HOME', home / '.codex')) / 'plugins/cache/yabook-local/yabook' / current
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
            download_archive(revision, output, address)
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
    parser.add_argument('--versao', metavar='X.Y.Z', help='Instala esta versão publicada, para voltar atrás; a próxima atualização traz a mais nova')
    args = parser.parse_args()
    if args.versao and not re.fullmatch(r'\d+\.\d+\.\d+', args.versao):
        parser.error('--versao espera o formato 0.82.5')
    try:
        print(json.dumps(update(apply=args.apply, version=args.versao), ensure_ascii=False))
    except FileNotFoundError as error:
        parser.exit(1, f'Falta neste PC: {error.filename or "um programa da atualização (gh, rtk ou codex)"}\n')
    except subprocess.TimeoutExpired:
        parser.exit(1, 'Um dos programas da atualização não respondeu a tempo\n')
    except subprocess.CalledProcessError as error:
        detail = error.stderr.decode('utf-8', 'replace') if isinstance(error.stderr, bytes) else error.stderr or ''
        parser.exit(1, f'O programa {error.cmd[0]} falhou: {masked(detail)[-250:] or "sem dizer o motivo"}\n')
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f'{error}\n')
