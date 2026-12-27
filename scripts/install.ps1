# Install HOI4 vs AI for one Windows user: a Python environment of its own, the package (copied,
# not linked, so the download folder can be deleted afterwards), the checks, and a desktop shortcut.
# Nothing outside -Target and the desktop is changed; the computer's own Python packages are not
# touched. Run by Install.cmd.
param(
    [string]$Target = (Join-Path $env:LOCALAPPDATA "HOI4 vs AI"),
    [switch]$NoShortcut
)
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot

function Stop-Install($message) {
    Write-Host ""
    Write-Host "PROBLEM  $message"
    exit 1
}

function Find-Python {
    foreach ($candidate in @(@("py", "-3"), @("python"), @("python3"))) {
        $exe = $candidate[0]
        $pre = @($candidate | Select-Object -Skip 1)
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
        $found = & $exe @pre -c "import sys, tkinter, venv; print(sys.executable) if sys.version_info >= (3, 10) else None" 2>$null
        if ($LASTEXITCODE -eq 0 -and $found) { return ($found | Select-Object -Last 1) }
    }
    return $null
}

# What to install: a built package beside this script's folder, else this folder itself.
$source = Get-ChildItem -Path $root, (Join-Path $root "dist") -Filter "hoi4_agent_harness-*.whl" -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
if (-not $source) {
    if (-not (Test-Path (Join-Path $root "pyproject.toml"))) { Stop-Install "nothing to install was found in $root. Download the whole folder again." }
    $source = $root
}

Write-Host "Looking for Python..."
$python = Find-Python
if (-not $python) {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        $answer = Read-Host "Python is needed and was not found. Install it now with Windows' own installer (winget)? [Y/n]"
        if ($answer -eq "" -or $answer -match "^[yY]") {
            winget install --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
            $env:Path = [Environment]::GetEnvironmentVariable("Path", "User") + ";" + [Environment]::GetEnvironmentVariable("Path", "Machine")
            $python = Find-Python
        }
    }
    if (-not $python) { Stop-Install "Python 3.10 or newer is needed. Get it from https://www.python.org/downloads/ (leave 'tcl/tk' ticked), then run Install.cmd again." }
}

$venv = Join-Path $Target "venv"
$own = Join-Path $venv "Scripts\python.exe"
if (Test-Path $own) {
    & $own -c "import sys" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "The earlier installation is broken (its Python is gone); making it again."
    }
}
if (-not (Test-Path $own) -or $LASTEXITCODE -ne 0) {
    if (Test-Path (Join-Path $venv "pyvenv.cfg")) { Remove-Item -Recurse -Force -Confirm:$false $venv }
    Write-Host "Making an environment in $venv ..."
    & $python -m venv $venv
    if ($LASTEXITCODE -ne 0) { Stop-Install "the environment could not be made in $venv." }
}

Write-Host "Installing (a minute or two)..."
& $own -m pip install --disable-pip-version-check --quiet --upgrade --force-reinstall $source
if ($LASTEXITCODE -ne 0) { Stop-Install "the package did not install. An internet connection is needed for this step." }
# Map pictures for the AI's view of the world. Without them it plays the same, from text.
& $own -m pip install --disable-pip-version-check --quiet "numpy>=1.24" "pillow>=10"
if ($LASTEXITCODE -ne 0) { Write-Host "note     map pictures were not installed; the AI works without them." }

# An older hoi4-harness command elsewhere on this PC is reported, never changed.
foreach ($old in @(Get-Command hoi4-harness -All -ErrorAction SilentlyContinue)) {
    & $old.Source --version *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "note     the command $($old.Source) is a broken older installation (what it pointed to is gone)."
        Write-Host "         This installation does not use it. To remove it: pip uninstall hoi4-agent-harness"
    }
}

Write-Host ""
Write-Host "Checking this PC:"
& $own -m hoi4_harness.cli check
$problems = $LASTEXITCODE

if (-not $NoShortcut) {
    & $own -m hoi4_harness.cli play-ai --shortcut
    if ($LASTEXITCODE -ne 0) { Stop-Install "the desktop shortcut could not be made." }
}

Write-Host ""
if ($problems -ne 0) {
    Write-Host "Installed. Fix the PROBLEM lines above before you press Play."
} elseif (-not $NoShortcut) {
    Write-Host "Installed. Double-click 'Play HOI4 vs AI' on your desktop."
} else {
    Write-Host "Installed."
}
exit 0
