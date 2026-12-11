# ==============================================================================
#  Script Name      : install.ps1
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Installs UVT Fact Checker on Windows. Creates a private
#                     Python virtual environment, installs the Python packages
#                     UVT needs, copies the single-file app and runs
#                     'uvt --install' to create the uvt command. Adds the
#                     command folder to the user PATH. Never needs admin rights.
#  Requirements     : Windows 10/11, Windows PowerShell 5.1+, Python 3.10+
#  Associated Files : dist\uvt.pyz (built on demand by scripts\build.py),
#                     %LOCALAPPDATA%\UVT\ (install location), README.md
# ==============================================================================
[CmdletBinding()]
param(
    [switch]$Yes,
    [switch]$DryRun,
    [switch]$SkipDeps,
    [switch]$Uninstall,
    [switch]$Help
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$InstallDir = Join-Path $env:LOCALAPPDATA 'UVT'
if ($env:UVT_INSTALL_DIR) { $InstallDir = $env:UVT_INSTALL_DIR }

# Print a tagged status line.
function Write-Status {
    param([string]$Tag, [string]$Message)
    Write-Host ("[{0}] {1}" -f $Tag, $Message)
}

# Show usage.
function Show-Usage {
    Write-Host @"
Usage: powershell -ExecutionPolicy Bypass -File .\install.ps1 [-Yes] [-DryRun] [-SkipDeps] [-Uninstall]

  -Yes        Do not ask before installing packages.
  -DryRun     Show what would be done; change nothing.
  -SkipDeps   Install UVT itself but no dependencies (for re-installs).
  -Uninstall  Remove UVT and everything it created (asks first; with -DryRun only
              lists it). Saved reports are kept unless you say otherwise.

Installs to: $InstallDir  (override with the UVT_INSTALL_DIR environment variable)
After installing, open a new terminal and run:  uvt --doctor
Exit codes: 0 success, 1 error, 2 cancelled by the user.
"@
}

# Ask a yes/no question; -Yes and -DryRun answer yes.
function Confirm-Step {
    param([string]$Question)
    if ($Yes -or $DryRun) { return $true }
    $answer = Read-Host ("{0} [Y/n]" -f $Question)
    return ([string]::IsNullOrWhiteSpace($answer) -or $answer -match '^[Yy]')
}

# Run a native command (or only print it in dry-run mode) and fail on a non-zero exit code.
function Invoke-Step {
    param([string]$Exe, [string[]]$Arguments)
    if ($DryRun) {
        Write-Status 'DRY-RUN' ("{0} {1}" -f $Exe, ($Arguments -join ' '))
        return
    }
    # Native tools write progress to stderr; that must not abort the script.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        # Convert stderr records to plain text so 5.1 does not paint progress output as errors.
        & $Exe @Arguments 2>&1 | ForEach-Object { "$_" } | Out-Host
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
    }
    if ($code -ne 0) {
        throw ("Command failed with exit code {0}: {1} {2}" -f $code, $Exe, ($Arguments -join ' '))
    }
}

# Find a Python 3.10+ interpreter and return its full path.
function Find-Python {
    $candidates = @(
        @{ Exe = 'py'; Args = @('-3') },
        @{ Exe = 'python'; Args = @() },
        @{ Exe = 'python3'; Args = @() }
    )
    foreach ($candidate in $candidates) {
        if (-not (Get-Command $candidate.Exe -ErrorAction SilentlyContinue)) { continue }
        $probe = $candidate.Args + @('-c', 'import sys; print(sys.executable if sys.version_info >= (3, 10) else str())')
        $previous = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try { $found = (& $candidate.Exe @probe 2>$null | Select-Object -First 1) }
        finally { $ErrorActionPreference = $previous }
        if ($found -and (Test-Path -LiteralPath $found)) { return [string]$found }
    }
    throw 'Python 3.10 or newer was not found. Install it with:  winget install --id Python.Python.3.13 -e'
}

# Build dist\uvt.pyz when it does not exist yet and return its path.
function Get-Archive {
    param([string]$Python)
    $archive = Join-Path $ScriptDir 'dist\uvt.pyz'
    $builder = Join-Path $ScriptDir 'scripts\build.py'
    if ((Test-Path -LiteralPath $builder) -and (Test-Path -LiteralPath (Join-Path $ScriptDir 'src\uvt'))) {
        # Always rebuild in a source checkout so a pull followed by a re-install is never stale.
        Write-Status 'INFO' 'Building the single-file app...'
        Invoke-Step -Exe $Python -Arguments @($builder, 'build')
    }
    elseif (-not (Test-Path -LiteralPath $archive)) {
        throw 'dist\uvt.pyz is missing and scripts\build.py is not available to build it.'
    }
    return $archive
}

# Return $true when the virtual environment exists and its pip works.
function Test-VenvHealthy {
    param([string]$VenvPython)
    if (-not (Test-Path -LiteralPath $VenvPython)) { return $false }
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { & $VenvPython -m pip --version 2>&1 | Out-Null; $ok = ($LASTEXITCODE -eq 0) }
    finally { $ErrorActionPreference = $previous }
    return $ok
}

