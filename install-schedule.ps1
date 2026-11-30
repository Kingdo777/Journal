[CmdletBinding()]
param(
    [string]$PythonPath,
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'
$journalDirectory = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$journalServer = Join-Path $journalDirectory 'server.py'
$digest = [System.Security.Cryptography.SHA256]::Create()
try {
    $nameBytes = [Text.Encoding]::UTF8.GetBytes($journalDirectory.ToLowerInvariant())
    $suffix = [BitConverter]::ToString($digest.ComputeHash($nameBytes)).Replace('-', '').Substring(0, 12)
} finally {
    $digest.Dispose()
}
$taskName = "WorkJournal-Codex-$suffix"

if ($Remove) {
    $installed = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($installed) {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    }
    Write-Output "Removed scheduled check for this Work Journal installation."
    return
}

if (-not $PythonPath) {
    $pythonCandidates = @(
        (Join-Path $journalDirectory 'runtime\pythonw.exe'),
        (Join-Path $journalDirectory 'runtime\python.exe'),
        (Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe'),
        (Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe')
    )
    $PythonPath = $pythonCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
    if (-not $PythonPath) {
        $PythonPath = (Get-Command python.exe -CommandType Application -ErrorAction Stop).Source
    }
}
$pythonExe = (Resolve-Path -LiteralPath $PythonPath).Path
$journalServer = (Resolve-Path -LiteralPath $journalServer).Path
$runArgs = '"{0}" --collect-if-due' -f $journalServer
$action = New-ScheduledTaskAction -Execute $pythonExe -Argument $runArgs -WorkingDirectory $journalDirectory
$trigger = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(1)) -RepetitionInterval (New-TimeSpan -Minutes 5)
$options = New-ScheduledTaskSettingsSet -Hidden -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
$owner = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $owner -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $options -Principal $principal -Force | Out-Null
Write-Output "Registered $taskName for the current user."
Write-Output "Choose the projects and enable the daily draft time in the app settings. Checks run every five minutes while signed in."
