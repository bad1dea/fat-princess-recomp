<#
Windows setup, started by setup.bat: installs Git, Python and Visual Studio's C++ tools if they are missing (asks first),
then runs tools\setup.py, which builds the game from your own copy and starts it.

  -Yes       do not ask anything; online play is left alone unless -Online is given
  -Online    fill in the online settings without asking
  -Check     only check the tools and fetch the framework; needs no game files
  -NoStart   build, but do not start the game
#>
param([switch]$Yes, [switch]$Online, [switch]$Check, [switch]$NoStart)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location $root

function Stop-Setup($text) { Write-Host ''; Write-Host ('STOPPED: ' + $text); exit 1 }

# A new install changes PATH in the registry only; read it again so this window sees it.
function Update-Path {
    $env:PATH = (@([Environment]::GetEnvironmentVariable('PATH', 'Machine'), [Environment]::GetEnvironmentVariable('PATH', 'User'), $env:PATH) | Where-Object { $_ }) -join ';'
}

# The "python" that Windows ships only opens the Store, so a candidate has to run and be new enough.
function Find-Python {
    foreach ($c in @(@('py', '-3'), @('python'), @('python3'))) {
        if (-not (Get-Command $c[0] -ErrorAction SilentlyContinue)) { continue }
        $pre = @($c | Select-Object -Skip 1)
        $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
        $path = & $c[0] @pre -c 'import sys; print(sys.executable if sys.version_info >= (3, 9) else str())' 2>$null
        $ok = ($LASTEXITCODE -eq 0); $ErrorActionPreference = $old
        if ($ok -and $path) { return ([string]$path).Trim() }
    }
    return $null
}

function Find-VisualStudio {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    if (-not (Test-Path $vswhere)) { return $null }
    return (& $vswhere -latest -products '*' -property installationPath | Select-Object -First 1)
}

function Install-Tool($name, $id, $extra) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { Stop-Setup "$name is missing, and winget is not here to install it. Install $name yourself and run setup.bat again." }
    if (-not $Yes) {
        $answer = Read-Host "$name is needed. Install it now? (y/n)"
        if ($answer -notmatch '^[Yy]') { Stop-Setup "$name is needed." }
    }
    & winget install --id $id --exact --source winget --accept-package-agreements --accept-source-agreements @extra | Out-Host
    Update-Path
}

if ($root.Length -gt 60) { Stop-Setup "The folder path is too long for some of the tools: $root`nMove the folder to somewhere short, for example C:\fatprincess, and start again." }

Write-Host '== Checking the tools'
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Install-Tool 'Git' 'Git.Git' @() }
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Stop-Setup 'Git was not found after installing it. Restart the PC and run setup.bat again.' }
$python = Find-Python
if (-not $python) { Install-Tool 'Python' 'Python.Python.3.13' @(); $python = Find-Python }
if (-not $python) { Stop-Setup 'Python was not found after installing it. Restart the PC and run setup.bat again.' }
if (-not (Find-VisualStudio)) {
    # build_vs.ps1 checks for the exact components and adds any that are missing.
    Install-Tool 'Visual Studio 2022 Community (C++ tools, several GB)' 'Microsoft.VisualStudio.2022.Community' @('--override',
        '--passive --wait --norestart --add Microsoft.VisualStudio.Workload.NativeDesktop --includeRecommended --add Microsoft.VisualStudio.Component.VC.Llvm.Clang --add Microsoft.VisualStudio.Component.VC.Llvm.ClangToolset')
}
if (-not (Find-VisualStudio)) { Stop-Setup 'Visual Studio was not found after installing it. Restart the PC and run setup.bat again.' }
Write-Host ('  Python: ' + $python)

$setupArgs = @((Join-Path $root 'tools\setup.py'))
if ($Check) { $setupArgs += '--check' }
if ($NoStart) { $setupArgs += '--no-start' }
if ($Online) { $setupArgs += '--online' } elseif ($Yes) { $setupArgs += '--no-online' }
$env:PYTHONUTF8 = '1'
& $python @setupArgs
exit $LASTEXITCODE
