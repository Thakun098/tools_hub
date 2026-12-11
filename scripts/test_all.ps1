# Run every Tools Hub test suite with the paths each one needs. Exit code is non-zero if any suite fails.
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = $root
$srtPython = Join-Path $root 'plugins\free_srt\venv\Scripts\python.exe'
$imagePython = Join-Path $root 'plugins\image_universal_tools\venv\Scripts\python.exe'
$failed = @()

function Invoke-Suite($name, $directory, [scriptblock]$command) {
    Write-Host "== $name" -ForegroundColor Cyan
    Push-Location $directory
    try {
        $global:LASTEXITCODE = 0
        & $command
        if (-not $? -or $LASTEXITCODE -ne 0) { $script:failed += $name }
    } catch {
        Write-Host $_ -ForegroundColor Red
        $script:failed += $name
    } finally {
        Pop-Location
    }
}

Invoke-Suite 'hub' $root { & $srtPython -m pytest hub/tests -q -p no:cacheprovider }
Invoke-Suite 'free_srt (python)' (Join-Path $root 'plugins\free_srt') {
    & $srtPython -m pytest tests scratch -q -p no:cacheprovider --ignore=scratch/portable_smoke_test.py --ignore=scratch/test_app.py
}
Invoke-Suite 'free_srt (js)' (Join-Path $root 'plugins\free_srt') { node --test (Get-ChildItem scratch\*.mjs).FullName }
Invoke-Suite 'image_universal_tools' (Join-Path $root 'plugins\image_universal_tools') { & $imagePython -m unittest discover -s tests -q }

if ($failed) { Write-Host "FAILED: $($failed -join ', ')" -ForegroundColor Red; exit 1 }
Write-Host 'All suites passed' -ForegroundColor Green
