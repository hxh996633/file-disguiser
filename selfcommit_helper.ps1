# File Disguiser self-update helper (v3.2).
#
# The main exe cannot replace itself while running (Windows locks the image),
# so the app launches this script hidden right before exit:
#   powershell -File selfcommit_helper.ps1 <pid> <tmp> <exe> <journal>
# It waits for the main process to exit, then swaps <tmp> over <exe> and
# removes <journal>. ASCII only on purpose: Windows PowerShell 5.1 reads
# BOM-less files as ANSI.
param(
    [int]$TargetPid = 0,
    [string]$Tmp = "",
    [string]$Exe = "",
    [string]$Journal = ""
)

if (-not $Tmp -or -not $Exe) { exit 2 }

function Remove-Quiet([string]$p) {
    if ($p -and (Test-Path -LiteralPath $p)) {
        try { Remove-Item -LiteralPath $p -Force -ErrorAction Stop } catch { }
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
        exit 0
    } catch {
        try {
            [System.IO.File]::Copy($Tmp, $Exe, $true)
            Remove-Quiet $Tmp
            Remove-Quiet $Journal
            exit 0
        } catch { }
    }
    Start-Sleep -Milliseconds 200
}
exit 1
