# Start the Diabetes World playground in Docker. Windows PowerShell 5.1+, no administrator rights.
#   powershell -ExecutionPolicy Bypass -File scripts\start.ps1 [-Port 8000] [-Build] [-NoBrowser]
param([int]$Port = 8000, [switch]$Build, [switch]$NoBrowser)
$root = Split-Path -Parent $PSScriptRoot
$image = 'diabetesworld:0.1.0rc3'
function Stop-WithMessage($text) { Write-Host $text -ForegroundColor Red; exit 1 }

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Stop-WithMessage 'Docker was not found. Install Docker Desktop, or run scripts\native-start.ps1 (needs Python 3.11+).'
}
docker info | Out-Null
if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'Docker is not running. Start Docker Desktop, wait until it is ready, then run this again.' }

$env:DW_PORT = "$Port"
$compose = @('compose', '-f', (Join-Path $root 'compose.yaml'))
if (-not (docker @compose ps -q --status running)) {
    $client = New-Object System.Net.Sockets.TcpClient
    try { $client.Connect('127.0.0.1', $Port); $busy = $true } catch { $busy = $false } finally { $client.Close() }
    if ($busy) { Stop-WithMessage "Port $Port is already in use. Run again with another port, e.g. -Port 8080." }
}

$mode = @()
if ($Build) { $mode = @('--build') }
elseif (-not (docker images -q $image)) {
    $tar = Get-ChildItem -Path $root -Filter 'diabetesworld-*-image.tar.gz' | Select-Object -First 1
    if ($tar) {
        Write-Host "Loading the image from $($tar.Name) ..."
        docker load -i $tar.FullName
        if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'The image could not be loaded.' }
    } else {
        Write-Host 'Building the image (first run only; needs internet) ...'
        $mode = @('--build')
    }
}
docker @compose up -d --wait --wait-timeout 180 @mode
if ($LASTEXITCODE -ne 0) {
    docker @compose logs --tail 40
    Stop-WithMessage 'The playground did not become healthy. The last log lines are above.'
}
$url = "http://127.0.0.1:$Port"
Write-Host "Diabetes World playground: $url   (stop with scripts\stop.ps1)" -ForegroundColor Green
if (-not $NoBrowser) { Start-Process $url }
