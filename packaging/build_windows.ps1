# Builds dist\Scenecraft\Scenecraft.exe and (if Inno Setup is installed) dist\Scenecraft-Setup.exe
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python -m pip install -q -e ".[dev]" pyinstaller
.\.venv\Scripts\python -m PyInstaller packaging\scenecraft.spec --noconfirm --clean
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
$iscc = Get-Command iscc -ErrorAction SilentlyContinue
if (-not $iscc) { $iscc = Get-Item "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" -ErrorAction SilentlyContinue }
if ($iscc) { $exe = if ($iscc.Source) { $iscc.Source } else { $iscc.FullName }; & $exe packaging\scenecraft.iss } else { Write-Host "Inno Setup not found: only the dist\Scenecraft folder was built." }
