#!/usr/bin/env python3
"""Valida o manifesto do VSIX e compara a cópia instalada sem alterá-la."""
import json
import os
import stat
import sys
import zipfile
from pathlib import Path, PurePosixPath

MAX_SIZE = 160 * 1024 * 1024


def inspect(archive):
    with zipfile.ZipFile(archive) as package:
        items = package.infolist()
        names = [item.filename for item in items]
        if len(items) > 10000 or len(names) != len(set(names)) or sum(item.file_size for item in items) > MAX_SIZE:
            raise ValueError('VSIX inseguro')
        for item in items:
            name = item.filename
            if (name.startswith('/') or '\\' in name or ':' in name or '..' in PurePosixPath(name).parts or
                    stat.S_ISLNK(item.external_attr >> 16)):
                raise ValueError('Caminho inseguro no VSIX')
        manifest = package.getinfo('extension/package.json')
        if manifest.file_size > 1024 * 1024:
            raise ValueError('Manifesto excede o limite')
        return json.loads(package.read(manifest).decode('utf-8'))


def matches_installation(archive, installed):
    inspect(archive)
    if Path(installed).is_symlink():
        return False
    root = Path(installed).resolve(strict=True)
    with zipfile.ZipFile(archive) as package:
        expected = {item.filename[len('extension/'):]: item for item in package.infolist()
                    if item.filename.startswith('extension/') and not item.is_dir()}
        if (not expected or 'package.json' not in expected or 'extension.vsixmanifest' not in package.namelist() or
                package.getinfo('extension.vsixmanifest').file_size > 1024 * 1024):
            return False
        observed = set()
        for directory, subdirs, files in os.walk(root, followlinks=False):
            for name in subdirs:
                if (Path(directory) / name).is_symlink():
                    return False
            for name in files:
                file = Path(directory) / name
                if file.is_symlink() or not file.is_file():
                    return False
                relative = file.relative_to(root).as_posix()
                observed.add(relative)
                if relative == '.vsixmanifest':
                    if file.stat().st_size != package.getinfo('extension.vsixmanifest').file_size or file.read_bytes() != package.read('extension.vsixmanifest'):
                        return False
                elif relative not in expected:
                    return False
                elif relative == 'package.json':
                    if file.stat().st_size > 1024 * 1024:
                        return False
                    installed_manifest = json.loads(file.read_text(encoding='utf-8'))
                    installed_manifest.pop('__metadata', None)
                    if installed_manifest != json.loads(package.read(expected[relative]).decode('utf-8')):
                        return False
                elif file.stat().st_size != expected[relative].file_size or file.read_bytes() != package.read(expected[relative]):
                    return False
        return observed == set(expected) | {'.vsixmanifest'}


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'inspect':
        print(json.dumps(inspect(sys.argv[2]), ensure_ascii=False))
    elif len(sys.argv) == 4 and sys.argv[1] == 'match':
        print(json.dumps({'matches': matches_installation(sys.argv[2], sys.argv[3])}))
    else:
        raise SystemExit('Uso: vsix_check.py inspect VSIX | match VSIX INSTALAÇÃO')
