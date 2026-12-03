# Install or update Stealthbox on Windows (Docker Desktop with WSL 2).
#
# For an agent, which needs real exit codes: download it and run it as a file.
#   irm https://raw.githubusercontent.com/jonclegg/stealthbox/main/install.ps1 -OutFile install.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
# For a person, in PowerShell: irm https://raw.githubusercontent.com/jonclegg/stealthbox/main/install.ps1 | iex
# (run that way it cannot set an exit code; it throws instead and the STEALTHBOX_NEEDS line is
# printed all the same).
#
# Windows PowerShell 5.1 and PowerShell 7. It puts the release in ~\.stealthbox\app (replaced
# whole on an update; the one before is kept in app.previous, and box\.env carries over), puts
# the stealthbox command on the PATH, and runs `stealthbox start`. Which release: the latest
# tag, or $env:STEALTHBOX_RELEASE = "v2.0.0". $env:STEALTHBOX_ZIP_URL installs a zip from that
# address instead (for testing).
#
# Without Docker Desktop it changes nothing and exits 3 after a line starting
# STEALTHBOX_NEEDS: docker. Ask the owner; if they agree set $env:STEALTHBOX_INSTALL_DOCKER = "yes"
# and run it again. Exit 4 (STEALTHBOX_NEEDS: user) is a step only the owner can do. It never
# runs longer than about 90 seconds: a longer step carries on in the background and the output
# says to run the installer again to check. --json prints exactly one JSON object.
# Exit codes: 0 ok (also "still going"), 1 failed, 2 wrong usage, 3 needs a container engine,
# 4 the owner must do something.

# Windows PowerShell 5.1 turns a native command's stderr into a terminating error under
# "Stop", even redirected, and docker writes there when the engine is down.
$ErrorActionPreference = "Continue"

$ExitFailed = 1
$ExitUsage = 2
$ExitEngine = 3
$ExitOwner = 4
$RepositoryUrl = if ($env:STEALTHBOX_REPOSITORY) { $env:STEALTHBOX_REPOSITORY } else { "https://github.com/jonclegg/stealthbox" }
$InstallerCommand = "irm https://raw.githubusercontent.com/jonclegg/stealthbox/main/install.ps1 -OutFile install.ps1; powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1"
$script:Json = $false

function Say([string]$text) {
    if (-not $script:Json) { [Console]::Out.WriteLine($text) }
}

function Write-Result($fields) {
    [Console]::Out.WriteLine((ConvertTo-Json -InputObject $fields -Compress -Depth 4))
}

function Stop-Install([int]$code) {
    # Run as a file it has an exit code. Run by iex, `exit` would close the owner's terminal.
    if ($PSCommandPath) { exit $code }
    throw "Stealthbox install stopped (exit code $code)."
}

function Stop-With([int]$code, [string]$needs, [string]$problem, [string]$next) {
    if ($needs) { [Console]::Error.WriteLine("STEALTHBOX_NEEDS: $needs") }
    [Console]::Error.WriteLine("Error: $problem")
    if ($next) { [Console]::Error.WriteLine("Next: $next") }
    if ($script:Json) {
        $fields = [ordered]@{ ok = $false; error = $problem; next = $(if ($next) { $next } else { $null }) }
        if ($needs) { $fields["needs"] = $needs }
        Write-Result $fields
    }
    Stop-Install $code
}

function Stop-Failed([string]$problem, [string]$next) { Stop-With $ExitFailed "" $problem $next }
function Stop-Usage([string]$problem, [string]$next) { Stop-With $ExitUsage "" "wrong usage: $problem" $next }
function Stop-NeedsDocker([string]$problem, [string]$next) { Stop-With $ExitEngine "docker" $problem $next }
function Stop-NeedsUser([string]$problem, [string]$next) { Stop-With $ExitOwner "user" $problem $next }

function Stop-StillGoing([string]$detail, [string]$next) {
    if ($script:Json) {
        Write-Result ([ordered]@{ ok = $true; state = "installing"; detail = $detail; next = $next })
    } else {
        [Console]::Out.WriteLine("$detail`nNext: $next")
    }
    Stop-Install 0
}

