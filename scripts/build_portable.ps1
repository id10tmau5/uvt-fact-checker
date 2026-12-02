# ==============================================================================
#  Script Name      : build_portable.ps1
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Builds the portable Windows edition: one ZIP that runs
#                     after unzipping, with no installation. It contains the
#                     official embeddable Python, UVT's packages (CPU-only
#                     PyTorch), an LGPL build of ffmpeg, the single-file app and
#                     launchers that keep every setting, key, report and model
#                     inside the folder (deleting the folder removes UVT).
#  Requirements     : Windows 10/11, Windows PowerShell 5.1+ or PowerShell 7,
#                     internet access, Python 3.10+ on the build machine (to
#                     build uvt.pyz), about 3 GB of free space
#  Associated Files : requirements.txt, scripts/build.py, dist/ (output:
#                     UVT-Portable-<version>-win64.zip),
#                     .github/workflows/release.yml (runs this on each release)
# ==============================================================================
param(
    [string]$PythonVersion = '3.12.10',
    [string]$FfmpegUrl = 'https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-lgpl.zip',
    [string]$OutputDir = '',
    [switch]$Help
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
if (-not $OutputDir) { $OutputDir = Join-Path $Root 'dist' }

# Print a tagged status line.
function Write-Status {
    param([string]$Tag, [string]$Message)
    Write-Host ("[{0}] {1}" -f $Tag, $Message)
}

# Run a native program; stop with its output when it fails.
function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments)
    $ErrorActionPreference = 'Continue'           # native stderr is progress text, not an error
    & $Exe @Arguments | Out-Host
    if ($LASTEXITCODE -ne 0) { throw ("{0} failed with exit code {1}" -f $Exe, $LASTEXITCODE) }
}

# Download a file over HTTPS.
function Get-Download {
    param([string]$Url, [string]$Path)
    Write-Status 'INFO' ("Downloading {0}" -f $Url)
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $Url -OutFile $Path -UseBasicParsing
}

# Read UVT's version from the package.
function Get-UvtVersion {
    $init = Get-Content -LiteralPath (Join-Path $Root 'src\uvt\__init__.py') -Raw -Encoding UTF8
    if ($init -match '__version__\s*=\s*"([^"]+)"') { return $Matches[1] }
    throw 'Could not read __version__ from src\uvt\__init__.py'
}

# Find a Python 3.10+ on the build machine (only used to build uvt.pyz).
function Find-BuildPython {
    foreach ($candidate in @(@('py', '-3'), @('python'), @('python3'))) {
        $exe = $candidate[0]
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
        $rest = @($candidate | Select-Object -Skip 1)
        $ok = & $exe @rest -c 'import sys; print(sys.version_info >= (3, 10))' 2>$null
        if ($ok -eq 'True') { return ,$candidate }
    }
    throw 'Python 3.10+ is needed on the build machine to build uvt.pyz.'
}

# Unpack the embeddable Python and let it use site-packages.
function Install-EmbeddedPython {
    param([string]$Folder, [string]$Work)
    $zip = Join-Path $Work 'python-embed.zip'
    Get-Download -Url ("https://www.python.org/ftp/python/{0}/python-{0}-embed-amd64.zip" -f $PythonVersion) -Path $zip
    Expand-Archive -LiteralPath $zip -DestinationPath $Folder -Force
    # The ._pth file turns site-packages off by default; switch it on so pip-installed packages load.
    $pth = Get-ChildItem -LiteralPath $Folder -Filter 'python*._pth' | Select-Object -First 1
    $lines = Get-Content -LiteralPath $pth.FullName | ForEach-Object { if ($_ -eq '#import site') { 'import site' } else { $_ } }
    Set-Content -LiteralPath $pth.FullName -Value $lines -Encoding ASCII
    $getPip = Join-Path $Work 'get-pip.py'
    Get-Download -Url 'https://bootstrap.pypa.io/get-pip.py' -Path $getPip
    Invoke-Checked -Exe (Join-Path $Folder 'python.exe') -Arguments @($getPip, '--no-warn-script-location')
}

# Install CPU-only PyTorch and UVT's packages into the embedded Python.
function Install-Packages {
    param([string]$Python)
    Invoke-Checked -Exe $Python -Arguments @('-m', 'pip', 'install', '--no-warn-script-location', '--index-url', 'https://download.pytorch.org/whl/cpu', 'torch')
    Invoke-Checked -Exe $Python -Arguments @('-m', 'pip', 'install', '--no-warn-script-location', '-r', (Join-Path $Root 'requirements.txt'))
}

# Add ffmpeg (LGPL build) with its licence notice.
function Install-Ffmpeg {
    param([string]$Folder, [string]$Work)
    $zip = Join-Path $Work 'ffmpeg.zip'
    Get-Download -Url $FfmpegUrl -Path $zip
    $unpacked = Join-Path $Work 'ffmpeg'
    Expand-Archive -LiteralPath $zip -DestinationPath $unpacked -Force
    New-Item -ItemType Directory -Force -Path $Folder | Out-Null
    foreach ($name in @('ffmpeg.exe', 'ffprobe.exe', 'LICENSE.txt')) {
        $found = Get-ChildItem -LiteralPath $unpacked -Recurse -Filter $name | Select-Object -First 1
        if ($found) { Copy-Item -LiteralPath $found.FullName -Destination $Folder }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $Folder 'ffmpeg.exe'))) { throw 'ffmpeg.exe was not found in the download.' }
}

