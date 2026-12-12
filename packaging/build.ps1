# Build Linis: dist\Linis\ (Linis.exe + linis-cli.exe) and dist\Linis-Setup-<version>.exe
#   powershell -ExecutionPolicy Bypass -File packaging\build.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = Join-Path $root '.venv\Scripts\python.exe'

$iscc = @(
  "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
  "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
  "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw 'Inno Setup 6 is not installed:  winget install JRSoftware.InnoSetup' }

Write-Host '1/4 Cleaning old build'
foreach ($d in 'build', 'dist') { if (Test-Path $d) { Remove-Item -Recurse -Force $d } }

Write-Host '2/4 Icon and version'
& $py packaging\make_icon.py | Out-Null
$ver = (& $py packaging\version_info.py).Trim()
if ($LASTEXITCODE -ne 0) { throw 'version_info failed' }

Write-Host "3/4 PyInstaller (Linis $ver)"
& $py -m PyInstaller --noconfirm --log-level WARN packaging\linis.spec
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }

Write-Host '4/4 Installer'
& $iscc /Q "/DAppVer=$ver" packaging\installer.iss
if ($LASTEXITCODE -ne 0) { throw 'Inno Setup failed' }

Get-Item "dist\Linis-Setup-$ver.exe" | Select-Object Name, @{n='MB'; e={[math]::Round($_.Length / 1MB, 1)}}
