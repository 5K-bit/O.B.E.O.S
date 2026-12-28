<#
.SYNOPSIS
  The one starter of the D.A.I.S.E hub (`blackfong hud`) on BLACKFONG.

.DESCRIPTION
  Starts the hub on 127.0.0.1:8088 (loopback only; phones reach it through `tailscale serve`), starts it
  again a few seconds after it exits, and restarts it when it stops answering:

    - 5 minutes without an answer once it has been up;
    - 15 minutes for its first answer, because the first start after a reboot can take several minutes.

  Nothing else may start the hub. The glasses bridge (tools\frame_server.ps1) only waits for it. The hub
  itself refuses to start when its port is taken, so a second copy cannot run by accident.

  A hub that this script did not start is left alone. This script takes over when that one ends.

  The hub also runs the Event API on 127.0.0.1:8000. -Install sets the user variable OBEOS_EVENT_URL, so that
  3000, Nightwatch and MaxPayne send their events there. Programs that are already open do not see it.

  Logs: data\logs\hub_server.log, and the hub's own output in hud.out.log / hud.err.log (the previous
  run is kept as *.prev.log).

.EXAMPLE
  .\tools\hub_server.ps1               # run in the foreground (Ctrl+C to stop)
  .\tools\hub_server.ps1 -Install      # start at logon, and retire the old LegionHUD task
  .\tools\hub_server.ps1 -Uninstall    # remove the task, and bring the old LegionHUD task back if it exists
#>
[CmdletBinding()]
param(
    [int]$HubPort = 8088,
    [int]$HungAfterSeconds = 300,
    [int]$FirstAnswerSeconds = 900,
    [switch]$Install,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$TaskName = "OBEOS Hub"
$OldTaskName = "Local Services - LegionHUD"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$LogDir = Join-Path $RepoRoot "data\logs"
$LogFile = Join-Path $LogDir "hub_server.log"
$HubUrl = "http://127.0.0.1:$HubPort"
$EventUrl = "http://127.0.0.1:8000/events/v1/publish"

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "Removed scheduled task '$TaskName'."
    if ([Environment]::GetEnvironmentVariable("OBEOS_EVENT_URL", "User") -eq $EventUrl) {
        [Environment]::SetEnvironmentVariable("OBEOS_EVENT_URL", $null, "User")
        Write-Output "Removed the user variable OBEOS_EVENT_URL."
    }
    if (Get-ScheduledTask -TaskName $OldTaskName -ErrorAction SilentlyContinue) {
        Enable-ScheduledTask -TaskName $OldTaskName | Out-Null
        Write-Output "Enabled '$OldTaskName' again."
    }
    return
}

