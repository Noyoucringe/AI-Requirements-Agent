$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
$env:npm_config_cache = Join-Path $root '.studio/npm-cache'
$env:PIP_CACHE_DIR = Join-Path $root '.studio/pip-cache'
if (!(Test-Path '.venv/Scripts/python.exe')) { python -m venv .venv; if ($LASTEXITCODE) { exit $LASTEXITCODE } }
& ./.venv/Scripts/python.exe -m pip install -r backend/requirements.txt -c backend/requirements-windows.lock.txt
if ($LASTEXITCODE) { exit $LASTEXITCODE }
if (!(Test-Path '.env')) { Copy-Item '.env.example' '.env' }
# Local embedding model for retrieval (about 90 MB); without it retrieval is keyword-only.
& ./.venv/Scripts/python.exe -m backend.fetch_embedding_model
if ($LASTEXITCODE) { Write-Warning 'Embedding model not downloaded; retrieval will use keywords only.' }
Push-Location frontend
try { npm.cmd ci; if ($LASTEXITCODE) { exit $LASTEXITCODE } } finally { Pop-Location }
