# The stealthbox command on Windows (Windows PowerShell 5.1 and PowerShell 7), the same
# commands, output and exit codes as bin/stealthbox on macOS and Linux:
#
#   stealthbox start | stop | update [--json]   these run here, on the host
#   stealthbox <anything else>                  goes into the box, to the client, unchanged
#
# Exit codes: 0 ok (also "still going"), 1 failed, 2 wrong usage, 3 this computer needs a
# container engine, 4 the owner must do something. A stop that needs a person prints a line
# starting STEALTHBOX_NEEDS: docker or STEALTHBOX_NEEDS: user. With --json, stdout is exactly
# one JSON object: {"ok": true, ...} or {"ok": false, "error": ..., "next": ...}.
#
# No command waits without a limit, and none runs longer than about 90 seconds: a download
# or a first start that takes longer carries on in the background and the command says which
# command to run to check again.
#
# Arguments: they reach the client exactly as given. This script receives them as they are
# (they are never parsed by cmd.exe) and hands them to docker.exe quoted by the rules of
# CommandLineToArgvW. stealthbox.cmd, which cmd.exe needs, passes them on with %*, and cmd.exe
# itself splits an unquoted & | < > ^ before this script sees it: from cmd.exe put double
# quotes around such an argument, or run this script directly:
#   powershell -NoProfile -ExecutionPolicy Bypass -File "$HOME\.stealthbox2\bin\stealthbox.ps1" chat "a & b"
#
# Settings (environment): STEALTHBOX_HOME (default ~\.stealthbox2), STEALTHBOX_DATA_DIR
# (default $STEALTHBOX_HOME\data), STEALTHBOX_CONTAINER (default stealthbox2),
# STEALTHBOX_START_SECONDS (default 85; the time every command may take),
# STEALTHBOX_COMMAND_SECONDS (25; the time one docker query may take), STEALTHBOX_POLL_SECONDS (2).

# Windows PowerShell 5.1 turns a native command's stderr into a terminating error under
# "Stop", even redirected, and docker writes there when the engine is down.
$ErrorActionPreference = "Continue"

$ExitFailed = 1
$ExitUsage = 2
$ExitEngine = 3
$ExitOwner = 4
$script:Json = $false
# Run by the copy of itself typed in a PowerShell session (below), which reads this as UTF-8.
if ($env:STEALTHBOX_LAUNCHER_CHILD) { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false }

function Say([string]$text) {
    if (-not $script:Json) { [Console]::Out.WriteLine($text) }
}

function Write-Result($fields) {
    [Console]::Out.WriteLine((ConvertTo-Json -InputObject $fields -Compress -Depth 4))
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
    exit $code
}

function Stop-Failed([string]$problem, [string]$next) { Stop-With $ExitFailed "" $problem $next }
function Stop-NeedsDocker([string]$problem, [string]$next) { Stop-With $ExitEngine "docker" $problem $next }
function Stop-NeedsUser([string]$problem, [string]$next) { Stop-With $ExitOwner "user" $problem $next }

function Stop-Ok([string]$text, $fields) {
    if ($script:Json) {
        $result = [ordered]@{ ok = $true }
        foreach ($name in $fields.Keys) { $result[$name] = $fields[$name] }
        Write-Result $result
    } else {
        [Console]::Out.WriteLine($text)
    }
    exit 0
}

function Stop-StillGoing([string]$detail, [string]$next) {
    Stop-Ok "$detail`nNext: $next" ([ordered]@{ state = "starting"; detail = $detail; next = $next })
}

# ---------------------------------------------------------------- time and processes

function Get-SecondsLeft {
    $left = [int][Math]::Floor(($script:Deadline - (Get-Date)).TotalSeconds)
    if ($left -lt 0) { return 0 }
    return $left
}

