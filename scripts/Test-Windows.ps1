# ==============================================================================
#  Script Name      : Test-Windows.ps1
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Unattended Windows acceptance test for UVT. Asks every
#                     question up front (missing tools, repository folder and
#                     clone URL, install folder, API key, test video),
#                     then gets the code, dry-runs and runs install.ps1, checks
#                     the uvt command, the background web interface, one real
#                     fact-check and a second install, and writes a PASS/FAIL
#                     summary plus a full log to a folder on the Desktop.
#  Requirements     : Windows 10/11, Windows PowerShell 5.1+, internet access.
#                     Started from an Administrator window, it reopens itself
#                     in a normal-user window (the test must not run elevated).
#  Associated Files : install.ps1, %LOCALAPPDATA%\UVT\ (default install;
#                     UVT_INSTALL_DIR overrides),
#                     %APPDATA%\UVT\ (settings, web_session.json),
#                     %USERPROFILE%\UVT_transcripts\ (the test report),
#                     Desktop\UVT-Windows-Test-<time>\ (log.txt, summary.txt)
# ==============================================================================
param(
    [string]$RepoDir = '',          # empty: ask (an existing clone is offered first)
    [string]$Branch = 'main',
    [string]$RepoUrl = '',          # empty: ask (SSH by default)
    [string]$InstallTo = '',        # empty: ask (default %LOCALAPPDATA%\UVT or UVT_INSTALL_DIR)
    [int]$Port = 8787,
    [switch]$Relaunched,
    [switch]$Help
)

# Native tools write progress to stderr; under 'Stop' Windows PowerShell 5.1 would abort on it.
$ErrorActionPreference = 'Continue'
$ScriptVersion = '2.0.0'
$ScriptPath = $MyInvocation.MyCommand.Path
# Only the options given on the command line are passed on when the script reopens itself.
$BoundOptions = @{}
foreach ($name in $PSBoundParameters.Keys) { $BoundOptions[$name] = $PSBoundParameters[$name] }
$RepoName = 'uvt-fact-checker'
$HttpsUrl = 'https://github.com/id10tmau5/uvt-fact-checker.git'     # the project's public repository
# Run from inside a clone (scripts\Test-Windows.ps1)? Then that clone and its origin (a fork, for example) are the defaults.
$OwnClone = ''
if ($ScriptPath) {
    $parent = Split-Path -Parent (Split-Path -Parent $ScriptPath)
    if ($parent -and (Test-Path -LiteralPath (Join-Path $parent '.git'))) { $OwnClone = $parent }
}
if ($OwnClone -and (Get-Command git -ErrorAction SilentlyContinue)) {
    $origin = (& git -C $OwnClone remote get-url origin 2>$null)
    if ($origin -match 'github\.com[:/](.+?)(\.git)?$') { $HttpsUrl = 'https://github.com/{0}.git' -f $Matches[1] }
}
$SshUrl = $HttpsUrl -replace '^https://github\.com/', 'git@github.com:'
$MinFreeGB = 4                                 # PyTorch, Whisper and the Python environment need about 2-3 GB
$ConfigDir = Join-Path $env:APPDATA 'UVT'
$IncludeUpdateCheck = $true
# Set by Set-InstallDir once the install folder is chosen.
$InstallDir = ''
$BinDir = ''
$UvtCmd = ''
$DefaultVideo = 'https://www.youtube.com/watch?v=jNQXAC9IVRw'
$Providers = @(
    @{ Id = 'gemini'; Label = 'Google / Gemini' },
    @{ Id = 'openai'; Label = 'OpenAI / ChatGPT' },
    @{ Id = 'anthropic'; Label = 'Anthropic / Claude' },
    @{ Id = 'perplexity'; Label = 'Perplexity AI' },
    @{ Id = 'xai'; Label = 'xAI / Grok' },
    @{ Id = 'deepseek'; Label = 'DeepSeek' }
)
$Results = New-Object System.Collections.Generic.List[object]

# --- small helpers ------------------------------------------------------------------

# Print the usage text.
function Show-Usage {
    Write-Host @"
Test-Windows.ps1 $ScriptVersion - unattended Windows test for UVT.

Run it from any PowerShell window (an Administrator window reopens it as a normal user):
    powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\uvt-fact-checker\scripts\Test-Windows.ps1"

Every question is asked at the start; after that it runs on its own (about 20-45 minutes,
mostly the PyTorch download) and writes Desktop\UVT-Windows-Test-<time>\summary.txt and log.txt.

Options: -RepoDir <folder>  -RepoUrl <url>  -InstallTo <folder>  -Branch <name>  -Port <number>  -Help
Folders and the clone URL left out are asked for at the start.
(-Relaunched is set internally on the normal-user copy.)
"@
}

