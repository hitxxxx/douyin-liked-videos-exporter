$ErrorActionPreference = 'Stop'
$desktop = [Environment]::GetFolderPath('Desktop')
$links = @{
    'Douyin - Update' = 'install_and_login.bat'
    'Douyin - Filter' = 'filter_by_date.bat'
    'Douyin - Exports' = 'out'
}
[void][System.IO.Directory]::CreateDirectory((Join-Path $PSScriptRoot 'out'))
$wsh = New-Object -ComObject WScript.Shell
foreach ($entry in $links.GetEnumerator()) {
    $destination = Join-Path $desktop ($entry.Key + '.lnk')
    if (Test-Path -LiteralPath $destination) {
        Write-Warning "Already exists: $destination"
        continue
    }
    $link = $wsh.CreateShortcut($destination)
    $link.TargetPath = Join-Path $PSScriptRoot $entry.Value
    $link.WorkingDirectory = $PSScriptRoot
    $link.Save()
}
