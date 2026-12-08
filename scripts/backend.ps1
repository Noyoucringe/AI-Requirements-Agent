$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
# Include tools installed after the current desktop session started.
$env:Path += ';' + [Environment]::GetEnvironmentVariable('Path','User')
# Conservative defaults; preserve explicit operator overrides.
if (-not $env:OPENBLAS_NUM_THREADS) { $env:OPENBLAS_NUM_THREADS = '1' }
if (-not $env:OMP_NUM_THREADS) { $env:OMP_NUM_THREADS = '1' }
& ./.venv/Scripts/python.exe -m backend.run
exit $LASTEXITCODE
