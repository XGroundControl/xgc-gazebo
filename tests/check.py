# SPDX-License-Identifier: LicenseRef-XGC-NonCommercial-1.0
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tools'))
import source_lock as source
import stage_runtime as runtime
from collect_notices import collect

REAL = '--with-inputs' in sys.argv


class Metadata(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "linux", "Linux CPU affinity")
    def test_single_cpu_refused_before_server_start(self):
        import os
        cpu = min(os.sched_getaffinity(0))
        result = subprocess.run(["taskset", "-c", str(cpu), "./bootstrap.sh", "headless"],
                                cwd=ROOT, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"at least two available CPUs", result.stderr)

    def test_relocatable_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp).resolve() / "valid"
            pc = prefix / "lib/native/pkgconfig"
            alt = prefix.parent / "foreign"
            pc.mkdir(parents=True)
            alt.mkdir()
            def write(folder, value):
                (folder / "gazebo.pc").write_text(
                    "prefix=" + value + "\nName: gazebo\nDescription: Test path\nVersion: 11.15.1\n")

            def check(folder):
                return subprocess.run(
                    ["bash", "-eu", "-c", 'source ./bootstrap.sh; LIBDIR=lib/native; verify_pc'],
                    cwd=ROOT, env={"PATH": "/usr/bin:/bin", "PKG_CONFIG_LIBDIR": str(folder),
                                   "XGC_GAZEBO_PREFIX": str(prefix)}, capture_output=True)

            write(pc, "${pcfiledir}/../../../")
            self.assertEqual(check(pc).returncode, 0)
            write(pc, str(prefix))
            self.assertEqual(check(pc).returncode, 0)
            write(pc, str(alt))
            self.assertNotEqual(check(pc).returncode, 0)
            write(alt, str(prefix))
            self.assertNotEqual(check(alt).returncode, 0)
            (pc / "gazebo.pc").unlink()
            (pc / "gazebo.pc").symlink_to(alt / "gazebo.pc")
            self.assertNotEqual(check(pc).returncode, 0)

    def test_lock(self):
        doc = source.lock()
        self.assertEqual(len(doc['components']), 9)
        self.assertEqual(doc['assets_sha256'], source.checksum(ROOT/'assets.lock.json'))
        self.assertEqual(sum(len(item['notices']) for item in doc['components']), 65)
        self.assertIn('fonts-dejavu-core', (ROOT/'NOTICE').read_text())

    def test_malformed_lock(self):
        with tempfile.TemporaryDirectory() as scratch:
            dest = Path(scratch)
            for name in ('VERSION', 'sources.txt', 'apt-host.txt', 'sources.lock.json'):
                shutil.copyfile(ROOT/name, dest/name)
            lock = dest/'sources.lock.json'
            initial = json.loads(lock.read_bytes())
            for variant in ('swap', 'path', 'notice', 'commit', 'alias'):
                data = json.loads(lock.read_bytes()) if variant == 'swap' else json.loads((ROOT/'sources.lock.json').read_bytes())
                row = data['components'][0]
                if variant == 'swap':
                    data['components'].reverse()
                if variant == 'path':
                    row['notices'][0]['path'] = '../LICENSE'
                if variant == 'notice':
                    row['notices'] = []
                if variant == 'commit':
                    row['commit'] = row['commit'][:8]
                if variant == 'alias':
                    row['repository'] = 'another/project'
                lock.write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    source.lock(dest)
            lock.write_text(json.dumps(initial))
            (dest/'sources.txt').write_text('other\n')
            with self.assertRaises(ValueError):
                source.lock(dest)

    def test_tar_safety(self):
        row = source.lock()['components'][0]
        with tempfile.TemporaryDirectory() as scratch:
            temp = Path(scratch)
            for i, (name, kind, pin) in enumerate([
                ('a/../b', tarfile.REGTYPE, row['commit']),
                ('a', tarfile.SYMTYPE, row['commit']),
                ('a', tarfile.REGTYPE, '0'*40),
            ]):
                file = temp/'fixture.tar.gz'
                with tarfile.open(file, mode='w:gz', pax_headers={'comment':pin}) as archive:
                    obj = tarfile.TarInfo(row['repository'].split('/')[1] + '-' + row['tag'] + '/' + name)
                    obj.type = kind
                    if kind == tarfile.SYMTYPE:
                        obj.linkname = '/dev/null'
                    archive.addfile(obj)
                with self.assertRaises(ValueError):
                    source.unpack_one(file, temp/str(i), row)
            with self.assertRaises(ValueError):
                source.archive(temp, {**row, 'name': 'fixture'})

    def test_prefix(self):
        with tempfile.TemporaryDirectory() as scratch:
            for arch, triplet in [('amd64','x86_64-linux-gnu'), ('arm64','aarch64-linux-gnu')]:
                temp = Path(scratch)/arch/'test prefix'
                (temp/'bin').mkdir(parents=True)
                for cmd in ('gz','gzserver'):
                    (temp/'bin'/cmd).symlink_to('/bin/true')
                wrapper = temp/'bin/dpkg'
                wrapper.write_text('#!/bin/sh\nprintf "%s\\n" ' + arch + '\n')
                wrapper.chmod(0o755)
                code = r'''
set -eu
export XGC_GAZEBO_PREFIX="$1" PATH="$1/bin:$PATH"
. "$2"
first="$PATH|$LD_LIBRARY_PATH|$CMAKE_PREFIX_PATH|$GAZEBO_MODEL_PATH"
. "$2"
test "$first" = "$PATH|$LD_LIBRARY_PATH|$CMAKE_PREFIX_PATH|$GAZEBO_MODEL_PATH"
test "$(command -v gz)" = "$1/bin/gz"
test "$(command -v gzserver)" = "$1/bin/gzserver"
test "$GAZEBO_PLUGIN_PATH" = "$1/lib/$3/gazebo-11/plugins"
test "$GAZEBO_MODEL_DATABASE_URI" = "file://$1/share/gazebo-11/models/"
'''
                for shell in ('bash', 'dash'):
                    subprocess.run([shell,'-c',code,'prefix',temp,ROOT/'prefix.sh',triplet],check=True,
                                   env={'PATH':'/usr/bin:/bin'})

    def test_staging_guard(self):
        with self.assertRaises(ValueError):
            runtime.stage(Path('/opt/ros/noetic/opt/gazebo'), Path('report.json'))
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(OSError):
                runtime.stage(Path(tmp).joinpath(*runtime.SUFFIX), Path(tmp)/'report.json')


