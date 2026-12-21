param(
    [string]$Run = "ma35-v4-nsga2",
    [ValidateRange(1, 61)][int]$Workers = 4,
    [switch]$VerifyOnly,
    [switch]$AllowPendingWindTunnel
)

$ErrorActionPreference = 'Stop'
$environment = Join-Path (Split-Path -Parent $PSScriptRoot) '.venv'
$projectPython = Join-Path $environment 'python.exe'
if (-not (Test-Path -LiteralPath $projectPython -PathType Leaf)) {
    $projectPython = Join-Path $environment 'Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $projectPython -PathType Leaf)) {
    throw "Project Python not found under $environment"
}
$localPackages = Join-Path $PSScriptRoot 'tools\python'
$previousPythonPath = $env:PYTHONPATH
$previousOpenBlas = $env:OPENBLAS_NUM_THREADS
$previousMkl = $env:MKL_NUM_THREADS
$previousOmp = $env:OMP_NUM_THREADS
Push-Location -LiteralPath $PSScriptRoot
try {
    $env:PYTHONPATH = $localPackages
    $env:OPENBLAS_NUM_THREADS = '1'
    $env:MKL_NUM_THREADS = '1'
    $env:OMP_NUM_THREADS = '1'
    $optimizerArgs = @('-B', '-m', 'nsga2.optimize', '--run', $Run, '--workers', "$Workers")
    if ($VerifyOnly) { $optimizerArgs += '--verify-only' }
    if ($AllowPendingWindTunnel) { $optimizerArgs += '--allow-pending-wind-tunnel' }
    & $projectPython @optimizerArgs
    $optimizerExit = $LASTEXITCODE
}
finally {
    Pop-Location
    $env:PYTHONPATH = $previousPythonPath
    $env:OPENBLAS_NUM_THREADS = $previousOpenBlas
    $env:MKL_NUM_THREADS = $previousMkl
    $env:OMP_NUM_THREADS = $previousOmp
}
exit $optimizerExit
