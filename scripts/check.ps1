$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
# Reset verification must keep even synthetic backups outside the repository.
$tempDir = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'RequirementsStudio/test-temp'
New-Item -Force -ItemType Directory $tempDir | Out-Null
$env:TEMP = $tempDir
$env:TMP = $tempDir
$env:GOMAXPROCS = '2'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$env:Path += ';' + [Environment]::GetEnvironmentVariable('Path','User')
# Run the build and speech tests sequentially on the development workstation.
Push-Location frontend
try {
    foreach ($task in 'lint','typecheck','test','build') {
        if ($task -eq "test") { npm.cmd run test -- --no-file-parallelism } else { npm.cmd run $task }
        if ($LASTEXITCODE) { exit $LASTEXITCODE }
    }
} finally { Pop-Location }
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'make-media.ps1')
if ($LASTEXITCODE) { exit $LASTEXITCODE }
& ./.venv/Scripts/python.exe -m pip check
if ($LASTEXITCODE) { exit $LASTEXITCODE }
& ./.venv/Scripts/ruff.exe check backend
if ($LASTEXITCODE) { exit $LASTEXITCODE }
& ./.venv/Scripts/python.exe -m pytest -q -rs -m "not live"
exit $LASTEXITCODE
