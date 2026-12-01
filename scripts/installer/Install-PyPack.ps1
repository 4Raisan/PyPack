# Lightweight per-user Windows installer/uninstaller for PyPack.
# Installs from an adjacent PyPack-*-win64-portable.zip, PyPack.exe, or source checkout.
[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Programs\PyPack'),
    [switch]$AddToPath,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
$startMenuDir = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\PyPack'
$shortcutPath = Join-Path $startMenuDir 'PyPack.lnk'

function Update-UserPath {
    param([string]$Entry, [switch]$Remove)
    $current = [Environment]::GetEnvironmentVariable('Path', 'User')
    $parts = @()
    if ($current) {
        $parts = $current -split ';' | Where-Object { $_ -and ($_.TrimEnd('\') -ne $Entry.TrimEnd('\')) }
    }
    if (-not $Remove) {
        $parts = @($parts) + $Entry
    }
    [Environment]::SetEnvironmentVariable('Path', ($parts -join ';'), 'User')
}

if ($Uninstall) {
    if (Test-Path $shortcutPath) { Remove-Item -LiteralPath $shortcutPath -Force }
    if ((Test-Path $startMenuDir) -and -not (Get-ChildItem -LiteralPath $startMenuDir -Force)) {
        Remove-Item -LiteralPath $startMenuDir -Force
    }
    if (Test-Path $InstallDir) { Remove-Item -LiteralPath $InstallDir -Recurse -Force }
    Update-UserPath -Entry $InstallDir -Remove
    Write-Host "[PyPack] Uninstalled from $InstallDir"
    exit 0
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = Resolve-Path (Join-Path $scriptDir '..\..') -ErrorAction SilentlyContinue
$portableCandidates = @(
    Get-ChildItem -Path $scriptDir -Filter 'PyPack-*-win64-portable.zip' -ErrorAction SilentlyContinue
    Get-ChildItem -Path (Join-Path $scriptDir '..\..\Portable\Windows') -Filter 'PyPack-*-win64-portable.zip' -ErrorAction SilentlyContinue
) | Select-Object -First 1

$exeCandidates = @(
    Join-Path $scriptDir 'PyPack.exe'
    Get-ChildItem -Path $scriptDir -Filter 'PyPack-*-win64-portable.exe' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName
    Get-ChildItem -Path (Join-Path $scriptDir '..\..\Portable\Windows') -Filter 'PyPack-*-win64-portable.exe' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null

if ($portableCandidates) {
    $tempExtract = Join-Path ([IO.Path]::GetTempPath()) ('pypack-setup-' + [guid]::NewGuid().ToString('N'))
    try {
        Expand-Archive -LiteralPath $portableCandidates.FullName -DestinationPath $tempExtract -Force
        $inner = Get-ChildItem -LiteralPath $tempExtract -Directory | Select-Object -First 1
        $sourceRoot = if ($inner) { $inner.FullName } else { $tempExtract }
        Get-ChildItem -LiteralPath $sourceRoot -Force | Where-Object { $_.Name -ne 'portable.txt' } | ForEach-Object {
            Copy-Item -LiteralPath $_.FullName -Destination $InstallDir -Recurse -Force
        }
    } finally {
        if (Test-Path $tempExtract) { Remove-Item -LiteralPath $tempExtract -Recurse -Force -ErrorAction SilentlyContinue }
    }
    $targetExe = Join-Path $InstallDir 'PyPack.exe'
    $targetArgs = ''
    $iconLocation = "$targetExe,0"
} elseif ($exeCandidates) {
    $targetExe = Join-Path $InstallDir 'PyPack.exe'
    Copy-Item -LiteralPath $exeCandidates -Destination $targetExe -Force
    $targetArgs = ''
    $iconLocation = "$targetExe,0"
} elseif ($repoRoot -and (Test-Path (Join-Path $repoRoot 'pypack_setup.py'))) {
    foreach ($item in @('pypack_setup.py', 'PyPack-Setup.bat', 'pypack-bootstrap.ps1', 'LICENSE', 'VERSION', 'assets')) {
        $src = Join-Path $repoRoot $item
        if (Test-Path $src) { Copy-Item -LiteralPath $src -Destination $InstallDir -Recurse -Force }
    }
    $targetExe = Join-Path $InstallDir 'PyPack-Setup.bat'
    $targetArgs = ''
    $iconLocation = (Join-Path $InstallDir 'assets\pypack.ico') + ',0'
} else {
    throw 'Place PyPack-*-win64-portable.zip, PyPack.exe, or the source checkout beside Install-PyPack.ps1.'
}

New-Item -ItemType Directory -Path $startMenuDir -Force | Out-Null
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $targetExe
if ($targetArgs) { $shortcut.Arguments = $targetArgs }
$shortcut.WorkingDirectory = $InstallDir
$shortcut.IconLocation = $iconLocation
$shortcut.Description = 'PyPack - Python Package Manager'
$shortcut.Save()

if ($AddToPath) {
    Update-UserPath -Entry $InstallDir
}

Write-Host "[PyPack] Installed to $InstallDir"
Write-Host "[PyPack] Start Menu shortcut created: $shortcutPath"