function Get-SecondsLeft {
    $left = [int][Math]::Floor(($script:Deadline - (Get-Date)).TotalSeconds)
    if ($left -lt 0) { return 0 }
    return $left
}

function Test-Consent { return ($env:STEALTHBOX_INSTALL_DOCKER -eq "yes") }

# The line that checks on a step that carries on: this run again, with its consent and --json.
function Get-RerunCommand {
    if (Test-Consent) { return Get-ConsentCommand }
    $json = if ($script:Json) { " --json" } else { "" }
    return "$InstallerCommand$json"
}

# The line that asks the owner's agent to run this installer again with consent, with --json
# when this run had it (an agent copies the line as given).
function Get-ConsentCommand {
    $json = if ($script:Json) { " --json" } else { "" }
    return "`$env:STEALTHBOX_INSTALL_DOCKER = `"yes`"; $InstallerCommand$json"
}

# Runs a native command with its output captured. Code is its exit code, or 124 when the
# time ran out (it is killed).
function Invoke-Limited([string]$file, [string[]]$arguments, [int]$seconds) {
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $file
    $info.Arguments = (($arguments | ForEach-Object { if ($_ -ne "" -and $_ -notmatch '[\s"]') { $_ } else { '"' + ($_ -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"' } }) -join " ")
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    try { $process = [System.Diagnostics.Process]::Start($info) }
    catch { return [pscustomobject]@{ Code = 127; Output = $_.Exception.Message } }
    $outputTask = $process.StandardOutput.ReadToEndAsync()
    $errorTask = $process.StandardError.ReadToEndAsync()
    if (-not $process.WaitForExit($seconds * 1000)) {
        $process.Kill()
        return [pscustomobject]@{ Code = 124; Output = "" }
    }
    $process.WaitForExit()
    return [pscustomobject]@{ Code = $process.ExitCode; Output = ($outputTask.Result + $errorTask.Result).Trim() }
}

# A job is a long command that carries on after this installer returns. Its output is
# <jobs>\<name>.log and, when it ends, its exit code is in <jobs>\<name>.status.
function Get-DetachedState([string]$name) {
    $status = Join-Path $script:JobsDirectory "$name.status"
    $processFile = Join-Path $script:JobsDirectory "$name.pid"
    if (Test-Path $status) {
        if ([int](Get-Content $status -TotalCount 1) -eq 0) { return "done" } else { return "failed" }
    }
    if (Test-Path $processFile) {
        if (Get-Process -Id ([int](Get-Content $processFile -TotalCount 1)) -ErrorAction SilentlyContinue) { return "running" }
    }
    return "none"
}

function Start-Detached([string]$name, [string]$command) {
    New-Item -ItemType Directory -Force -Path $script:JobsDirectory | Out-Null
    $log = Join-Path $script:JobsDirectory "$name.log"
    $status = Join-Path $script:JobsDirectory "$name.status"
    Remove-Item -Force -ErrorAction SilentlyContinue $status, (Join-Path $script:JobsDirectory "$name.pid")
    $commandLine = "$command *> '$log'; Set-Content -Path '$status' -Value `$LASTEXITCODE"
    $process = Start-Process -FilePath powershell.exe -ArgumentList "-NoProfile -Command `"$commandLine`"" -WindowStyle Hidden -PassThru
    Set-Content -Path (Join-Path $script:JobsDirectory "$name.pid") -Value $process.Id
}

# Runs COMMAND (a PowerShell command line) as a job and waits for it within this installer's
# time. Returns when it succeeded; otherwise stops the installer.
function Invoke-Job([string]$name, [string]$description, [string]$command) {
    $state = Get-DetachedState $name
    if ($state -eq "failed") {
        $log = Join-Path $script:JobsDirectory "$name.log"
        $tail = if (Test-Path $log) { (Get-Content $log -Tail 8) -join "`n" } else { "" }
        Remove-Item -Force (Join-Path $script:JobsDirectory "$name.status")
        Stop-NeedsUser "$description failed: $tail" "Ask the owner to do it themselves (the error says why), then run the installer again."
    }
    if ($state -ne "running") {
        Say "$description..."
        Start-Detached $name $command
    }
    while ((Get-DetachedState $name) -eq "running" -and (Get-SecondsLeft) -gt 0) { Start-Sleep -Seconds $script:PollSeconds }
    if ((Get-DetachedState $name) -eq "running") {
        Stop-StillGoing "$description is still going in the background" "Run the installer again in a minute to check: $(Get-RerunCommand)"
    }
    if ((Get-DetachedState $name) -eq "failed") { Invoke-Job $name $description $command }
}

