#!/usr/bin/env sh
# Stop the playground. Saved cases stay in the Docker volume; delete them too with: docker compose down -v
set -eu
cd "$(dirname -- "$0")/.."
exec docker compose down
