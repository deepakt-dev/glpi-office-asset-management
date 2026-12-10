param(
    [string]$TargetExe = "$PSScriptRoot\..\dist\IndependentAssetManager\IndependentAssetManager.exe",
    [string]$ShortcutName = "Independent Asset Manager.lnk"
)

$resolvedExe = Resolve-Path $TargetExe -ErrorAction Stop
$desktop = [Environment]::GetFolderPath("Desktop")
$shortcutPath = Join-Path $desktop $ShortcutName

$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($shortcutPath)
$sc.TargetPath = $resolvedExe.Path
$sc.WorkingDirectory = Split-Path $resolvedExe.Path -Parent
$sc.Description = "Independent Asset Manager — Offline IT Asset Management"
$sc.Save()

Write-Output "Created desktop shortcut: $shortcutPath -> $($resolvedExe.Path)"