# Create the private virtual environment and install the Python packages.
function Install-Dependencies {
    param([string]$Python)
    $venv = Join-Path $InstallDir 'venv'
    $venvPython = Join-Path $venv 'Scripts\python.exe'
    if ($SkipDeps) {
        Write-Status 'INFO' 'Skipping dependency installation (-SkipDeps).'
    }
    else {
        Write-Status 'INFO' ("A private Python environment will be created at {0}" -f $venv)
        Write-Status 'INFO' 'Packages: yt-dlp, openai-whisper (pulls in PyTorch, a download of 1-3 GB), cryptography'
        if (-not (Confirm-Step 'Create the environment and install these packages now?')) {
            Write-Status 'INFO' 'Cancelled.'
            exit 2
        }
        if (-not (Test-VenvHealthy -VenvPython $venvPython)) {
            if ((Test-Path -LiteralPath $venv) -and (-not $DryRun)) {
                # A half-created environment (no pip) would fail forever; start clean.
                Remove-Item -LiteralPath $venv -Recurse -Force
            }
            Invoke-Step -Exe $Python -Arguments @('-m', 'venv', $venv)
        }
        Invoke-Step -Exe $venvPython -Arguments @('-m', 'pip', 'install', '--upgrade', 'pip')
        Invoke-Step -Exe $venvPython -Arguments @('-m', 'pip', 'install', '--upgrade', 'yt-dlp>=2025.10.22', 'openai-whisper>=20240930', 'cryptography>=42.0')
    }
    if (Test-Path -LiteralPath $venvPython) { return $venvPython }
    return $Python
}

# Copy the app into place and return the installed path.
function Install-App {
    param([string]$Archive)
    $target = Join-Path $InstallDir 'uvt.pyz'
    if ($DryRun) {
        Write-Status 'DRY-RUN' ("copy {0} -> {1}" -f $Archive, $target)
        return $target
    }
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    Copy-Item -LiteralPath $Archive -Destination $target -Force
    Write-Status 'OK' ("App installed: {0}" -f $target)
    return $target
}

# Add the uvt command folder to the user's PATH (no admin rights needed).
function Add-UserPath {
    param([string]$Folder)
    # Read the raw registry value so entries such as %USERPROFILE%\bin are kept unexpanded.
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
    $current = [string]$key.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
    $parts = @($current -split ';' | Where-Object { $_ -ne '' })
    if ($parts -contains $Folder) { $key.Close(); return }
    if ($DryRun) {
        $key.Close()
        Write-Status 'DRY-RUN' ("add {0} to the user PATH" -f $Folder)
        return
    }
    $key.SetValue('Path', (($parts + $Folder) -join ';'), [Microsoft.Win32.RegistryValueKind]::ExpandString)
    $key.Close()
    Write-Status 'OK' ("Added {0} to your PATH. Open a new terminal to use the 'uvt' command." -f $Folder)
}

# Remember a custom install folder (UVT_INSTALL_DIR) for this user, so later installs and
# "Update UVT" in the web interface reinstall to the same place instead of the default.
function Save-InstallDir {
    if (-not $env:UVT_INSTALL_DIR) { return }
    $saved = [Environment]::GetEnvironmentVariable('UVT_INSTALL_DIR', 'User')
    if ($saved -eq $InstallDir) { return }
    if ($DryRun) {
        Write-Status 'DRY-RUN' ("remember UVT_INSTALL_DIR={0} for this user" -f $InstallDir)
        return
    }
    [Environment]::SetEnvironmentVariable('UVT_INSTALL_DIR', $InstallDir, 'User')
    Write-Status 'OK' ("Remembered the install folder {0} (user variable UVT_INSTALL_DIR)." -f $InstallDir)
}

# Tell the user about anything left to do by hand.
function Write-Result {
    if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
        Write-Status 'WARNING' 'ffmpeg is not installed. Install it with:  winget install --id Gyan.FFmpeg -e'
    }
    if ($DryRun) {
        Write-Status 'OK' 'Dry run finished. Nothing was changed.'
    }
    else {
        Write-Status 'OK' 'Finished. Open a new terminal and check the installation with:  uvt --doctor'
    }
}

# Remove UVT: the installed app does the work ('uvt --uninstall'), so the
# installer and the app always agree on what UVT created.
function Invoke-Uninstall {
    $app = Join-Path $InstallDir 'uvt.pyz'
    if (-not (Test-Path -LiteralPath $app)) {
        Write-Status 'INFO' ("No installed app at {0}; nothing to uninstall there." -f $app)
        Write-Status 'INFO' 'If UVT lives elsewhere, set UVT_INSTALL_DIR to that folder and run this again.'
        return 0
    }
    $runtime = Join-Path $InstallDir 'venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $runtime)) { $runtime = Find-Python }
    $arguments = @($app, '--uninstall')
    if ($Yes) { $arguments += '--yes' }
    if ($DryRun) { $arguments += '--dry-run' }
    & $runtime @arguments | Out-Host
    return $LASTEXITCODE
}

function Invoke-Main {
    if ($Help) { Show-Usage; return 0 }
    if ($Uninstall) { return (Invoke-Uninstall) }
    $python = Find-Python
    Write-Status 'INFO' ("Python: {0}" -f $python)
    $archive = Get-Archive -Python $python
    $runtime = Install-Dependencies -Python $python
    $installed = Install-App -Archive $archive
    $binDir = Join-Path $InstallDir 'bin'
    $env:UVT_BIN_DIR = $binDir
    $env:UVT_SOURCE_DIR = $ScriptDir     # lets "Update UVT" in the web interface find this checkout
    Invoke-Step -Exe $runtime -Arguments @($installed, '--install')
    Add-UserPath -Folder $binDir
    Save-InstallDir
    Write-Result
    return 0
}

try {
    $exitCode = Invoke-Main
    exit $exitCode
}
catch {
    Write-Status 'ERROR' $_.Exception.Message
    exit 1
}
