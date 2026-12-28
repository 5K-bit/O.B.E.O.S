# Makes "obeos-sync" work from any folder on this Windows account, and from Linux in WSL. Safe to run again.
#   powershell -ExecutionPolicy Bypass -File tools\install-sync-command.ps1
# Writes ~\bin\obeos-sync.cmd, and adds ~\bin to your PATH if it is missing.
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = "python" }

$bin = Join-Path $HOME "bin"
New-Item -ItemType Directory -Force $bin | Out-Null
$lines = "@echo off", "`"$python`" -I `"$repo\blackfong_ecosystem\sync.py`" %*"
$lines | Set-Content -LiteralPath (Join-Path $bin "obeos-sync.cmd") -Encoding Oem

$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (($userPath -split ";" | ForEach-Object { $_.TrimEnd("\") }) -notcontains $bin) {
    [Environment]::SetEnvironmentVariable("Path", ("$userPath".TrimEnd(";") + ";$bin").TrimStart(";"), "User")
}
Write-Host "Done. Open a new terminal and type: obeos-sync --help"
