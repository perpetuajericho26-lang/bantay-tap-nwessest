# Makes Bantay Tap icons that start it with no black window. Used by Install-BantayTap.bat.
param([string]$Mode = "install", [string]$Startup = "no")
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $PSScriptRoot
$icon = Join-Path $here "installer\bantaytap.ico"
$menu = Join-Path ([Environment]::GetFolderPath("Programs")) "Bantay Tap"
$desk = Join-Path ([Environment]::GetFolderPath("Desktop")) "Bantay Tap.lnk"
$boot = Join-Path ([Environment]::GetFolderPath("Startup")) "Bantay Tap.lnk"

if ($Mode -eq "remove") {
  Remove-Item -Force -ErrorAction SilentlyContinue $desk, $boot
  Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $menu
  Write-Host "Bantay Tap icons removed. Your data folder was not touched."
  exit 0
}

$pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $pyw) {
  $py = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
  if ($py) { $pyw = Join-Path (Split-Path $py) "pythonw.exe" }
}
if (-not $pyw -or -not (Test-Path $pyw)) {
  Write-Host "Could not find pythonw.exe. Reinstall Python from python.org and tick 'Add python.exe to PATH'."
  exit 1
}

$shell = New-Object -ComObject WScript.Shell
function Make($path, $arguments, $desc) {
  $s = $shell.CreateShortcut($path)
  $s.TargetPath = $pyw
  $s.Arguments = $arguments
  $s.WorkingDirectory = $here
  $s.IconLocation = "$icon,0"
  $s.Description = $desc
  $s.Save()
}
New-Item -ItemType Directory -Force -Path $menu | Out-Null
$run = '"' + (Join-Path $here "run.py") + '"'
Make $desk $run "Bantay Tap school attendance"
Make (Join-Path $menu "Bantay Tap.lnk") $run "Bantay Tap school attendance"
Make (Join-Path $menu "Stop Bantay Tap.lnk") "$run --stop" "Stop Bantay Tap"
$data = $shell.CreateShortcut((Join-Path $menu "Data and backups folder.lnk"))
$data.TargetPath = Join-Path $here "data"
$data.Save()
if ($Startup -eq "yes") { Make $boot $run "Start Bantay Tap with Windows" }
else { Remove-Item -Force -ErrorAction SilentlyContinue $boot }
Write-Host "Done. Use the Bantay Tap icon on the desktop or in the Start menu."
