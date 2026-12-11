<#
.SYNOPSIS
Package and publish a Tools Hub core release or Plugin release and update the floating catalog manifest.

.DESCRIPTION
Builds/packages either:
  -Target hub -Version X.Y.Z
    Validates semantic version X.Y.Z, stamps or verifies hub\version.py, runs the
    clean portable build (unless -PrebuiltHubDir or -SkipBuild is provided),
    packages ToolsHub-<Version>-win-x64.zip containing ONLY ToolsHub.exe and
    _internal/, generates its .sha256 sidecar, creates/updates GitHub Release
    v<Version>, and updates the `hub` entry in release-manifest.json on the
    floating `catalog` release without clobbering existing `plugins` entries.

  -Target plugin -PluginId <id>
    Reads plugins\<id>\plugin.json metadata, packages the Plugin ZIP using
    `python -m hub.plugin_package`, generates its .sha256 sidecar, creates/updates
    GitHub Release plugin-<id>-v<Version>, and updates only that Plugin's entry in
    release-manifest.json on the floating `catalog` release without clobbering
    `hub` or other `plugins` entries.

Use -DryRun to produce the packaged ZIP, .sha256 sidecar, and updated
release-manifest.json locally inside -OutputDir without invoking any `gh` write
or upload commands.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File scripts\publish_release.ps1 -Target hub -Version 0.2.0 -DryRun
powershell -ExecutionPolicy Bypass -File scripts\publish_release.ps1 -Target plugin -PluginId free_srt -DryRun
powershell -ExecutionPolicy Bypass -File scripts\publish_release.ps1 -Target hub -Version 0.2.0
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("hub", "plugin")]
    [string]$Target,

    [string]$Version = "",
    [string]$PluginId = "",
    [string]$PluginDir = "",
    [string]$PrebuiltHubDir = "",
    [switch]$SkipBuild,
    [string]$BuildOutDir = "",
    [string]$OutputDir = "",
    [string]$Python = "",
    [string]$Repo = "Thakun098/tools_hub",
    [string]$CatalogTag = "catalog",
    [string]$ExistingManifestPath = "",
    [string]$MinHubVersion = "",
    [string]$ReleaseNotes = "",
    [switch]$VerifyVersionOnly,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$SemVerPattern = '^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$'
$PluginIdPattern = '^[a-z][a-z0-9_]*$'
$Sha256Pattern = '^[0-9a-f]{64}$'
$UserDataDirNames = @("plugins", "data", "models", "runtimes", "uploads", "outputs", "external_plugins")

function Resolve-CallerPath {
    param([Parameter(Mandatory = $true)][string]$PathValue)
    if ([System.IO.Path]::IsPathRooted($PathValue)) {
        return [System.IO.Path]::GetFullPath($PathValue)
    }
    return [System.IO.Path]::GetFullPath((Join-Path $PWD.Path $PathValue))
}

function Assert-ValidSemVer {
    param(
        [Parameter(Mandatory = $true)][string]$Value,
        [Parameter(Mandatory = $true)][string]$Label
    )
    if ([string]::IsNullOrWhiteSpace($Value) -or -not ($Value -match $SemVerPattern)) {
        throw "$Label must be a strict semantic version (e.g. 0.2.0), got: '$Value'"
    }
}

function Ensure-Directory {
    param([Parameter(Mandatory = $true)][string]$DirPath)
    if (-not (Test-Path -LiteralPath $DirPath -PathType Container)) {
        [void](New-Item -ItemType Directory -Path $DirPath -Force)
    }
}

function Write-Utf8NoBomFile {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Content
    )
    $parent = Split-Path -Parent $Path
    if (-not [string]::IsNullOrWhiteSpace($parent)) {
        Ensure-Directory -DirPath $parent
    }
    [System.IO.File]::WriteAllText($Path, $Content, $Utf8NoBom)
}

function Get-FileSha256Lower {
    param([Parameter(Mandatory = $true)][string]$FilePath)
    $hash = (Get-FileHash -LiteralPath $FilePath -Algorithm SHA256).Hash.ToLowerInvariant()
    if (-not ($hash -match $Sha256Pattern)) {
        throw "Unexpected SHA-256 format for ${FilePath}: $hash"
    }
    return $hash
}

