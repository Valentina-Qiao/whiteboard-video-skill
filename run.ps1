param([Parameter(ValueFromRemainingArguments = $true)][string[]]$SkillArguments)
$ErrorActionPreference = 'Stop'
$runtimeDirectory = 'F:/Software part/codex/agent-runtime/whiteboard-video-skill'
if ($env:WHITEBOARD_RUNTIME) { $runtimeDirectory = $env:WHITEBOARD_RUNTIME }
$env:WHITEBOARD_RUNTIME = $runtimeDirectory
$pythonPath = $null
$runtimeConfig = Join-Path $runtimeDirectory 'runtime.json'
if (Test-Path -LiteralPath $runtimeConfig) {
    $configuredPython = (Get-Content -Raw -Encoding UTF8 -LiteralPath $runtimeConfig | ConvertFrom-Json).python
    if (Test-Path -LiteralPath $configuredPython) { $pythonPath = $configuredPython }
}
if ($env:WHITEBOARD_PYTHON -and (Test-Path -LiteralPath $env:WHITEBOARD_PYTHON)) {
    $pythonPath = $env:WHITEBOARD_PYTHON
}
if (-not $pythonPath) {
    $runtimePackages = Get-ChildItem -LiteralPath 'C:/Program Files/WindowsApps' -Directory -Filter 'OpenAI.CodexPrimaryRuntime*' -ErrorAction SilentlyContinue | Sort-Object Name -Descending
    foreach ($package in $runtimePackages) {
        $candidate = Join-Path $package.FullName 'dependencies/python/python.exe'
        if (Test-Path -LiteralPath $candidate) { $pythonPath = $candidate; break }
    }
}
if (-not $pythonPath) {
    $command = Get-Command python -ErrorAction SilentlyContinue
    if ($command -and $command.Source -notlike '*Microsoft/WindowsApps*' -and $command.Source -notlike '*Microsoft\WindowsApps*') { $pythonPath = $command.Source }
}
if (-not $pythonPath) { throw '找不到可用 Python。请设置 WHITEBOARD_PYTHON 为 Python 3.10+ 的绝对路径。' }
if ($SkillArguments.Count -eq 1 -and $SkillArguments[0] -eq 'setup') {
    & $pythonPath -m pip install --target (Join-Path $runtimeDirectory 'python') --upgrade -r (Join-Path $PSScriptRoot 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw '依赖安装失败，请检查联网情况。' }
} else {
    & $pythonPath (Join-Path $PSScriptRoot 'scripts/skill.py') @SkillArguments
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
