param(
    [ValidateSet('on', 'off', 'status')]
    [string]$Action = 'status'
)

$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$launcher = Join-Path $projectRoot 'run_windows.bat'
$startupDirectory = [Environment]::GetFolderPath('Startup')
if (-not $startupDirectory) {
    throw 'Windows could not locate the current user Startup folder.'
}
$shortcutPath = Join-Path $startupDirectory 'NotebookLM Mini.lnk'
$shell = New-Object -ComObject WScript.Shell

if (Test-Path -LiteralPath $shortcutPath) {
    $existing = $shell.CreateShortcut($shortcutPath)
    if ($existing.WorkingDirectory.TrimEnd('\') -ne $projectRoot.TrimEnd('\')) {
        throw 'A NotebookLM startup shortcut belongs to another project folder. Manage it from that folder first.'
    }
}

switch ($Action) {
    'on' {
        if (-not (Test-Path -LiteralPath (Join-Path $projectRoot '.venv\Scripts\python.exe')) -or
            -not (Test-Path -LiteralPath (Join-Path $projectRoot 'frontend\dist\index.html'))) {
            throw 'Run run_windows.bat successfully once before enabling startup.'
        }
        # cmd.exe expands percent signs even inside quoted paths.
        if ($launcher.Contains('%')) {
            throw 'Move the project to a folder without percent signs before enabling startup.'
        }
        $shortcut = $shell.CreateShortcut($shortcutPath)
        $shortcut.TargetPath = Join-Path $env:SystemRoot 'System32\cmd.exe'
        $shortcut.Arguments = '/d /s /c ""{0}" --no-browser"' -f $launcher
        $shortcut.WorkingDirectory = $projectRoot
        $shortcut.Description = 'Start NotebookLM Mini when this Windows user signs in'
        $shortcut.WindowStyle = 7
        $shortcut.Save()
        Write-Host 'Enabled: NotebookLM Mini will start minimized when you sign in.'
        Write-Host 'Open http://localhost:8000 to use it. Close its console window to stop it.'
    }
    'off' {
        if (Test-Path -LiteralPath $shortcutPath) {
            Remove-Item -LiteralPath $shortcutPath
        }
        Write-Host 'Disabled: NotebookLM Mini will no longer start when you sign in.'
    }
    'status' {
        if (Test-Path -LiteralPath $shortcutPath) {
            Write-Host 'Enabled: NotebookLM Mini starts when this Windows user signs in.'
        } else {
            Write-Host 'Disabled: run run_windows.bat to start NotebookLM Mini manually.'
        }
    }
}
