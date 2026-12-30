#!/usr/bin/env bash
# SPDX-License-Identifier: LicenseRef-XGC-NonCommercial-1.0
# Build Gazebo Classic for the Ubuntu 24.04 Noetic prefix.
set -euo pipefail
umask 022
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
WORK="$ROOT/gazebo"
PREFIX="${XGC_GAZEBO_PREFIX:-$WORK/usr}"
VERSION="$(cat "$ROOT/VERSION")"
LOCK="$ROOT/tools/source_lock.py"

die() { printf '%s\n' "$*" >&2; exit 1; }

platform() {
  [[ "$(. /etc/os-release; printf '%s-%s' "$ID" "$VERSION_ID")" == ubuntu-24.04 ]] ||
    die "Ubuntu 24.04 required"
  case "$(dpkg --print-architecture)" in
    amd64) LIBDIR=lib/x86_64-linux-gnu ;;
    arm64) LIBDIR=lib/aarch64-linux-gnu ;;
    *) die "Expected amd64 or arm64" ;;
  esac
  [[ "$PREFIX" = /* && "$PREFIX" != / && "$PREFIX" != /usr && "$PREFIX" != /usr/* &&
     "$PREFIX" != /opt/ros/noetic && "$PREFIX" != /opt/ros/jazzy* &&
     "$PREFIX" = "$(realpath -m -- "$PREFIX")" && "$PREFIX" != *:* ]] ||
    die "Use a separate absolute Gazebo prefix"
  [[ ! -L "$WORK" ]] || die "Linked workspace refused"
}

deps() {
  (( EUID != 0 )) || die "Run dependencies as an unprivileged user"
  local packages=()
  mapfile -t packages < <(awk '!/^#/ && NF { print $1 }' "$ROOT/apt-host.txt")
  sudo apt-get update
  sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${packages[@]}"
}

fetch() {
  local name hash url cache tmp
  cache="$WORK/cache"
  [[ ! -L "$cache" ]] || die "Linked cache refused"
  mkdir -p "$cache"
  while read -r name hash url; do
    [[ -n "$name" && "${name:0:1}" != '#' ]] || continue
    if [[ -L "$cache/$name.tar.gz" ]]; then
      die "Linked archive refused"
    elif [[ -e "$cache/$name.tar.gz" ]]; then
      [[ "$(sha256sum < "$cache/$name.tar.gz")" = "$hash  -" ]] || die "Invalid cached archive: $name"
      continue
    fi
    tmp="$(mktemp "$cache/.download.XXXXXXXX")"
    if ! wget --no-config --no-hsts --https-only -q --timeout=60 --tries=2 -O "$tmp" "$url" ||
       [[ "$(sha256sum < "$tmp")" != "$hash  -" ]] || ! ln -T "$tmp" "$cache/$name.tar.gz"; then
      rm -f -- "$tmp"
      die "Could not obtain the pinned archive for $name"
    fi
    rm -- "$tmp"
  done < "$ROOT/sources.txt"
  python3 -IB "$LOCK" stage
}

prepare_env() {
  export CMAKE_PREFIX_PATH="$PREFIX${CMAKE_PREFIX_PATH:+:$CMAKE_PREFIX_PATH}"
  export PKG_CONFIG_PATH="$PREFIX/$LIBDIR/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
  export LD_LIBRARY_PATH="$PREFIX/$LIBDIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
}

build_one() {
  local name="$1" jobs="$2" build="$3/$1"
  local args=()
  case "$name" in
    sdformat) args+=(-DUSE_INTERNAL_URDF=ON -DSKIP_PYBIND11=ON) ;;
    ignition-math|ignition-common|ignition-msgs|ignition-transport|ignition-fuel-tools)
      args+=(-DSKIP_PYBIND11=ON) ;;
  esac
  cmake -G 'Unix Makefiles' -S "$WORK/src/$name" -B "$build" \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PREFIX" \
    -DCMAKE_INSTALL_LIBDIR="$LIBDIR" -DCMAKE_PREFIX_PATH="$PREFIX" \
    -DCMAKE_INSTALL_RPATH="$PREFIX/$LIBDIR;$PREFIX/lib" \
    -DCMAKE_INSTALL_RPATH_USE_LINK_PATH=ON \
    -DBUILD_TESTING=OFF -DFETCHCONTENT_FULLY_DISCONNECTED=ON "${args[@]}"
  cmake --build "$build" -j"$jobs"
  if grep -q '^man-gz:' "$build/Makefile"; then
    cmake --build "$build" -j"$jobs" --target man-gz
  fi
  cmake --install "$build"
}

build() {
  local jobs="${GAZEBO_BUILD_JOBS:-2}" host name build
  [[ "$jobs" =~ ^[1-9][0-9]?$ ]] || die "Invalid build job count"
  host="$(nproc)"
  if (( jobs > 16 )); then jobs=16; fi
  if (( jobs > host )); then jobs=$host; fi
  python3 -IB "$LOCK" verify
  mkdir -p "$PREFIX"
  [[ -z "$(find "$PREFIX" -mindepth 1 -maxdepth 1 -print -quit)" ]] || die "Use an empty installation prefix"
  prepare_env
  build="$(mktemp -d "$WORK/build.XXXXXXXX")"
  while read -r name _; do
    [[ -n "$name" && "${name:0:1}" != '#' ]] || continue
    build_one "$name" "$jobs" "$build"
  done < "$ROOT/sources.txt"
}

verify_pc() {
  local pc_dir actual
  pc_dir="$(pkg-config --variable=pcfiledir gazebo)" || die "Gazebo pkg-config metadata missing"
  actual="$(pkg-config --variable=prefix gazebo)" || die "Gazebo pkg-config dependencies missing"
  [[ "$pc_dir" = /* && "$actual" = /* ]] || die "Absolute pkg-config paths required"
  [[ "$(realpath -e -- "$pc_dir/gazebo.pc")" = "$PREFIX/$LIBDIR/pkgconfig/gazebo.pc" ]] ||
    die "Unexpected pkg-config file"
  # Gazebo uses a relocatable prefix relative to the .pc directory.
  [[ "$(realpath -e -- "$actual")" = "$PREFIX" ]] || die "Unexpected pkg-config prefix"
  [[ "$(pkg-config --modversion gazebo)" = "$VERSION" ]] || die "Unexpected pkg-config version"
}

smoke() {
  local reported status=0
  [[ -x "$PREFIX/bin/gzserver" && -x "$PREFIX/bin/gz" ]] || die "Server tools missing"
  [[ -f "$PREFIX/$LIBDIR/libgazebo.so.11" && -f "$PREFIX/$LIBDIR/cmake/gazebo/gazebo-config.cmake" ]] ||
    die "Server library or development files missing"
  prepare_env
  reported="$(timeout 20 "$PREFIX/bin/gzserver" --version 2>&1)" || status=$?
  (( status == 0 || status == 255 )) || die "gzserver version query failed"
  [[ "$reported" == *"version $VERSION"* ]] || die "Incorrect Gazebo version"
  verify_pc
}

main() {
  [[ $# -le 1 ]] || die "Expected one action"
  case "${1:-all}" in
    -h|--help|help) echo "Usage: ./bootstrap.sh [all|deps|fetch|build|verify|smoke|headless]"; return ;;
  esac
  platform
  python3 -IB "$LOCK" check
  case "${1:-all}" in
    all) deps; fetch; build; smoke ;;
    deps) deps ;;
    fetch) fetch ;;
    verify) python3 -IB "$LOCK" verify ;;
    build) build; smoke ;;
    smoke) smoke ;;
    headless)
      python3 -IB -c 'import os, sys; sys.exit(0 if len(os.sched_getaffinity(0)) >= 2 else 1)' ||
        die "The headless transport check requires at least two available CPUs"
      python3 -IB "$ROOT/tools/headless.py" --prefix "$PREFIX"
      ;;
    *) die "Unknown action" ;;
  esac
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi
