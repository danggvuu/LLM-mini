param(
    [switch]$CheckExisting,
    [switch]$NoBrowser,
    [ValidateRange(1, 600)]
    [int]$TimeoutSeconds = 120
)

$appUrl = 'http://127.0.0.1:8000'
$startupTimer = [System.Diagnostics.Stopwatch]::StartNew()

# Use a real loop: break inside ForEach-Object exits the script before opening
# the browser on Windows PowerShell 5.1.
do {
    try {
        $readiness = Invoke-RestMethod -Uri "$appUrl/api/system/ready" -TimeoutSec 2 -ErrorAction Stop
    }
    catch {
        $readiness = $null
    }

    if ($readiness.service -eq 'notebooklm-mini' -and $readiness.ready -eq $true -and $readiness.database -eq $true -and $readiness.frontend -eq $true) {
        if ($NoBrowser) {
            Write-Host "NotebookLM Mini is ready at $appUrl."
            exit 0
        }
        Write-Host "Frontend is ready at $appUrl. Opening your browser..."
        try {
            Start-Process -FilePath $appUrl -ErrorAction Stop
        }
        catch {
            Write-Warning "Could not open the default browser. Open $appUrl manually."
        }
        exit 0
    }

    if ($CheckExisting) {
        exit 1
    }

    Start-Sleep -Milliseconds 500
} while ($startupTimer.Elapsed.TotalSeconds -lt $TimeoutSeconds)

Write-Warning "The frontend was not ready after $TimeoutSeconds seconds. Check the backend output, then open $appUrl."
exit 1
