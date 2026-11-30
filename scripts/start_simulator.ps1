# Start the Practice Simulator for a demo: the backend on port 8010 and the frontend on port 5183.
#
#   powershell -ExecutionPolicy Bypass -File scripts\start_simulator.ps1          # start
#   powershell -ExecutionPolicy Bypass -File scripts\start_simulator.ps1 -Stop    # stop what this script started
#
# It is for THIS simulator only:
#   - it never stops, restarts or touches anything on ports 8000 and 5173 or any other process;
#   - if port 8010 or 5183 is already in use by something else, it tells you and starts nothing;
#   - it remembers the two windows it opened (scripts\.simulator_pids.json) and -Stop closes only those.
# The first run creates the local demo databases and the demo users (no PostgreSQL needed).
# Needs: backend\venv and frontend\node_modules (scripts\setup.ps1 makes them) and GROQ_API_KEY in backend\.env.

param(
    [switch]$Stop,
    [int]$BackendPort = 8010,
    [int]$FrontendPort = 5183,
    [int]$WaitSeconds = 120
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$backend = Join-Path $root "backend"
$frontend = Join-Path $root "frontend"
$python = Join-Path $backend "venv\Scripts\python.exe"
$pidFile = Join-Path $PSScriptRoot ".simulator_pids.json"

function Get-OurPids {
    if (Test-Path $pidFile) { return @((Get-Content $pidFile -Raw | ConvertFrom-Json).pids) }
    return @()
}

function Stop-Ours {
    $stopped = 0
    foreach ($id in (Get-OurPids)) {
        if ($id -and (Get-Process -Id $id -ErrorAction SilentlyContinue)) {
            & taskkill.exe /PID $id /T /F | Out-Null     # this window and the server inside it, nothing else
            $stopped++
        }
    }
    if (Test-Path $pidFile) { Remove-Item $pidFile -Force }
    return $stopped
}

function Get-PortOwner([int]$port) {
    $c = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $c) { return $null }
    $p = Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue
    return [pscustomobject]@{ Id = $c.OwningProcess; Name = $(if ($p) { $p.ProcessName } else { "unknown" }) }
}

function Test-Up([string]$url) {
    try { Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3 | Out-Null; return $true } catch { return $false }
}

$address = "http://127.0.0.1:$FrontendPort/login"

if ($Stop) {
    $n = Stop-Ours
    if ($n -gt 0) { Write-Host "Stopped the simulator ($n window(s) closed). Ports $BackendPort and $FrontendPort are free again." -ForegroundColor Green }
    else { Write-Host "Nothing to stop: this script has no simulator running. (It never touches other programs.)" }
    exit 0
}

# ---- checks ------------------------------------------------------------------------------------
if (-not (Test-Path $python)) { throw "backend\venv is missing. Run:  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1" }
if (-not (Test-Path (Join-Path $frontend "node_modules"))) { throw "frontend\node_modules is missing. Run:  cd frontend; npm install" }
if (-not (Test-Path (Join-Path $backend ".env"))) { throw "backend\.env is missing. Copy backend\.env.example to backend\.env and put your GROQ_API_KEY in it." }
$envText = Get-Content (Join-Path $backend ".env") -Raw
if ($envText -notmatch "(?m)^GROQ_API_KEY=\S+") {
    Write-Host "WARNING: GROQ_API_KEY is empty in backend\.env. The screens will open, but the AI will say it is not set up." -ForegroundColor Yellow
}

$ours = Get-OurPids
foreach ($pair in @(@("backend", $BackendPort), @("frontend", $FrontendPort))) {
    $owner = Get-PortOwner $pair[1]
    if ($owner) {
        if ($ours.Count -gt 0 -and (Test-Up $(if ($pair[0] -eq "backend") { "http://127.0.0.1:$BackendPort/health" } else { $address }))) {
            Write-Host "The simulator is already running." -ForegroundColor Green
            Write-Host "Open:  $address"
            Write-Host "Stop:  powershell -ExecutionPolicy Bypass -File scripts\start_simulator.ps1 -Stop"
            exit 0
        }
        Write-Host "Port $($pair[1]) (the simulator's $($pair[0])) is already in use by '$($owner.Name)' (process $($owner.Id)), which this script did not start." -ForegroundColor Red
        Write-Host "Nothing was started and nothing was stopped. Close that program, or choose other ports:"
        Write-Host "  powershell -ExecutionPolicy Bypass -File scripts\start_simulator.ps1 -BackendPort 8020 -FrontendPort 5190"
        exit 1
    }
}

# ---- first run: local demo databases and demo users --------------------------------------------
Push-Location $backend
try { & $python (Join-Path $PSScriptRoot "simulator\seed_demo.py") } finally { Pop-Location }

# ---- start both, each in its own window -----------------------------------------------------------
$backendCmd = @"
`$Host.UI.RawUI.WindowTitle = 'Simulator backend :$BackendPort'
Set-Location '$backend'
`$env:CORS_ORIGINS = 'http://127.0.0.1:$FrontendPort,http://localhost:$FrontendPort'
`$env:HF_HUB_OFFLINE = '1'; `$env:TRANSFORMERS_OFFLINE = '1'; `$env:NER_ENABLED = 'false'; `$env:PYTHONIOENCODING = 'utf-8'
& '$python' -m uvicorn app.main:app --host 127.0.0.1 --port $BackendPort
"@
$frontendCmd = @"
`$Host.UI.RawUI.WindowTitle = 'Simulator frontend :$FrontendPort'
Set-Location '$frontend'
`$env:VITE_API_BASE_URL = 'http://127.0.0.1:$BackendPort/api/v1'
npm run dev -- --host 127.0.0.1 --port $FrontendPort --strictPort
"@
$b = Start-Process powershell -PassThru -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-Command", $backendCmd)
$f = Start-Process powershell -PassThru -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-Command", $frontendCmd)
@{ pids = @($b.Id, $f.Id); backend = $BackendPort; frontend = $FrontendPort; started = (Get-Date).ToString("s") } |
    ConvertTo-Json | Set-Content $pidFile -Encoding utf8

# ---- wait until both answer --------------------------------------------------------------------------------
Write-Host "Starting the simulator (the first start loads the app, about a minute)..."
$deadline = (Get-Date).AddSeconds($WaitSeconds)
$ready = $false
while ((Get-Date) -lt $deadline) {
    if ((Test-Up "http://127.0.0.1:$BackendPort/health") -and (Test-Up $address)) { $ready = $true; break }
    Start-Sleep -Seconds 2
}
if (-not $ready) {
    Write-Host "The simulator did not answer within $WaitSeconds seconds. Look at the two windows it opened for the error." -ForegroundColor Red
    exit 1
}

Write-Host ""
Write-Host "The Practice Simulator is running." -ForegroundColor Green
Write-Host "  Open in Chrome or Edge:   $address"
Write-Host "  Student login:            demo.student@example.com   password  Demo@12345"
Write-Host "  Lawyer login:             demo.lawyer@example.com    password  Demo@12345"
Write-Host "  Stop it:                  powershell -ExecutionPolicy Bypass -File scripts\start_simulator.ps1 -Stop"
Write-Host "                            (or just close the two windows it opened)"
Write-Host "  Ports used: backend $BackendPort, frontend $FrontendPort. Ports 8000 and 5173 and every other program were left alone."