# Print a tagged status line (also captured by the transcript).
function Write-Status {
    param([string]$Tag, [string]$Message)
    $color = 'Gray'
    if ($Tag -eq 'PASS' -or $Tag -eq 'OK') { $color = 'Green' }
    elseif ($Tag -eq 'WARN' -or $Tag -eq 'SKIP') { $color = 'Yellow' }
    elseif ($Tag -eq 'FAIL' -or $Tag -eq 'ERROR') { $color = 'Red' }
    elseif ($Tag -eq 'STEP') { $color = 'Cyan' }
    Write-Host ("[{0}] {1}" -f $Tag, $Message) -ForegroundColor $color
}

# Record one test result for the summary.
function Add-Result {
    param([string]$Step, [string]$Status, [string]$Detail)
    $Results.Add([pscustomobject]@{ Step = $Step; Status = $Status; Detail = $Detail })
    Write-Status $Status ("{0}: {1}" -f $Step, $Detail)
}

# Ask a yes/no question; Enter takes the default.
function Confirm-Choice {
    param([string]$Question, [bool]$Default = $true)
    $hint = '[y/N]'
    if ($Default) { $hint = '[Y/n]' }
    $answer = Read-Host ("{0} {1}" -f $Question, $hint)
    if ([string]::IsNullOrWhiteSpace($answer)) { return $Default }
    return ($answer -match '^[Yy]')
}

# Run a native command, echo and keep its output, and return the exit code and text.
function Invoke-Native {
    param([string]$Exe, [string[]]$Arguments)
    $lines = New-Object System.Collections.Generic.List[string]
    & $Exe @Arguments 2>&1 | ForEach-Object {
        $line = "$_"
        $lines.Add($line)
        Write-Host $line
    }
    $code = $LASTEXITCODE
    return [pscustomobject]@{ Code = $code; Output = ($lines -join "`n") }
}

# Reload PATH from the registry, as a new terminal would see it.
function Update-SessionPath {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = (@($machine, $user) | Where-Object { $_ }) -join ';'
}

