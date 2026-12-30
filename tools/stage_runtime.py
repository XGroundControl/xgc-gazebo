#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-XGC-NonCommercial-1.0
"""Apply or reverse the headless resource policy on a disposable Debian staging copy."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
from source_lock import ROOT, checksum, lock, require, sha

FONT = Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')
FONT_LINK = 'media/fonts/DejaVuSans.ttf'
FONT_DEF = 'media/fonts/Gazebo.fontdef'
MATERIAL = 'media/materials/scripts/gazebo.material'
WORLD = 'worlds/empty.world'
MODELS = ('sun', 'ground_plane')
KEEP = {WORLD, *(f'models/{model}/{f}' for model in MODELS for f in ('model.config', 'model.sdf'))}
RESOURCE_DIRS = ('media', 'models', 'worlds')
SUFFIX = ('opt', 'ros', 'noetic', 'opt', 'gazebo')
SHARE = Path('share/gazebo-11')


def font_dependency():
    require(FONT.is_file(), 'install fonts-dejavu-core in the build environment')
    status = subprocess.check_output(['dpkg-query', '-W', '-f=${db:Status-Status}', 'fonts-dejavu-core'], text=True)
    listing = subprocess.check_output(['dpkg-query', '-L', 'fonts-dejavu-core'], text=True)
    require(status == 'installed' and str(FONT) in listing.splitlines(), 'system font package missing')


def demand_runtime(prefix):
    def local(path):
        require(path.resolve(strict=True).is_relative_to(prefix.resolve()), 'runtime path outside prefix')
        require(path.is_file() and path.stat().st_size, f'missing runtime input: {path.name}')
    for name in ('gzserver', 'gz'):
        local(prefix/'bin'/name)
        require(os.access(prefix/'bin'/name, os.X_OK), f'not executable: {name}')
    local(prefix/'include/gazebo-11/gazebo/gazebo.hh')
    targets = [prefix/'lib'/triplet for triplet in ('x86_64-linux-gnu', 'aarch64-linux-gnu')
               if (prefix/'lib'/triplet).is_dir()]
    require(len(targets) == 1, 'expected a single architecture')
    lib = targets[0]
    for f in ('libgazebo.so.11', 'cmake/gazebo/gazebo-config.cmake', 'pkgconfig/gazebo.pc'):
        local(lib/f)
    plugins = list((lib/'gazebo-11/plugins').glob('*.so'))
    require(plugins, 'plugins missing')
    for f in plugins:
        local(f)
    return lib.name


def resources(share, staged=False):
    require(share.is_dir() and not share.is_symlink(), 'missing Gazebo share')
    result = {}
    for group in RESOURCE_DIRS:
        directory = share/group
        require(directory.is_dir() and not directory.is_symlink(), 'missing resource directory')
        for p in directory.rglob('*'):
            name = p.relative_to(share).as_posix()
            if stat.S_ISDIR(p.lstat().st_mode):
                continue
            if staged and name == FONT_LINK:
                require(p.is_symlink() and p.readlink() == FONT, 'incorrect system font link')
                result[name] = 'link:' + str(FONT)
            else:
                result[name] = checksum(p)
    return result


def select(src, dst, original):
    doc = lock()
    specs = ROOT/'assets.lock.json'
    require(checksum(specs) == doc['assets_sha256'], 'asset lock mismatch')
    pinned = json.loads(specs.read_bytes())
    for name in KEEP | {FONT_DEF, MATERIAL}:
        require(original.get(name) == pinned[name], f'missing or changed input: {name}')
    # The upstream world uses only these two local models.
    require({v.text for v in ET.parse(src/WORLD).findall('.//uri')} ==
            {'model://' + key for key in MODELS}, 'unexpected world resource')
    for key in MODELS:
        require(ET.parse(src/f'models/{key}/model.config').findtext('sdf') == 'model.sdf',
                'unresolved model config')
    ground = ET.parse(src/'models/ground_plane/model.sdf')
    require(ground.findtext('.//script/uri') == 'file://' + MATERIAL and
            ground.findtext('.//script/name') == 'Gazebo/Grey', 'unresolved ground material')
    for name in KEEP:
        (dst/name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src/name, dst/name)
    # Retain the solid-colour material only. Never reference texture packs.
    match = re.search(r'(?ms)^material Gazebo/Grey\n\{.*?^\}\n', (src/MATERIAL).read_text())
    require(match and 'texture' not in match[0] and match[0].count('{') == match[0].count('}'),
            'missing solid material')
    (dst/MATERIAL).parent.mkdir(parents=True, exist_ok=True)
    (dst/MATERIAL).write_text(match[0])
    font = (src/FONT_DEF).read_text()
    require(re.findall(r'\bsource\s+(\S+)', font) == ['console.ttf', 'arial.ttf'], 'unsupported font map')
    (dst/FONT_DEF).parent.mkdir(parents=True, exist_ok=True)
    (dst/FONT_DEF).write_text(font.replace('console.ttf', FONT.name).replace('arial.ttf', FONT.name))
    (dst/FONT_LINK).symlink_to(FONT)
    targets = resources(dst, staged=True)
    require(set(targets) == KEEP | {FONT_LINK, FONT_DEF, MATERIAL}, 'unexpected output resources')
    return targets


def swap(share, fresh, saved, finish):
    saved.mkdir()
    previous, installed = [], []
    try:
        for name in RESOURCE_DIRS:
            (share/name).rename(saved/name)
            previous.append(name)
            (fresh/name).rename(share/name)
            installed.append(name)
        finish()
    except BaseException:
        for name in reversed(installed):
            (share/name).rename(fresh/name)
        for name in reversed(previous):
            (saved/name).rename(share/name)
        raise


def stage(prefix, report, restore=None):
    prefix = prefix.absolute()
    require(prefix.parts[-5:] == SUFFIX and len(prefix.parts) > 6 and
            prefix.resolve() == prefix and not prefix.is_relative_to('/opt'),
            'expected a disposable package root ending in opt/ros/noetic/opt/gazebo')
    require(not report.resolve().is_relative_to(prefix) and not report.is_symlink(),
            'report must be outside the Gazebo prefix')
    share = prefix/SHARE
    require(share.resolve() == share, 'linked resource tree')
    triplet = demand_runtime(prefix)
    font_dependency()
    with tempfile.TemporaryDirectory(dir=prefix.parent) as scratch:
        temp = Path(scratch)
        fresh = temp/'resources'
        fresh.mkdir()
        if restore is not None:
            require(restore.is_dir() and not restore.resolve().is_relative_to(prefix) and
                    not prefix.is_relative_to(restore.resolve()), 'separate original prefix required')
            proof = json.loads(report.read_bytes())
            original = resources(restore/SHARE)
            require(proof['original'] == original and proof['triplet'] == triplet and
                    resources(share, staged=True) == proof['staged'], 'restore input mismatch')
            for name in RESOURCE_DIRS:
                shutil.copytree(restore/SHARE/name, fresh/name)
            require(original == resources(fresh), 'incomplete restore')
            swap(share, fresh, temp/'old', lambda: require(resources(share) == original, 'restore failed'))
            return
        require(not report.exists(), 'report already exists')
        original = resources(share)
        staged = select(share, fresh, original)
        record = {
            'schema': 1, 'profile': 'headless', 'triplet': triplet,
            'dependency': 'fonts-dejavu-core', 'font': str(FONT),
            'aliases': {'Arial': 'DejaVu Sans', 'Console': 'DejaVu Sans'},
            'scope': 'Empty world, sun and ground plane. No GUI or example asset coverage.',
            'original': original, 'staged': staged,
            'omitted': sorted(set(original) - set(staged)),
            'modified': sorted(k for k in set(staged) & set(original) if staged[k] != original[k]),
        }
        def finish():
            require(resources(share, staged=True) == staged, 'staging readback mismatch')
            require(demand_runtime(prefix) == triplet, 'runtime changed')
            report.parent.mkdir(exist_ok=True, parents=True)
            with report.open('x', encoding='utf-8') as stream:
                json.dump(record, stream, sort_keys=True, indent=2)
                stream.write('\n')
        swap(share, fresh, temp/'old', finish)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prefix', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--restore-from', type=Path, help='unmodified original prefix')
    args = parser.parse_args()
    try:
        stage(args.prefix, args.report, args.restore_from)
    except (OSError, KeyError, TypeError, ValueError, ET.ParseError, subprocess.SubprocessError) as error:
        sys.exit(f'Headless staging failed: {error}')