# Write the launchers and the read-me that go next to the app.
function Write-Launchers {
    param([string]$Folder, [string]$Version)
    $common = @(
        '@echo off',
        'setlocal',
        'rem Portable UVT: everything it saves stays in the "data" folder next to this file.',
        'set "HERE=%~dp0"',
        'set "UVT_HOME=%HERE%data"',
        'set "PATH=%HERE%ffmpeg;%PATH%"'
    )
    Set-Content -LiteralPath (Join-Path $Folder 'UVT.cmd') -Encoding ASCII -Value ($common + @('"%HERE%python\python.exe" "%HERE%app\uvt.pyz" %*'))
    Set-Content -LiteralPath (Join-Path $Folder 'UVT Web Interface.cmd') -Encoding ASCII -Value ($common + @(
        '"%HERE%python\python.exe" "%HERE%app\uvt.pyz" --gui --background',
        'if errorlevel 1 pause'))
    $readme = @"
UVT Fact Checker $Version - portable Windows edition
=====================================================

Nothing to install. Unzip this folder anywhere (a USB stick works too), then:

  * Double-click "UVT Web Interface.cmd" for the web interface in your browser.
  * Or open a terminal in this folder and run:  UVT.cmd "https://video-link"
    (UVT.cmd --help lists every option.)

Everything UVT saves - settings, encrypted API keys, reports, downloaded speech
models - stays in the "data" folder here. To remove UVT, stop the web
interface (System tab > Shut down completely) and delete this folder.

Get an API key: see "Get an API key" in the README:
https://github.com/id10tmau5/uvt-fact-checker#get-an-api-key

Included third-party software (see THIRD-PARTY-NOTICES.txt):
  Python (PSF License), PyTorch (BSD-3-Clause), OpenAI Whisper (MIT),
  yt-dlp (Unlicense), cryptography (Apache-2.0/BSD), ffmpeg (LGPL-2.1+,
  build from https://github.com/BtbN/FFmpeg-Builds; source: https://ffmpeg.org).
"@
    Set-Content -LiteralPath (Join-Path $Folder 'README-PORTABLE.txt') -Encoding UTF8 -Value $readme
    Copy-Item -LiteralPath (Join-Path $Root 'LICENSE') -Destination (Join-Path $Folder 'LICENSE.txt')
    Copy-Item -LiteralPath (Join-Path $Root 'NOTICE') -Destination (Join-Path $Folder 'NOTICE.txt')
    Copy-Item -LiteralPath (Join-Path $Root 'THIRD-PARTY-NOTICES.md') -Destination (Join-Path $Folder 'THIRD-PARTY-NOTICES.txt')
}

function Invoke-Main {
    if ($Help) {
        Write-Host "Builds dist\UVT-Portable-<version>-win64.zip. Options: -PythonVersion 3.12.10 -FfmpegUrl <zip> -OutputDir <folder>"
        return 0
    }
    $version = Get-UvtVersion
    $work = Join-Path ([IO.Path]::GetTempPath()) ('uvt-portable-' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
    $stage = Join-Path $work 'UVT-Portable'
    New-Item -ItemType Directory -Force -Path $stage, (Join-Path $stage 'app'), (Join-Path $stage 'data') | Out-Null
    try {
        Write-Status 'STEP' 'Building uvt.pyz'
        $buildPython = Find-BuildPython
        $exe = $buildPython[0]
        $rest = @($buildPython | Select-Object -Skip 1)
        Invoke-Checked -Exe $exe -Arguments ($rest + @((Join-Path $Root 'scripts\build.py'), 'build', '--output', (Join-Path $stage 'app\uvt.pyz')))
        Write-Status 'STEP' ("Embedding Python {0}" -f $PythonVersion)
        Install-EmbeddedPython -Folder (Join-Path $stage 'python') -Work $work
        Write-Status 'STEP' 'Installing packages (CPU-only PyTorch, Whisper, yt-dlp, cryptography)'
        Install-Packages -Python (Join-Path $stage 'python\python.exe')
        Write-Status 'STEP' 'Adding ffmpeg'
        Install-Ffmpeg -Folder (Join-Path $stage 'ffmpeg') -Work $work
        Write-Launchers -Folder $stage -Version $version
        Write-Status 'STEP' 'Checking the result'
        $env:UVT_HOME = Join-Path $stage 'data'
        $env:PATH = (Join-Path $stage 'ffmpeg') + ';' + $env:PATH        # as UVT.cmd does
        Invoke-Checked -Exe (Join-Path $stage 'python\python.exe') -Arguments @((Join-Path $stage 'app\uvt.pyz'), '--doctor')
        Remove-Item Env:\UVT_HOME
        Get-ChildItem -LiteralPath (Join-Path $stage 'data') -Force | Remove-Item -Recurse -Force     # ship an empty data folder
        New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
        $zip = Join-Path $OutputDir ("UVT-Portable-{0}-win64.zip" -f $version)
        if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
        Write-Status 'STEP' ("Compressing to {0}" -f $zip)
        Compress-Archive -Path $stage -DestinationPath $zip -CompressionLevel Optimal
        Write-Status 'OK' ("Portable build ready: {0} ({1:N0} MB)" -f $zip, ((Get-Item -LiteralPath $zip).Length / 1MB))
        return 0
    }
    finally {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}

try { exit (Invoke-Main) }
catch { Write-Status 'ERROR' $_.Exception.Message; exit 1 }