# Return $true when this window runs with Administrator rights.
function Test-Elevated {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# Reopen this script in a normal-user window. Explorer runs as the signed-in user without
# elevation, so a .cmd it opens is not elevated either. Returns $true when the window was asked for.
function Start-AsNormalUser {
    $launcher = Join-Path $env:TEMP ('UVT-Windows-Test-{0}.cmd' -f (Get-Date -Format 'yyyyMMddHHmmss'))
    $powershell = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
    # cmd.exe expands %; double it so paths are passed through unchanged.
    $quote = { param([string]$Text) '"' + $Text.Replace('%', '%%') + '"' }
    $command = '{0} -NoProfile -ExecutionPolicy Bypass -File {1} -Relaunched' -f (& $quote $powershell), (& $quote $ScriptPath)
    foreach ($name in @('RepoDir', 'RepoUrl', 'InstallTo', 'Branch', 'Port')) {
        if ($BoundOptions.ContainsKey($name)) {
            # A trailing \ before the closing quote would escape it.
            $command += (' -{0} {1}' -f $name, (& $quote ([string]$BoundOptions[$name]).TrimEnd('\')))
        }
    }
    $lines = @(
        '@echo off',
        'title UVT Windows test (normal user)',
        $command,
        'echo.',
        'pause',
        '(goto) 2>nul & del "%~f0"'
    )
    try { Set-Content -LiteralPath $launcher -Value $lines -Encoding Default -ErrorAction Stop }
    catch { Write-Status 'ERROR' ("Could not write {0}: {1}" -f $launcher, $_.Exception.Message); return $false }
    try { Start-Process -FilePath (Join-Path $env:WINDIR 'explorer.exe') -ArgumentList ('"{0}"' -f $launcher) -ErrorAction Stop }
    catch { Write-Status 'ERROR' ("Could not open a normal-user window: {0}" -f $_.Exception.Message); return $false }
    return $true
}

# Print how to open a normal (not Administrator) PowerShell window by hand.
function Write-ManualHint {
    Write-Host '  Open a normal PowerShell window with the line below, then run this script there:'
    Write-Host ('    explorer.exe "{0}\System32\WindowsPowerShell\v1.0\powershell.exe"' -f $env:WINDIR)
}

# Return a Python 3.10+ launcher description, or $null.
function Find-Python {
    $candidates = @(@{ Exe = 'py'; Args = @('-3') }, @{ Exe = 'python'; Args = @() }, @{ Exe = 'python3'; Args = @() })
    foreach ($candidate in $candidates) {
        if (-not (Get-Command $candidate.Exe -ErrorAction SilentlyContinue)) { continue }
        $probe = $candidate.Args + @('-c', 'import sys; print(sys.executable if sys.version_info >= (3, 10) else str())')
        $found = (& $candidate.Exe @probe 2>$null | Select-Object -First 1)
        if ($found -and (Test-Path -LiteralPath $found)) { return [string]$found }
    }
    return $null
}

# Install a package with winget (user scope where possible). Returns $true on success.
function Install-WithWinget {
    param([string]$Id, [string]$Name)
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Write-Status 'ERROR' ("winget is not available; install {0} by hand and run this again." -f $Name)
        return $false
    }
    Write-Status 'INFO' ("Installing {0} with winget (approve any prompt that appears)..." -f $Name)
    $result = Invoke-Native -Exe 'winget' -Arguments @('install', '--id', $Id, '-e', '--accept-source-agreements', '--accept-package-agreements')
    Update-SessionPath
    return ($result.Code -eq 0)
}

# Return how many times a folder appears in the user PATH.
function Get-UserPathCount {
    param([string]$Folder)
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $false)
    $raw = [string]$key.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
    $key.Close()
    $target = $Folder.TrimEnd('\')
    return @($raw -split ';' | Where-Object { $_ -and ([Environment]::ExpandEnvironmentVariables($_).TrimEnd('\') -ieq $target) }).Count
}

# Read the web session file (port and token); $null when it is missing.
function Get-WebSession {
    $path = Join-Path $ConfigDir 'web_session.json'
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    try { return (Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json) } catch { return $null }
}

# Call the local web interface with the session token. Returns the parsed reply, or $null.
function Invoke-Web {
    param([string]$Path, [string]$Method = 'Get')
    $session = Get-WebSession
    if (-not $session -or -not $session.token -or -not $session.port) { return $null }
    $headers = @{ 'X-UVT-Token' = [string]$session.token }
    $uri = 'http://127.0.0.1:{0}{1}' -f $session.port, $Path
    try {
        if ($Method -eq 'Post') {
            return Invoke-RestMethod -Uri $uri -Method Post -Headers $headers -Body '{}' -ContentType 'application/json' -TimeoutSec 60
        }
        return Invoke-RestMethod -Uri $uri -Method Get -Headers $headers -TimeoutSec 15
    }
    catch {
        # Error replies carry a JSON body with the reason; keep it for the summary.
        if ($_.ErrorDetails -and $_.ErrorDetails.Message) {
            try { return ($_.ErrorDetails.Message | ConvertFrom-Json) } catch { return $null }
        }
        return $null
    }
}

# Wait until the web interface answers (or stops answering). Returns $true when it did.
function Wait-Web {
    param([bool]$Running, [int]$Seconds = 25)
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        $ping = Invoke-Web -Path '/api/ping'
        $up = ($null -ne $ping -and $ping.app)
        if ($up -eq $Running) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

# Wait until the web interface answers as the standby listener (Stop keeps a Start button). Returns $true when it did.
function Wait-Standby {
    param([int]$Seconds = 25)
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        $ping = Invoke-Web -Path '/api/ping'
        if ($null -ne $ping -and $ping.standby) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

# Turn a SecureString into plain text (only for the environment of this window).
function ConvertFrom-Secure {
    param([Security.SecureString]$Secure)
    if (-not $Secure -or $Secure.Length -eq 0) { return '' }
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
}

# --- part 1: questions and anything that may need you ---------------------------------

# Check tools, offer winget installs, and get the code. Returns $false when the test cannot run.
function Invoke-Preflight {
    Write-Status 'OK' ("Running as {0}, not elevated." -f [Security.Principal.WindowsIdentity]::GetCurrent().Name)
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        if (-not (Confirm-Choice 'git is missing. Install it with winget now?')) { return $false }
        if (-not (Install-WithWinget -Id 'Git.Git' -Name 'git')) { return $false }
    }
    if (-not (Find-Python)) {
        if (-not (Confirm-Choice 'Python 3.10+ is missing. Install Python 3.13 with winget now?')) { return $false }
        if (-not (Install-WithWinget -Id 'Python.Python.3.13' -Name 'Python 3.13')) { return $false }
        if (-not (Find-Python)) { Write-Status 'ERROR' 'Python still is not found. Open a new window and run this again.'; return $false }
    }
    Write-Status 'OK' ("Python: {0}" -f (Find-Python))
    if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
        if (Confirm-Choice 'ffmpeg is missing (needed to read audio). Install it with winget now?') {
            [void](Install-WithWinget -Id 'Gyan.FFmpeg' -Name 'ffmpeg')
        }
    }
    Select-RepoDir
    if (-not (Get-Code)) { return $false }
    Select-InstallDir
    return $true
}

# Point $InstallDir, $BinDir and $UvtCmd at a folder, and pass it to install.ps1.
function Set-InstallDir {
    param([string]$Folder)
    $script:InstallDir = $Folder.TrimEnd('\')
    $script:BinDir = Join-Path $script:InstallDir 'bin'
    $script:UvtCmd = Join-Path $script:BinDir 'uvt.cmd'
    $default = Join-Path $env:LOCALAPPDATA 'UVT'
    if ($script:InstallDir -ieq $default) { Remove-Item Env:\UVT_INSTALL_DIR -ErrorAction SilentlyContinue }
    else { $env:UVT_INSTALL_DIR = $script:InstallDir }
}

# Return the free space in GB on the drive that holds a folder (it need not exist yet).
function Get-FreeGB {
    param([string]$Folder)
    try {
        $root = [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($Folder))
        return [math]::Round((New-Object IO.DriveInfo($root)).AvailableFreeSpace / 1GB, 1)
    }
    catch { return -1 }
}

# Choose the repository folder: an option, the clone this script runs from, a clone in a usual
# place (Visual Studio's source\repos or the profile folder), or a typed folder.
function Select-RepoDir {
    if ($RepoDir) { $script:RepoDir = $RepoDir.TrimEnd('\'); return }
    $candidates = @(
        (Join-Path $env:USERPROFILE ('source\repos\' + $RepoName)),
        (Join-Path $env:USERPROFILE $RepoName)
    )
    $default = $OwnClone
    if (-not $default) {
        foreach ($candidate in $candidates) {
            if (Test-Path -LiteralPath (Join-Path $candidate '.git')) { $default = $candidate; break }
        }
    }
    if (-not $default) { $default = $candidates[1] }
    $answer = Read-Host ("Repository folder (an existing clone is updated, otherwise it is cloned there) [{0}]" -f $default)
    if ([string]::IsNullOrWhiteSpace($answer)) { $answer = $default }
    $script:RepoDir = $answer.Trim().Trim('"').TrimEnd('\')
}

# Choose where UVT is installed, showing the free space (the default is on C:).
function Select-InstallDir {
    $default = Join-Path $env:LOCALAPPDATA 'UVT'
    if ($env:UVT_INSTALL_DIR) { $default = $env:UVT_INSTALL_DIR }
    $folder = $InstallTo
    while ($true) {
        if (-not $folder) {
            Write-Host ("UVT installs to {0} by default ({1} GB free there; it needs about {2} GB)." -f $default, (Get-FreeGB $default), $MinFreeGB)
            $folder = Read-Host ("Install folder [{0}]" -f $default)
            if ([string]::IsNullOrWhiteSpace($folder)) { $folder = $default }
        }
        $folder = $folder.Trim().Trim('"')
        $free = Get-FreeGB $folder
        if ($free -lt 0 -or $free -ge $MinFreeGB) { break }
        Write-Status 'WARN' ("Only {0} GB free on that drive; the install may run out of space." -f $free)
        if (Confirm-Choice 'Use it anyway?' $false) { break }
        $folder = ''
    }
    Set-InstallDir $folder
    if ($env:UVT_INSTALL_DIR) {
        # Keep pip's download cache off C: too; it is not needed again after the install.
        $env:PIP_NO_CACHE_DIR = '1'
        Write-Status 'OK' ("Installing to {0} (install.ps1 remembers it in the user variable UVT_INSTALL_DIR)." -f $InstallDir)
    }
    else { Write-Status 'OK' ("Installing to {0}." -f $InstallDir) }
}

# Run git attached to this window (not captured), so SSH agents, host-key questions and
# sign-in windows can talk to you. Returns git's exit code.
function Invoke-Git {
    param([string[]]$Arguments)
    Write-Host ('> git ' + ($Arguments -join ' ')) -ForegroundColor DarkGray
    & git @Arguments | Out-Host          # Out-Host: git's output must not become this function's return value
    return $LASTEXITCODE
}

# Print what to check when git cannot reach GitHub.
function Write-GitHint {
    param([string]$Url)
    if ($Url -match '^(git@|ssh://)') {
        Write-Host '  SSH checklist: your SSH agent (OpenSSH, Bitwarden, 1Password, KeePassXC...) is running and unlocked;'
        Write-Host '  for agents other than the built-in OpenSSH agent, git must use Windows OpenSSH'
        Write-Host '  so it can reach that agent:  git config --global core.sshCommand C:/Windows/System32/OpenSSH/ssh.exe'
        Write-Host '  Test it with:  ssh -T git@github.com'
    }
    else {
        Write-Host '  HTTPS needs a credential helper or token. To use your SSH key instead, run this again and'
        Write-Host ("  enter {0} as the clone URL." -f $SshUrl)
    }
}

# Clone the repository or bring an existing clone to the test branch. Returns $true on success.
function Get-Code {
    if (Test-Path -LiteralPath (Join-Path $RepoDir '.git')) {
        $origin = (& git -C $RepoDir remote get-url origin 2>$null)
        Write-Status 'INFO' ("Updating {0} ({1}) to {2}..." -f $RepoDir, $origin, $Branch)
        $dirty = (& git -C $RepoDir status --porcelain --untracked-files=no 2>$null)
        if ($dirty) { Write-Status 'ERROR' ("{0} has local changes; commit or stash them first." -f $RepoDir); return $false }
        foreach ($step in @(@('fetch', 'origin'), @('checkout', $Branch), @('pull', '--ff-only'))) {
            if ((Invoke-Git (@('-C', $RepoDir) + $step)) -ne 0) { Write-GitHint $origin; return $false }
        }
    }
    else {
        $url = $RepoUrl
        if (-not $url) {
            Write-Host 'Clone URL: 1. SSH (your SSH key / agent)  2. HTTPS'
            $answer = Read-Host ("Choose 1 or 2, or paste a URL [1 = {0}]" -f $SshUrl)
            if ([string]::IsNullOrWhiteSpace($answer) -or $answer.Trim() -eq '1') { $url = $SshUrl }
            elseif ($answer.Trim() -eq '2') { $url = $HttpsUrl }
            else { $url = $answer.Trim() }
        }
        $parent = Split-Path -Parent $RepoDir
        if ($parent -and -not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
        Write-Status 'INFO' ("Cloning {0} into {1} (approve your SSH key or sign in if asked)..." -f $Branch, $RepoDir)
        if ((Invoke-Git @('clone', '-b', $Branch, $url, $RepoDir)) -ne 0) {
            Write-Status 'ERROR' 'Clone failed.'
            Write-GitHint $url
            return $false
        }
    }
    $head = (& git -C $RepoDir log --oneline -1 2>$null)
    Write-Status 'OK' ("Code: {0}" -f $head)
    $origin = (& git -C $RepoDir remote get-url origin 2>$null)
    if ($origin -match '^(git@|ssh://)') {
        Write-Host ''
        Write-Host 'Step 4 runs "Check for updates", which does one unattended git fetch with your SSH key.'
        Write-Host 'If your SSH agent asks to approve each use while you are away, that step times out and shows FAIL.'
        $script:IncludeUpdateCheck = Confirm-Choice 'Include the update check?' $true
    }
    return $true
}

# Ask for the provider, its key, an optional Fact Check key and the test video. Returns a settings object.
function Read-Answers {
    Write-Host ''
    Write-Host 'Which AI provider should the real fact-check use?'
    for ($i = 0; $i -lt $Providers.Count; $i++) { Write-Host ("  {0}. {1}" -f ($i + 1), $Providers[$i].Label) }
    Write-Host '  0. None (transcript only)'
    $provider = $null
    while ($true) {
        $choice = Read-Host 'Number [1]'
        if ([string]::IsNullOrWhiteSpace($choice)) { $choice = '1' }
        $number = 0
        if ([int]::TryParse($choice, [ref]$number) -and $number -ge 0 -and $number -le $Providers.Count) { break }
        Write-Status 'ERROR' 'Enter one of the numbers shown.'
    }
    $key = ''
    if ($number -gt 0) {
        $provider = $Providers[$number - 1]
        $key = ConvertFrom-Secure (Read-Host ("API key for {0} (hidden; used for this test only, not saved)" -f $provider.Label) -AsSecureString)
        if (-not $key) { Write-Status 'WARN' 'No key entered; the check runs as transcript only.'; $provider = $null }
    }
    $factKey = ConvertFrom-Secure (Read-Host 'Google Fact Check API key (optional, hidden; Enter to skip)' -AsSecureString)
    $video = Read-Host ("Video to check [{0}]" -f $DefaultVideo)
    if ([string]::IsNullOrWhiteSpace($video)) { $video = $DefaultVideo }
    return [pscustomobject]@{ Provider = $provider; Key = $key; FactKey = $factKey; Video = $video.Trim() }
}

# --- part 2: unattended steps ------------------------------------------------------------

# Step 1: the dry run must succeed and change nothing.
function Test-DryRun {
    $installer = Join-Path $RepoDir 'install.ps1'
    $app = Join-Path $InstallDir 'uvt.pyz'
    $before = $null
    if (Test-Path -LiteralPath $app) { $before = (Get-Item -LiteralPath $app).LastWriteTimeUtc }
    $run = Invoke-Native -Exe 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $installer, '-DryRun', '-Yes')
    $after = $null
    if (Test-Path -LiteralPath $app) { $after = (Get-Item -LiteralPath $app).LastWriteTimeUtc }
    if ($run.Code -ne 0) { Add-Result '1 Dry run' 'FAIL' ("install.ps1 -DryRun exited {0}" -f $run.Code); return }
    if ($run.Output -notmatch 'Dry run finished') { Add-Result '1 Dry run' 'FAIL' "no 'Dry run finished' line"; return }
    if ($before -ne $after) { Add-Result '1 Dry run' 'FAIL' 'uvt.pyz changed during a dry run'; return }
    Add-Result '1 Dry run' 'PASS' 'finished, nothing changed'
}

# Step 2: the real install. Returns $true when the app and command exist.
function Test-Install {
    param([string]$Label)
    $installer = Join-Path $RepoDir 'install.ps1'
    $run = Invoke-Native -Exe 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $installer, '-Yes')
    if ($run.Code -ne 0) { Add-Result $Label 'FAIL' ("install.ps1 exited {0}" -f $run.Code); return $false }
    $missing = @((Join-Path $InstallDir 'uvt.pyz'), $UvtCmd) | Where-Object { -not (Test-Path -LiteralPath $_) }
    if ($missing) { Add-Result $Label 'FAIL' ("missing after install: {0}" -f ($missing -join ', ')); return $false }
    $count = Get-UserPathCount -Folder $BinDir
    if ($count -ne 1) { Add-Result $Label 'FAIL' ("bin folder is in the user PATH {0} times (expected 1)" -f $count); return $false }
    Add-Result $Label 'PASS' 'installed; command created; bin folder in PATH once'
    return $true
}

# Step 3: a fresh PATH finds uvt; version and doctor.
function Test-Command {
    Update-SessionPath
    $found = Get-Command uvt -ErrorAction SilentlyContinue
    if (-not $found) { Add-Result '3 uvt on PATH' 'FAIL' 'a new terminal would not find uvt' }
    else { Add-Result '3 uvt on PATH' 'PASS' $found.Source }
    $version = Invoke-Native -Exe $UvtCmd -Arguments @('--version')
    if ($version.Code -eq 0 -and $version.Output -match [regex]::Escape($ScriptVersion)) { Add-Result '3 uvt --version' 'PASS' $version.Output.Trim() }
    else { Add-Result '3 uvt --version' 'FAIL' ("exit {0}: {1}" -f $version.Code, $version.Output.Trim()) }
    $doctor = Invoke-Native -Exe $UvtCmd -Arguments @('--doctor')
    if ($doctor.Code -eq 0) { Add-Result '3 uvt --doctor' 'PASS' 'everything installed and importable' }
    else {
        $problems = ($doctor.Output -split "`n" | Where-Object { $_ -match '\[(ERROR|WARN|WARNING|FAIL)' } | Select-Object -First 4) -join ' | '
        Add-Result '3 uvt --doctor' 'WARN' ("exit {0}: {1}" -f $doctor.Code, $problems)
    }
}

# Step 4: background web interface: start, API, update check, stop, restart, stop.
function Test-WebInterface {
    [void](Invoke-Native -Exe $UvtCmd -Arguments @('--gui', '--stop'))
    [void](Wait-Web -Running $false -Seconds 15)
    $start = Invoke-Native -Exe $UvtCmd -Arguments @('--gui', '--background', '--no-browser', '--port', [string]$Port)
    if ($start.Code -ne 0 -or -not (Wait-Web -Running $true)) { Add-Result '4 Web start' 'FAIL' ("--gui --background exited {0}" -f $start.Code); return }
    Add-Result '4 Web start' 'PASS' ("running in the background on port {0}" -f $Port)
    $state = Invoke-Web -Path '/api/state'
    $session = Get-WebSession
    $page = $null
    try { $page = Invoke-WebRequest -Uri ('http://127.0.0.1:{0}/' -f $session.port) -UseBasicParsing -TimeoutSec 15 } catch { $page = $null }
    if ($null -ne $state -and $page -and $page.Content -match 'UVT Fact Checker') { Add-Result '4 Web page and API' 'PASS' 'page served; API answers with the token' }
    else { Add-Result '4 Web page and API' 'FAIL' 'page or /api/state did not answer' }
    $update = $null
    if ($IncludeUpdateCheck) { $update = Invoke-Web -Path '/api/update/check' -Method 'Post' }
    if (-not $IncludeUpdateCheck) { Add-Result '4 Update check' 'SKIP' 'skipped at the start (unattended SSH key use)' }
    elseif ($null -eq $update) { Add-Result '4 Update check' 'FAIL' 'POST /api/update/check failed (see log)' }
    elseif ($update.error) { Add-Result '4 Update check' 'FAIL' $update.error }
    elseif ($update.source_dir -and ((Resolve-Path -LiteralPath $update.source_dir).Path.TrimEnd('\') -ieq (Resolve-Path -LiteralPath $RepoDir).Path.TrimEnd('\'))) {
        Add-Result '4 Update check' 'PASS' ("source {0}; branch {1}; behind {2}" -f $update.source_dir, $update.branch, $update.behind)
    }
    else { Add-Result '4 Update check' 'FAIL' ("recorded source is '{0}', expected {1}" -f $update.source_dir, $RepoDir) }
    $stop = Invoke-Native -Exe $UvtCmd -Arguments @('--gui', '--stop')
    if ($stop.Code -eq 0 -and (Wait-Web -Running $false)) { Add-Result '4 Web stop' 'PASS' 'shut down' }
    else { Add-Result '4 Web stop' 'FAIL' 'still answering after --gui --stop' }
    $again = Invoke-Native -Exe $UvtCmd -Arguments @('--gui', '--background', '--no-browser', '--port', [string]$Port)
    if ($again.Code -ne 0 -or -not (Wait-Web -Running $true)) { Add-Result '4 Web restart' 'FAIL' 'did not start a second time'; return }
    Add-Result '4 Web restart' 'PASS' 'started again after a full stop'
    # Stop with a Start button left behind (what the page's Stop does), then Start, then shut down completely.
    $standby = Invoke-Native -Exe $UvtCmd -Arguments @('--gui', '--stop', '--standby')
    if ($standby.Code -ne 0 -or -not (Wait-Standby)) { Add-Result '4 Web standby' 'FAIL' 'no standby listener after --gui --stop --standby'; return }
    $wake = Invoke-Native -Exe $UvtCmd -Arguments @('--gui', '--background', '--no-browser', '--port', [string]$Port)
    $woken = $false
    if ($wake.Code -eq 0) {
        $ping = Invoke-Web -Path '/api/ping'
        $woken = ($null -ne $ping -and $ping.app -and -not $ping.standby)
    }
    if (-not $woken) { Add-Result '4 Web standby' 'FAIL' 'Start from standby did not bring the web interface back'; return }
    $off = Invoke-Native -Exe $UvtCmd -Arguments @('--gui', '--stop')
    if ($off.Code -eq 0 -and (Wait-Web -Running $false)) { Add-Result '4 Web standby' 'PASS' 'Stop left a Start button; Start brought it back; Shut down turned it off' }
    else { Add-Result '4 Web standby' 'FAIL' 'still answering after the final --gui --stop' }
}

# Step 5: one real check with the key from the environment (never saved).
function Test-RealCheck {
    param($Answers)
    $arguments = @($Answers.Video, '-y', '--max-claims', '5')
    $envName = ''
    if ($Answers.Provider) {
        $envName = 'UVT_KEY_' + $Answers.Provider.Id.ToUpper()
        Set-Item -Path ("Env:\{0}" -f $envName) -Value $Answers.Key
        $arguments += @('-P', $Answers.Provider.Id)
    }
    else { $arguments += '--no-ai' }
    if ($Answers.FactKey) { $env:UVT_KEY_GOOGLE_FACTCHECK = $Answers.FactKey }
    try {
        $started = Get-Date
        $run = Invoke-Native -Exe $UvtCmd -Arguments $arguments
        $minutes = [math]::Round(((Get-Date) - $started).TotalMinutes, 1)
    }
    finally {
        if ($envName) { Remove-Item -Path ("Env:\{0}" -f $envName) -ErrorAction SilentlyContinue }
        Remove-Item -Path Env:\UVT_KEY_GOOGLE_FACTCHECK -ErrorAction SilentlyContinue
    }
    # Find the report on disk rather than in the output (long paths wrap across lines there).
    $report = ''
    $reports = Join-Path $env:USERPROFILE 'UVT_transcripts'
    if ($env:UVT_OUTPUT_DIR) { $reports = $env:UVT_OUTPUT_DIR }
    if (Test-Path -LiteralPath $reports) {
        $newest = Get-ChildItem -LiteralPath $reports -File -Filter '*.md' | Where-Object { $_.LastWriteTime -ge $started } |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($newest) { $report = $newest.FullName }
    }
    $detail = ("exit {0} after {1} min; report: {2}" -f $run.Code, $minutes, $report)
    if ($run.Code -eq 0 -and $report -and (Test-Path -LiteralPath $report)) { Add-Result '5 Real check' 'PASS' $detail }
    elseif ($run.Code -eq 2) { Add-Result '5 Real check' 'WARN' ("partial success: " + $detail) }
    else { Add-Result '5 Real check' 'FAIL' $detail }
    return $report
}

# Step 6: a second install keeps the environment and does not duplicate PATH.
function Test-Reinstall {
    $marker = Join-Path $InstallDir 'venv\pyvenv.cfg'
    $before = $null
    if (Test-Path -LiteralPath $marker) { $before = (Get-Item -LiteralPath $marker).CreationTimeUtc }
    if (-not (Test-Install -Label '6 Second install')) { return }
    $after = $null
    if (Test-Path -LiteralPath $marker) { $after = (Get-Item -LiteralPath $marker).CreationTimeUtc }
    if ($before -and $before -eq $after) { Add-Result '6 Environment kept' 'PASS' 'the Python environment was reused, not rebuilt' }
    else { Add-Result '6 Environment kept' 'WARN' 'the Python environment was created again' }
}

# Write the summary file and print it.
function Write-Summary {
    param([string]$Folder, [string]$Report, [datetime]$Started)
    $lines = New-Object System.Collections.Generic.List[string]
    $lines.Add(("UVT Windows test {0} - {1}" -f $ScriptVersion, (Get-Date -Format 'yyyy-MM-dd HH:mm')))
    $lines.Add(("Windows {0}; PowerShell {1}; took {2} min" -f [Environment]::OSVersion.Version, $PSVersionTable.PSVersion, [math]::Round(((Get-Date) - $Started).TotalMinutes, 1)))
    $lines.Add(("Repository: {0}; install folder: {1}" -f $RepoDir, $InstallDir))
    $lines.Add('')
    foreach ($row in $Results) { $lines.Add(("{0,-5} {1,-24} {2}" -f $row.Status, $row.Step, $row.Detail)) }
    $failed = @($Results | Where-Object { $_.Status -eq 'FAIL' }).Count
    $warned = @($Results | Where-Object { $_.Status -eq 'WARN' }).Count
    $lines.Add('')
    $lines.Add(("{0} passed, {1} warnings, {2} failed, {3} skipped" -f (@($Results | Where-Object { $_.Status -eq 'PASS' }).Count), $warned, $failed, (@($Results | Where-Object { $_.Status -eq 'SKIP' }).Count)))
    if ($Report) { $lines.Add(("Report: {0}" -f $Report)) }
    $lines.Add('Still worth a quick look by hand: open the web page with "uvt --gui" and click around.')
    $path = Join-Path $Folder 'summary.txt'
    Set-Content -LiteralPath $path -Value $lines -Encoding UTF8
    Write-Host ''
    $lines | ForEach-Object { Write-Host $_ }
    Write-Host ''
    Write-Status 'OK' ("Summary and full log: {0}" -f $Folder)
    return $failed
}

function Invoke-Main {
    if ($Help) { Show-Usage; return 0 }
    # The test must see what a normal user sees (PATH, file ownership, no elevation), so it never runs elevated.
    if (Test-Elevated) {
        if ($Relaunched) {
            Write-Status 'ERROR' 'The reopened window is still elevated (User Account Control may be turned off), so a normal-user test is not possible here.'
            Write-ManualHint
            return 1
        }
        Write-Status 'INFO' 'This window runs as Administrator; reopening the test in a normal-user window...'
        if (-not (Start-AsNormalUser)) { Write-ManualHint; return 1 }
        Write-Status 'OK' 'A new window titled "UVT Windows test (normal user)" should open; continue there. This window can be closed.'
        Write-Host '  If no window appears within 10 seconds:'
        Write-ManualHint
        return 0
    }
    $started = Get-Date
    $folder = Join-Path ([Environment]::GetFolderPath('Desktop')) ('UVT-Windows-Test-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
    Start-Transcript -LiteralPath (Join-Path $folder 'log.txt') | Out-Null
    try {
        Write-Status 'STEP' 'Part 1: questions (stay for this part)'
        if (-not (Invoke-Preflight)) { Write-Status 'ERROR' 'Stopped before the test started.'; return 1 }
        $answers = Read-Answers
        Write-Host ''
        Write-Status 'OK' 'That is everything. You can walk away now (about 20-45 minutes).'
        Write-Status 'STEP' 'Part 2: running on its own'
        Write-Status 'STEP' '1/6 Dry run'
        Test-DryRun
        Write-Status 'STEP' '2/6 Install (the PyTorch download takes a while)'
        $installed = Test-Install -Label '2 Install'
        $report = ''
        if ($installed) {
            Write-Status 'STEP' '3/6 uvt command'
            Test-Command
            Write-Status 'STEP' '4/6 Web interface'
            Test-WebInterface
            Write-Status 'STEP' '5/6 Real check'
            $report = Test-RealCheck -Answers $answers
            Write-Status 'STEP' '6/6 Second install'
            Test-Reinstall
        }
        $answers.Key = ''
        $answers.FactKey = ''
        $failed = Write-Summary -Folder $folder -Report $report -Started $started
        [console]::Beep(880, 300); [console]::Beep(660, 300); [console]::Beep(880, 300)
        if ($failed -gt 0) { return 1 }
        return 0
    }
    finally {
        Stop-Transcript | Out-Null
    }
}

$exitCode = Invoke-Main
exit $exitCode
