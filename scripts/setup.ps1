$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
$venvPath = Join-Path $projectRoot '.venv'
$cachePath = 'D:\Codex\pip-cache'
$tempPath = 'D:\Codex\temp'

if (-not (Test-Path -LiteralPath (Join-Path $venvPath 'Scripts\python.exe'))) {
    python -m venv $venvPath
}

$env:PIP_CACHE_DIR = $cachePath
$env:TEMP = $tempPath
$env:TMP = $tempPath

$venvPython = Join-Path $venvPath 'Scripts\python.exe'
& $venvPython -m pip install --no-cache-dir -r (Join-Path $projectRoot 'requirements.txt')
Write-Host "Environment ready: $venvPython"
