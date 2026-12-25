# Run the playground without Docker: make a private virtual environment, install, start. Python 3.11+.
#   powershell -ExecutionPolicy Bypass -File scripts\native-start.ps1 [-Port 8000] [-VenvDir DIR] [-NoBrowser]
# The first run downloads the dependencies from the Python package index.
param([int]$Port = 8000, [string]$VenvDir = "$env:LOCALAPPDATA\DiabetesWorld\venv-0.1.0rc3", [switch]$NoBrowser)
$root = Split-Path -Parent $PSScriptRoot
function Stop-WithMessage($text) { Write-Host $text -ForegroundColor Red; exit 1 }

$client = New-Object System.Net.Sockets.TcpClient
try { $client.Connect('127.0.0.1', $Port); $busy = $true } catch { $busy = $false } finally { $client.Close() }
if ($busy) { Stop-WithMessage "Port $Port is already in use. Run again with another port, e.g. -Port 8080." }

$python = Join-Path $VenvDir 'Scripts\python.exe'
$ready = Join-Path $VenvDir 'installed.ok'
if (-not (Test-Path $ready)) {
    $check = 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'
    $base = $null
    foreach ($c in @(@('py', '-3.11'), @('py', '-3'), @('python'), @('python3'))) {
        if (-not (Get-Command $c[0] -ErrorAction SilentlyContinue)) { continue }
        $rest = @($c | Select-Object -Skip 1)
        & $c[0] @rest -c $check
        if ($LASTEXITCODE -eq 0) { $base = $c; break }
    }
    if (-not $base) { Stop-WithMessage 'Python 3.11 or newer was not found. Install it from python.org and run this again.' }
    Write-Host "Creating a virtual environment in $VenvDir ..."
    $rest = @($base | Select-Object -Skip 1)
    & $base[0] @rest -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'Could not create the virtual environment.' }
    $wheel = Get-ChildItem -Path $root, (Join-Path $root 'dist') -Filter 'diabetesworld-*.whl' -ErrorAction SilentlyContinue | Select-Object -First 1
    $target = $root
    if ($wheel) { $target = $wheel.FullName }
    & $python -m pip install --disable-pip-version-check -c (Join-Path $root 'docker\requirements.in') "$target[playground]"
    if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'Installation failed (see the messages above; the first run needs internet).' }
    Set-Content -Path $ready -Value 'ok' -Encoding ascii
}
$url = "http://127.0.0.1:$Port"
$opener = $null
if (-not $NoBrowser) {
    $opener = Start-Job -ArgumentList $url -ScriptBlock {
        param($u)
        foreach ($i in 1..90) {
            try { Invoke-WebRequest -UseBasicParsing "$u/api/ready" -TimeoutSec 2 | Out-Null; Start-Process $u; break }
            catch { Start-Sleep -Seconds 1 }
        }
    }
}
Write-Host "Starting on $url   (stop with Ctrl+C)" -ForegroundColor Green
try { & $python -m diabetesworld playground --host 127.0.0.1 --port $Port }
finally { if ($opener) { Remove-Job $opener -Force } }
exit $LASTEXITCODE