function Write-Sha256Sidecar {
    param(
        [Parameter(Mandatory = $true)][string]$ArchivePath,
        [Parameter(Mandatory = $true)][string]$Digest
    )
    $assetName = Split-Path -Leaf $ArchivePath
    $sidecarPath = "$ArchivePath.sha256"
    Write-Utf8NoBomFile -Path $sidecarPath -Content ("{0}  {1}`n" -f $Digest.ToLowerInvariant(), $assetName)
    return $sidecarPath
}

function Convert-JsonValueToOrdered {
    param($Value)
    if ($null -eq $Value) {
        return $null
    }
    if ($Value -is [System.Management.Automation.PSCustomObject]) {
        $map = [ordered]@{}
        foreach ($prop in $Value.PSObject.Properties) {
            $map[$prop.Name] = Convert-JsonValueToOrdered -Value $prop.Value
        }
        return $map
    }
    if ($Value -is [System.Collections.IDictionary]) {
        $map = [ordered]@{}
        foreach ($key in $Value.Keys) {
            $map[[string]$key] = Convert-JsonValueToOrdered -Value $Value[$key]
        }
        return $map
    }
    if ($Value -is [System.Collections.IEnumerable] -and -not ($Value -is [string])) {
        $list = New-Object System.Collections.ArrayList
        foreach ($item in $Value) {
            [void]$list.Add((Convert-JsonValueToOrdered -Value $item))
        }
        return ,$list.ToArray()
    }
    return $Value
}

function Read-JsonOrdered {
    param([Parameter(Mandatory = $true)][string]$Path)
    $raw = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
    $parsed = $raw | ConvertFrom-Json
    return (Convert-JsonValueToOrdered -Value $parsed)
}

function Resolve-PythonInvocation {
    param([string]$RequestedPython)
    if (-not [string]::IsNullOrWhiteSpace($RequestedPython)) {
        if (Test-Path -LiteralPath $RequestedPython -PathType Leaf) {
            return @{ Exe = (Resolve-Path -LiteralPath $RequestedPython).Path; PrefixArgs = @() }
        }
        $parts = $RequestedPython.Trim() -split '\s+'
        if ($parts.Count -gt 1) {
            return @{ Exe = $parts[0]; PrefixArgs = @($parts[1..($parts.Count - 1)]) }
        }
        return @{ Exe = $parts[0]; PrefixArgs = @() }
    }

    $candidates = @(
        (Join-Path $RepoRoot "build\hub-venv\Scripts\python.exe"),
        (Join-Path $RepoRoot "plugins\free_srt\venv\Scripts\python.exe")
    )
    foreach ($cand in $candidates) {
        if (Test-Path -LiteralPath $cand -PathType Leaf) {
            return @{ Exe = $cand; PrefixArgs = @() }
        }
    }

    $pythonCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($null -ne $pythonCmd) {
        return @{ Exe = $pythonCmd.Source; PrefixArgs = @() }
    }
    $pyCmd = Get-Command py -ErrorAction SilentlyContinue
    if ($null -ne $pyCmd) {
        return @{ Exe = $pyCmd.Source; PrefixArgs = @("-3") }
    }
    throw "Could not find a Python interpreter. Pass -Python or create build\hub-venv."
}

function Invoke-PythonChecked {
    param(
        [Parameter(Mandatory = $true)][hashtable]$PySpec,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )
    $allArgs = @($PySpec.PrefixArgs) + $Arguments
    $prevPythonPath = $env:PYTHONPATH
    try {
        if ([string]::IsNullOrWhiteSpace($prevPythonPath)) {
            $env:PYTHONPATH = $RepoRoot
        } else {
            $env:PYTHONPATH = "$RepoRoot;$prevPythonPath"
        }
        & $PySpec.Exe @allArgs
        if ($LASTEXITCODE -ne 0) {
            throw "Python command failed with exit code $LASTEXITCODE`: $($PySpec.Exe) $($allArgs -join ' ')"
        }
    } finally {
        $env:PYTHONPATH = $prevPythonPath
    }
}