# One argument quoted by the rules of CommandLineToArgvW, which every Windows program reads.
function ConvertTo-WindowsArgument([string]$value) {
    if ($value -ne "" -and $value -notmatch '[\s"]') { return $value }
    $escaped = $value -replace '(\\*)"', '$1$1\"'
    $escaped = $escaped -replace '(\\+)$', '$1$1'
    return '"' + $escaped + '"'
}

function Join-WindowsArguments([string[]]$arguments) {
    return (($arguments | ForEach-Object { ConvertTo-WindowsArgument $_ }) -join " ")
}

# Runs a program with its output captured. Code is its exit code, or 124 when the time ran
# out (it is killed).
function Invoke-Limited([string[]]$arguments, [int]$seconds) {
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $script:Docker
    $info.Arguments = Join-WindowsArguments $arguments
    $info.WorkingDirectory = $script:BoxDirectory
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $process = [System.Diagnostics.Process]::Start($info)
    $outputTask = $process.StandardOutput.ReadToEndAsync()
    $errorTask = $process.StandardError.ReadToEndAsync()
    if (-not $process.WaitForExit($seconds * 1000)) {
        $process.Kill()
        return [pscustomobject]@{ Code = 124; Output = "" }
    }
    $process.WaitForExit()
    return [pscustomobject]@{ Code = $process.ExitCode; Output = ($outputTask.Result + $errorTask.Result).Trim() }
}

# A job is a long command (an image download, a build) that carries on after this command
# returns. Its output is <jobs>\<name>.log and, when it ends, its exit code is in <jobs>\<name>.status.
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

function Start-Detached([string]$name, [string[]]$arguments) {
    New-Item -ItemType Directory -Force -Path $script:JobsDirectory | Out-Null
    $log = Join-Path $script:JobsDirectory "$name.log"
    $status = Join-Path $script:JobsDirectory "$name.status"
    Remove-Item -Force -ErrorAction SilentlyContinue $status, (Join-Path $script:JobsDirectory "$name.pid")
    $quoted = ($arguments | ForEach-Object { "'" + ($_ -replace "'", "''") + "'" }) -join " "
    $command = "& '$($script:Docker -replace "'", "''")' $quoted *> '$log'; Set-Content -Path '$status' -Value `$LASTEXITCODE"
    $process = Start-Process -FilePath powershell.exe -ArgumentList "-NoProfile -Command `"$command`"" -WindowStyle Hidden -PassThru `
        -WorkingDirectory $script:BoxDirectory
    Set-Content -Path (Join-Path $script:JobsDirectory "$name.pid") -Value $process.Id
}

function Wait-Detached([string]$name) {
    while ((Get-DetachedState $name) -eq "running" -and (Get-SecondsLeft) -gt 0) { Start-Sleep -Seconds $script:PollSeconds }
}

function Get-DetachedLogTail([string]$name) {
    $log = Join-Path $script:JobsDirectory "$name.log"
    if (Test-Path $log) { return ((Get-Content $log -Tail 8) -join "`n") }
    return ""
}

# ---------------------------------------------------------------- setup

function Set-Up {
    $script:HomeDirectory = if ($env:STEALTHBOX_HOME) { $env:STEALTHBOX_HOME } else { Join-Path $HOME ".stealthbox2" }
    $script:AppDirectory = Join-Path $script:HomeDirectory "app"
    $script:BoxDirectory = Join-Path $script:AppDirectory "box"
    $script:JobsDirectory = Join-Path $script:HomeDirectory "jobs"
    # The name compose gives the box, from the environment or box\.env as compose reads it.
    $script:Container = Get-Setting "STEALTHBOX_CONTAINER"
    if (-not $script:Container) { $script:Container = "stealthbox2" }
    $script:PollSeconds = if ($env:STEALTHBOX_POLL_SECONDS) { [int]$env:STEALTHBOX_POLL_SECONDS } else { 2 }
    $script:CommandSeconds = if ($env:STEALTHBOX_COMMAND_SECONDS) { [int]$env:STEALTHBOX_COMMAND_SECONDS } else { 25 }
    $startSeconds = if ($env:STEALTHBOX_START_SECONDS) { [int]$env:STEALTHBOX_START_SECONDS } else { 85 }
    $script:Deadline = (Get-Date).AddSeconds($startSeconds)
    # compose.yml reads the data folder from here, and Windows has no HOME for it to fall back on.
    $dataDirectory = Get-Setting "STEALTHBOX_DATA_DIR"
    if (-not $dataDirectory) { $dataDirectory = Join-Path $script:HomeDirectory "data" }
    $env:STEALTHBOX_DATA_DIR = $dataDirectory
    New-Item -ItemType Directory -Force -Path $script:HomeDirectory | Out-Null
    # docker.exe: Docker Desktop also puts an extensionless docker (a script for WSL) on the
    # PATH, and the two together are not one program to run (2026-11-29).
    $docker = Get-Command docker.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $script:Docker = if ($docker) { $docker.Source } else { $null }
}