@unittest.skipUnless(REAL, 'run with --with-inputs after fetching sources')
class Inputs(unittest.TestCase):
    def test_verified_source(self):
        doc = source.lock()
        for row in doc['components']:
            source.archive(ROOT/'gazebo/cache', row)
        source.check_sources(ROOT/'gazebo/src', doc)

    def test_readonly_collector(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            source_root = ROOT/'gazebo/src'
            out = temp/'notices'
            collect(source_root, out)
            entries = json.loads((out/'sources.json').read_bytes())['components']
            for row in entries:
                for notice in row['notices']:
                    self.assertEqual(source.checksum(out/notice['output']), notice['output_sha256'])
            with self.assertRaises(ValueError):
                collect(source_root, out)
            with self.assertRaises(ValueError):
                collect(source_root, source_root/'notices')
            bad = temp/'untrusted'
            name = entries[0]['name']
            (bad/name).mkdir(parents=True)
            (bad/name/'LICENSE').symlink_to(source_root/name/'LICENSE')
            target = temp/'invalid'
            with self.assertRaises((ValueError,OSError)):
                collect(bad,target)
            self.assertFalse(target.exists())

    def test_resource_policy(self):
        original = ROOT/'gazebo/src/gazebo'
        pins = json.loads((ROOT/'assets.lock.json').read_bytes())
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            out = temp/'staged'
            wrong = dict(pins)
            wrong.pop(runtime.WORLD)
            with self.assertRaises(ValueError):
                runtime.select(original, out, wrong)
            staged = runtime.select(original, out, pins)
            self.assertEqual(len(staged),8)
            self.assertFalse((out/'media/fonts/arial.ttf').exists())
            self.assertEqual((out/runtime.FONT_LINK).readlink(),runtime.FONT)
            self.assertEqual((out/runtime.FONT_DEF).read_text().count('source DejaVuSans.ttf'),2)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--with-inputs', action='store_true')
    parser.parse_args()
    unittest.main(argv=[sys.argv[0]], verbosity=2)
