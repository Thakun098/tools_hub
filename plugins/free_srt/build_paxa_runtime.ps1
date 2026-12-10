<#
.SYNOPSIS
Build the FreeSRT Paxa ASR CPU sidecar runtime ZIP using PyInstaller.

.DESCRIPTION
Creates an isolated build venv under <OutputRoot>\build-venv, installs CPU-only
PyTorch, paxa-poopeyasr, and PyInstaller, freezes paxa_sidecar\freesrt_paxa.py
into a --onedir bundle, smoke-tests freesrt-paxa.exe --help, writes
runtime-manifest.json, and packages the result as a release ZIP with SHA-256.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File plugins\free_srt\build_paxa_runtime.ps1
powershell -ExecutionPolicy Bypass -File plugins\free_srt\build_paxa_runtime.ps1 -Python "python" -Version "0.1.0-freesrt.1" -RecreateVenv
#>
param(
    [string]$Python = "py -3.11",
    [string]$OutputRoot = "paxa-artifacts",
    [string]$Version = "0.1.0-freesrt.1",
    [string]$PaxaPackage = "paxa-poopeyasr",
    [string]$TorchIndexUrl = "https://download.pytorch.org/whl/cpu",
    [switch]$RecreateVenv
)

$ErrorActionPreference = "Stop"

function Resolve-FullPath([string]$PathValue) {
    if ([IO.Path]::IsPathRooted($PathValue)) {
        return [IO.Path]::GetFullPath($PathValue)
    }
    return [IO.Path]::GetFullPath((Join-Path $PWD.ProviderPath $PathValue))
}

function Invoke-Checked {
    param(
        [string]$Exe,
        [string[]]$Arguments
    )
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Exe $($Arguments -join ' ') failed with exit code $LASTEXITCODE"
    }
}

function New-BuildVenv([string]$PythonSpec, [string]$VenvPath) {
    $candidates = @($PythonSpec)
    if ($PythonSpec -eq "py -3.11") {
        $candidates += "python"
    }

    $lastError = $null
    foreach ($candidate in $candidates) {
        $parts = @($candidate.Trim() -split '\s+' | Where-Object { $_ -ne "" })
        if ($parts.Count -eq 0) { continue }
        $exe = $parts[0]
        $pyArgs = @()
        if ($parts.Count -gt 1) {
            $pyArgs = $parts[1..($parts.Count - 1)]
        }

        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) {
            $lastError = "Python launcher/executable not found: $exe"
            continue
        }

        & $exe @($pyArgs + @("-m", "venv", $VenvPath))
        if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath (Join-Path $VenvPath "Scripts\python.exe"))) {
            return
        }
        $lastError = "Failed creating venv with '$candidate' (exit code $LASTEXITCODE)"
        if (Test-Path -LiteralPath $VenvPath) {
            Remove-Item -LiteralPath $VenvPath -Recurse -Force
        }
    }

    throw "Unable to create build venv at '$VenvPath'. Last error: $lastError"
}

$pluginRoot = $PSScriptRoot
$sidecarDir = Join-Path $pluginRoot "paxa_sidecar"
$entryScript = Join-Path $sidecarDir "freesrt_paxa.py"
$requirementsFile = Join-Path $sidecarDir "requirements.txt"

if (-not (Test-Path -LiteralPath $entryScript -PathType Leaf)) {
    throw "Paxa sidecar entrypoint not found: $entryScript"
}

$output = Resolve-FullPath $OutputRoot
New-Item -ItemType Directory -Force -Path $output | Out-Null

$venvDir = Join-Path $output "build-venv"
$venvPython = Join-Path $venvDir "Scripts\python.exe"
$workDir = Join-Path $output "build-work"
$distDir = Join-Path $output "build-dist"
$specDir = Join-Path $output "build-spec"
$stagedDir = Join-Path $distDir "freesrt-paxa"
$archiveName = "FreeSRT-paxa-cpu-win-x64-$Version.zip"
$archive = Join-Path $output $archiveName
$sha256File = "$archive.sha256"

if ($RecreateVenv -and (Test-Path -LiteralPath $venvDir)) {
    Remove-Item -LiteralPath $venvDir -Recurse -Force
}

