param(
    [switch]$Status,
    [switch]$Restart,
    [switch]$WithoutShopping,
    [switch]$NoWakeAfterReply,
    [switch]$NoMute,
    [ValidateRange(15,300)][int]$DialogSeconds = 45,
    [string]$CodexExe
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root '.venv-xiao\Scripts\python.exe'
$state = Join-Path $root '.xiao-local'
$pidFile = Join-Path $state 'voice-listener.pid'
$out = Join-Path $state 'voice-listener.out'
$err = Join-Path $state 'voice-listener.err'

$old = $null
if (Test-Path -LiteralPath $pidFile) {
    $oldPid = [int](Get-Content -LiteralPath $pidFile -TotalCount 1)
    if ($oldPid -gt 0 -and (Get-Process -Id $oldPid -ErrorAction SilentlyContinue)) {
        $old = Get-CimInstance Win32_Process -Filter "ProcessId=$oldPid"
    }
    if ($old) {
        if ($old.Name -ne 'python.exe' -or $old.CommandLine -notmatch ' -m xiao_bridge listen --hardware LX06 --did ') {
            if ($Status) {
                Write-Output 'VoiceListener=False; Marker=stale_or_unverified'
                exit 0
            }
            throw '监听进程标记与实际进程不符，未停止任何进程。'
        }
    }
}
if ($Status) {
    if (!$old) {
        Write-Output 'VoiceListener=False; Source=start-voice.ps1'
    } else {
        $window = if ($old.CommandLine -match '--dialog-seconds\s+(\d+)') { $Matches[1] } else { 'unknown' }
        $wake = $old.CommandLine -match '--wake-after-reply'
        $mute = $old.CommandLine -notmatch '--no-mute'
        Write-Output "VoiceListener=True; DialogSeconds=$window; WakeAfterReply=$wake; PauseNative=$mute"
    }
    exit 0
}
if ($old -and !$Restart) {
    Write-Output 'VoiceListener=True; AlreadyRunning=True; OptionsUnchanged=True'
    exit 0
}

$exe = $CodexExe
if (!$exe) {
    $app = Get-AppxPackage OpenAI.Codex | Select-Object -First 1
    if (!$app) { throw '未找到 Codex，请用 -CodexExe 指定可用的本机 codex.exe。' }
    $exe = Join-Path $app.InstallLocation 'app\resources\codex.exe'
}
$exe = (Resolve-Path -LiteralPath $exe).Path
New-Item -ItemType Directory -Path $state -Force | Out-Null
Set-Location -LiteralPath $root
if ($old) {
    $busy = & $py -c "import sqlite3,time; c=sqlite3.connect('file:.xiao-local/voice-jobs.sqlite3?mode=ro',uri=True); print(c.execute('select count(*) from voice_jobs where expires>?',(time.time(),)).fetchone()[0] + c.execute('select count(*) from voice_tool_lease where until>?',(time.time(),)).fetchone()[0])"
    if ($LASTEXITCODE -ne 0 -or $busy -ne '0') { throw '正在对话或购物，暂不替换监听。' }
}
$raw = & $py -E -m xiao_bridge devices
if ($LASTEXITCODE -ne 0) { throw '当前无法核实小爱音箱登录态，没有停止现有监听。' }
$devices = @(ConvertFrom-Json -InputObject ($raw -join "`n") | Where-Object { $_.hardware -ceq 'LX06' -and [string]$_.did -cmatch '^[A-Za-z0-9_-]{1,64}$' })
if ($devices.Count -ne 1) { throw '未找到唯一的小爱音箱 Pro。' }
if ($old) {
    # The real venv interpreter can be a child of python.exe on Windows.
    $children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$oldPid" |
        Where-Object { ($_.Name -eq 'python.exe' -and $_.CommandLine -match ' -m xiao_bridge listen --hardware LX06 --did ') -or
                       ($_.Name -eq 'codex.exe' -and $_.CommandLine -match 'app-server --listen stdio://') })
    foreach ($child in $children) {
        if ($child.Name -eq 'python.exe') {
            Get-CimInstance Win32_Process -Filter "ParentProcessId=$($child.ProcessId)" |
                Where-Object { $_.Name -eq 'codex.exe' -and $_.CommandLine -match 'app-server --listen stdio://' } |
                ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
        }
        Stop-Process -Id $child.ProcessId -ErrorAction SilentlyContinue
    }
    Stop-Process -Id $oldPid -ErrorAction SilentlyContinue
}
$listenerArgs = @('-E','-m','xiao_bridge','listen','--hardware','LX06','--did',[string]$devices[0].did,
    '--dialog-seconds',[string]$DialogSeconds,'--codex-exe',('"' + $exe + '"'),'--private-dialog',
    '--disable-mcp','chatcut_desktop','--disable-mcp','codex-claude-agent','--disable-mcp','node_repl')
if (!$NoWakeAfterReply) { $listenerArgs += '--wake-after-reply' }
if ($NoMute) { $listenerArgs += '--no-mute' }
if (!$WithoutShopping) { $listenerArgs += @('--shopping-tools','--auto-shop') }
$p = Start-Process -FilePath $py -WorkingDirectory $root -ArgumentList $listenerArgs -WindowStyle Hidden `
    -RedirectStandardOutput $out -RedirectStandardError $err -PassThru
Set-Content -LiteralPath $pidFile -Value $p.Id -Encoding ascii
for ($i=0; $i -lt 100; $i++) {
    if (Select-String -LiteralPath $out -Encoding utf8 -Pattern "^正在监听.*；$($DialogSeconds)秒" -Quiet) {
        Write-Output "VoiceListener=True; Mode=private; DialogSeconds=$DialogSeconds; DesktopWriter=not_used"
        exit 0
    }
    if ($p.HasExited) { throw '后台监听未就绪，请检查 voice-listener.err。' }
    Start-Sleep -Milliseconds 250
}
throw '未确认后台监听已就绪。'
