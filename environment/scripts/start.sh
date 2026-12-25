#!/usr/bin/env sh
# Start the Diabetes World playground in Docker.  Usage: sh scripts/start.sh [PORT]   (BUILD=1 forces a rebuild)
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
port=${1:-8000}
image=diabetesworld:0.1.0rc3
die() { echo "$1" >&2; exit 1; }
command -v docker >/dev/null 2>&1 || die "Docker was not found. Install it, or run scripts/native-start.sh (needs Python 3.11+)."
docker info >/dev/null 2>&1 || die "Docker is not running (or this user may not use it). Start Docker and try again."
export DW_PORT="$port"
cd "$root"
if [ -z "$(docker compose ps -q --status running)" ] && command -v curl >/dev/null 2>&1; then
    rc=0; curl -s -o /dev/null --max-time 2 "http://127.0.0.1:$port/" || rc=$?
    case $rc in 0|1|52|56) die "Port $port is already in use. Run again with another port: sh scripts/start.sh 8080" ;; esac   # something answered on this port
fi
mode=
if [ "${BUILD:-}" = 1 ]; then
    mode=--build
elif [ -z "$(docker images -q "$image")" ]; then
    tar=$(ls diabetesworld-*-image.tar.gz 2>/dev/null | head -n 1)
    if [ -n "$tar" ]; then echo "Loading the image from $tar ..."; docker load -i "$tar"
    else echo "Building the image (first run only; needs internet) ..."; mode=--build; fi
fi
docker compose up -d --wait --wait-timeout 180 $mode || { docker compose logs --tail 40; die "The playground did not become healthy."; }
echo "Diabetes World playground: http://127.0.0.1:$port   (stop with: sh scripts/stop.sh)"
