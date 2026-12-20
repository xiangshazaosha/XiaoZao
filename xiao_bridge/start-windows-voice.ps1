param([switch]$Check)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $root
try {
    $app = Get-AppxPackage OpenAI.Codex | Select-Object -First 1
    if (!$app) { throw 'Codex Desktop not found' }
    $exe = Join-Path $app.InstallLocation 'app/resources/codex.exe'
    $python = Join-Path $root '.venv-xiao/Scripts/python.exe'
    $flags = @()
    if ($Check) { $flags += '--check' }
    & $python -E -X utf8 -m xiao_bridge.windows_voice --codex-exe $exe @flags
    if ($LASTEXITCODE -ne 0) { throw "Voice bridge failed: $LASTEXITCODE" }
} finally { Pop-Location }
