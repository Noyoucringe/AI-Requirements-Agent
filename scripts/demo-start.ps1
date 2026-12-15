<#
.SYNOPSIS
  Start Requirements Studio for a remote demonstration through a forwarded HTTPS address.

.DESCRIPTION
  Architecture: browser -> forwarded HTTPS URL -> web gateway on 127.0.0.1:<GatewayPort>
  -> same-origin /api -> private backend on 127.0.0.1:<BackendPort> -> MongoDB on 127.0.0.1:27017.
  Forward ONLY the gateway port. Never forward the backend port or MongoDB.

  Demonstration mode is on only for the processes this script starts. Nothing is written to .env.
  The standard scripts (backend.ps1, frontend.ps1) are unchanged and still work on localhost.

.PARAMETER PublicUrl
  The exact forwarded address, for example https://abc123-5173.inc1.devtunnels.ms (host only,
  no path, no wildcard). Copy it from the VS Code Ports panel.

.PARAMETER RegistrationAllowlist
  Comma-separated approved email addresses or domains that may register through Google.
  Required: registration is never left open to everyone during a demonstration.
#>
param(
  [Parameter(Mandatory = $true)][string]$PublicUrl,
  [Parameter(Mandatory = $true)][string]$RegistrationAllowlist,
  [int]$GatewayPort = 5173,
  [int]$BackendPort = 8000,
  [string]$Database = '',
  [string]$MongoUri = '',
  [switch]$SkipBuild
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
$stateDir = Join-Path $root '.studio\demo'
New-Item -Force -ItemType Directory $stateDir | Out-Null
$pidFile = Join-Path $stateDir 'processes.json'

function Fail($message) { Write-Host "ERROR: $message" -ForegroundColor Red; exit 1 }

# 1. The address must be one exact HTTPS host.
$uri = $null
if (-not [Uri]::TryCreate($PublicUrl.Trim(), [UriKind]::Absolute, [ref]$uri) -or $uri.Scheme -ne 'https') { Fail 'PublicUrl must be an https address.' }
if ($uri.AbsolutePath -ne '/' -or $uri.Query -or $uri.Fragment -or $uri.UserInfo -or -not $uri.IsDefaultPort) { Fail 'PublicUrl must be only https://<host> (no path, port or credentials).' }
if ($uri.Host -match '[*,\s]' -or $uri.Host -in @('localhost', '127.0.0.1', '::1')) { Fail 'PublicUrl must be the forwarded address, not a wildcard or a loopback name.' }
$origin = 'https://' + $uri.Host.ToLowerInvariant()
if ($RegistrationAllowlist -match '[*]' -or -not $RegistrationAllowlist.Trim()) { Fail 'RegistrationAllowlist must list approved addresses or domains (no wildcard).' }

# 2. Prerequisites. Stop the standard dev servers first if they use the same ports.
if (Test-Path $pidFile) { Fail 'A demonstration is already recorded. Run scripts\demo-stop.ps1 first.' }
$mongoHost = '127.0.0.1'; $mongoPort = 27017
if ($MongoUri -match '^mongodb://([^:/]+):(\d+)') { $mongoHost = $Matches[1]; $mongoPort = [int]$Matches[2] }
if ($mongoHost -notin @('127.0.0.1', 'localhost')) { Fail 'MongoDB must be a local instance on loopback.' }
if (-not (Test-NetConnection -ComputerName 127.0.0.1 -Port $mongoPort -InformationLevel Quiet -WarningAction SilentlyContinue)) { Fail "MongoDB is not running on 127.0.0.1:$mongoPort. Start it first; this script does not." }
foreach ($port in $BackendPort, $GatewayPort) {
  $busy = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
  if ($busy) {
    $owner = ($busy | Select-Object -First 1).OwningProcess
    $name = (Get-Process -Id $owner -ErrorAction SilentlyContinue).ProcessName
    Fail "Port $port is already in use by process $owner ($name). Close that program (for example the standard dev server terminal) and try again. Nothing was stopped."
  }
}
if (-not (Test-Path (Join-Path $root 'frontend\.env.local'))) { Fail 'frontend\.env.local (public Firebase web configuration) is missing. See docs/FIREBASE_AUTHENTICATION.md.' }

# 3. Build the client that the gateway serves.
if (-not $SkipBuild) {
  Push-Location frontend
  try { npm.cmd run build; if ($LASTEXITCODE) { Fail 'The frontend build failed.' } } finally { Pop-Location }
}
if (-not (Test-Path (Join-Path $root 'frontend\dist\index.html'))) { Fail 'frontend\dist is missing. Run without -SkipBuild.' }

# 4. Demonstration settings exist only in the environment of the processes started below.
$env:DEMO_MODE_ENABLED = 'true'
$env:DEMO_PUBLIC_ORIGIN = $origin
$env:DEMO_ALLOWED_HOST = $uri.Host.ToLowerInvariant()
$env:AUTH_GOOGLE_SELF_REGISTRATION_ENABLED = 'true'
$env:AUTH_REGISTRATION_ALLOWLIST = $RegistrationAllowlist.Trim()
$env:BACKEND_PORT = "$BackendPort"
$env:GATEWAY_PORT = "$GatewayPort"
$env:CORS_ORIGINS = "http://localhost:$GatewayPort,http://127.0.0.1:$GatewayPort"
if ($Database) { $env:MONGODB_DATABASE = $Database }
if ($MongoUri) { $env:MONGODB_URI = $MongoUri }
if (-not $env:OPENBLAS_NUM_THREADS) { $env:OPENBLAS_NUM_THREADS = '1' }
if (-not $env:OMP_NUM_THREADS) { $env:OMP_NUM_THREADS = '1' }
$python = Join-Path $root '.venv\Scripts\python.exe'

function Wait-Url($url, $seconds) {
  $until = (Get-Date).AddSeconds($seconds)
  while ((Get-Date) -lt $until) {
    try { $r = Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 3; if ($r.StatusCode -eq 200) { return $true } } catch { Start-Sleep -Milliseconds 700 }
  }
  return $false
}

$started = @()
try {
  $backend = Start-Process -FilePath $python -ArgumentList '-m', 'backend.run' -WorkingDirectory $root -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $stateDir 'backend.log') -RedirectStandardError (Join-Path $stateDir 'backend.err')
  $started += @{ role = 'backend'; pid = $backend.Id; match = 'backend.run' }
  if (-not (Wait-Url "http://127.0.0.1:$BackendPort/api/health" 180)) { Fail "The backend did not become healthy. See .studio\demo\backend.err" }
  $gateway = Start-Process -FilePath $python -ArgumentList '-m', 'backend.gateway' -WorkingDirectory $root -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $stateDir 'gateway.log') -RedirectStandardError (Join-Path $stateDir 'gateway.err')
  $started += @{ role = 'gateway'; pid = $gateway.Id; match = 'backend.gateway' }
  if (-not (Wait-Url "http://127.0.0.1:$GatewayPort/gateway/health" 30)) { Fail "The gateway did not become healthy. See .studio\demo\gateway.err" }
} catch {
  Write-Host "Start failed: $($_.Exception.Message)" -ForegroundColor Red
  foreach ($p in $started) { Stop-Process -Id $p.pid -Force -ErrorAction SilentlyContinue }
  exit 1
}
(@{ origin = $origin; gateway_port = $GatewayPort; backend_port = $BackendPort; processes = $started; started = (Get-Date).ToString('o') } | ConvertTo-Json -Depth 4) | Set-Content -Encoding UTF8 $pidFile

Write-Host ''
Write-Host 'Demonstration is running.' -ForegroundColor Green
Write-Host "  Public address (once forwarded): $origin"
Write-Host "  Local web entry:                  http://127.0.0.1:$GatewayPort   <- forward THIS port only"
Write-Host "  Private backend:                  http://127.0.0.1:$BackendPort   (never forward)"
Write-Host "  MongoDB:                          127.0.0.1:$mongoPort            (never forward)"
Write-Host ''
Write-Host 'Before the colleague signs in, add this exact host to Firebase Console -> Authentication -> Settings -> Authorized domains:'
Write-Host "  $($uri.Host.ToLowerInvariant())" -ForegroundColor Yellow
Write-Host 'Check everything with scripts\demo-health.ps1 and stop with scripts\demo-stop.ps1.'