# ---------------------------------------------------------------- the engine

function Get-DockerPath {
    # docker.exe: Docker Desktop also puts an extensionless docker (a script for WSL) on the
    # PATH, and the two together are not one program to run (2026-11-29).
    $docker = Get-Command docker.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($docker) { return $docker.Source }
    return $null
}

function Get-WslStatus {
    $answer = Invoke-Limited "wsl.exe" @("--status") $script:CommandSeconds
    # wsl.exe writes UTF-16: the NULs between the letters go.
    return [pscustomobject]@{ Code = $answer.Code; Output = ($answer.Output -replace "`0", "") }
}

function Test-Wsl { return ((Get-WslStatus).Code -eq 0) }

# Windows marks a feature install (Virtual Machine Platform, which WSL 2 needs) that waits for
# a restart here; wsl --status can answer before that restart all the same.
function Test-RestartPending {
    return (Test-Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending")
}

# Docker Desktop runs its engine in WSL 2. Without WSL it installs but never starts
# ("Docker Desktop is unable to start"), so WSL comes first, then a restart. A WSL that is
# there but out of date (Windows Server 2022's own: "The WSL 2 kernel file is not found ...
# run wsl.exe --update") needs an update, not another install: installing again only asked
# for one more restart, every time (2026-11-29).
# Runs wsl.exe elevated: Windows asks the owner. A declined or unseen prompt is the owner's step.
function Invoke-ElevatedWsl([string[]]$arguments) {
    try { Start-Process wsl.exe -ArgumentList $arguments -Verb RunAs -Wait -ErrorAction Stop }
    catch {
        Stop-NeedsUser "the administrator prompt for wsl $($arguments -join ' ') was declined or could not be shown" `
            "Ask the owner to approve the administrator prompt when it appears (or to run wsl $($arguments -join ' ') in an administrator terminal), then run the installer again: $(Get-ConsentCommand)"
    }
}

function Install-Wsl {
    $status = Get-WslStatus
    if ($status.Code -eq 0) { return }
    # No wsl.exe at all: a Windows older than Windows 10 2004 or Server 2022, which Docker Desktop
    # does not run on.
    if ($status.Code -eq 127) {
        Stop-NeedsUser "this Windows has no WSL, and Docker Desktop needs WSL 2 (Windows 10 version 2004 or later, Windows 11, or Windows Server 2022)" `
            "Ask the owner to update Windows, then run the installer again."
    }
    $outdated = $status.Output -match "wsl(\.exe)? --update"
    if (-not (Test-Consent)) {
        if ($outdated) {
            Stop-NeedsDocker "Docker Desktop needs WSL 2, and this computer's WSL is out of date" `
                "Ask the owner: Stealthbox would update WSL with wsl --update --web-download (Windows asks for administrator approval). If they agree run: $(Get-ConsentCommand)  Nothing has been installed or changed."
        }
        Stop-NeedsDocker "Docker Desktop needs WSL 2, and WSL is not installed" `
            "Ask the owner: Stealthbox would install WSL with wsl --install --no-distribution (Windows asks for administrator approval). Windows may then need a restart; the installer says so only if it does. If they agree run: $(Get-ConsentCommand)  Nothing has been installed or changed."
    }
    if ($outdated) {
        Say "Updating WSL, which Docker Desktop runs on (the owner must approve the administrator prompt)..."
        Invoke-ElevatedWsl @("--update", "--web-download")
        $status = Get-WslStatus
        if ($status.Code -eq 0) { return }
        $lastLine = @($status.Output -split "`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ }) | Select-Object -Last 1
        Stop-NeedsUser "WSL was updated and still does not work$(if ($lastLine) { ": $lastLine" })" `
            "Ask the owner to restart Windows, then run the installer again: $(Get-ConsentCommand)"
    }
    Say "Installing WSL 2, which Docker Desktop runs on (the owner must approve the administrator prompt)..."
    Invoke-ElevatedWsl @("--install", "--no-distribution")
    # Often WSL works at once (it came from the Store, or Windows' own parts were already on):
    # then there is nothing to restart for. Asking anyway told owners to restart a computer
    # that did not need it (a Windows 11 PC, 2026-12-03).
    if ((Test-Wsl) -and -not (Test-RestartPending)) { return }
    Stop-NeedsUser "WSL 2 is installed, and Windows needs a restart to finish it" `
        "Ask the owner to restart Windows, then run the installer again with STEALTHBOX_INSTALL_DOCKER=yes: $(Get-ConsentCommand)"
}

function Install-DockerDesktop {
    # Without winget (Windows Server, an older or trimmed Windows) there is nothing to consent
    # to: only the owner can install Docker Desktop.
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Stop-NeedsDocker "this computer has no container engine, Stealthbox runs in one, and winget is not here to install it" `
            "Ask the owner to install Docker Desktop from https://docs.docker.com/desktop/setup/install/windows-install/ (it sets up WSL 2 and may ask for a restart), open it once and finish its first-run setup, then run the installer again. Nothing has been installed or changed."
    }
    if (-not (Test-Consent)) {
        Stop-NeedsDocker "this computer has no container engine, and Stealthbox runs in one" `
            "Ask the owner: Stealthbox would install Docker Desktop with winget (winget install -e --id Docker.DockerDesktop --source winget; Windows asks for administrator approval). If they agree run: $(Get-ConsentCommand)  Nothing has been installed or changed."
    }
    Install-Wsl
    Invoke-Job "docker-desktop" "Installing Docker Desktop with winget (the owner must approve the administrator prompt)" `
        "& winget install -e --id Docker.DockerDesktop --source winget --accept-package-agreements --accept-source-agreements"
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}

function Start-DockerDesktop {
    Install-Wsl
    $application = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
    if (Test-Path $application) {
        Say "Opening Docker Desktop and waiting for its engine..."
        Start-Process $application
        while ((Get-SecondsLeft) -gt 5) {
            if ((Invoke-Limited $script:Docker @("info") $script:CommandSeconds).Code -eq 0) { return }
            Start-Sleep -Seconds $script:PollSeconds
        }
        # Its first start takes minutes ("Starting the Docker Engine..."), longer than one run. Ten
        # minutes after it opened, an engine still not up is a Docker Desktop that needs the owner.
        $opened = Get-Process "Docker Desktop" -ErrorAction SilentlyContinue | Sort-Object StartTime | Select-Object -First 1
        if ($opened -and ((Get-Date) - $opened.StartTime).TotalMinutes -lt 10) {
            Stop-StillGoing "Docker Desktop is open and its engine is still starting" "Run the installer again in a minute to check: $(Get-RerunCommand)"
        }
    }
    Stop-NeedsUser "Docker Desktop is installed but its engine is not running" `
        "Ask the owner to open Docker Desktop from the Start menu and finish its first-run setup (accept the terms; if it asks to install or update WSL, allow it and restart Windows), then run the installer again."
}

function Assert-Engine {
    $script:Docker = Get-DockerPath
    if (-not $script:Docker) {
        Install-DockerDesktop
        $script:Docker = Get-DockerPath
        if (-not $script:Docker) {
            Stop-NeedsUser "Docker Desktop was installed but the docker command is not on the PATH yet" "Ask the owner to open a new terminal, then run the installer again."
        }
    }
    $answer = Invoke-Limited $script:Docker @("info", "--format", "{{.OSType}}") $script:CommandSeconds
    if ($answer.Code -ne 0) {
        Start-DockerDesktop
        $answer = Invoke-Limited $script:Docker @("info", "--format", "{{.OSType}}") $script:CommandSeconds
    }
    if ($answer.Output -ne "linux") {
        Stop-NeedsUser "Docker is set to Windows containers, and Stealthbox needs Linux containers" `
            "Ask the owner to right-click the Docker icon in the taskbar, choose Switch to Linux containers, then run the installer again."
    }
    if ((Invoke-Limited $script:Docker @("compose", "version") $script:CommandSeconds).Code -ne 0) {
        Stop-NeedsUser "the container engine has no docker compose" "Ask the owner to update Docker Desktop (it includes compose), then run the installer again."
    }
    Say "Container engine: Docker Desktop (Linux containers)."
}

# ---------------------------------------------------------------- the app

# The newest release's tag. GitHub's latest release must be a v* one: the browser core,
# bot-check and llvmpipe releases are created with --latest=false. The github.com redirect
# is followed rather than the API, which allows 60 requests an hour per address.
function Get-LatestRelease {
    try {
        $response = Invoke-WebRequest -Uri "$RepositoryUrl/releases/latest" -UseBasicParsing -Method Head -TimeoutSec 40
    } catch {
        Stop-Failed "could not reach $RepositoryUrl/releases/latest to find the newest release: $($_.Exception.Message)" "Check the internet connection and run the installer again."
    }
    $final = if ($response.BaseResponse.ResponseUri) { $response.BaseResponse.ResponseUri } else { $response.BaseResponse.RequestMessage.RequestUri }
    $tag = ($final.AbsoluteUri -split "/")[-1]
    if ($tag -notmatch "^v[0-9]") {
        Stop-Failed "the newest release at $RepositoryUrl/releases is $tag, which is not a Stealthbox version" `
            "Name the release yourself: `$env:STEALTHBOX_RELEASE = `"v<version>`" (see $RepositoryUrl/releases) and run the installer again."
    }
    return $tag
}

function Install-App {
    $installDirectory = Join-Path $script:HomeDirectory "app"
    $version = $env:STEALTHBOX_RELEASE
    $zipUrl = $env:STEALTHBOX_ZIP_URL
    if (-not $zipUrl) {
        if (-not $version) { $version = Get-LatestRelease }
        $zipUrl = "$RepositoryUrl/archive/refs/tags/$version.zip"
    }
    if ($version -and $version -notmatch "^v[0-9]") {
        Stop-Failed "STEALTHBOX_RELEASE=$version is not a Stealthbox release" "Releases are named like v2.0.0: see $RepositoryUrl/releases"
    }
    $script:Release = $version
    # The same release again changes nothing: it would replace the previous copy with this one.
    $releaseFile = Join-Path $installDirectory ".release"
    if ($version -and -not $env:STEALTHBOX_ZIP_URL -and (Test-Path $releaseFile) -and
        ((Get-Content $releaseFile -TotalCount 1).Trim() -eq $version) -and (Test-Path (Join-Path $installDirectory "bin\stealthbox.ps1"))) {
        Say "Stealthbox $version is already installed in $installDirectory."
        return
    }
    New-Item -ItemType Directory -Force -Path $script:HomeDirectory | Out-Null
    # The app folder cannot be moved aside while this session's current folder is inside it.
    if ((Get-Location).Path -like "$installDirectory*") { Set-Location $HOME }
    Get-ChildItem -Path $script:HomeDirectory -Filter ".download-*" -Directory -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
    $stage = Join-Path $script:HomeDirectory (".download-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $stage | Out-Null
    try {
        Say "Downloading Stealthbox $(if ($version) { $version } else { "from $zipUrl" })..."
        $zip = Join-Path $stage "app.zip"
        try { Invoke-WebRequest -Uri $zipUrl -OutFile $zip -UseBasicParsing -TimeoutSec 60 }
        catch { Stop-Failed "could not download ${zipUrl}: $($_.Exception.Message)" "Check the internet connection and that the release exists, then run the installer again." }
        try { Expand-Archive -Path $zip -DestinationPath (Join-Path $stage "x") }
        catch { Stop-Failed "the download from $zipUrl is not a zip" "Run the installer again." }
        $new = Get-ChildItem -Path (Join-Path $stage "x") -Directory |
            Where-Object { (Test-Path (Join-Path $_.FullName "bin\stealthbox.ps1")) -and (Test-Path (Join-Path $_.FullName "box\compose.yml")) } |
            Select-Object -First 1
        if (-not $new) { Stop-Failed "the download from $zipUrl does not look like Stealthbox" "Check the address and run the installer again." }
        # Files from the internet are marked as such; unblock them so the scripts may run.
        Get-ChildItem -Path $new.FullName -Recurse -File | Unblock-File
        $oldSettings = Join-Path $installDirectory "box\.env"
        if (Test-Path $oldSettings) { Copy-Item $oldSettings (Join-Path $new.FullName "box\.env") }
        # The release this is: start downloads its prebuilt image. Without one start builds.
        if ($version) { Set-Content -Path (Join-Path $new.FullName ".release") -Value $version -Encoding ascii }
        if (Test-Path $installDirectory) {
            $previous = Join-Path $script:HomeDirectory "app.previous"
            if (Test-Path $previous) { Remove-Item -Recurse -Force $previous }
            Move-Item $installDirectory $previous
            Move-Item $new.FullName $installDirectory
            Say "Updated Stealthbox. The previous copy is in $previous"
        } else {
            Move-Item $new.FullName $installDirectory
            Say "Installed Stealthbox in $installDirectory"
        }
    } finally {
        if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
    }
}

# Adds a folder to the user's PATH in the registry, keeping its entries unexpanded
# (%USERPROFILE%\...) and its type, then tells running programs, so new terminals have it.
# [Environment]::SetEnvironmentVariable would write the PATH back expanded.
function Add-UserPath([string]$folder) {
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("Environment", $true)
    try {
        $path = [string]$key.GetValue("Path", "", [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        if (($path -split ";") -contains $folder) { return }
        $key.SetValue("Path", ($path.TrimEnd(";") + ";" + $folder).TrimStart(";"), [Microsoft.Win32.RegistryValueKind]::ExpandString)
    } finally { $key.Close() }
    if (-not ("Stealthbox.Broadcast" -as [type])) {
        Add-Type -Namespace Stealthbox -Name Broadcast -MemberDefinition @'
[DllImport("user32.dll", CharSet = CharSet.Unicode)]
public static extern IntPtr SendMessageTimeout(IntPtr hWnd, uint Msg, UIntPtr wParam, string lParam, uint fuFlags, uint uTimeout, out UIntPtr lpdwResult);
'@
    }
    $result = [UIntPtr]::Zero
    # HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG
    [Stealthbox.Broadcast]::SendMessageTimeout([IntPtr]0xffff, 0x1a, [UIntPtr]::Zero, "Environment", 2, 5000, [ref]$result) | Out-Null
}

# The command is stealthbox.cmd (for cmd.exe) and stealthbox.ps1 (which does the work), in one
# folder that goes on the PATH of new terminals; this session gets it now.
function Install-Command {
    $binDirectory = Join-Path $script:HomeDirectory "bin"
    New-Item -ItemType Directory -Force -Path $binDirectory | Out-Null
    foreach ($name in "stealthbox.cmd", "stealthbox.ps1") {
        Copy-Item (Join-Path $script:HomeDirectory "app\bin\$name") $binDirectory -Force
    }
    Add-UserPath $binDirectory
    if (-not (($env:Path -split ";") -contains $binDirectory)) { $env:Path = $env:Path.TrimEnd(";") + ";" + $binDirectory }
    $script:CommandPath = Join-Path $binDirectory "stealthbox.cmd"
    Say "The stealthbox command is $($script:CommandPath). New terminals have it on their PATH; in this one use that full path if stealthbox is not found."
}

function Start-Box {
    $seconds = [Math]::Max(3, (Get-SecondsLeft))
    $env:STEALTHBOX_START_SECONDS = "$seconds"
    $launcher = Join-Path $script:HomeDirectory "bin\stealthbox.ps1"
    $launcherArguments = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $launcher, "start")
    if (-not $script:Json) {
        & powershell.exe @launcherArguments
        Stop-Install $LASTEXITCODE
    }
    $launcherArguments += "--json"
    $output = (& powershell.exe @launcherArguments) -join "`n"
    $code = $LASTEXITCODE
    try { $result = ConvertFrom-Json -InputObject $output -ErrorAction Stop } catch { Stop-Failed "stealthbox start printed no result" "Run stealthbox start --json yourself and read what it says." }
    # The launcher's one object, with the release and the command's path added to it.
    $combined = [ordered]@{}
    foreach ($property in $result.PSObject.Properties) { $combined[$property.Name] = $property.Value }
    $combined["release"] = $script:Release
    $combined["command"] = $script:CommandPath
    Write-Result $combined
    Stop-Install $code
}

# Installs this one must not land on, in the default folder only (STEALTHBOX_HOME picks another):
# v2.0.0-v2.0.2 lived in ~\.stealthbox2 with a box named stealthbox2, which would hold the ports;
# Stealthbox 1 lived in ~\.stealthbox, whose app this would replace. Only the owner can move them.
function Assert-NoEarlierInstall {
    if ($env:STEALTHBOX_HOME) { return }
    $renamed = Join-Path $HOME ".stealthbox2"
    if (Test-Path $renamed) {
        Stop-NeedsUser "an install from before Stealthbox's rename is on this computer, in $renamed (its box is the container stealthbox2)" `
            "Ask the owner to remove it: run stealthbox stop, then docker rm -f stealthbox2, then move $renamed out of the way (its data folder is in it). Then run the installer again. Its sign-ins are in the volume stealthbox2_profile; https://github.com/jonclegg/stealthbox/blob/main/docs/release.md (v2.1.0) says how to keep them."
    }
    $app = Join-Path $script:HomeDirectory "app"
    if ((Test-Path $app) -and -not (Test-Path (Join-Path $app "box\compose.yml"))) {
        Stop-NeedsUser "an older Stealthbox (version 1) is installed in $($script:HomeDirectory)" `
            "Ask the owner to stop it (in $($app): docker compose down) and move $($script:HomeDirectory) out of the way, then run the installer again."
    }
}

function Install-Stealthbox([string[]]$arguments) {
    foreach ($argument in $arguments) {
        if ($argument -ceq "--json") { $script:Json = $true } else { Stop-Usage "the installer takes only --json, not $argument" "Run it without arguments." }
    }
    $script:HomeDirectory = if ($env:STEALTHBOX_HOME) { $env:STEALTHBOX_HOME } else { Join-Path $HOME ".stealthbox" }
    $script:JobsDirectory = Join-Path $script:HomeDirectory "jobs"
    $script:PollSeconds = if ($env:STEALTHBOX_POLL_SECONDS) { [int]$env:STEALTHBOX_POLL_SECONDS } else { 2 }
    $script:CommandSeconds = if ($env:STEALTHBOX_COMMAND_SECONDS) { [int]$env:STEALTHBOX_COMMAND_SECONDS } else { 25 }
    $startSeconds = if ($env:STEALTHBOX_START_SECONDS) { [int]$env:STEALTHBOX_START_SECONDS } else { 85 }
    $script:Deadline = (Get-Date).AddSeconds($startSeconds)
    # Windows PowerShell 5.1 may default to TLS 1.0, which GitHub refuses.
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    Assert-NoEarlierInstall
    Assert-Engine
    Install-App
    Install-Command
    Say "Starting Stealthbox..."
    Start-Box
}

Install-Stealthbox @($args)
