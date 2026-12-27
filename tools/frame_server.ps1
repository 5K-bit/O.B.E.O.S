<#
.SYNOPSIS
  Home Frame server: keeps the Brilliant Labs Frame bridge connected to the D.A.I.S.E hub on BLACKFONG.

.DESCRIPTION
  Runs `blackfong frame agent` in a loop. When the glasses sleep, walk out of Bluetooth range, or the
  hub hiccups, the bridge exits (link watchdog in frame_bridge.py) and this script reconnects with
  backoff, so the glasses re-attach on their own when you get home.

  The bridge runs natively because Docker on Windows cannot reach Bluetooth LE.

  It never starts the hub. tools\hub_server.ps1 is the only thing that does; when two scripts did, a slow
  boot or a restart left two hubs running at once. If the hub is down, this script waits for it.

  Hub address: by default the hub listens on loopback only, http://127.0.0.1:8088 (-HubPort). Phones reach
  it through `tailscale serve --https=8443 http://127.0.0.1:8088`, never the LAN. Port 8080 is not used
  on this machine because Docker's EarthGlass web container holds 127.0.0.1:8080, and tailscale serve
  cannot proxy to the machine's own Tailscale IP (502).

.EXAMPLE
  .\tools\frame_server.ps1                      # run in the foreground (Ctrl+C to stop)
  .\tools\frame_server.ps1 -FrameName "Frame 4F"
  .\tools\frame_server.ps1 -Install             # start automatically at logon (Scheduled Task)
  .\tools\frame_server.ps1 -Uninstall
#>
[CmdletBinding()]
param(
    [string]$Hub = "",
    [string]$FrameName = "",
    [int]$HubPort = 8088,
    [int]$MaxBackoffSeconds = 60,
    [switch]$Install,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$TaskName = "OBEOS Frame Bridge"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$LogDir = Join-Path $RepoRoot "data\logs"
$LogFile = Join-Path $LogDir "frame_bridge.log"

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "Removed scheduled task '$TaskName'."
    return
}

