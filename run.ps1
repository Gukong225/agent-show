param(
    [string]$BindAddress = '127.0.0.1',
    [ValidateRange(0, 65535)][int]$Port = 3000,
    [string]$DataDir,
    [string]$ModelsConfig,
    [string]$ToolsConfig,
    [string]$SkillsConfig,
    [string]$ValidatorsConfig,
    [switch]$Chat,
    [string]$SessionId
)

$pythonExe = $env:TERRA_PYTHON
if (-not $pythonExe) {
    $bundledPython = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
    if (Test-Path -LiteralPath $bundledPython) {
        $pythonExe = $bundledPython
    } else {
        $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
        if ($pythonCommand -and $pythonCommand.Source -notlike '*WindowsApps*') {
            $pythonExe = $pythonCommand.Source
        } else {
            throw 'Python 3.11+ was not found. Set TERRA_PYTHON to the full path of python.exe.'
        }
    }
}
$launchArgs = @('-B', '-X', 'utf8', (Join-Path $PSScriptRoot 'main.py'), '--host', $BindAddress, '--port', "$Port")
if ($DataDir) { $launchArgs += @('--data-dir', $DataDir) }
if ($ModelsConfig) { $launchArgs += @('--models-config', $ModelsConfig) }
if ($ToolsConfig) { $launchArgs += @('--tools-config', $ToolsConfig) }
if ($SkillsConfig) { $launchArgs += @('--skills-config', $SkillsConfig) }
if ($ValidatorsConfig) { $launchArgs += @('--validators-config', $ValidatorsConfig) }
if ($SessionId -and -not $Chat) { throw '-SessionId requires -Chat.' }
if ($Chat) {
    $launchArgs += 'chat'
    if ($SessionId) { $launchArgs += @('--session-id', $SessionId) }
}
& $pythonExe @launchArgs
exit $LASTEXITCODE
