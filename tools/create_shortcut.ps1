# Creates "AP PKG MatFit" shortcuts that start the GUI with the app icon (no console window).
# Called by install.bat. Usage: create_shortcut.ps1 -Root <repo folder> [-NoDesktop]
param([Parameter(Mandatory = $true)][string]$Root, [switch]$NoDesktop)
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path $Root).Path
$target = Join-Path $Root '.venv\Scripts\pythonw.exe'
$icon = Join-Path $Root 'src\ap_pkg_matfit\resources\icons\matfit.ico'
if (-not (Test-Path $target)) { throw "pythonw.exe not found: $target" }
$dirs = @($Root)
if (-not $NoDesktop) { $dirs += [Environment]::GetFolderPath('Desktop') }
$shell = New-Object -ComObject WScript.Shell
foreach ($d in $dirs) {
    $lnk = $shell.CreateShortcut((Join-Path $d 'AP PKG MatFit.lnk'))
    $lnk.TargetPath = $target
    $lnk.Arguments = '-m ap_pkg_matfit.ui'
    $lnk.WorkingDirectory = $Root
    $lnk.IconLocation = "$icon,0"
    $lnk.Description = 'AP PKG MatFit'
    $lnk.Save()
    Write-Host "       Shortcut: $(Join-Path $d 'AP PKG MatFit.lnk')"
}
