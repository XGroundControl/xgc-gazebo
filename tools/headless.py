#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-XGC-NonCommercial-1.0
"""Check local world progress in an isolated builder without network access."""
import argparse
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from source_lock import ROOT, checksum, require
from stage_runtime import KEEP, SHARE, WORLD, demand_runtime
import json


def probe(prefix):
    arch = demand_runtime(prefix)
    library = prefix/'lib'/arch
    root = prefix/SHARE
    assets = json.loads((ROOT/'assets.lock.json').read_bytes())
    for name in KEEP:
        require(checksum(root/name) == assets[name], 'unexpected model or world')
    gz, server = prefix/'bin/gz', prefix/'bin/gzserver'
    with tempfile.TemporaryDirectory() as tmp:
        with socket.socket() as port:
            port.bind(('127.0.0.1', 0))
            address = 'http://127.0.0.1:' + str(port.getsockname()[1])
        env = dict(PATH=f'{prefix}/bin:/usr/bin:/bin', HOME=tmp, TMPDIR=tmp,
                   GAZEBO_IP='127.0.0.1', GAZEBO_MASTER_URI=address,
                   GAZEBO_MODEL_DATABASE_URI=(root/'models').as_uri() + '/',
                   GAZEBO_RESOURCE_PATH=str(root), GAZEBO_MODEL_PATH=str(root/'models'),
                   GAZEBO_PLUGIN_PATH=str(library/'gazebo-11/plugins'),
                   LD_LIBRARY_PATH=f'{library}/gazebo-11/plugins:{library}',
                   IGN_FUEL_CACHE_PATH=str(Path(tmp)/'cache'))
        with (Path(tmp)/'server.log').open('wb') as log:
            proc = subprocess.Popen([server, root/WORLD], cwd=tmp, env=env,
                                    stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                deadline = time.monotonic()+60
                topic = b'/gazebo/default/world_stats'
                while time.monotonic() < deadline and proc.poll() is None:
                    try:
                        response = subprocess.run([gz, 'topic', '-l'], env=env, cwd=tmp,
                                                  capture_output=True, timeout=4)
                    except subprocess.TimeoutExpired:
                        continue
                    if not response.returncode and topic in response.stdout.splitlines():
                        break
                    time.sleep(0.25)
                else:
                    raise ValueError('Gazebo world statistics unavailable')
                try:
                    response = subprocess.run([gz, 'topic', '-e', topic.decode()], cwd=tmp,
                                              capture_output=True, env=env, timeout=6)
                    data = response.stdout
                except subprocess.TimeoutExpired as exc:
                    data = exc.stdout or b''
                values = [int(n) for n in re.findall(rb'\biterations:\s*(\d+)', data)]
                require(proc.poll() is None and len(values) > 1 and values[-1] > values[0],
                        'simulation iterations did not advance')
                print(f'Gazebo world iterations {values[0]} -> {values[-1]}')
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGINT)
                    try:
                        proc.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--prefix', type=Path, required=True)
    args = cli.parse_args()
    try:
        probe(args.prefix.resolve(strict=True))
    except (OSError, ValueError) as err:
        sys.exit(f'Headless check failed: {err}')
