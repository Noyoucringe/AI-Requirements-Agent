<#
.SYNOPSIS
  Stop only the processes that scripts\demo-start.ps1 started. MongoDB is left running.
#>
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$pidFile = Join-Path $root '.studio\demo\processes.json'
if (-not (Test-Path $pidFile)) { Write-Host 'No demonstration is recorded. Nothing to stop.'; exit 0 }
$state = Get-Content $pidFile -Raw | ConvertFrom-Json
$left = @()
foreach ($p in $state.processes) {
  $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $($p.pid)" -ErrorAction SilentlyContinue
  if (-not $proc) { Write-Host "$($p.role): already stopped."; continue }
  # Identify before stopping: a recycled process id must never be killed by mistake.
  if ($proc.CommandLine -notmatch [regex]::Escape($p.match)) { Write-Host "$($p.role): process $($p.pid) is no longer ours ($($proc.Name)); leaving it alone."; continue }
  try {
    Stop-Process -Id $p.pid -Force -ErrorAction Stop
    Write-Host "$($p.role): stopped process $($p.pid)."
  } catch {
    Write-Host "$($p.role): Windows did not allow stopping process $($p.pid). Close the terminal or program that owns it, then run this script again." -ForegroundColor Yellow
    $left += $p
  }
}
if ($left.Count) { exit 1 }
Remove-Item $pidFile -Force
Write-Host 'Demonstration stopped. MongoDB was not touched. Remove the forwarded port in the VS Code Ports panel and, if you added it, the host from Firebase Authorized domains.'
