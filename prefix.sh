# SPDX-License-Identifier: LicenseRef-XGC-NonCommercial-1.0
# Source this file from the Noetic shell.
_xgc_gz=${XGC_GAZEBO_PREFIX:-/opt/ros/noetic/opt/gazebo}
if [ ! -x "$_xgc_gz/bin/gzserver" ] || [ ! -x "$_xgc_gz/bin/gz" ]; then
  unset _xgc_gz
  return 0
fi
case "$(dpkg --print-architecture)" in
  amd64) _xgc_gz_lib=$_xgc_gz/lib/x86_64-linux-gnu ;;
  arm64) _xgc_gz_lib=$_xgc_gz/lib/aarch64-linux-gnu ;;
  *) unset _xgc_gz; return 1 ;;
esac
_xgc_prepend() {
  case ":$3:" in
    *":$2:"*) ;;
    *) export "$1=$2${3:+:$3}" ;;
  esac
}
export XGC_GAZEBO_PREFIX="$_xgc_gz"
export GAZEBO_INSTALL_PREFIX="$_xgc_gz"
export GAZEBO_MASTER_URI="${GAZEBO_MASTER_URI:-http://127.0.0.1:11345}"
export GAZEBO_MODEL_DATABASE_URI="${GAZEBO_MODEL_DATABASE_URI:-file://$_xgc_gz/share/gazebo-11/models/}"
_xgc_prepend GAZEBO_RESOURCE_PATH "$_xgc_gz/share/gazebo-11" "${GAZEBO_RESOURCE_PATH-}"
_xgc_prepend GAZEBO_MODEL_PATH "$_xgc_gz/share/gazebo-11/models" "${GAZEBO_MODEL_PATH-}"
_xgc_prepend GAZEBO_PLUGIN_PATH "$_xgc_gz_lib/gazebo-11/plugins" "${GAZEBO_PLUGIN_PATH-}"
if [ -z "${OGRE_RESOURCE_PATH:-}" ] && [ -d "/usr/lib/${_xgc_gz_lib##*/}/OGRE-1.9.0" ]; then
  export OGRE_RESOURCE_PATH="/usr/lib/${_xgc_gz_lib##*/}/OGRE-1.9.0"
fi
_xgc_prepend PATH "$_xgc_gz/bin" "${PATH-}"
_xgc_prepend CMAKE_PREFIX_PATH "$_xgc_gz" "${CMAKE_PREFIX_PATH-}"
_xgc_prepend PKG_CONFIG_PATH "$_xgc_gz_lib/pkgconfig" "${PKG_CONFIG_PATH-}"
_xgc_prepend LD_LIBRARY_PATH "$_xgc_gz_lib" "${LD_LIBRARY_PATH-}"
_xgc_prepend LD_LIBRARY_PATH "$_xgc_gz_lib/gazebo-11/plugins" "${LD_LIBRARY_PATH-}"
unset -f _xgc_prepend
unset _xgc_gz _xgc_gz_lib
