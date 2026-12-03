param(
    [string]$PythonExe = "python",
    [string]$Wheelhouse = "",
    [string]$OutputRoot = "dist/etapa18",
    [switch]$SkipTests
)
$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
Set-Location -LiteralPath $ProjectRoot

function Invoke-ProjectPython {
    param([string[]]$Arguments)
    $ErrorActionPreference = "Continue"
    & $PythonExe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Python encerrou com código $LASTEXITCODE." }
}

$required = (Get-Content -LiteralPath ".python-version" -Raw).Trim()
$actual = Invoke-ProjectPython -Arguments @("-c", "import sys, struct; print(sys.version.split()[0], struct.calcsize('P') * 8)")
if ($actual -ne "$required 64") { throw "Use CPython $required x64 em um ambiente de build isolado." }

if (!$Wheelhouse) {
    $Wheelhouse = Join-Path $ProjectRoot "build/etapa18-wheelhouse"
    Invoke-ProjectPython -Arguments @("-m", "pip", "--isolated", "download", "--index-url", "https://pypi.org/simple",
        "--require-hashes", "--only-binary=:all:", "--dest", $Wheelhouse, "-r", "requirements-build.txt")
}
$Wheelhouse = (Resolve-Path -LiteralPath $Wheelhouse).Path
Invoke-ProjectPython -Arguments @("-m", "pip", "--isolated", "install", "--no-index", "--no-user", "--require-hashes",
    "--only-binary=:all:", "--find-links", $Wheelhouse, "--force-reinstall", "-r", "requirements-build.txt")
Invoke-ProjectPython -Arguments @("-m", "pip", "check")
Invoke-ProjectPython -Arguments @("-m", "compileall", "-q", "src", "scripts", "tests")
if (!$SkipTests) {
    $env:QT_QPA_PLATFORM = "offscreen"
    Invoke-ProjectPython -Arguments @("-m", "pytest", "-q", "tests")
}
$candidate = Invoke-ProjectPython -Arguments @("-m", "scripts.fatec_package", $OutputRoot, $Wheelhouse) |
    Select-Object -Last 1
& (Join-Path $PSScriptRoot "verify_candidate.ps1") -Candidate $candidate -Repeats 1
Write-Output $candidate
