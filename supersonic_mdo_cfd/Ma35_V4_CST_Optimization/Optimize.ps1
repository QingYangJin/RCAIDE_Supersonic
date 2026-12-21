param(
    [string]$RunName = ('DE_' + (Get-Date -Format 'yyyyMMdd_HHmmss_fff')),
    [ValidateRange(1, 16)][int]$Workers = 8,
    [ValidateRange(1, 10)][int]$Generations = 10,
    [int]$Seed = 35124,
    [switch]$ResumeRefinement
)

$ErrorActionPreference = 'Stop'
if ($RunName -notmatch '^[A-Za-z0-9_-]+$') {
    throw 'RunName must contain only letters, digits, underscores or hyphens.'
}
$python = Join-Path (Split-Path -Parent $PSScriptRoot) '.venv\python.exe'
$scratch = Join-Path $PSScriptRoot '.scratch'
New-Item -ItemType Directory -Path $scratch -Force | Out-Null
$settings = @{
    OPENBLAS_NUM_THREADS = '1'
    OMP_NUM_THREADS = '1'
    MKL_NUM_THREADS = '1'
    NUMEXPR_NUM_THREADS = '1'
    TEMP = $scratch
    TMP = $scratch
    NUMBA_CACHE_DIR = $scratch
}
$previous = @{}
Push-Location -LiteralPath $PSScriptRoot
try {
    foreach ($name in $settings.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $settings[$name], 'Process')
    }
    $options = @('--workers', $Workers, '--generations', $Generations, '--seed', $Seed)
    if ($ResumeRefinement) { $options += '--resume-refinement' }
    & $python -B -m ma25_mvp.optimize_v4 --baseline baseline --output "runs\$RunName" @options
    if ($LASTEXITCODE -ne 0) { throw "Optimization exited with code $LASTEXITCODE." }
}
finally {
    foreach ($name in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
    }
    Pop-Location
}
