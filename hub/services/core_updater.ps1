<#
.SYNOPSIS
Detached Windows self-replace updater for Tools Hub core portable builds.

.DESCRIPTION
Waits for the exiting Hub PID to release file locks, backs up existing
ToolsHub.exe and _internal/ into a sibling backup directory, moves the staged
ToolsHub.exe and _internal/ into the runtime directory without modifying any
user data directories or files, launches the replaced executable on the
preserved port, and polls /api/hub/health until healthy.

On swap failure, early process exit, or health-check timeout, terminates any
failing new process, restores ToolsHub.exe and _internal/ from backup,
relaunches the previous version, and writes a structured JSON update result
record beside the runtime directory.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$StagingDir,

    [Parameter(Mandatory = $true)]
    [string]$RuntimeDir,

    [Parameter(Mandatory = $true)]
    [int]$ExitingPid,

    [Parameter(Mandatory = $true)]
    [ValidateRange(1, 65535)]
    [int]$Port,

    [string]$FromVersion = "",
    [string]$ToVersion = "",
    [string]$BackupDir = "",
    [string]$ResultPath = "",
    [string]$LogPath = "",
    [string]$ExecutableName = "ToolsHub.exe",
    [int]$ExitTimeoutSeconds = 30,
    [int]$HealthTimeoutSeconds = 45,
    [int]$MoveRetryTimeoutSeconds = 10,
    [int]$PollIntervalMs = 200,
    [string[]]$LaunchArgs = @(),
    [string]$LaunchArgsJson = "",
    [string]$LaunchEnvJson = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$StartedAt = [DateTime]::UtcNow.ToString("o")

