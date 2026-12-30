#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-XGC-NonCommercial-1.0
"""Validate the release inventory and stage the exact Gazebo source files."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
NAMES = ('ignition-cmake', 'ignition-math', 'ignition-tools', 'ignition-common',
         'ignition-msgs', 'ignition-transport', 'sdformat', 'ignition-fuel-tools', 'gazebo')
HEX = re.compile(r'[0-9a-f]{64}')
OID = re.compile(r'[0-9a-f]{40}')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def checksum(path):
    require(stat.S_ISREG(path.lstat().st_mode), f'expected a regular file: {path}')
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def unique(pairs):
    doc = dict(pairs)
    require(len(doc) == len(pairs), 'duplicate JSON field')
    return doc


def relative(name):
    path = PurePosixPath(name)
    require(path.parts and not path.is_absolute() and str(path) == name
            and '..' not in path.parts and '.git' not in path.parts
            and not re.search(r'[\\\x00-\x1f\x7f]', name), 'unsafe source path')
    return path


def lock(root=ROOT):
    path = root / 'sources.lock.json'
    require(not path.is_symlink(), 'linked source lock')
    doc = json.loads(path.read_bytes(), object_pairs_hook=unique)
    require(doc['schema'] == 1 and doc['version'] == (root/'VERSION').read_text().strip(),
            'release version mismatch')
    for key, filename in [('archives_sha256', 'sources.txt'), ('dependencies_sha256', 'apt-host.txt')]:
        require(doc[key] == checksum(root/filename), f'inconsistent {filename}')
    components = doc['components']
    require(tuple(row['name'] for row in components) == NAMES, 'invalid component order')
    entries = [line.split() for line in (root/'sources.txt').read_text().splitlines()
               if line.strip() and not line.lstrip().startswith('#')]
    require(len(entries) == len(components), 'missing or extra source entry')
    for row, entry in zip(components, entries):
        n, repo, tag = row['name'], row['repository'], row['tag']
        require(re.fullmatch('gazebosim/[a-z0-9-]+', repo) and
                re.fullmatch('[a-z0-9-]+_[0-9]+[.][0-9]+[.][0-9]+', tag), 'invalid source origin')
        require(entry == [n, row['archive_sha256'],
                          f'https://github.com/{repo}/archive/refs/tags/{tag}.tar.gz'],
                f'archive identity mismatch: {n}')
        require(HEX.fullmatch(row['archive_sha256']) and HEX.fullmatch(row['content_sha256'])
                and OID.fullmatch(row['commit']) and OID.fullmatch(row['tree'])
                and type(row['file_count']) is int and row['file_count'] > 0, f'invalid source pin: {n}')
        files = set()
        for item in row['notices']:
            name = item['path']
            relative(name)
            require(name not in files and HEX.fullmatch(item['sha256']), f'invalid notice: {n}')
            files.add(name)
            keys = {'path', 'sha256'}
            if 'header_bytes' in item:
                require(type(item['header_bytes']) is int and item['header_bytes'] > 0
                        and HEX.fullmatch(item['header_sha256']), 'invalid notice range')
                keys.update({'header_bytes', 'header_sha256'})
            require(keys == set(item), 'unexpected notice fields')
        require('LICENSE' in files, f'missing license: {n}')
    require(components[-1]['tag'] == 'gazebo11_' + doc['version'], 'Gazebo tag/version mismatch')
    return doc


def check_tree(directory, row):
    require(directory.is_dir() and not directory.is_symlink(), f'missing source directory: {row["name"]}')
    entries = []
    for file in directory.rglob('*'):
        if stat.S_ISDIR(file.lstat().st_mode):
            continue
        name = file.relative_to(directory).as_posix()
        relative(name)
        mode = 'x' if file.lstat().st_mode & stat.S_IXUSR else '-'
        entries.append(f'{mode} {checksum(file)} {name}\n')
    require(len(entries) == row['file_count'] and
            sha(''.join(sorted(entries)).encode()) == row['content_sha256'],
            f'source inventory mismatch: {row["name"]}')


def check_sources(source, doc):
    require(source.is_dir() and not source.is_symlink(), 'source directory required')
    require({p.name for p in source.iterdir()} == set(NAMES), 'component set mismatch')
    for row in doc['components']:
        check_tree(source/row['name'], row)


def archive(cache, row):
    require(cache.is_dir() and not cache.is_symlink(), 'cache directory required')
    path = cache / (row['name'] + '.tar.gz')
    require(checksum(path) == row['archive_sha256'], f'archive checksum mismatch: {row["name"]}')
    return path


def unpack_one(path, destination, row):
    top = row['repository'].split('/')[1] + '-' + row['tag']
    destination.mkdir()
    with tarfile.open(path, 'r:gz') as tar:
        require(tar.pax_headers.get('comment') == row['commit'], 'unexpected archive commit')
        for member in tar:
            name = relative(member.name)
            require(name.parts[0] == top, 'unexpected archive root')
            if member.isdir():
                continue
            require(member.isfile() and len(name.parts) > 1, 'invalid archive member')
            target = destination.joinpath(*name.parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as source, target.open('xb') as out:
                shutil.copyfileobj(source, out)
                if member.mode & 0o100:
                    os.fchmod(out.fileno(), 0o755)
    check_tree(destination, row)


def stage(cache, root, doc):
    archives = [(archive(cache, row), row) for row in doc['components']]
    if root.exists() or root.is_symlink():
        check_sources(root, doc)
        return
    root.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as scratch:
        source = Path(scratch)/'src'
        source.mkdir()
        for path, row in archives:
            unpack_one(path, source/row['name'], row)
        source.rename(root)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('action', choices=('check', 'stage', 'verify'))
    cli.add_argument('--cache', type=Path, default=ROOT/'gazebo/cache')
    cli.add_argument('--source-root', type=Path, default=ROOT/'gazebo/src')
    opts = cli.parse_args()
    doc = lock()
    if opts.action == 'stage':
        stage(opts.cache, opts.source_root, doc)
    elif opts.action == 'verify':
        for row in doc['components']:
            archive(opts.cache, row)
        check_sources(opts.source_root, doc)
    print(f'Gazebo {doc["version"]}: {len(NAMES)} components, {opts.action} complete')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, tarfile.TarError) as error:
        print(f'Source check failed: {error}', file=sys.stderr)
        sys.exit(1)
