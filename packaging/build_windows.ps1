# Build CloudLogPicker on Windows 11 x64 (one-folder) and produce SHA-256 sums.
# Usage (PowerShell): ./packaging/build_windows.ps1
$ErrorActionPreference = "Stop"

# Windows PowerShell 5.1 does not stop on a native command's non-zero exit code.
function Invoke-Native([string]$What, [scriptblock]$Command) {
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit $LASTEXITCODE)" }
}

$running = Get-Process -Name CloudLogPicker -ErrorAction SilentlyContinue
if ($running) { throw "CloudLogPicker.exe is running (PID $($running.Id -join ', ')); close it before building" }

Invoke-Native "uv sync" { uv sync --group build }
Invoke-Native "gen_notices" { uv run python tools/gen_notices.py }
Invoke-Native "pyinstaller" { uv run pyinstaller --noconfirm --clean packaging/cloudlogpicker.spec --distpath dist --workpath build }
Copy-Item LICENSE, THIRD_PARTY_NOTICES, README.md, README.en.md dist/CloudLogPicker/

# The EXE is a windowed (GUI subsystem) app: `&` does not wait for it, so
# $LASTEXITCODE would be stale and Compress-Archive would race the running EXE.
$selfTestOut = Join-Path $env:TEMP "cloudlogpicker-selftest.out"
$selfTestErr = Join-Path $env:TEMP "cloudlogpicker-selftest.err"
$selfTest = Start-Process -FilePath "dist/CloudLogPicker/CloudLogPicker.exe" -ArgumentList "--self-test" `
    -PassThru -NoNewWindow -RedirectStandardOutput $selfTestOut -RedirectStandardError $selfTestErr
$null = $selfTest.Handle  # cache the handle, otherwise ExitCode can be $null after exit
if (-not $selfTest.WaitForExit(120000)) {
    Stop-Process -Id $selfTest.Id -Force
    throw "self-test timed out (likely blocked on an error dialog)"
}
Get-Content $selfTestOut
if ($selfTest.ExitCode -ne 0) { Get-Content $selfTestErr; throw "self-test failed (exit $($selfTest.ExitCode))" }

$version = (uv run python -c "import cloudlogpicker; print(cloudlogpicker.__version__)").Trim()
if ($LASTEXITCODE -ne 0) { throw "version lookup failed" }
$zip = "dist/CloudLogPicker-$version-win-x64.zip"
Compress-Archive -Path dist/CloudLogPicker -DestinationPath $zip -Force
Invoke-Native "sha256sums" { uv run python tools/sha256sums.py $zip }
