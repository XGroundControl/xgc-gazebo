# Gazebo Classic 11.15.1 for Ubuntu 24.04

These build tools target amd64 and arm64. The Noetic package uses a
separate prefix at `/opt/ros/noetic/opt/gazebo`. No library or command
from that prefix is installed in `/usr`.

## Build

Use a clean Ubuntu 24.04 builder with Python 3.12. Install the build
dependencies once. Only the dependency step uses sudo.

~~~sh
./bootstrap.sh deps
./bootstrap.sh fetch
./bootstrap.sh verify
GAZEBO_BUILD_JOBS=2 ./bootstrap.sh build
source env.bash
~~~

The default installation directory is `gazebo/usr`. Set
`XGC_GAZEBO_PREFIX` to an empty absolute directory to override it.
Run `fetch` with network access and `build` without network access.
The build checks every cached archive and extracted file before CMake.
To retry a failed build, choose a fresh empty installation directory.

`sources.txt` lists the archives in build order. `sources.lock.json`
pins Git revisions, archive and source digests, and notice locations.
`assets.lock.json` records upstream asset hashes. See [NOTICE](NOTICE)
for licensing details. The upstream archives retain their original terms.

## Noetic package

The package supports **headless simulation**. It retains the server,
command-line tools, plugins, development headers and libraries. The
resource set contains the empty world, sun, ground plane and solid grey
material. The packaged GUI, examples, animations, textures and audio
are not supported. Do not distribute the raw build prefix as a package.

The Ogre font resource names Arial and Console use system DejaVu Sans.
Their metrics and appearance differ. Install `fonts-dejavu-core` in the
packaging environment and declare it as a runtime dependency.

Collect notices before discarding the extracted source. Apply the
resource policy only to a fresh copy of the installation in a package
root. Keep the complete original prefix for another build or restoration.

~~~sh
doc="$pkg/usr/share/doc/xgc-ros-noetic/gazebo"
prefix="$pkg/opt/ros/noetic/opt/gazebo"
python3 tools/collect_notices.py --source-root gazebo/src --output "$doc"
python3 tools/stage_runtime.py --prefix "$prefix" --report "$doc/runtime-assets.json"
~~~

Include `$doc/copyright` in the main package copyright. The collector
records upstream provenance for all source assets. The staging report
lists what the package actually keeps, replaces and omits. For a local
comparison, repeat the staging command with `--restore-from` followed by
the unmodified build prefix. Restored assets are outside the package scope.

## Checks

~~~sh
python3 -IB tests/check.py
python3 -IB tests/check.py --with-inputs
./bootstrap.sh smoke
./bootstrap.sh headless
~~~

The input tests require `fetch`. The final two commands require an
installation. Run the headless test in a disposable environment with
external networking disabled. It starts only `gzserver` and `gz` from the
prefix and requires simulation iterations to advance. It uses a fresh
home, loopback transport and local models. A user-selected world can
refer to external content, including Fuel. Those downloads are outside
the build lock and the packaged model set.
