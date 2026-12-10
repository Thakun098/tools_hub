<#
.SYNOPSIS
Build the Tools Hub core exe from a clean venv (dev build).

.DESCRIPTION
Creates build\hub-venv with only requirements.txt + pyinstaller, then runs
ToolsHub.spec into a separate output folder so it never overwrites a release
folder such as dist\release-core. Plugins run inside the frozen interpreter,
so building from a busy system Python would leak its site-packages into the
build.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File scripts\build_hub.ps1
powershell -ExecutionPolicy Bypass -File scripts\build_hub.ps1 -Python 'C:\Python311\python.exe' -Recreate
#>
param(
    # Interpreter that creates the venv. Release builds so far are CPython 3.11.
    [string]$Python = 'py -V:Astral/CPython3.11.15',
    # Output root; the build lands in <OutDir>\ToolsHub.
    [string]$OutDir = 'dist\hub-dev',
    # Delete and recreate the venv.
    [switch]$Recreate
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Venv = Join-Path $Root 'build\hub-venv'
$VenvPython = Join-Path $Venv 'Scripts\python.exe'
$WorkDir = Join-Path $Root 'build\hub-dev-work'
$DistDir = Join-Path $Root $OutDir

function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe $($Arguments -join ' ') failed with exit code $LASTEXITCODE" }
}

if ($Recreate -and (Test-Path $Venv)) { Remove-Item -Recurse -Force $Venv }
if (-not (Test-Path $VenvPython)) {
    $parts = $Python -split ' '
    $pyArgs = @()
    if ($parts.Count -gt 1) { $pyArgs = $parts[1..($parts.Count - 1)] }
    Invoke-Checked $parts[0] ($pyArgs + @('-m', 'venv', $Venv))
}

Invoke-Checked $VenvPython @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', '-r', 'requirements.txt', 'pyinstaller')

Invoke-Checked $VenvPython @('-m', 'PyInstaller', '--noconfirm', '--clean',
    '--distpath', $DistDir, '--workpath', $WorkDir, 'ToolsHub.spec')

$Exe = Join-Path $DistDir 'ToolsHub\ToolsHub.exe'
$bytes = (Get-ChildItem -Recurse -File (Join-Path $DistDir 'ToolsHub') | Measure-Object Length -Sum).Sum
Write-Host ("Built {0} ({1:N1} MB folder)" -f $Exe, ($bytes / 1MB))
