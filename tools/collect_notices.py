#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-XGC-NonCommercial-1.0
"""Collect verified upstream notices from the extracted Gazebo build inputs."""
import argparse
import json
from pathlib import Path
import stat
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from source_lock import ROOT, checksum, lock, relative, require, sha


def encoded(doc):
    return (json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False) + '\n').encode()


def inventory(gazebo):
    result = {}
    for tree in ('models', 'worlds', 'media'):
        directory = gazebo / tree
        require(directory.is_dir() and not directory.is_symlink(), 'missing asset directory')
        for f in directory.rglob('*'):
            if stat.S_ISDIR(f.lstat().st_mode) or f.name == 'CMakeLists.txt':
                continue
            name = f.relative_to(gazebo).as_posix()
            relative(name)
            result[name] = checksum(f)
    return result


def notice(source, item):
    name = relative(item['path'])
    file = source
    for part in name.parts:
        file = file / part
        require(not file.is_symlink(), f'linked notice: {name}')
    require(checksum(file) == item['sha256'], f'unexpected notice: {name}')
    data = file.read_bytes()
    require(data.strip() and b'\0' not in data and sha(data) == item['sha256'], f'invalid notice: {name}')
    if 'header_bytes' in item:
        data = data[:item['header_bytes']]
        require(sha(data) == item['header_sha256'], f'header digest mismatch: {name}')
    return data


def collect(source, output):
    doc = lock()
    require(source.is_dir() and not source.is_symlink(), 'invalid source root')
    require(not output.exists() and not output.is_symlink(), 'output already exists')
    require(not output.resolve().is_relative_to(source.resolve()), 'output must be outside the source tree')
    require(not source.resolve().is_relative_to(output.resolve()), 'output cannot contain the source tree')
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        work = Path(scratch) / 'gazebo'
        work.mkdir()
        chunks = ['Gazebo Classic ' + doc['version'] + ' and dependencies\n',
                  'Upstream license texts, author lists and selected file notices follow.',
                  'These notices describe the source distributions. Optional files may be absent from the package.',
                  'Models obtained by users at runtime are outside this inventory.\n']
        summary, entries = [], []
        for row in doc['components']:
            directory = source / row['name']
            require(directory.is_dir() and not directory.is_symlink(), 'missing source component')
            url = f'https://github.com/{row["repository"]}/tree/{row["commit"]}'
            summary.append(f'{row["name"]} {row["tag"]}\n{url}')
            chunks.append(f'\n{row["name"]} {row["tag"]}\n{url}')
            entry = {k:v for k,v in row.items() if k != 'notices'}
            entry['notices'] = []
            for item in row['notices']:
                data = notice(directory, item)
                name = item['path']
                out = work / 'licenses' / row['name'] / (name + ('.notice' if 'header_bytes' in item else ''))
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
                try:
                    text = data.decode('utf-8')
                except UnicodeDecodeError:
                    text = data.decode('latin-1')
                chunks.extend(['\n' + name + '\n', text.rstrip()])
                entry['notices'].append({**item, 'output':out.relative_to(work).as_posix(),
                                         'output_sha256':sha(data)})
            entries.append(entry)
        assets = inventory(source/'gazebo')
        require(sha(encoded(assets)) == doc['assets_sha256'], 'asset inventory mismatch')
        report = {'schema': 1, 'version': doc['version'], 'components': entries,
                  'lock_sha256': checksum(ROOT/'sources.lock.json'), 'assets_sha256': doc['assets_sha256']}
        (work/'assets.json').write_bytes(encoded(assets))
        (work/'sources.json').write_bytes(encoded(report))
        (work/'NOTICE').write_text('Gazebo Classic source inventory\n\n' + '\n\n'.join(summary) +
                                 '\n\nSee copyright and licenses/ for the upstream notices.\n'
                                 'assets.json identifies source assets, including optional examples.\n')
        (work/'copyright').write_text('\n'.join(chunks) + '\n', encoding='utf-8')
        require(not output.exists() and not output.is_symlink(), 'output already exists')
        work.rename(output)
    print(f'Collected {len(entries)} source records and {len(assets)} asset digests')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, default=ROOT/'gazebo/src')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        collect(args.source_root, args.output)
    except (OSError, KeyError, TypeError, ValueError) as error:
        sys.exit(f'Notice collection failed: {error}')
