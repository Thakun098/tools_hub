<#
.SYNOPSIS
Package the CC BY-SA 4.0 paxa-poopeyasr-50m-int8 model bundle ZIP.

.DESCRIPTION
Validates that ModelSourceDir contains all 6 required non-empty model and
license files, stages only those 6 files into <OutputRoot>\stage-paxa-model,
creates <OutputRoot>\paxa-poopeyasr-50m-int8-<Version>.zip, and reports the
archive path, size in MB, and lowercase SHA-256 checksum.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File plugins\free_srt\build_paxa_model_bundle.ps1 -ModelSourceDir C:\models\paxa-poopeyasr-50m
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$ModelSourceDir,
    [string]$OutputRoot = "paxa-artifacts",
    [string]$Version = "freesrt.1"
)

$ErrorActionPreference = "Stop"

function Resolve-FullPath([string]$PathValue) {
    if ([IO.Path]::IsPathRooted($PathValue)) {
        return [IO.Path]::GetFullPath($PathValue)
    }
    return [IO.Path]::GetFullPath((Join-Path $PWD.ProviderPath $PathValue))
}

$source = Resolve-FullPath $ModelSourceDir
if (-not (Test-Path -LiteralPath $source -PathType Container)) {
    throw "Model source directory does not exist: $source"
}

$requiredFiles = @(
    "model.int8.safetensors",
    "config.json",
    "LICENSE",
    "LICENSE-APACHE",
    "NOTICE",
    "README.md"
)

$missing = @()
$empty = @()
foreach ($fileName in $requiredFiles) {
    $filePath = Join-Path $source $fileName
    if (-not (Test-Path -LiteralPath $filePath -PathType Leaf)) {
        $missing += $fileName
        continue
    }
    $item = Get-Item -LiteralPath $filePath
    if ($item.Length -le 0) {
        $empty += $fileName
    }
}

if ($missing.Count -gt 0 -or $empty.Count -gt 0) {
    $details = @()
    if ($missing.Count -gt 0) {
        $details += "missing: $($missing -join ', ')"
    }
    if ($empty.Count -gt 0) {
        $details += "empty (0 bytes): $($empty -join ', ')"
    }
    throw "Model source directory '$source' failed validation ($($details -join '; '))."
}

$output = Resolve-FullPath $OutputRoot
New-Item -ItemType Directory -Force -Path $output | Out-Null

$stage = Join-Path $output "stage-paxa-model"
$archiveName = "paxa-poopeyasr-50m-int8-$Version.zip"
$archive = Join-Path $output $archiveName
$sha256File = "$archive.sha256"

if (Test-Path -LiteralPath $stage) {
    Remove-Item -LiteralPath $stage -Recurse -Force
}
if (Test-Path -LiteralPath $archive) {
    Remove-Item -LiteralPath $archive -Force
}
if (Test-Path -LiteralPath $sha256File) {
    Remove-Item -LiteralPath $sha256File -Force
}

New-Item -ItemType Directory -Force -Path $stage | Out-Null
foreach ($fileName in $requiredFiles) {
    Copy-Item -LiteralPath (Join-Path $source $fileName) -Destination (Join-Path $stage $fileName) -Force
}

$previousProgressPreference = $global:ProgressPreference
try {
    $global:ProgressPreference = "SilentlyContinue"
    Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $archive -CompressionLevel Optimal
} finally {
    $global:ProgressPreference = $previousProgressPreference
}

$sizeMb = (Get-Item -LiteralPath $archive).Length / 1MB
$hash = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
$utf8NoBom = New-Object Text.UTF8Encoding($false)
[IO.File]::WriteAllText($sha256File, "$hash  $archiveName`n", $utf8NoBom)

Write-Host ("Paxa model bundle: {0} ({1:N2} MB)" -f $archive, $sizeMb) -ForegroundColor Green
Write-Host "SHA-256: $hash"
Write-Host "Checksum file: $sha256File"