if ($Install) {
    # Not powershell.exe directly: Windows Terminal opens a window for it even with -WindowStyle Hidden, and
    # closing that window ends this script.
    $argList = "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    if ($Hub) { $argList += " -Hub `"$Hub`"" }
    if ($FrameName) { $argList += " -FrameName `"$FrameName`"" }
    if ($HubPort -ne 8088) { $argList += " -HubPort $HubPort" }
    $action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\conhost.exe" -Argument $argList -WorkingDirectory $RepoRoot
    # At logon of this user: Bluetooth LE via WinRT needs the interactive user session.
    $logon = New-ScheduledTaskTrigger -AtLogOn -User ([Security.Principal.WindowsIdentity]::GetCurrent().Name)
    # Watchdog: re-launch every 5 min if the supervisor ever dies (IgnoreNew makes this a no-op while it runs).
    $every5 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
    $trigger = @($logon, $every5)
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
        -Description "Keeps Brilliant Frame glasses connected to the D.A.I.S.E hub (tools\frame_server.ps1)." -Force | Out-Null
    Write-Output "Installed scheduled task '$TaskName' (runs at logon). Start now with: Start-ScheduledTask -TaskName '$TaskName'"
    return
}

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Add-FrameLogLines([string[]]$Lines) {
    # Never fatal: a reader (Get-Content -Wait in another window) can hold the log briefly, and a
    # thrown "file in use" under ErrorAction Stop used to kill this supervisor.
    if (-not $Lines) { return }
    for ($i = 0; $i -lt 10; $i++) {
        try {
            $fs = [System.IO.FileStream]::new($LogFile, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite)
            try {
                $sw = [System.IO.StreamWriter]::new($fs, [System.Text.UTF8Encoding]::new($false))
                foreach ($l in $Lines) { $sw.WriteLine($l) }
                $sw.Flush()
            } finally { $fs.Dispose() }
            return
        } catch { Start-Sleep -Milliseconds 250 }
    }
}

function Write-FrameLog([string]$Message) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $Message
    Add-FrameLogLines @($line)
    Write-Host $line  # not Write-Output: that leaks into a function's return value and reads as success
}

function Resolve-Hub {
    if ($Hub) { return $Hub.TrimEnd("/") }
    return "http://127.0.0.1:$HubPort"
}

function Test-Hub([string]$Url) {
    try {
        # 10 s: a CPU-only model turn can make the hub slow to answer without it being down.
        $r = Invoke-WebRequest "$Url/api/metrics" -UseBasicParsing -TimeoutSec 10
        return ($r.StatusCode -eq 200 -and $r.Content -match "agent_performance|system_health")
    } catch { return $false }
}

# The scheduled task runs this under `conhost --headless`. When the task is stopped, only conhost ends.
$launcherId = (Get-CimInstance Win32_Process -Filter "ProcessId=$PID").ParentProcessId
$script:Launcher = Get-Process -Id $launcherId -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -eq "conhost" }
if ($script:Launcher) { $null = $script:Launcher.Handle }
function Test-TaskStopped { return [bool]($script:Launcher -and $script:Launcher.HasExited) }

Set-Location $RepoRoot
# From here on this is a long-running supervisor: errors are logged and retried, never fatal.
$ErrorActionPreference = "Continue"
$backoff = 5
Write-FrameLog "frame_server starting (repo: $RepoRoot)"

while (-not (Test-TaskStopped)) {
    $hubUrl = Resolve-Hub
    if (-not (Test-Hub $hubUrl)) {
        Write-FrameLog "hub not answering at $hubUrl - retry in ${backoff}s"
    } else {
        $agentArgs = @("-m", "blackfong_ecosystem.cli", "frame", "agent", "--hub", $hubUrl)
        if ($FrameName) { $agentArgs += @("--name", $FrameName) }
        Write-FrameLog "connecting bridge -> $hubUrl$(if ($FrameName) { " (name: $FrameName)" })"
        $started = Get-Date
        # Run the bridge in its OWN hidden console: sharing ours let a console control event from the
        # crashing bridge kill this supervisor too (task result 0xC000013A). Output goes to temp files
        # and is appended to the UTF-8 log afterwards.
        $env:PYTHONIOENCODING = "utf-8"
        $env:PYTHONUNBUFFERED = "1"
        $outFile = Join-Path $LogDir "frame_bridge.current.out"
        $errFile = Join-Path $LogDir "frame_bridge.current.err"
        $quoted = $agentArgs | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }
        $code = -1
        try {
            $proc = Start-Process -FilePath "python" -ArgumentList $quoted -WorkingDirectory $RepoRoot -WindowStyle Hidden `
                -RedirectStandardOutput $outFile -RedirectStandardError $errFile -PassThru
            $null = $proc.Handle  # PS 5.1: without an early handle, ExitCode reads back empty
            while (-not $proc.WaitForExit(5000)) {
                if (Test-TaskStopped) { & taskkill.exe /PID $proc.Id /T /F | Out-Null }
            }
            $code = $proc.ExitCode
        } catch {
            Write-FrameLog "could not start bridge: $($_.Exception.Message)"
        }
        foreach ($f in $outFile, $errFile) {
            if (Test-Path $f) {
                Add-FrameLogLines @(Get-Content $f -Encoding utf8 -ErrorAction SilentlyContinue)
                Remove-Item $f -Force -ErrorAction SilentlyContinue
            }
        }
        $ranFor = [int]((Get-Date) - $started).TotalSeconds
        Write-FrameLog "bridge exited (code $code) after ${ranFor}s - glasses asleep/out of range or Bluetooth off?"
        if ($ranFor -gt 120) { $backoff = 5 }  # it was a real session; reconnect promptly
    }
    Start-Sleep -Seconds $backoff
    $backoff = [Math]::Min($MaxBackoffSeconds, $backoff * 2)
}
Write-FrameLog "task stopped"
