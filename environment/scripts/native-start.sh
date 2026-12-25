#!/usr/bin/env sh
# Run the playground without Docker.  Usage: sh scripts/native-start.sh [PORT]   (Python 3.11+, VENV_DIR optional)
# The first run downloads the dependencies from the Python package index.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
port=${1:-8000}
venv=${VENV_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/diabetesworld/venv-0.1.0rc3}
die() { echo "$1" >&2; exit 1; }
if [ ! -f "$venv/installed.ok" ]; then
    base=
    for c in python3.11 python3 python; do
        command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' && { base=$c; break; }
    done
    [ -n "$base" ] || die "Python 3.11 or newer was not found."
    echo "Creating a virtual environment in $venv ..."
    "$base" -m venv "$venv" || die "Could not create the virtual environment (on Debian/Ubuntu install python3-venv)."
    target=$(ls "$root"/diabetesworld-*.whl "$root"/dist/diabetesworld-*.whl 2>/dev/null | head -n 1)
    "$venv/bin/python" -m pip install --disable-pip-version-check -c "$root/docker/requirements.in" "${target:-$root}[playground]" \
        || die "Installation failed (the first run needs internet)."
    : > "$venv/installed.ok"
fi
echo "Starting on http://127.0.0.1:$port   (stop with Ctrl+C)"
exec "$venv/bin/python" -m diabetesworld playground --host 127.0.0.1 --port "$port"