if ($Install) {
    # Not powershell.exe directly: Windows Terminal opens a window for it even with -WindowStyle Hidden, and
    # closing that window ends this script.
    $argList = "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    if ($HubPort -ne 8088) { $argList += " -HubPort $HubPort" }
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\conhost.exe" -Argument $argList -WorkingDirectory $RepoRoot
    $logon = New-ScheduledTaskTrigger -AtLogOn -User $user
    # Watchdog: starts this script again if it ever dies. IgnoreNew makes it a no-op while the script runs.
    $every5 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($logon, $every5) -Settings $settings `
        -Description "Runs the D.A.I.S.E hub and restarts it if it stops (tools\hub_server.ps1)." -Force | Out-Null
    Write-Output "Installed scheduled task '$TaskName'. Start it now with: Start-ScheduledTask -TaskName '$TaskName'"
    $current = [Environment]::GetEnvironmentVariable("OBEOS_EVENT_URL", "User")
    if (-not $current) {
        [Environment]::SetEnvironmentVariable("OBEOS_EVENT_URL", $EventUrl, "User")
        Write-Output "Set the user variable OBEOS_EVENT_URL to $EventUrl. Open a new PowerShell window to use it."
    } elseif ($current -ne $EventUrl) {
        Write-Output "Left OBEOS_EVENT_URL as it is: $current"
    }
    if (Get-ScheduledTask -TaskName $OldTaskName -ErrorAction SilentlyContinue) {
        # Kept, not deleted, so that -Uninstall can bring it back. Its running hub carries on until it ends.
        Disable-ScheduledTask -TaskName $OldTaskName | Out-Null
        Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
            Where-Object { $_.CommandLine -match 'supervise\.ps1"?\s+-Service\s+LegionHUD' } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
        Write-Output "Disabled '$OldTaskName', which used to start the hub."
    }
    return
}

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Write-HubLog([string]$Message) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $Message
    # Never fatal: a reader can hold the log for a moment.
    for ($i = 0; $i -lt 10; $i++) {
        try { [System.IO.File]::AppendAllText($LogFile, "$line`r`n"); break } catch { Start-Sleep -Milliseconds 250 }
    }
    Write-Host $line  # last, because there is no console once the task has been stopped
}

function Test-Hub {
    try {
        # 10 s: a CPU-only model turn can make the hub slow to answer without it being down.
        $r = Invoke-WebRequest "$HubUrl/api/metrics" -UseBasicParsing -TimeoutSec 10
        return ($r.StatusCode -eq 200 -and $r.Content -match "agent_performance|system_health")
    } catch { return $false }
}

function Get-PortOwner {
    Get-NetTCPConnection -State Listen -LocalPort $HubPort -ErrorAction SilentlyContinue |
        Select-Object -First 1 -ExpandProperty OwningProcess
}

function Start-Hub {
    foreach ($name in "hud.out", "hud.err") {
        $current = Join-Path $LogDir "$name.log"
        if (Test-Path $current) { Move-Item $current (Join-Path $LogDir "$name.prev.log") -Force -ErrorAction SilentlyContinue }
    }
    $python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path $python)) { $python = "python" }
    $process = Start-Process -FilePath $python -WorkingDirectory $RepoRoot -WindowStyle Hidden -PassThru `
        -ArgumentList @("-m", "blackfong_ecosystem.cli", "hud", "--host", "127.0.0.1", "--port", "$HubPort", "--no-open-browser") `
        -RedirectStandardOutput (Join-Path $LogDir "hud.out.log") -RedirectStandardError (Join-Path $LogDir "hud.err.log")
    $null = $process.Handle  # PS 5.1: without an early handle, ExitCode reads back empty
    return $process
}

# The scheduled task runs this under `conhost --headless`. When the task is stopped, only conhost ends.
$launcherId = (Get-CimInstance Win32_Process -Filter "ProcessId=$PID").ParentProcessId
$script:Launcher = Get-Process -Id $launcherId -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -eq "conhost" }
if ($script:Launcher) { $null = $script:Launcher.Handle }
function Test-TaskStopped { return [bool]($script:Launcher -and $script:Launcher.HasExited) }

$mutex = New-Object System.Threading.Mutex($false, "Local\OBEOS-Hub-$HubPort")
try { $first = $mutex.WaitOne(30000) } catch [System.Threading.AbandonedMutexException] { $first = $true }
if (-not $first) {
    Write-HubLog "another hub_server.ps1 already looks after port $HubPort - exiting"
    exit 0
}

# From here on this is a long-running supervisor: errors are logged and retried, never fatal.
$ErrorActionPreference = "Continue"
Write-HubLog "hub_server starting (repo: $RepoRoot, port $HubPort)"
$pause = 3
$waitingFor = $null
while (-not (Test-TaskStopped)) {
    $owner = Get-PortOwner
    if ($owner) {
        if ($owner -ne $waitingFor) { Write-HubLog "port $HubPort is held by process $owner, which this script did not start - waiting for it to end" }
        $waitingFor = $owner
        Start-Sleep -Seconds 5
        continue
    }
    $waitingFor = $null
    $started = Get-Date
    try {
        $hub = Start-Hub
        Write-HubLog "started hub (PID $($hub.Id))"
        $lastAnswer = $null
        while (-not $hub.WaitForExit(15000)) {
            if (Test-TaskStopped) { break }
            if (Test-Hub) {
                if (-not $lastAnswer) { Write-HubLog "hub answering after $([int]((Get-Date) - $started).TotalSeconds)s" }
                $lastAnswer = Get-Date
                continue
            }
            $silent = [int]((Get-Date) - $(if ($lastAnswer) { $lastAnswer } else { $started })).TotalSeconds
            $limit = if ($lastAnswer) { $HungAfterSeconds } else { $FirstAnswerSeconds }
            if ($silent -gt $limit -and -not $hub.HasExited) {
                Write-HubLog "hub (PID $($hub.Id)) has not answered for ${silent}s - restarting it"
                # /T: the .venv python.exe is a launcher, and the hub itself is its child.
                & taskkill.exe /PID $hub.Id /T /F | Out-Null
            }
        }
        if (Test-TaskStopped) { break }
        $code = $hub.ExitCode
    } catch {
        $code = "none: $($_.Exception.Message)"
    }
    $ranFor = [int]((Get-Date) - $started).TotalSeconds
    # Prompt after a normal run, slower each time when it keeps failing at the start.
    $pause = if ($ranFor -gt 60) { 3 } else { [Math]::Min(60, $pause * 2) }
    Write-HubLog "hub ended (code $code) after ${ranFor}s - starting it again in ${pause}s"
    Start-Sleep -Seconds $pause
}
Write-HubLog "task stopped - the hub keeps running, but nothing restarts it until the task runs again"
