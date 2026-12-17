param([string]$Installer = '', [string]$PreviousInstaller = '')
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
if (-not $Installer) {
    $Version = ((Get-Content (Join-Path $Root 'pyproject.toml') | Select-String '^version\s*=\s*"([\d.]+)"').Matches.Groups[1].Value)
    if (-not $Version) { throw 'Missing project version' }
    $Installer = Join-Path $Root "release/DugoutAtlas-v$Version-Setup.exe"
}
$Validation = Join-Path $Root 'output/installer-validation'
if ($PreviousInstaller) { $Validation = Join-Path $Validation 'from-1.95' }
$InstallDir = [IO.Path]::GetFullPath((Join-Path $Validation '설치 확인/Dugout Atlas'))
$AppKey = 'HKCU:/Software/Microsoft/Windows/CurrentVersion/Uninstall/{4170AF12-1FF4-4BAA-A9C7-9D49359BB183}_is1'
if (Test-Path $AppKey) {
    $Existing = (Get-ItemProperty $AppKey).InstallLocation
    if (-not $Existing -or [IO.Path]::GetFullPath($Existing).TrimEnd('\') -ne $InstallDir) {
        throw 'A real Dugout Atlas installation exists. Use a clean Windows test account.'
    }
}
New-Item -ItemType Directory -Path $Validation -Force | Out-Null
function Run-Checked([string]$Exe, [string[]]$Arguments) {
    $Process = Start-Process -FilePath $Exe -ArgumentList $Arguments -WindowStyle Hidden -PassThru
    if (-not $Process.WaitForExit(120000)) {
        Stop-Process -Id $Process.Id
        throw 'Installer test timed out'
    }
    if ($Process.ExitCode -ne 0) { throw "Process failed: $Exe ($($Process.ExitCode))" }
}
$ArgsForInstall = @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/SP-','/TASKS=""',
    ('/DIR="' + $InstallDir + '"'), ('/LOG="' + (Join-Path $Validation 'install.log') + '"'))
if ($PreviousInstaller) {
    $Expected = '7cce44a4606cee6c2ed57e5172ec62b46cd12d5a5d6b9451bff0f811ef0e2e38'
    if ((Get-FileHash -LiteralPath $PreviousInstaller -Algorithm SHA256).Hash -ne $Expected) {
        throw 'Unexpected v1.95 installer checksum'
    }
    Run-Checked $PreviousInstaller $ArgsForInstall
} else {
    Run-Checked $Installer $ArgsForInstall
}
$Exe = Join-Path $InstallDir 'DugoutAtlas.exe'
if (-not (Test-Path -LiteralPath $Exe)) { throw 'Missing installed executable' }
# This process sees no Python installation on PATH; frozen runtime must stand alone.
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
$Report = Join-Path $Validation 'installed/report.json'
Run-Checked $Exe @('--self-test', ('"' + $Report + '"'))
$Smoke = Get-Content -LiteralPath $Report -Raw | ConvertFrom-Json
if (-not $Smoke.ok -or -not $Smoke.frozen) { throw 'Installed application self-test failed' }
$TargetVersion = (Get-Item -LiteralPath $Installer).VersionInfo.ProductVersion.Trim()
$InitialVersion = if ($PreviousInstaller) { '1.95' } else { $TargetVersion }
if ($Smoke.version -ne $InitialVersion) {
    throw 'Installed runtime version differs from the installer'
}
$UserData = Join-Path $Validation 'installed/isolated-runtime/Dugout Atlas/data'
$Sentinel = Join-Path $UserData 'favorites.json'
[IO.File]::WriteAllText($Sentinel, '{"players":[{"id":592450,"name":"Validation"}],"teams":[]}')
$Database = Join-Path $UserData 'mlb_advanced_gameday.sqlite3'
$Before = @{}
foreach ($File in @($Sentinel, $Database)) { $Before[$File] = (Get-FileHash -LiteralPath $File).Hash }
Run-Checked $Installer $ArgsForInstall
foreach ($File in $Before.Keys) {
    if ((Get-FileHash -LiteralPath $File).Hash -ne $Before[$File]) { throw 'Upgrade changed user data' }
}
$UpdatedReport = Join-Path $Validation 'installed/after-update.json'
Run-Checked $Exe @('--self-test', ('"' + $UpdatedReport + '"'))
$Updated = Get-Content -LiteralPath $UpdatedReport -Raw | ConvertFrom-Json
if (-not $Updated.ok -or -not $Updated.frozen -or $Updated.version -ne $TargetVersion) {
    throw 'Unexpected runtime after update'
}
if ((Get-FileHash -LiteralPath $Sentinel).Hash -ne $Before[$Sentinel]) {
    throw 'Updated runtime changed favorites'
}
# Opening SQLite can change its file header. Compare uninstall against
# the database immediately after the updated application exits.
$Before[$Database] = (Get-FileHash -LiteralPath $Database).Hash
$Uninstaller = Join-Path $InstallDir 'unins000.exe'
$ResolvedInstall = [IO.Path]::GetFullPath($InstallDir)
if (-not $ResolvedInstall.StartsWith([IO.Path]::GetFullPath($Validation) + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Refusing to uninstall outside validation directory'
}
Run-Checked $Uninstaller @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',('/LOG="' + (Join-Path $Validation 'uninstall.log') + '"'))
if (Test-Path -LiteralPath $Exe) { throw 'Uninstall did not remove the program' }
foreach ($File in $Before.Keys) {
    if ((Get-FileHash -LiteralPath $File).Hash -ne $Before[$File]) { throw 'Uninstall changed user data' }
}
$Result = @{ok=$true; from=$Smoke.version; version=$Updated.version; checks=@('silent install','Korean and space path','no Python on PATH',
    'frozen app self-test','upgrade preserves SQLite and favorites','upgraded app starts','uninstall preserves user data')}
$Result | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $Validation 'installer-result.json') -Encoding UTF8
Write-Output "Installer lifecycle checks passed ($InitialVersion to $TargetVersion)."
