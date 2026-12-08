param(
    [Parameter(Mandatory)][string] $Installer,
    [Parameter(Mandatory)][string] $UpdateArchive,
    [Parameter(Mandatory)][long] $BuildNumber
)

$ErrorActionPreference = 'Stop'
$Installer = (Resolve-Path -LiteralPath $Installer).Path
$UpdateArchive = (Resolve-Path -LiteralPath $UpdateArchive).Path
$appId = 'Kingdo.WorkJournal.Desktop'
$uninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\${appId}_is1"
$programs = [Environment]::GetFolderPath('Programs')
$shortcut = Join-Path $programs '工作手记.lnk'
if ((Test-Path -LiteralPath $uninstallKey) -or (Test-Path -LiteralPath $shortcut)) {
    throw 'Run the installer smoke test on a Windows account without an existing Work Journal installation.'
}

$sandbox = Join-Path ([IO.Path]::GetTempPath()) ("Journal setup " + [guid]::NewGuid())
$app = Join-Path $sandbox 'Work Journal'
$data = Join-Path $app 'data'
$journal = Join-Path $data 'personal.sqlite3'
$note = Join-Path $app 'personal-note.txt'
New-Item -ItemType Directory -Path $data -Force | Out-Null
Set-Content -LiteralPath $note -Value 'personal file' -NoNewline

function Invoke-Setup([string] $Exe, [string] $Options, [string] $LogName) {
    $log = Join-Path $sandbox $LogName
    $process = Start-Process -FilePath $Exe -ArgumentList "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG=`"$log`" $Options" -PassThru -Wait
    if ($process.ExitCode -ne 0) {
        if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Tail 40 | Out-Host }
        throw "$Exe exited with code $($process.ExitCode)."
    }
}

# Use the same data layout as an existing portable installation.
Push-Location (Join-Path $PSScriptRoot '..')
try {
    @'
from contextlib import closing
from pathlib import Path
import sys
import server
server.DATA = Path(sys.argv[1])
with closing(server.connection()) as db:
    server.dispatch(db, "task.save", {"title": "Pre-install journal entry"})
'@ | python -B - $data
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the migration fixture.' }
} finally { Pop-Location }
$journalHash = (Get-FileHash -LiteralPath $journal).Hash

Invoke-Setup $Installer "/DIR=`"$app`"" 'install.log'
Invoke-Setup $Installer '' 'upgrade.log'  # Setup should reuse the registered location.

$registration = Get-ItemProperty -LiteralPath $uninstallKey
if ($registration.InstallLocation.TrimEnd('\') -ne $app) { throw 'Unexpected per-user install location.' }
$uninstaller = $registration.UninstallString.Trim('"')
if ((Split-Path $uninstaller) -ne $app -or !(Test-Path -LiteralPath $uninstaller -PathType Leaf)) {
    throw 'Invalid registered uninstaller.'
}
if (!(Test-Path -LiteralPath $shortcut -PathType Leaf)) { throw 'Missing Start menu shortcut.' }
$target = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut).TargetPath
if ($target -ne (Join-Path $app 'WorkJournal.exe')) { throw "Unexpected shortcut target: $target" }
$shell = New-Object -ComObject Shell.Application
$link = $shell.NameSpace($programs).ParseName((Split-Path $shortcut -Leaf))
if ($link.ExtendedProperty('System.AppUserModel.ID') -cne $appId) { throw 'Shortcut AppUserModelID mismatch.' }

$compiler = Join-Path $env:SystemRoot 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
$probe = Join-Path $sandbox 'TaskbarIdentityProbe.exe'
& $compiler /nologo /codepage:65001 /platform:x64 /reference:System.Windows.Forms.dll "/out:$probe" (Join-Path $PSScriptRoot 'TaskbarIdentityProbe.cs')
if ($LASTEXITCODE -ne 0) { throw 'Could not compile the window identity probe.' }
$updateDir = Join-Path $sandbox 'update'
Expand-Archive -LiteralPath $UpdateArchive -DestinationPath $updateDir
foreach ($gui in $target, (Join-Path $updateDir 'WorkJournal-lite.exe'), (Join-Path $updateDir 'WorkJournal-offline.exe')) {
    & $probe $app $gui
    if ($LASTEXITCODE -ne 0) { throw "Window identity check failed for $gui." }
}

Push-Location $app
try {
    $python = Join-Path $app 'runtime\python.exe'
    @'
import sqlite3
import sys
from pathlib import Path
import journal_update
import server
root = Path.cwd()
for name in ("WorkJournal.exe", "start-journal.cmd", "runtime/pythonw.exe", "web/index.html"):
    assert (root / name).is_file(), name
assert not (root / "runtime/webview2").exists()
status = journal_update.get_update_status(root, root)
assert status["enabled"] and status["running"] == int(sys.argv[1]) and status["status"] == "idle", status
database = server.data_directory(root) / "personal.sqlite3"
with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as db:
    assert db.execute("SELECT title FROM tasks").fetchall() == [("Pre-install journal entry",)]
'@ | & $python -B - $BuildNumber
    if ($LASTEXITCODE -ne 0) { throw 'Installed runtime, journal, or update metadata check failed.' }
    & $python -B -m unittest discover -s tests -q
    if ($LASTEXITCODE -ne 0) { throw 'Installed application tests failed.' }
} finally { Pop-Location }

Invoke-Setup $uninstaller '' 'uninstall.log'
foreach ($path in $uninstallKey, $shortcut, $target, $uninstaller, $python) {
    if (Test-Path -LiteralPath $path) { throw "Uninstall left a registered application component: $path" }
}
if ((Get-FileHash -LiteralPath $journal).Hash -ne $journalHash -or (Get-Content -LiteralPath $note -Raw) -ne 'personal file') {
    throw 'User data changed during installation, upgrade, or uninstall.'
}
Remove-Item -LiteralPath $sandbox -Recurse -Force
Write-Host 'Windows installer, shortcut identity, upgrade, packaged runtime, and data-preserving uninstall verified.'