if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    Write-Host "Creating isolated build venv: $venvDir"
    New-BuildVenv -PythonSpec $Python -VenvPath $venvDir
}

Write-Host "Installing CPU-only PyTorch from $TorchIndexUrl..."
Invoke-Checked $venvPython @("-m", "pip", "install", "--disable-pip-version-check", "--index-url", $TorchIndexUrl, "torch")

if (Test-Path -LiteralPath $requirementsFile -PathType Leaf) {
    Write-Host "Installing sidecar requirements from $requirementsFile..."
    Invoke-Checked $venvPython @("-m", "pip", "install", "--disable-pip-version-check", "--extra-index-url", $TorchIndexUrl, "-r", $requirementsFile)
}

Write-Host "Installing $PaxaPackage and PyInstaller..."
Invoke-Checked $venvPython @("-m", "pip", "install", "--disable-pip-version-check", "--extra-index-url", $TorchIndexUrl, $PaxaPackage, "pyinstaller")

foreach ($dir in @($workDir, $distDir, $specDir)) {
    if (Test-Path -LiteralPath $dir) {
        Remove-Item -LiteralPath $dir -Recurse -Force
    }
}

Write-Host "Building freesrt-paxa with PyInstaller..."
Invoke-Checked $venvPython @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onedir",
    "--name", "freesrt-paxa",
    "--distpath", $distDir,
    "--workpath", $workDir,
    "--specpath", $specDir,
    "--collect-all", "poopeyasr",
    "--collect-data", "safetensors",
    "--hidden-import", "poopeyasr",
    "--hidden-import", "safetensors",
    "--hidden-import", "safetensors.torch",
    $entryScript
)

$exePath = Join-Path $stagedDir "freesrt-paxa.exe"
if (-not (Test-Path -LiteralPath $exePath -PathType Leaf)) {
    throw "PyInstaller build did not produce expected executable: $exePath"
}

Write-Host "Smoke-testing $exePath --help..."
& $exePath --help | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "Smoke test failed: '$exePath --help' exited with code $LASTEXITCODE"
}

$manifest = [ordered]@{
    product      = "FreeSRT Paxa ASR CPU runtime"
    engine       = "paxa"
    backend      = "cpu"
    version      = $Version
    architecture = "win-x64"
    executable   = "freesrt-paxa.exe"
    package      = $PaxaPackage
    built_at_utc = [DateTime]::UtcNow.ToString("o")
} | ConvertTo-Json -Depth 5
$utf8NoBom = New-Object Text.UTF8Encoding($false)
[IO.File]::WriteAllText((Join-Path $stagedDir "runtime-manifest.json"), $manifest, $utf8NoBom)

$licenseFiles = @(
    (Join-Path $pluginRoot "licenses\paxa-poopeyasr-NOTICE.txt"),
    (Join-Path $pluginRoot "licenses\paxa-poopeyasr-Apache-2.0.txt")
)
foreach ($licenseFile in $licenseFiles) {
    if (-not (Test-Path -LiteralPath $licenseFile -PathType Leaf)) {
        throw "Required Paxa license/notice file not found: $licenseFile"
    }
    Copy-Item -LiteralPath $licenseFile -Destination $stagedDir -Force
}

if (Test-Path -LiteralPath $archive) {
    Remove-Item -LiteralPath $archive -Force
}
if (Test-Path -LiteralPath $sha256File) {
    Remove-Item -LiteralPath $sha256File -Force
}

Write-Host "Packaging $archive..."
$previousProgressPreference = $global:ProgressPreference
try {
    $global:ProgressPreference = "SilentlyContinue"
    Compress-Archive -Path (Join-Path $stagedDir "*") -DestinationPath $archive -CompressionLevel Optimal
} finally {
    $global:ProgressPreference = $previousProgressPreference
}

$sizeMb = (Get-Item -LiteralPath $archive).Length / 1MB
$hash = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
[IO.File]::WriteAllText($sha256File, "$hash  $archiveName`n", $utf8NoBom)

Write-Host ("Paxa CPU runtime: {0} ({1:N2} MB)" -f $archive, $sizeMb) -ForegroundColor Green
Write-Host "SHA-256: $hash"
Write-Host "Checksum file: $sha256File"