function Get-InstallerCommand {
    return "`$env:STEALTHBOX_INSTALL_DOCKER = `"yes`"; powershell -NoProfile -ExecutionPolicy Bypass -File `"$($script:AppDirectory)\install.ps1`""
}

function Assert-Engine {
    if (-not $script:Docker) {
        Stop-NeedsDocker "this computer has no container engine, and Stealthbox runs in one" `
            "Ask the owner whether to install Docker Desktop (it needs WSL 2). If they agree run: $(Get-InstallerCommand)  Nothing has been installed or changed yet."
    }
    $answer = Invoke-Limited @("info", "--format", "{{.OSType}}") $script:CommandSeconds
    if ($answer.Code -eq 124) {
        Stop-Failed "docker info did not answer within $($script:CommandSeconds) seconds" "Ask the owner to restart Docker Desktop, then run stealthbox start."
    }
    if ($answer.Code -ne 0) {
        Start-DockerDesktop
        $answer = Invoke-Limited @("info", "--format", "{{.OSType}}") $script:CommandSeconds
    }
    if ($answer.Output -eq "windows") {
        Stop-NeedsUser "Docker is set to Windows containers, and Stealthbox needs Linux containers" `
            "Ask the owner to right-click the Docker icon in the taskbar, choose Switch to Linux containers, then run stealthbox start."
    }
    if ((Invoke-Limited @("compose", "version") $script:CommandSeconds).Code -ne 0) {
        Stop-NeedsDocker "the container engine has no docker compose" `
            "Ask the owner to update Docker Desktop (it includes compose), then run stealthbox start."
    }
}

# Opens Docker Desktop and waits for its engine, within this command's time.
function Start-DockerDesktop {
    $application = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
    if (Test-Path $application) {
        Say "Opening Docker Desktop and waiting for its engine..."
        Start-Process $application
        while ((Get-SecondsLeft) -gt 5) {
            if ((Invoke-Limited @("info") $script:CommandSeconds).Code -eq 0) { return }
            Start-Sleep -Seconds $script:PollSeconds
        }
        # Its first start takes minutes ("Starting the Docker Engine..."), longer than one command. Ten
        # minutes after it opened, an engine still not up is a Docker Desktop that needs the owner.
        $opened = Get-Process "Docker Desktop" -ErrorAction SilentlyContinue | Sort-Object StartTime | Select-Object -First 1
        if ($opened -and ((Get-Date) - $opened.StartTime).TotalMinutes -lt 10) {
            Stop-StillGoing "Docker Desktop is open and its engine is still starting" "Run stealthbox start again in a minute."
        }
    }
    Stop-NeedsUser "Docker Desktop is installed but its engine is not running" `
        "Ask the owner to open Docker Desktop from the Start menu and finish its first-run setup (accept the terms; if it asks to install or update WSL, allow it and restart Windows), then run stealthbox start."
}

function Get-DotenvValue([string]$name) {
    $file = Join-Path $script:BoxDirectory ".env"
    if (-not (Test-Path $file)) { return "" }
    $found = ""
    foreach ($line in Get-Content $file) {
        if ($line -match "^\s*$name=\s*([^#]*?)\s*(#.*)?$") { $found = $Matches[1] }
    }
    return $found
}

function Get-Setting([string]$name) {
    $fromEnvironment = [Environment]::GetEnvironmentVariable($name)
    if ($fromEnvironment) { return $fromEnvironment }
    return Get-DotenvValue $name
}

# ---------------------------------------------------------------- start

# A failure in a log that only the owner can fix: stop with the right words.
function Test-LogForOwnerProblems([string]$text) {
    if ($text -match "(?i)no space left on device") {
        Stop-NeedsUser "there is no disk space left for Stealthbox's image" `
            "Ask the owner to free some disk space (the image is about 2 GB, and the box needs a few more while it runs), then run stealthbox start."
    }
    if ($text -match "port is already allocated|address already in use|ports are not available") {
        $cdp = Get-Setting "STEALTHBOX_CDP_PORT"; if (-not $cdp) { $cdp = "9222" }
        $api = Get-Setting "STEALTHBOX_API_PORT"; if (-not $api) { $api = "8423" }
        Stop-NeedsUser "port $cdp or $api is already in use by another program on this computer" `
            "Ask the owner to stop that program, or to agree to other ports: set STEALTHBOX_CDP_PORT=9333 and STEALTHBOX_API_PORT=8433 in $($script:BoxDirectory)\.env, then run stealthbox start."
    }
}

# Sets Image and ImageSource (pull or build): a release install runs that release's prebuilt
# image; a clone builds its own; a STEALTHBOX_IMAGE of the owner's is used as given.
function Select-Image {
    $configured = Get-Setting "STEALTHBOX_IMAGE"
    $releaseFile = Join-Path $script:AppDirectory ".release"
    if ($configured -and $configured -ne "stealthbox2:local") {
        $script:Image = $configured; $script:ImageSource = "pull"
    } elseif (Test-Path $releaseFile) {
        $repository = if ($env:STEALTHBOX_IMAGE_REPOSITORY) { $env:STEALTHBOX_IMAGE_REPOSITORY } else { "ghcr.io/jonclegg/stealthbox2" }
        $script:Image = "${repository}:$((Get-Content $releaseFile -TotalCount 1).Trim())"; $script:ImageSource = "pull"
    } else {
        $script:Image = "stealthbox2:local"; $script:ImageSource = "build"
    }
    $env:STEALTHBOX_IMAGE = $script:Image
}

# A pulled image is fetched once. A built one is built at every start: the copy of the
# source may have changed (an update, a pull), and with nothing changed Docker's cache makes
# it a no-op of about a second. Only checking that an image exists kept an updated install
# running the old code.
function Assert-Image {
    $statusFile = Join-Path $script:JobsDirectory "image.status"
    $pidFile = Join-Path $script:JobsDirectory "image.pid"
    if ($script:ImageSource -eq "pull" -and (Invoke-Limited @("image", "inspect", $script:Image) $script:CommandSeconds).Code -eq 0) {
        Remove-Item -Force -ErrorAction SilentlyContinue $statusFile, $pidFile
        return
    }
    $state = Get-DetachedState "image"
    if ($state -eq "failed") {
        $tail = Get-DetachedLogTail "image"
        Test-LogForOwnerProblems $tail
        Remove-Item -Force $statusFile
        if ($script:ImageSource -eq "build") {
            Stop-Failed "could not build the image $($script:Image): $tail" "Fix what the error says (the internet connection, disk space, or the copy of the source), then run stealthbox start again."
        }
        Stop-Failed "could not get the image $($script:Image): $tail" "Check the internet connection, then run stealthbox start again to retry."
    }
    if ($state -ne "running") {
        if ($script:ImageSource -eq "pull") {
            Say "Downloading the Stealthbox image $($script:Image) (about 2 GB the first time)..."
            Start-Detached "image" @("pull", $script:Image)
        } else {
            Say "Building the Stealthbox image on this computer (several minutes the first time, seconds after)..."
            Start-Detached "image" @("compose", "build")
        }
    }
    Wait-Detached "image"
    $state = Get-DetachedState "image"
    if ($state -eq "running") {
        $doing = if ($script:ImageSource -eq "build") { "building" } else { "downloading" }
        Stop-StillGoing "the image $($script:Image) is still $doing" "Run stealthbox start again in a minute; it returns as soon as the box is ready."
    }
    if ($state -eq "failed") { Assert-Image }
    if ((Invoke-Limited @("image", "inspect", $script:Image) $script:CommandSeconds).Code -ne 0) {
        Stop-Failed "the image $($script:Image) is not on this computer after its download ended" "Run stealthbox start again to retry."
    }
    Remove-Item -Force -ErrorAction SilentlyContinue $statusFile, $pidFile
}

function Wait-UntilReady {
    while ($true) {
        $state = Invoke-Limited @("inspect", "-f", "{{.State.Status}}", $script:Container) $script:CommandSeconds
        if ($state.Output -eq "exited" -or $state.Output -eq "dead") {
            $log = (Invoke-Limited @("logs", "--tail", "12", $script:Container) $script:CommandSeconds).Output
            Stop-Failed "the box stopped right after it started: $log" "Run stealthbox start again; if it stops again tell the owner and send them this error."
        }
        $answer = Invoke-Limited @("exec", $script:Container, "stealthbox-client", "status", "--json") $script:CommandSeconds
        try { $status = ConvertFrom-Json -InputObject $answer.Output -ErrorAction Stop } catch { $status = $null }
        if ($status -and $status.ready -eq $true) { return $status }
        if ((Get-SecondsLeft) -le 0) { return $null }
        Start-Sleep -Seconds $script:PollSeconds
    }
}

# Copies of the box a stopped compose up left behind: a container created and never started, which
# the next up refused on its name, and the box under a temporary name (<id>_stealthbox2) from a
# recreate cut short (2026-11-30). Neither holds anything (the profile and data are in volumes and
# the data folder): they go, and up makes the box again.
function Remove-StrayContainers {
    $listed = Invoke-Limited @("ps", "-a", "--filter", "label=com.docker.compose.project=$($script:Container)", "--format", "{{.Names}}") $script:CommandSeconds
    if ($listed.Code -ne 0) { return }
    foreach ($name in ($listed.Output -split "\r?\n" | ForEach-Object { $_.Trim() } | Where-Object { $_ })) {
        if ($name -eq $script:Container) {
            $state = Invoke-Limited @("inspect", "-f", "{{.State.Status}}", $name) $script:CommandSeconds
            if ($state.Output -ne "created") { continue }
        }
        $removed = Invoke-Limited @("rm", "-f", $name) $script:CommandSeconds
        if ($removed.Code -ne 0) {
            Stop-Failed "could not remove $name, a copy of the box left by a start that was cut short: $($removed.Output)" `
                "Run stealthbox start again; if it fails again tell the owner and send them this error."
        }
    }
}

function Start-Box {
    Assert-Engine
    if (-not (Test-Path (Join-Path $script:BoxDirectory "compose.yml"))) {
        Stop-Failed "there is no $($script:BoxDirectory)\compose.yml" "Run the installer again."
    }
    # The Windows persona is no override file; one left by another host kind goes.
    Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $script:BoxDirectory "compose.override.yml")
    $dotenv = Join-Path $script:BoxDirectory ".env"
    if (-not (Test-Path $dotenv)) {
        Copy-Item (Join-Path $script:BoxDirectory ".env.example") $dotenv
        Say "Created $dotenv with the default settings."
    }
    New-Item -ItemType Directory -Force -Path $env:STEALTHBOX_DATA_DIR | Out-Null
    Select-Image
    Assert-Image
    # compose up runs as a job that carries on past this command's time: stopped halfway (a long image
    # download had used the time) it left a copy of the box behind (Remove-StrayContainers).
    if ((Get-DetachedState "up") -ne "running") {
        Remove-StrayContainers
        Say "Starting the box (host kind: windows)..."
        Start-Detached "up" @("compose", "up", "-d")
    }
    Wait-Detached "up"
    $upState = Get-DetachedState "up"
    if ($upState -eq "running") { Stop-StillGoing "docker compose up is still working" "Run stealthbox start again to check." }
    $upStatus = Join-Path $script:JobsDirectory "up.status"
    $upPid = Join-Path $script:JobsDirectory "up.pid"
    if ($upState -eq "failed") {
        $tail = Get-DetachedLogTail "up"
        Remove-Item -Force -ErrorAction SilentlyContinue $upStatus, $upPid
        Test-LogForOwnerProblems $tail
        Stop-Failed "docker compose could not start the box: $tail" `
            "Fix what the error says and run stealthbox start again; if it is unclear tell the owner and send them this error."
    }
    Remove-Item -Force -ErrorAction SilentlyContinue $upStatus, $upPid
    $status = Wait-UntilReady
    if (-not $status) {
        Stop-StillGoing "the box is up and its browser is not ready yet" "Run stealthbox start again to check; it returns as soon as the box is ready."
    }
    Write-Ready $status
}

function Write-Ready($status) {
    $missing = @()
    $names = @()
    $next = $null
    # The model key is optional (only stealthbox chat needs it), so it is never missing here.
    if ($status.console_password_set -eq $false) {
        $missing += "console_password"
        $names += "the console password"
        $next = "stealthbox password"
    }
    $text = "Stealthbox is ready. Console: $($status.console_url)"
    if ($next) {
        $text += "`nStill missing: $($names -join ' and ').`nNext: $next"
    } else {
        $next = 'stealthbox open'
        $text += "`nNext: $next"
    }
    Stop-Ok $text ([ordered]@{ state = "ready"; console_url = $status.console_url; missing = @($missing); next = $next })
}

# ---------------------------------------------------------------- stop and update

function Stop-Box {
    if (-not $script:Docker -or (Invoke-Limited @("info") $script:CommandSeconds).Code -ne 0) {
        Stop-Ok "Stealthbox is not running: the container engine is not either." ([ordered]@{ state = "stopped"; next = "stealthbox start" })
    }
    $down = Invoke-Limited @("compose", "down") (Get-SecondsLeft)
    if ($down.Code -eq 124) {
        Stop-Ok "The box is still stopping (browsers write their profile first).`nNext: Run stealthbox stop again to check." `
            ([ordered]@{ state = "stopping"; next = "Run stealthbox stop again to check." })
    }
    if ($down.Code -ne 0) {
        Stop-Failed "docker compose could not stop the box: $($down.Output)" "Run stealthbox stop again; if it fails again tell the owner and send them this error."
    }
    Stop-Ok "Stealthbox stopped. Its data and browser profile are kept; stealthbox start brings it back.`nNext: stealthbox start" `
        ([ordered]@{ state = "stopped"; next = "stealthbox start" })
}

function Update-Box {
    $installer = Join-Path $script:AppDirectory "install.ps1"
    if (-not (Test-Path $installer)) { Stop-Failed "there is no $installer" "Run the installer again." }
    $installerArguments = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $installer)
    if ($script:Json) { $installerArguments += "--json" }
    & powershell.exe @installerArguments
    exit $LASTEXITCODE
}

# ---------------------------------------------------------------- forwarding

# Every other command runs in the box, in the client, with its arguments exactly as given.
function Send-ToBox([string[]]$arguments) {
    if ($arguments -contains "--json") { $script:Json = $true }
    if (-not $script:Docker) {
        Stop-NeedsDocker "this computer has no container engine, and Stealthbox runs in one" `
            "Ask the owner whether to install Docker Desktop (it needs WSL 2). If they agree run: $(Get-InstallerCommand)"
    }
    $running = Invoke-Limited @("inspect", "-f", "{{.State.Running}}", $script:Container) $script:CommandSeconds
    if ($running.Code -ne 0 -or $running.Output -ne "true") { Stop-Failed "Stealthbox is not running" "stealthbox start" }
    # No redirection: the client's output goes straight to this one's, and so does its exit code.
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $script:Docker
    $info.Arguments = Join-WindowsArguments (@("exec", $script:Container, "stealthbox-client") + $arguments)
    $info.UseShellExecute = $false
    $process = [System.Diagnostics.Process]::Start($info)
    $process.WaitForExit()
    exit $process.ExitCode
}

function Show-Help {
    $text = @"
Usage: stealthbox <command> [--json]

Run here, on the host:
  start    Start the box and wait (up to about 85 seconds) until it is ready.
  stop     Stop the box. Its data and browser profile are kept.
  update   Install the latest release, keep the previous copy and the settings, and restart.

Every other command goes into the box, to the client: run ``stealthbox help`` for the list.
With --json the command prints exactly one JSON object.
Exit codes: 0 ok, 1 failed, 2 wrong usage, 3 this computer needs a container engine, 4 the owner must do something.
"@
    [Console]::Out.WriteLine($text)
}

function Invoke-Stealthbox([string[]]$arguments) {
    if ($arguments.Count -eq 0) { Stop-With $ExitUsage "" "wrong usage: no command given" "stealthbox --help" }
    $command = $arguments[0]
    if ($command -ceq "-h" -or $command -ceq "--help") { Show-Help; exit 0 }
    if ($command -ceq "start" -or $command -ceq "stop" -or $command -ceq "update") {
        foreach ($argument in $arguments[1..($arguments.Count)]) {
            if ($null -eq $argument) { continue }
            if ($argument -ceq "--json") { $script:Json = $true } else { Stop-With $ExitUsage "" "wrong usage: $command takes only --json, not $argument" "stealthbox --help" }
        }
        Set-Up
        switch ($command) {
            "start" { Start-Box }
            "stop" { Stop-Box }
            "update" { Update-Box }
        }
    }
    Set-Up
    Send-ToBox $arguments
}

# Typed in PowerShell, `stealthbox` is this script run inside that session, where what it writes
# goes straight to the console and past the pipeline: `$status = stealthbox status --json` got
# nothing (2026-11-29). Then it runs itself as its own process and passes that output on.
# STEALTHBOX_LAUNCHER_CHILD marks that process, so it never starts another (a path Windows spells
# two ways, 8.3 or through a junction, would otherwise do so without end).
if (-not $env:STEALTHBOX_LAUNCHER_CHILD -and -not (@([Environment]::GetCommandLineArgs()) -contains $PSCommandPath)) {
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = (Get-Process -Id $PID).Path
    $info.Arguments = Join-WindowsArguments (@("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $PSCommandPath) + @($args))
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    # UTF-8 both ways: the console's code page turned page titles' accents into other letters.
    $utf8 = New-Object System.Text.UTF8Encoding $false
    $info.StandardOutputEncoding = $utf8
    $info.StandardErrorEncoding = $utf8
    $info.EnvironmentVariables["STEALTHBOX_LAUNCHER_CHILD"] = "1"
    $child = [System.Diagnostics.Process]::Start($info)
    $errorText = $child.StandardError.ReadToEndAsync()
    while ($null -ne ($line = $child.StandardOutput.ReadLine())) { $line }
    $child.WaitForExit()
    # The error stream, as a native command's stderr is, so `2>&1` and `2>` in the session take it.
    foreach ($line in ($errorText.Result -split "\r?\n" | Where-Object { $_ })) {
        Write-Error -Message $line -Category NotSpecified -ErrorAction Continue
    }
    exit $child.ExitCode
}

Invoke-Stealthbox @($args)
