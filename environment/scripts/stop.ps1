# Stop the playground. Saved cases stay in the Docker volume; delete them too with: docker compose down -v
$root = Split-Path -Parent $PSScriptRoot
docker compose -f (Join-Path $root 'compose.yaml') down
exit $LASTEXITCODE
