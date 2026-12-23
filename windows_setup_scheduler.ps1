<#
  windows_setup_scheduler.ps1
  Local backup for the Zero-Grok-credit dual-brand carousel autopilot.
  Registers the same schedule as GitHub Actions (.github/workflows/autopilot_carousels.yml):
    06:30 IST  -> plan (20 topics) + render all 10+10 carousels
    DEEKOYA AI Official      : 08:00, 10:00, 12:00, 14:00, 16:00, 17:30, 19:00, 20:30, 21:30, 23:00 IST
    AI by Arjun Dayaveer     : 08:30, 10:30, 12:30, 14:30, 16:30, 18:30, 19:30, 21:00, 22:00, 23:30 IST

  Usage (PowerShell, from this folder):
    powershell -ExecutionPolicy Bypass -File .\windows_setup_scheduler.ps1            # DRY-RUN mode (nothing is posted)
    powershell -ExecutionPolicy Bypass -File .\windows_setup_scheduler.ps1 -Live       # live posting (only if platform API tokens are set)
    powershell -ExecutionPolicy Bypass -File .\windows_setup_scheduler.ps1 -Remove     # remove all autopilot tasks

  Times are IST. If Windows is not on India Standard Time, the IST times are converted to the PC's local time.
  Keep this as a BACKUP: if GitHub Actions is already posting live, do not also run -Live here (duplicate posts).
#>
param(
  [switch]$Live,
  [switch]$Remove
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Prefix = "DeekoyaAutopilot"

if ($Remove) {
  Get-ScheduledTask -TaskName "$Prefix*" -ErrorAction SilentlyContinue | Unregister-ScheduledTask -Confirm:$false
  Write-Host "Removed all $Prefix* tasks."
  exit 0
}

# Find Python
$Python = $null
foreach ($c in @("python", "py", "python3")) {
  $cmd = Get-Command $c -ErrorAction SilentlyContinue
  if ($cmd) { $Python = $cmd.Source; break }
}
if (-not $Python) { throw "Python not found. Install Python 3.11+ from python.org and tick 'Add to PATH'." }

# Dependency install (safe to re-run)
& $Python -m pip install -q -r (Join-Path $Root "requirements.txt")
& $Python -m playwright install chromium

# Convert an IST HH:mm to this PC's local time
$Ist = [System.TimeZoneInfo]::FindSystemTimeZoneById("India Standard Time")
function Convert-IstToLocal([string]$hhmm) {
  $h, $m = $hhmm.Split(":") | ForEach-Object { [int]$_ }
  $today = (Get-Date).Date
  $istDt = [datetime]::new($today.Year, $today.Month, $today.Day, $h, $m, 0, [System.DateTimeKind]::Unspecified)
  $utc = [System.TimeZoneInfo]::ConvertTimeToUtc($istDt, $Ist)
  return [System.TimeZoneInfo]::ConvertTimeFromUtc($utc, [System.TimeZoneInfo]::Local)
}

$LiveFlag = ""
if ($Live) { $LiveFlag = " --live" }

$Jobs = @()
$Jobs += [pscustomobject]@{ Name = "Plan_0630"; Time = "06:30"; Cmd = "python fetch_deekoya.py && python generate_carousel.py" }

$Cfg = Get-Content (Join-Path $Root "schedule_config.json") -Raw | ConvertFrom-Json
foreach ($brand in @("deekoya", "arjun")) {
  foreach ($slot in $Cfg.brands.$brand.slots_ist) {
    $t = $slot.Replace(":", "")
    $Jobs += [pscustomobject]@{ Name = "$($brand)_$t"; Time = $slot; Cmd = "python publish_social.py --due --brand $brand$LiveFlag" }
  }
}

$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 60) -MultipleInstances IgnoreNew

foreach ($j in $Jobs) {
  $local = Convert-IstToLocal $j.Time
  $py = '"' + $Python + '"'
  $cmdLine = $j.Cmd.Replace("python ", "$py ")
  $logName = Join-Path $Root ("logs\task_" + $j.Name + ".log")
  $argLine = '/c cd /d "' + $Root + '" && if not exist logs mkdir logs && ( ' + $cmdLine + ' ) >> "' + $logName + '" 2>&1'
  $action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument $argLine -WorkingDirectory $Root
  $trigger = New-ScheduledTaskTrigger -Daily -At $local
  $taskName = $Prefix + "_" + $j.Name
  Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $Settings -Description ("Autopilot carousel: " + $j.Time + " IST") -Force | Out-Null
  Write-Host ("Registered {0,-32} {1} IST  (local {2})" -f $taskName, $j.Time, $local.ToString("HH:mm"))
}

$mode = "DRY-RUN (no posting)"
if ($Live) { $mode = "LIVE" }
Write-Host ""
Write-Host "Done: $($Jobs.Count) tasks registered. Publish mode: $mode. Logs: $Root\logs"
