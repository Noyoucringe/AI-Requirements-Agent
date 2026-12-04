$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
# Include tools installed after the current desktop session started.
$env:Path += ';' + [Environment]::GetEnvironmentVariable('Path','User')
& ./.venv/Scripts/python.exe -m backend.run
exit $LASTEXITCODE
