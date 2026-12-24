# File Disguiser self-update helper (v3.2, restart flag added in v3.5).
#
# The main exe cannot replace itself while running (Windows locks the image),
# so the app launches this script hidden right before exit:
#   powershell -File selfcommit_helper.ps1 <pid> <tmp> <exe> <journal> [restart]
# It waits for the main process to exit, then swaps <tmp> over <exe>,
# removes <journal>, and (when restart=1) starts the updated exe.
# ASCII only on purpose: Windows PowerShell 5.1 reads BOM-less files as ANSI.
param(
    [int]$TargetPid = 0,
    [string]$Tmp = "",
    [string]$Exe = "",
    [string]$Journal = "",
    [int]$Restart = 0
)

if (-not $Tmp -or -not $Exe) { exit 2 }

function Remove-Quiet([string]$p) {
    if ($p -and (Test-Path -LiteralPath $p)) {
        try { Remove-Item -LiteralPath $p -Force -ErrorAction Stop } catch { }
    }
}

function Start-NewExe {
    if ($Restart -eq 1) {
        try { Start-Process -FilePath $Exe -WorkingDirectory (Split-Path -Parent $Exe) | Out-Null } catch { }
    }
}

# 1) wait for the parent process to exit (at most 15 seconds)
if ($TargetPid -gt 0) {
    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-Date) -lt $deadline) {
        $alive = $false
        try {
            $proc = Get-Process -Id $TargetPid -ErrorAction Stop
            if (-not $proc.HasExited) { $alive = $true }
        } catch { $alive = $false }
        if (-not $alive) { break }
        Start-Sleep -Milliseconds 200
    }
}

# 2) retry replacing the exe until it is unlocked (at most ~60 seconds)
$deadline = (Get-Date).AddSeconds(60)
while ((Get-Date) -lt $deadline) {
    try {
        [System.IO.File]::Replace($Tmp, $Exe, $null)
        Remove-Quiet $Journal
        Start-NewExe
        exit 0
    } catch {
        try {
            [System.IO.File]::Copy($Tmp, $Exe, $true)
            Remove-Quiet $Tmp
            Remove-Quiet $Journal
            Start-NewExe
            exit 0
        } catch { }
    }
    Start-Sleep -Milliseconds 200
}
exit 1
