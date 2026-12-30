# SPDX-License-Identifier: LicenseRef-XGC-NonCommercial-1.0
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  echo 'Use source env.bash' >&2
  exit 1
fi
_xgc_root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
export XGC_GAZEBO_PREFIX="${XGC_GAZEBO_PREFIX:-$_xgc_root/gazebo/usr}"
if [[ ! -x "$XGC_GAZEBO_PREFIX/bin/gzserver" || ! -x "$XGC_GAZEBO_PREFIX/bin/gz" ]]; then
  echo 'Missing Gazebo server tools' >&2
  unset _xgc_root
  return 1
fi
source "$_xgc_root/prefix.sh"
unset _xgc_root