$RuntimeDirResolved = [System.IO.Path]::GetFullPath($RuntimeDir).TrimEnd('\', '/')
$StagingDirResolved = [System.IO.Path]::GetFullPath($StagingDir).TrimEnd('\', '/')
$ParentDir = Split-Path -Parent $RuntimeDirResolved
$RuntimeLeaf = Split-Path -Leaf $RuntimeDirResolved
if ([string]::IsNullOrWhiteSpace($ParentDir)) {
    $ParentDir = $RuntimeDirResolved
}

if ([string]::IsNullOrWhiteSpace($BackupDir)) {
    $safeFrom = if ([string]::IsNullOrWhiteSpace($FromVersion)) { "prev" } else { $FromVersion -replace "[^A-Za-z0-9._-]", "_" }
    $stamp = [DateTime]::UtcNow.ToString("yyyyMMddHHmmss")
    $BackupDirResolved = Join-Path $ParentDir ("$RuntimeLeaf.update-backup-$safeFrom-$stamp-$PID")
} else {
    $BackupDirResolved = [System.IO.Path]::GetFullPath($BackupDir).TrimEnd('\', '/')
}

if ([string]::IsNullOrWhiteSpace($ResultPath)) {
    $ResultPathResolved = Join-Path $ParentDir "ToolsHub-update-result.json"
} else {
    $ResultPathResolved = [System.IO.Path]::GetFullPath($ResultPath)
}

if ([string]::IsNullOrWhiteSpace($LogPath)) {
    $LogPathResolved = Join-Path $ParentDir "ToolsHub-update.log"
} else {
    $LogPathResolved = [System.IO.Path]::GetFullPath($LogPath)
}

$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Ensure-ParentDirectory {
    param([Parameter(Mandatory = $true)][string]$FilePath)
    $dir = Split-Path -Parent $FilePath
    if (-not [string]::IsNullOrWhiteSpace($dir) -and -not (Test-Path -LiteralPath $dir -PathType Container)) {
        [void](New-Item -ItemType Directory -Path $dir -Force)
    }
}

function Write-UpdaterLog {
    param([Parameter(Mandatory = $true)][string]$Message)
    try {
        Ensure-ParentDirectory -FilePath $LogPathResolved
        $ts = [DateTime]::UtcNow.ToString("o")
        [System.IO.File]::AppendAllText($LogPathResolved, "[$ts] $Message`r`n", $Utf8NoBom)
    } catch {
        # Best-effort logging only; never fail the update because log write failed.
    }
}

function Write-UpdateResult {
    param(
        [Parameter(Mandatory = $true)][string]$Status,
        [string]$ErrorReason = $null,
        [Nullable[int]]$LaunchedPid = $null,
        [bool]$RollbackRelaunched = $false,
        [bool]$RollbackRelaunchHealthy = $false,
        [string]$RollbackError = $null
    )
    Ensure-ParentDirectory -FilePath $ResultPathResolved
    $record = [ordered]@{
        schema_version          = 1
        status                  = $Status
        error                   = if ([string]::IsNullOrEmpty($ErrorReason)) { $null } else { $ErrorReason }
        from_version            = $FromVersion
        to_version              = $ToVersion
        started_at              = $StartedAt
        finished_at             = [DateTime]::UtcNow.ToString("o")
        runtime_dir             = $RuntimeDirResolved
        staging_dir             = $StagingDirResolved
        backup_dir              = $BackupDirResolved
        port                    = $Port
        pid                     = $LaunchedPid
        rollback_relaunched     = $RollbackRelaunched
        rollback_relaunch_healthy = $RollbackRelaunchHealthy
        rollback_error          = if ([string]::IsNullOrEmpty($RollbackError)) { $null } else { $RollbackError }
    }
    $json = $record | ConvertTo-Json -Depth 5
    $tmpPath = "$ResultPathResolved.tmp.$PID.$([Guid]::NewGuid().ToString('N'))"
    [System.IO.File]::WriteAllText($tmpPath, $json, $Utf8NoBom)
    if (Test-Path -LiteralPath $ResultPathResolved) {
        [System.IO.File]::Delete($ResultPathResolved)
    }
    [System.IO.File]::Move($tmpPath, $ResultPathResolved)
}

function Resolve-LaunchArgs {
    $items = New-Object System.Collections.Generic.List[string]
    foreach ($arg in $LaunchArgs) {
        if ($null -ne $arg) {
            [void]$items.Add([string]$arg)
        }
    }
    if (-not [string]::IsNullOrWhiteSpace($LaunchArgsJson)) {
        $parsed = $LaunchArgsJson | ConvertFrom-Json
        if ($null -ne $parsed) {
            if ($parsed -is [System.Array]) {
                foreach ($entry in $parsed) {
                    if ($null -ne $entry) {
                        [void]$items.Add([string]$entry)
                    }
                }
            } else {
                [void]$items.Add([string]$parsed)
            }
        }
    }
    return ,($items.ToArray())
}

function Resolve-LaunchEnv {
    $envMap = @{}
    if (-not [string]::IsNullOrWhiteSpace($LaunchEnvJson)) {
        $parsed = $LaunchEnvJson | ConvertFrom-Json
        if ($null -ne $parsed) {
            foreach ($prop in $parsed.PSObject.Properties) {
                $envMap[$prop.Name] = [string]$prop.Value
            }
        }
    }
    return $envMap
}

function Format-WindowsArg {
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Arg)
    if ($Arg.Length -gt 0 -and $Arg -notmatch '[\s"]') {
        return $Arg
    }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    $backslashes = 0
    for ($i = 0; $i -lt $Arg.Length; $i++) {
        $ch = $Arg[$i]
        if ($ch -eq '\') {
            $backslashes++
        } elseif ($ch -eq '"') {
            if ($backslashes -gt 0) {
                [void]$sb.Append('\', $backslashes * 2)
                $backslashes = 0
            }
            [void]$sb.Append('\"')
        } else {
            if ($backslashes -gt 0) {
                [void]$sb.Append('\', $backslashes)
                $backslashes = 0
            }
            [void]$sb.Append($ch)
        }
    }
    if ($backslashes -gt 0) {
        [void]$sb.Append('\', $backslashes * 2)
    }
    [void]$sb.Append('"')
    return $sb.ToString()
}

function Format-CommandLineArgs {
    param([string[]]$Arguments)
    if ($null -eq $Arguments -or $Arguments.Length -eq 0) {
        return ""
    }
    $formatted = foreach ($a in $Arguments) {
        Format-WindowsArg -Arg $a
    }
    return ($formatted -join " ")
}

function Wait-ForProcessExit {
    param(
        [Parameter(Mandatory = $true)][int]$TargetPid,
        [Parameter(Mandatory = $true)][int]$TimeoutSeconds,
        [Parameter(Mandatory = $true)][int]$IntervalMs
    )
    if ($TargetPid -le 0) {
        return
    }
    $proc = $null
    try {
        try {
            $proc = [System.Diagnostics.Process]::GetProcessById($TargetPid)
        } catch [System.ArgumentException] {
            Write-UpdaterLog "Exiting PID $TargetPid is already terminated."
            return
        }
        $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
        while (-not $proc.HasExited) {
            $remainingMs = [int][Math]::Ceiling(($deadline - [DateTime]::UtcNow).TotalMilliseconds)
            if ($remainingMs -le 0) {
                throw "Timed out after $TimeoutSeconds s waiting for exiting Hub PID $TargetPid to terminate."
            }
            $sliceMs = [Math]::Min($IntervalMs, $remainingMs)
            if ($sliceMs -lt 10) {
                $sliceMs = 10
            }
            if ($proc.WaitForExit($sliceMs)) {
                break
            }
            $proc.Refresh()
        }
        Write-UpdaterLog "Exiting PID $TargetPid terminated."
    } finally {
        if ($null -ne $proc) {
            $proc.Dispose()
        }
    }
}

function Move-PathWithRetry {
    param(
        [Parameter(Mandatory = $true)][string]$Source,
        [Parameter(Mandatory = $true)][string]$Destination,
        [Parameter(Mandatory = $true)][int]$TimeoutSeconds
    )
    if (-not (Test-Path -LiteralPath $Source)) {
        throw "Source path does not exist: $Source"
    }
    Ensure-ParentDirectory -FilePath $Destination
    $sameVolume = ([System.IO.Path]::GetPathRoot($Source) -ieq [System.IO.Path]::GetPathRoot($Destination))
    $isDir = Test-Path -LiteralPath $Source -PathType Container
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    $attempt = 0

    while ($true) {
        $attempt++
        try {
            if ($sameVolume) {
                if ($isDir) {
                    [System.IO.Directory]::Move($Source, $Destination)
                } else {
                    [System.IO.File]::Move($Source, $Destination)
                }
            } else {
                if ($isDir) {
                    Copy-Item -LiteralPath $Source -Destination $Destination -Recurse -Force
                    Remove-Item -LiteralPath $Source -Recurse -Force
                } else {
                    Copy-Item -LiteralPath $Source -Destination $Destination -Force
                    Remove-Item -LiteralPath $Source -Force
                }
            }
            return
        } catch {
            if ([DateTime]::UtcNow -ge $deadline) {
                throw "Failed to move '$Source' to '$Destination' after $attempt attempts: $($_.Exception.Message)"
            }
            Start-Sleep -Milliseconds 100
        }
    }
}

function Start-HubProcess {
    param(
        [Parameter(Mandatory = $true)][string]$ExePath,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [Parameter(Mandatory = $true)][int]$TargetPort,
        [string[]]$ExtraArgs = @(),
        [hashtable]$ExtraEnv = @{}
    )
    if (-not (Test-Path -LiteralPath $ExePath -PathType Leaf)) {
        throw "Hub executable not found: $ExePath"
    }
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $ExePath
    $psi.WorkingDirectory = $WorkingDirectory
    $psi.Arguments = Format-CommandLineArgs -Arguments $ExtraArgs
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
    $psi.RedirectStandardOutput = $false
    $psi.RedirectStandardError = $false
    $psi.EnvironmentVariables["PORT"] = [string]$TargetPort
    $psi.EnvironmentVariables["TOOLS_HUB_RESTARTING"] = "1"
    foreach ($key in $ExtraEnv.Keys) {
        $psi.EnvironmentVariables[$key] = [string]$ExtraEnv[$key]
    }
    $proc = [System.Diagnostics.Process]::Start($psi)
    if ($null -eq $proc) {
        throw "Failed to start Hub executable: $ExePath"
    }
    return $proc
}

function Stop-ChildProcess {
    param([System.Diagnostics.Process]$Process)
    if ($null -eq $Process) {
        return
    }
    try {
        if (-not $Process.HasExited) {
            Write-UpdaterLog "Terminating failing Hub process PID $($Process.Id)..."
            $Process.Kill()
            [void]$Process.WaitForExit(5000)
        }
    } catch {
        Write-UpdaterLog "Warning terminating process: $($_.Exception.Message)"
    }
}

function Wait-ForHealth {
    param(
        [Parameter(Mandatory = $true)][System.Diagnostics.Process]$Process,
        [Parameter(Mandatory = $true)][int]$TargetPort,
        [Parameter(Mandatory = $true)][int]$TimeoutSeconds,
        [Parameter(Mandatory = $true)][int]$IntervalMs
    )
    $healthUrl = "http://127.0.0.1:$TargetPort/api/hub/health"
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)

    while ($true) {
        $Process.Refresh()
        if ($Process.HasExited) {
            throw "Launched Hub process exited early with exit code $($Process.ExitCode)."
        }

        $resp = $null
        try {
            $req = [System.Net.WebRequest]::CreateHttp($healthUrl)
            $req.Method = "GET"
            $req.Proxy = $null
            $req.Timeout = 2000
            $req.ReadWriteTimeout = 2000
            $req.KeepAlive = $false

            $resp = [System.Net.HttpWebResponse]$req.GetResponse()
            if ([int]$resp.StatusCode -eq 200) {
                $stream = $resp.GetResponseStream()
                $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::UTF8)
                try {
                    $body = $reader.ReadToEnd()
                } finally {
                    $reader.Dispose()
                    $stream.Dispose()
                }
                $payload = $body | ConvertFrom-Json
                if ($null -ne $payload -and $payload.app -eq "tools-hub" -and $payload.status -eq "ok") {
                    Write-UpdaterLog "Health check succeeded on $healthUrl."
                    return
                }
            }
        } catch {
            # Not ready yet; continue polling until deadline.
        } finally {
            if ($null -ne $resp) {
                $resp.Close()
                $resp.Dispose()
            }
        }

        if ([DateTime]::UtcNow -ge $deadline) {
            throw "Timed out after $TimeoutSeconds s waiting for $healthUrl to become healthy."
        }
        Start-Sleep -Milliseconds $IntervalMs
    }
}

$ResolvedArgs = Resolve-LaunchArgs
$ResolvedEnv = Resolve-LaunchEnv

$TargetExe = Join-Path $RuntimeDirResolved $ExecutableName
$TargetInternal = Join-Path $RuntimeDirResolved "_internal"
$StagedExe = Join-Path $StagingDirResolved $ExecutableName
$StagedInternal = Join-Path $StagingDirResolved "_internal"
$BackupExe = Join-Path $BackupDirResolved $ExecutableName
$BackupInternal = Join-Path $BackupDirResolved "_internal"
$FailedDir = Join-Path $BackupDirResolved "failed"

$pidExited = $false
$movedOrigExe = $false
$movedOrigInternal = $false
$movedStagedExe = $false
$movedStagedInternal = $false
$newProc = $null

Write-UpdaterLog "Starting core update: RuntimeDir='$RuntimeDirResolved', StagingDir='$StagingDirResolved', BackupDir='$BackupDirResolved', ExitingPid=$ExitingPid, Port=$Port, From='$FromVersion', To='$ToVersion'"

try {
    if (-not (Test-Path -LiteralPath $RuntimeDirResolved -PathType Container)) {
        throw "Runtime directory does not exist: $RuntimeDirResolved"
    }

    # 1. Wait for exiting Hub process to terminate before touching ToolsHub.exe or _internal/.
    Wait-ForProcessExit -TargetPid $ExitingPid -TimeoutSeconds $ExitTimeoutSeconds -IntervalMs $PollIntervalMs
    $pidExited = $true

    # 2. Validate staged core payload before moving existing files out.
    if (-not (Test-Path -LiteralPath $StagedExe -PathType Leaf)) {
        throw "Staged executable not found: $StagedExe"
    }
    if (-not (Test-Path -LiteralPath $StagedInternal -PathType Container)) {
        throw "Staged _internal directory not found: $StagedInternal"
    }

    if ((Test-Path -LiteralPath $BackupExe) -or (Test-Path -LiteralPath $BackupInternal)) {
        throw "Backup directory already contains backup files: $BackupDirResolved"
    }
    if (-not (Test-Path -LiteralPath $BackupDirResolved -PathType Container)) {
        [void](New-Item -ItemType Directory -Path $BackupDirResolved -Force)
    }

    # 3. Move ONLY ToolsHub.exe and _internal/ into backup, then move staged files in.
    if (Test-Path -LiteralPath $TargetExe -PathType Leaf) {
        Write-UpdaterLog "Backing up $TargetExe -> $BackupExe"
        Move-PathWithRetry -Source $TargetExe -Destination $BackupExe -TimeoutSeconds $MoveRetryTimeoutSeconds
        $movedOrigExe = $true
    }
    if (Test-Path -LiteralPath $TargetInternal -PathType Container) {
        Write-UpdaterLog "Backing up $TargetInternal -> $BackupInternal"
        Move-PathWithRetry -Source $TargetInternal -Destination $BackupInternal -TimeoutSeconds $MoveRetryTimeoutSeconds
        $movedOrigInternal = $true
    }

    Write-UpdaterLog "Installing staged executable $StagedExe -> $TargetExe"
    Move-PathWithRetry -Source $StagedExe -Destination $TargetExe -TimeoutSeconds $MoveRetryTimeoutSeconds
    $movedStagedExe = $true

    Write-UpdaterLog "Installing staged _internal $StagedInternal -> $TargetInternal"
    Move-PathWithRetry -Source $StagedInternal -Destination $TargetInternal -TimeoutSeconds $MoveRetryTimeoutSeconds
    $movedStagedInternal = $true

    # 4. Launch replaced executable on preserved port and verify /api/hub/health.
    Write-UpdaterLog "Launching replaced executable $TargetExe on port $Port"
    $newProc = Start-HubProcess -ExePath $TargetExe -WorkingDirectory $RuntimeDirResolved -TargetPort $Port -ExtraArgs $ResolvedArgs -ExtraEnv $ResolvedEnv
    Wait-ForHealth -Process $newProc -TargetPort $Port -TimeoutSeconds $HealthTimeoutSeconds -IntervalMs $PollIntervalMs

    $newPid = $newProc.Id
    $newProc.Dispose()
    $newProc = $null

    Write-UpdateResult -Status "success" -LaunchedPid $newPid
    Write-UpdaterLog "Core update succeeded (PID $newPid)."
    exit 0
} catch {
    $primaryError = $_.Exception.Message
    Write-UpdaterLog "Core update failed: $primaryError"

    if ($null -ne $newProc) {
        Stop-ChildProcess -Process $newProc
        $newProc.Dispose()
        $newProc = $null
    }

    if (-not $pidExited) {
        Write-UpdaterLog "Exiting PID $ExitingPid did not terminate; leaving runtime files untouched."
        try {
            Write-UpdateResult -Status "rolled_back" -ErrorReason $primaryError -RollbackRelaunched $false -RollbackRelaunchHealthy $false
        } catch {
            Write-UpdaterLog "Failed to write update result record: $($_.Exception.Message)"
        }
        exit 1
    }

    $rollbackRelaunched = $false
    $rollbackRelaunchHealthy = $false
    $rollbackError = $null
    $rollbackPid = $null
    $relaunchProc = $null

    try {
        # Restore ToolsHub.exe and _internal/ from backup if any swap happened.
        if ($movedStagedExe -and (Test-Path -LiteralPath $TargetExe -PathType Leaf)) {
            $failedExe = Join-Path $FailedDir $ExecutableName
            Write-UpdaterLog "Moving failed $TargetExe -> $failedExe"
            Move-PathWithRetry -Source $TargetExe -Destination $failedExe -TimeoutSeconds $MoveRetryTimeoutSeconds
        }
        if ($movedStagedInternal -and (Test-Path -LiteralPath $TargetInternal -PathType Container)) {
            $failedInternal = Join-Path $FailedDir "_internal"
            Write-UpdaterLog "Moving failed $TargetInternal -> $failedInternal"
            Move-PathWithRetry -Source $TargetInternal -Destination $failedInternal -TimeoutSeconds $MoveRetryTimeoutSeconds
        }

        if ($movedOrigExe -and (Test-Path -LiteralPath $BackupExe -PathType Leaf)) {
            Write-UpdaterLog "Restoring $BackupExe -> $TargetExe"
            Move-PathWithRetry -Source $BackupExe -Destination $TargetExe -TimeoutSeconds $MoveRetryTimeoutSeconds
        }
        if ($movedOrigInternal -and (Test-Path -LiteralPath $BackupInternal -PathType Container)) {
            Write-UpdaterLog "Restoring $BackupInternal -> $TargetInternal"
            Move-PathWithRetry -Source $BackupInternal -Destination $TargetInternal -TimeoutSeconds $MoveRetryTimeoutSeconds
        }

        if (Test-Path -LiteralPath $TargetExe -PathType Leaf) {
            Write-UpdaterLog "Relaunching previous executable $TargetExe on port $Port"
            $relaunchProc = Start-HubProcess -ExePath $TargetExe -WorkingDirectory $RuntimeDirResolved -TargetPort $Port -ExtraArgs $ResolvedArgs -ExtraEnv $ResolvedEnv
            $rollbackRelaunched = $true
            $rollbackPid = $relaunchProc.Id
            Wait-ForHealth -Process $relaunchProc -TargetPort $Port -TimeoutSeconds $HealthTimeoutSeconds -IntervalMs $PollIntervalMs
            $rollbackRelaunchHealthy = $true
            Write-UpdaterLog "Rollback relaunch healthy (PID $rollbackPid)."
        } else {
            $rollbackError = "Previous executable missing after restore attempt: $TargetExe"
            Write-UpdaterLog $rollbackError
        }
    } catch {
        $rollbackError = $_.Exception.Message
        Write-UpdaterLog "Rollback recovery error: $rollbackError"
    } finally {
        if ($null -ne $relaunchProc) {
            $relaunchProc.Dispose()
        }
    }

    try {
        Write-UpdateResult -Status "rolled_back" -ErrorReason $primaryError -LaunchedPid $rollbackPid -RollbackRelaunched $rollbackRelaunched -RollbackRelaunchHealthy $rollbackRelaunchHealthy -RollbackError $rollbackError
    } catch {
        Write-UpdaterLog "Failed to write rollback result record: $($_.Exception.Message)"
    }
    exit 1
}
