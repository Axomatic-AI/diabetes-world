# Docker

One image runs the playground and the command line. **Every patient is synthetic. Nothing here is medical advice.**

## Start

From the folder that holds `compose.yaml`:

    docker load -i diabetesworld-0.1.0rc3-image.tar.gz     # only if you received the image file
    docker compose up -d --wait
    # http://127.0.0.1:8000

Without the image file, Compose builds it (needs internet, once). Another port: `DW_PORT=8080 docker compose up -d --wait`.
Stop: `docker compose down` (saved cases stay). Remove saved cases too: `docker compose down -v`.

Helper scripts do the same with checks for Docker and a busy port: `scripts/start.ps1` (Windows), `scripts/start.sh`,
`scripts/stop.ps1`, `scripts/stop.sh`.

## What the image is

| Item | Value |
|---|---|
| Base | `python:3.11-slim`, fixed by digest |
| Packages | Installed from a hash-locked list (numpy, fastapi, uvicorn and their dependencies) |
| User | A non-root user (id 10001) |
| Port | 8000 inside the container; Compose publishes `127.0.0.1:8000` only, so only this computer can connect |
| Data | A volume at `/data` holds saved playground cases (SQLite) |
| Health | `/api/ready` |

Compose also runs the container read-only, with a temporary file system on `/tmp`, all Linux capabilities dropped and `no-new-privileges`.
These and the image's user id are hardening choices of the provided Compose file. The simulator does not need them: it ran with any user id, with a
writable root, without the temporary file system and without a network, and `selfcheck` passed 50 of 50. Saved playground cases need a
writable data directory (`/data` in the image, or `--data-dir`).

## Run commands in the image

    docker run --rm diabetesworld:0.1.0rc3 diabetesworld version
    docker run --rm --network none diabetesworld:0.1.0rc3 diabetesworld selfcheck
    docker run --rm --network none diabetesworld:0.1.0rc3 diabetesworld patients --task management_only

`--network none` shows that nothing needs a network. To use your own scripts, mount a folder:
from the release folder (`examples/` is inside it):
`docker run --rm --network none -v "$PWD/examples":/work -w /work diabetesworld:0.1.0rc3 python 03_full_14_day_simulation.py`.
In Windows PowerShell use `-v "${PWD}\examples:/work"`.

## Build

    docker build -f docker/Dockerfile -t diabetesworld:0.1.0rc3 .

The build needs the network for the base image and the locked packages. The build context is this folder. The result is the same
pinned contents each time, not a byte-identical image. Export an image: `docker save diabetesworld:0.1.0rc3 | gzip > diabetesworld-0.1.0rc3-image.tar.gz`.

## Reproducibility

The pinned Linux container is the reference platform for results ([REPRODUCIBILITY.md](REPRODUCIBILITY.md)).

Problems: [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
