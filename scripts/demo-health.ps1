<#
.SYNOPSIS
  Check a running demonstration: ports, exposure, health and (optionally) the forwarded address.
#>
param([string]$PublicUrl = '', [int]$GatewayPort = 5173, [int]$BackendPort = 8000, [int]$MongoPort = 27017)
$ErrorActionPreference = 'Continue'
$bad = 0
function Report($ok, $text) { if ($ok) { Write-Host "  ok    $text" -ForegroundColor Green } else { Write-Host "  FAIL  $text" -ForegroundColor Red; $script:bad++ } }

Write-Host 'Listening sockets (each must be loopback only):'
foreach ($pair in @(@('web gateway', $GatewayPort), @('backend', $BackendPort), @('MongoDB', $MongoPort))) {
  $rows = Get-NetTCPConnection -State Listen -LocalPort $pair[1] -ErrorAction SilentlyContinue
  if (-not $rows) { Report $false "$($pair[0]) is not listening on port $($pair[1])"; continue }
  $open = $rows | Where-Object { $_.LocalAddress -notin @('127.0.0.1', '::1') }
  Report (-not $open) "$($pair[0]) port $($pair[1]) bound to $((($rows | Select-Object -ExpandProperty LocalAddress -Unique) -join ', '))"
}
Write-Host 'Health:'
try { $g = Invoke-RestMethod -Uri "http://127.0.0.1:$GatewayPort/gateway/health" -TimeoutSec 5; Report ($g.gateway -eq 'ok' -and $g.backend -eq 'ok' -and $g.client) "gateway: $($g | ConvertTo-Json -Compress)" } catch { Report $false "gateway health: $($_.Exception.Message)" }
try { $b = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/api/health" -TimeoutSec 5; Report ($b.status -eq 'ok') 'backend /api/health' } catch { Report $false "backend health: $($_.Exception.Message)" }
Write-Host 'Boundaries:'
try {
  $r = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$GatewayPort/api/health" -Headers @{ Host = 'evil.example.com' } -TimeoutSec 5 -ErrorAction Stop
  Report $false 'a foreign Host header was served'
} catch { Report ($_.Exception.Response.StatusCode.value__ -in 400, 421) 'a foreign Host header is refused by the gateway' }
try {
  Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$GatewayPort/.env" -TimeoutSec 5 -ErrorAction Stop | Out-Null
  Report $false '/.env was served'
} catch { Report ($_.Exception.Response.StatusCode.value__ -eq 404) 'hidden and source files are not served' }
if ($PublicUrl) {
  Write-Host 'Forwarded address:'
  try {
    $r = Invoke-WebRequest -UseBasicParsing -Uri ($PublicUrl.TrimEnd('/') + '/gateway/health') -TimeoutSec 15 -MaximumRedirection 0 -ErrorAction Stop
    Report ($r.StatusCode -eq 200) "$PublicUrl answers $($r.StatusCode)"
  } catch {
    $code = $_.Exception.Response.StatusCode.value__
    if ($code -in 301, 302, 401, 403) { Write-Host "  note  $PublicUrl asks for a tunnel sign-in ($code). That is expected for a private tunnel; sign in to the tunnel's account in the browser." -ForegroundColor Yellow }
    else { Report $false "$PublicUrl did not answer: $($_.Exception.Message)" }
  }
}
if ($bad) { Write-Host "$bad check(s) failed." -ForegroundColor Red; exit 1 }
Write-Host 'All checks passed.' -ForegroundColor Green