function Read-HubVersionFile {
    param([Parameter(Mandatory = $true)][string]$Path)
    $content = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
    $match = [regex]::Match($content, '(?m)^HUB_VERSION\s*=\s*"([^"]+)"\s*$')
    if (-not $match.Success) {
        throw "Could not parse HUB_VERSION from $Path"
    }
    return $match.Groups[1].Value
}

function Write-HubVersionFile {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$NewVersion
    )
    $content = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
    $updated = [regex]::Replace(
        $content,
        '(?m)^(HUB_VERSION\s*=\s*)"[^"]+"(\s*)$',
        ('${1}"' + $NewVersion + '"${2}'),
        1
    )
    if ((Read-HubVersionFile -Path $Path) -ne $NewVersion -and $updated -eq $content) {
        throw "Failed to update HUB_VERSION in $Path"
    }
    Write-Utf8NoBomFile -Path $Path -Content $updated
}

function New-CoreArchive {
    param(
        [Parameter(Mandatory = $true)][string]$PortableDir,
        [Parameter(Mandatory = $true)][string]$ArchivePath
    )
    $portableFull = [System.IO.Path]::GetFullPath($PortableDir).TrimEnd('\', '/')
    $exePath = Join-Path $portableFull "ToolsHub.exe"
    $internalDir = Join-Path $portableFull "_internal"

    if (-not (Test-Path -LiteralPath $exePath -PathType Leaf)) {
        throw "Portable Hub directory is missing ToolsHub.exe: $exePath"
    }
    if (-not (Test-Path -LiteralPath $internalDir -PathType Container)) {
        throw "Portable Hub directory is missing _internal/ directory: $internalDir"
    }

    $internalFiles = @(
        Get-ChildItem -LiteralPath $internalDir -Recurse -File -Force |
            Where-Object { ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -eq 0 } |
            Sort-Object FullName
    )
    if ($internalFiles.Count -eq 0) {
        throw "Portable Hub _internal/ directory contains no files: $internalDir"
    }

    $exeItem = Get-Item -LiteralPath $exePath -Force
    if (($exeItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "ToolsHub.exe must not be a symlink or reparse point: $exePath"
    }

    Ensure-Directory -DirPath (Split-Path -Parent $ArchivePath)
    $tempPath = "$ArchivePath.tmp"
    if (Test-Path -LiteralPath $tempPath) {
        Remove-Item -LiteralPath $tempPath -Force
    }

    $seenFolded = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    $archive = $null
    try {
        $archive = [System.IO.Compression.ZipFile]::Open($tempPath, [System.IO.Compression.ZipArchiveMode]::Create)
        [void]$seenFolded.Add("ToolsHub.exe")
        [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $archive,
            $exePath,
            "ToolsHub.exe",
            [System.IO.Compression.CompressionLevel]::Optimal
        )

        $internalFull = [System.IO.Path]::GetFullPath($internalDir).TrimEnd('\', '/')
        $prefixLen = $internalFull.Length + 1
        foreach ($file in $internalFiles) {
            $rel = $file.FullName.Substring($prefixLen).Replace('\', '/')
            $entryName = "_internal/$rel"
            $topSegment = ($entryName -split '/')[0].ToLowerInvariant()
            if ($UserDataDirNames -contains $topSegment) {
                throw "Refusing to package forbidden user data path '$entryName' into core ZIP"
            }
            if (-not $seenFolded.Add($entryName)) {
                throw "Duplicate case-insensitive path in core ZIP: $entryName"
            }
            [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                $archive,
                $file.FullName,
                $entryName,
                [System.IO.Compression.CompressionLevel]::Optimal
            )
        }
    } finally {
        if ($null -ne $archive) {
            $archive.Dispose()
        }
    }

    if (Test-Path -LiteralPath $ArchivePath) {
        Remove-Item -LiteralPath $ArchivePath -Force
    }
    [System.IO.File]::Move($tempPath, $ArchivePath)
}

function Invoke-GhChecked {
    param(
        [Parameter(Mandatory = $true)][string]$GhExe,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )
    & $GhExe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "gh $($Arguments -join ' ') failed with exit code $LASTEXITCODE"
    }
}

function Test-GhReleaseExists {
    param(
        [Parameter(Mandatory = $true)][string]$GhExe,
        [Parameter(Mandatory = $true)][string]$RepoSlug,
        [Parameter(Mandatory = $true)][string]$TagName
    )
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $GhExe release view $TagName --repo $RepoSlug --json tagName,assets 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    $text = ($output | ForEach-Object { $_.ToString() }) -join "`n"
    if ($code -ne 0) {
        if ($text -match '(?i)release not found|not found') {
            return @{ Exists = $false; Info = $null }
        }
        throw "Failed to query GitHub release '$TagName' in '$RepoSlug' (exit $code): $text"
    }
    $info = $text | ConvertFrom-Json
    return @{ Exists = $true; Info = $info }
}

function Normalize-ExistingManifest {
    param($RawManifest)
    if (-not ($RawManifest -is [System.Collections.IDictionary])) {
        throw "Existing release-manifest.json root must be a JSON object"
    }
    if ($RawManifest.Contains("schema_version") -and [int]$RawManifest["schema_version"] -ne 1) {
        throw "Unsupported existing release-manifest.json schema_version: $($RawManifest['schema_version'])"
    }

    $pluginsMap = [ordered]@{}
    if ($RawManifest.Contains("plugins") -and $null -ne $RawManifest["plugins"]) {
        $rawPlugins = $RawManifest["plugins"]
        if ($rawPlugins -is [System.Collections.IDictionary]) {
            foreach ($k in $rawPlugins.Keys) {
                $pluginsMap[[string]$k] = $rawPlugins[$k]
            }
        } elseif ($rawPlugins -is [System.Collections.IEnumerable] -and -not ($rawPlugins -is [string])) {
            foreach ($entry in $rawPlugins) {
                if (-not ($entry -is [System.Collections.IDictionary]) -or -not $entry.Contains("id")) {
                    throw "Existing release-manifest.json plugin list item is missing 'id'"
                }
                $pluginsMap[[string]$entry["id"]] = $entry
            }
        } else {
            throw "Existing release-manifest.json field 'plugins' must be an object or array"
        }
    }

    $hubEntry = $null
    if ($RawManifest.Contains("hub") -and $null -ne $RawManifest["hub"]) {
        if (-not ($RawManifest["hub"] -is [System.Collections.IDictionary])) {
            throw "Existing release-manifest.json field 'hub' must be an object"
        }
        $hubEntry = $RawManifest["hub"]
    }

    return [ordered]@{
        schema_version = 1
        generated_at   = ""
        hub            = $hubEntry
        plugins        = $pluginsMap
    }
}

function Load-CatalogManifest {
    param(
        [string]$ExplicitPath,
        [string]$LocalManifestPath,
        [bool]$IsDryRun,
        [string]$GhExe,
        [string]$RepoSlug,
        [string]$CatalogTagName
    )
    if (-not [string]::IsNullOrWhiteSpace($ExplicitPath)) {
        $resolvedExplicit = Resolve-CallerPath -PathValue $ExplicitPath
        if (-not (Test-Path -LiteralPath $resolvedExplicit -PathType Leaf)) {
            throw "Existing manifest file not found: $resolvedExplicit"
        }
        return (Normalize-ExistingManifest -RawManifest (Read-JsonOrdered -Path $resolvedExplicit))
    }

    if ($IsDryRun) {
        if (Test-Path -LiteralPath $LocalManifestPath -PathType Leaf) {
            return (Normalize-ExistingManifest -RawManifest (Read-JsonOrdered -Path $LocalManifestPath))
        }
        return [ordered]@{
            schema_version = 1
            generated_at   = ""
            hub            = $null
            plugins        = [ordered]@{}
        }
    }

    $probe = Test-GhReleaseExists -GhExe $GhExe -RepoSlug $RepoSlug -TagName $CatalogTagName
    if (-not $probe.Exists) {
        return [ordered]@{
            schema_version = 1
            generated_at   = ""
            hub            = $null
            plugins        = [ordered]@{}
        }
    }

    $hasManifestAsset = $false
    if ($null -ne $probe.Info -and $null -ne $probe.Info.assets) {
        foreach ($asset in $probe.Info.assets) {
            if ($asset.name -eq "release-manifest.json") {
                $hasManifestAsset = $true
                break
            }
        }
    }
    if (-not $hasManifestAsset) {
        return [ordered]@{
            schema_version = 1
            generated_at   = ""
            hub            = $null
            plugins        = [ordered]@{}
        }
    }

    $tmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("toolshub-catalog-" + [Guid]::NewGuid().ToString("N"))
    Ensure-Directory -DirPath $tmpDir
    try {
        Invoke-GhChecked -GhExe $GhExe -Arguments @(
            "release", "download", $CatalogTagName,
            "--repo", $RepoSlug,
            "--pattern", "release-manifest.json",
            "--dir", $tmpDir,
            "--clobber"
        )
        $downloaded = Join-Path $tmpDir "release-manifest.json"
        if (-not (Test-Path -LiteralPath $downloaded -PathType Leaf)) {
            throw "Failed to download existing release-manifest.json from catalog release '$CatalogTagName'"
        }
        return (Normalize-ExistingManifest -RawManifest (Read-JsonOrdered -Path $downloaded))
    } finally {
        if (Test-Path -LiteralPath $tmpDir) {
            Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

function Publish-GhReleaseAssets {
    param(
        [Parameter(Mandatory = $true)][string]$GhExe,
        [Parameter(Mandatory = $true)][string]$RepoSlug,
        [Parameter(Mandatory = $true)][string]$TagName,
        [Parameter(Mandatory = $true)][string]$Title,
        [Parameter(Mandatory = $true)][string]$Notes,
        [Parameter(Mandatory = $true)][string[]]$AssetPaths
    )
    $probe = Test-GhReleaseExists -GhExe $GhExe -RepoSlug $RepoSlug -TagName $TagName
    if ($probe.Exists) {
        $uploadArgs = @("release", "upload", $TagName) + $AssetPaths + @("--repo", $RepoSlug, "--clobber")
        Invoke-GhChecked -GhExe $GhExe -Arguments $uploadArgs
        if (-not [string]::IsNullOrWhiteSpace($Notes)) {
            Invoke-GhChecked -GhExe $GhExe -Arguments @("release", "edit", $TagName, "--repo", $RepoSlug, "--title", $Title, "--notes", $Notes)
        }
    } else {
        $createArgs = @("release", "create", $TagName) + $AssetPaths + @("--repo", $RepoSlug, "--title", $Title, "--notes", $Notes)
        Invoke-GhChecked -GhExe $GhExe -Arguments $createArgs
    }
}

# --- Main flow ---

$OutputDirResolved = if ([string]::IsNullOrWhiteSpace($OutputDir)) {
    if ($DryRun) {
        Join-Path $RepoRoot "dist\releases\dry-run"
    } else {
        Join-Path $RepoRoot "dist\releases"
    }
} else {
    Resolve-CallerPath -PathValue $OutputDir
}
Ensure-Directory -DirPath $OutputDirResolved

$GhExe = $null
if (-not $DryRun) {
    $ghCmd = Get-Command gh -ErrorAction SilentlyContinue
    if ($null -eq $ghCmd) {
        throw "GitHub CLI ('gh') was not found on PATH. Install gh or pass -DryRun."
    }
    $GhExe = $ghCmd.Source
}

$PublishedAt = [DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ")
$ManifestPath = Join-Path $OutputDirResolved "release-manifest.json"
$Manifest = Load-CatalogManifest `
    -ExplicitPath $ExistingManifestPath `
    -LocalManifestPath $ManifestPath `
    -IsDryRun ([bool]$DryRun) `
    -GhExe $GhExe `
    -RepoSlug $Repo `
    -CatalogTagName $CatalogTag

$ReleaseTag = ""
$ReleaseTitle = ""
$ReleaseNotesBody = ""
$ZipPath = ""
$Sha256Path = ""

if ($Target -eq "hub") {
    if ([string]::IsNullOrWhiteSpace($Version)) {
        throw "Parameter -Version is required when -Target is 'hub'."
    }
    Assert-ValidSemVer -Value $Version -Label "Hub -Version"

    $VersionFilePath = Join-Path $RepoRoot "hub\version.py"
    $OriginalVersionFileContent = [System.IO.File]::ReadAllText($VersionFilePath, [System.Text.Encoding]::UTF8)
    $CurrentHubVersion = Read-HubVersionFile -Path $VersionFilePath
    $ModifiedVersionFile = $false

    $BuildOutDirInput = if ([string]::IsNullOrWhiteSpace($BuildOutDir)) { "dist\release-core" } else { $BuildOutDir }
    if ([System.IO.Path]::IsPathRooted($BuildOutDirInput)) {
        $BuildOutDirResolved = [System.IO.Path]::GetFullPath($BuildOutDirInput)
        $repoPrefix = $RepoRoot.TrimEnd('\', '/') + "\"
        if ($BuildOutDirResolved.StartsWith($repoPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
            $BuildOutDirRelative = $BuildOutDirResolved.Substring($repoPrefix.Length)
        } else {
            $BuildOutDirRelative = $null
        }
    } else {
        $BuildOutDirRelative = $BuildOutDirInput
        $BuildOutDirResolved = [System.IO.Path]::GetFullPath((Join-Path $RepoRoot $BuildOutDirRelative))
    }

    try {
        $PortableDir = ""
        if (-not [string]::IsNullOrWhiteSpace($PrebuiltHubDir)) {
            $PortableDir = Resolve-CallerPath -PathValue $PrebuiltHubDir
            if ($VerifyVersionOnly -and ($CurrentHubVersion -ne $Version)) {
                throw "hub\version.py has HUB_VERSION='$CurrentHubVersion', expected '$Version'."
            }
        } elseif ($SkipBuild) {
            if (($CurrentHubVersion -ne $Version) -and ($VerifyVersionOnly -or -not $DryRun)) {
                throw "hub\version.py has HUB_VERSION='$CurrentHubVersion', expected '$Version' (cannot use -SkipBuild with mismatched version)."
            }
            $PortableDir = Join-Path $BuildOutDirResolved "ToolsHub"
        } else {
            if ([string]::IsNullOrWhiteSpace($BuildOutDirRelative)) {
                throw "When running build_hub.ps1, -BuildOutDir must be relative to or inside '$RepoRoot', got: '$BuildOutDirInput'"
            }
            if ($CurrentHubVersion -ne $Version) {
                if ($VerifyVersionOnly) {
                    throw "hub\version.py has HUB_VERSION='$CurrentHubVersion', expected '$Version'."
                }
                Write-HubVersionFile -Path $VersionFilePath -NewVersion $Version
                $ModifiedVersionFile = $true
            }
            $BuildScriptPath = Join-Path $PSScriptRoot "build_hub.ps1"
            $buildParams = @{ OutDir = $BuildOutDirRelative }
            if (-not [string]::IsNullOrWhiteSpace($Python)) {
                $buildParams["Python"] = $Python
            }
            $global:LASTEXITCODE = 0
            & $BuildScriptPath @buildParams
            if ($LASTEXITCODE -ne 0) {
                throw "build_hub.ps1 failed with exit code $LASTEXITCODE"
            }
            $PortableDir = Join-Path $BuildOutDirResolved "ToolsHub"
        }

        if (-not (Test-Path -LiteralPath $PortableDir -PathType Container)) {
            throw "Portable Hub directory not found: $PortableDir"
        }

        $AssetName = "ToolsHub-$Version-win-x64.zip"
        $ZipPath = Join-Path $OutputDirResolved $AssetName
        New-CoreArchive -PortableDir $PortableDir -ArchivePath $ZipPath

        $Digest = Get-FileSha256Lower -FilePath $ZipPath
        $Sha256Path = Write-Sha256Sidecar -ArchivePath $ZipPath -Digest $Digest
        $SizeBytes = [int64](Get-Item -LiteralPath $ZipPath).Length

        $ReleaseTag = "v$Version"
        $ReleaseTitle = "Tools Hub $ReleaseTag"
        $ReleaseNotesBody = if ([string]::IsNullOrWhiteSpace($ReleaseNotes)) {
            "Tools Hub core portable release $ReleaseTag."
        } else {
            $ReleaseNotes
        }

        $Manifest["hub"] = [ordered]@{
            version      = $Version
            tag          = $ReleaseTag
            asset_name   = $AssetName
            download_url = "https://github.com/$Repo/releases/download/$ReleaseTag/$AssetName"
            sha256       = $Digest
            size_bytes   = $SizeBytes
            release_url  = "https://github.com/$Repo/releases/tag/$ReleaseTag"
            published_at = $PublishedAt
        }
    } catch {
        if ($ModifiedVersionFile) {
            Write-Utf8NoBomFile -Path $VersionFilePath -Content $OriginalVersionFileContent
        }
        throw
    } finally {
        if ($DryRun -and $ModifiedVersionFile) {
            Write-Utf8NoBomFile -Path $VersionFilePath -Content $OriginalVersionFileContent
        }
    }
} else {
    if ([string]::IsNullOrWhiteSpace($PluginId)) {
        throw "Parameter -PluginId is required when -Target is 'plugin'."
    }
    if (-not ($PluginId -match $PluginIdPattern)) {
        throw "PluginId must match $PluginIdPattern, got: '$PluginId'"
    }
    if ($null -eq $Manifest["hub"]) {
        throw "Cannot write plugin entry to release-manifest.json without an existing 'hub' entry. Publish a Hub core release first or supply -ExistingManifestPath."
    }

    $PluginDirResolved = if ([string]::IsNullOrWhiteSpace($PluginDir)) {
        Join-Path $RepoRoot "plugins\$PluginId"
    } else {
        Resolve-CallerPath -PathValue $PluginDir
    }
    if (-not (Test-Path -LiteralPath $PluginDirResolved -PathType Container)) {
        throw "Plugin directory not found: $PluginDirResolved"
    }
    $PluginManifestFile = Join-Path $PluginDirResolved "plugin.json"
    if (-not (Test-Path -LiteralPath $PluginManifestFile -PathType Leaf)) {
        throw "Plugin manifest not found: $PluginManifestFile"
    }

    $PluginMeta = Read-JsonOrdered -Path $PluginManifestFile
    if (-not $PluginMeta.Contains("id") -or [string]$PluginMeta["id"] -ne $PluginId) {
        throw "plugin.json id '$($PluginMeta['id'])' does not match requested -PluginId '$PluginId'"
    }
    $PluginName = if ($PluginMeta.Contains("name") -and -not [string]::IsNullOrWhiteSpace([string]$PluginMeta["name"])) {
        [string]$PluginMeta["name"]
    } else {
        throw "plugin.json is missing required non-empty 'name'"
    }
    $PluginDescription = if ($PluginMeta.Contains("description") -and $null -ne $PluginMeta["description"]) {
        [string]$PluginMeta["description"]
    } else {
        ""
    }
    $PluginIcon = if ($PluginMeta.Contains("icon") -and $null -ne $PluginMeta["icon"]) {
        [string]$PluginMeta["icon"]
    } else {
        ""
    }
    $PluginVersion = if ($PluginMeta.Contains("version")) { [string]$PluginMeta["version"] } else { "" }
    Assert-ValidSemVer -Value $PluginVersion -Label "plugin.json version"
    if (-not [string]::IsNullOrWhiteSpace($Version) -and ($Version -ne $PluginVersion)) {
        throw "Requested -Version '$Version' does not match plugin.json version '$PluginVersion'"
    }

    $AdapterVersion = if ($PluginMeta.Contains("adapter_version") -and -not [string]::IsNullOrWhiteSpace([string]$PluginMeta["adapter_version"])) {
        [string]$PluginMeta["adapter_version"]
    } else {
        throw "plugin.json is missing required 'adapter_version'"
    }

    $ResolvedMinHubVersion = if (-not [string]::IsNullOrWhiteSpace($MinHubVersion)) {
        $MinHubVersion
    } elseif ($PluginMeta.Contains("min_hub_version") -and -not [string]::IsNullOrWhiteSpace([string]$PluginMeta["min_hub_version"])) {
        [string]$PluginMeta["min_hub_version"]
    } else {
        "0.1.0"
    }
    Assert-ValidSemVer -Value $ResolvedMinHubVersion -Label "min_hub_version"

    $PySpec = Resolve-PythonInvocation -RequestedPython $Python
    Invoke-PythonChecked -PySpec $PySpec -Arguments @(
        "-m", "hub.plugin_package",
        $PluginDirResolved,
        "--output-dir", $OutputDirResolved
    )

    $SanitizedVersion = [regex]::Replace($PluginVersion, '[^A-Za-z0-9._-]+', '_')
    $AssetName = "toolshub-plugin-$PluginId-$SanitizedVersion.zip"
    $ZipPath = Join-Path $OutputDirResolved $AssetName
    if (-not (Test-Path -LiteralPath $ZipPath -PathType Leaf)) {
        throw "Expected packaged plugin archive was not created: $ZipPath"
    }

    $Digest = Get-FileSha256Lower -FilePath $ZipPath
    $Sha256Path = Write-Sha256Sidecar -ArchivePath $ZipPath -Digest $Digest
    $SizeBytes = [int64](Get-Item -LiteralPath $ZipPath).Length

    $ReleaseTag = "plugin-$PluginId-v$PluginVersion"
    $ReleaseTitle = "$PluginName v$PluginVersion ($PluginId)"
    $ReleaseNotesBody = if ([string]::IsNullOrWhiteSpace($ReleaseNotes)) {
        "$PluginName plugin release v$PluginVersion."
    } else {
        $ReleaseNotes
    }

    $Manifest["plugins"][$PluginId] = [ordered]@{
        id              = $PluginId
        name            = $PluginName
        description     = $PluginDescription
        icon            = $PluginIcon
        version         = $PluginVersion
        adapter_version = $AdapterVersion
        min_hub_version = $ResolvedMinHubVersion
        tag             = $ReleaseTag
        asset_name      = $AssetName
        download_url    = "https://github.com/$Repo/releases/download/$ReleaseTag/$AssetName"
        sha256          = $Digest
        size_bytes      = $SizeBytes
        release_url     = "https://github.com/$Repo/releases/tag/$ReleaseTag"
        published_at    = $PublishedAt
    }
}

$Manifest["schema_version"] = [int]1
$Manifest["generated_at"] = $PublishedAt
$ManifestJson = ($Manifest | ConvertTo-Json -Depth 12) + "`n"
Write-Utf8NoBomFile -Path $ManifestPath -Content $ManifestJson

# Fail-closed validation using hub.services.updates when Repo is the official repo.
if ($Repo -eq "Thakun098/tools_hub") {
    $PyCheck = Resolve-PythonInvocation -RequestedPython $Python
    Invoke-PythonChecked -PySpec $PyCheck -Arguments @(
        "-c",
        "import json, pathlib, sys; from hub.services.updates import validate_release_manifest; validate_release_manifest(json.loads(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')))",
        $ManifestPath
    )
}

if (-not $DryRun) {
    Publish-GhReleaseAssets `
        -GhExe $GhExe `
        -RepoSlug $Repo `
        -TagName $ReleaseTag `
        -Title $ReleaseTitle `
        -Notes $ReleaseNotesBody `
        -AssetPaths @($ZipPath, $Sha256Path)

    Publish-GhReleaseAssets `
        -GhExe $GhExe `
        -RepoSlug $Repo `
        -TagName $CatalogTag `
        -Title "Tools Hub Release Catalog" `
        -Notes "Floating release catalog manifest for Tools Hub and Plugins." `
        -AssetPaths @($ManifestPath)
}

Write-Host ("{0} release prepared: {1}" -f ($(if ($DryRun) { "[DryRun]" } else { "[Published]" }), $ReleaseTag))
Write-Host ("  Archive : {0}" -f $ZipPath)
Write-Host ("  SHA-256 : {0}" -f $Sha256Path)
Write-Host ("  Manifest: {0}" -f $ManifestPath)
