# Run with Windows PowerShell 5.1 for the built-in System.Speech assembly.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$dir = Join-Path $root '.studio/samples'
New-Item -ItemType Directory -Force $dir | Out-Null
$env:Path += ';' + [Environment]::GetEnvironmentVariable('Path','User')
Add-Type -AssemblyName System.Speech
$speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $speaker.Rate = -1
    $speaker.SetOutputToWaveFile((Join-Path $dir 'library.wav'))
    $speaker.Speak('Library members must be able to renew borrowed books online. Staff must see a list of overdue loans.')
} finally { $speaker.Dispose() }
& ffmpeg -loglevel error -y -f lavfi -i 'color=c=black:s=160x90:r=5' -i (Join-Path $dir 'library.wav') -shortest -c:v libx264 -c:a aac (Join-Path $dir 'library.mp4')
if ($LASTEXITCODE) { exit $LASTEXITCODE }
& ffmpeg -loglevel error -y -i (Join-Path $dir 'library.wav') -c:a libopus (Join-Path $dir 'library.webm')
if ($LASTEXITCODE) { exit $LASTEXITCODE }
