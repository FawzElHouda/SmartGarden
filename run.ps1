$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$pythonExe = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $pythonExe)) {
    $pythonExe = $null
    foreach ($commandName in @("python", "py")) {
        $candidate = Get-Command $commandName -ErrorAction SilentlyContinue
        if ($candidate) {
            try {
                $versionOutput = (& $candidate.Source --version 2>&1 | Out-String).Trim()
                if (($LASTEXITCODE -eq 0) -and ($versionOutput -match '^Python\s+\d+\.\d+')) { $pythonExe = $candidate.Source; break }
            } catch { }
        }
    }
}

# Codex's bundled Python can run this project on a machine without a system install.
if (-not $pythonExe) {
    $bundledPython = Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
    if (Test-Path -LiteralPath $bundledPython) { $pythonExe = $bundledPython }
}

if (-not $pythonExe) {
    Write-Host "Python 3 n'est pas installé. Installe-le gratuitement depuis https://www.python.org/downloads/ puis relance ce fichier."
    Read-Host "Entrée pour fermer"
    exit 1
}
Write-Host "Jardin intelligent multi-agent Edge sur http://127.0.0.1:8765/edge-multiagent-demo/"
$lanAddresses = [System.Net.Dns]::GetHostAddresses([System.Net.Dns]::GetHostName()) |
    Where-Object { $_.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork -and $_.IPAddressToString -notlike '127.*' }
foreach ($address in $lanAddresses) {
    Write-Host "Accès téléphone (même Wi-Fi) : http://$($address.IPAddressToString):8765/edge-multiagent-demo/"
}
Write-Host "Garde cette fenêtre ouverte. Ctrl+C arrête le serveur."
$brokerProcess = $null
$brokerConfig = Join-Path $PSScriptRoot "mosquitto.local.conf"
$brokerExecutable = Join-Path $env:ProgramFiles "Mosquitto\mosquitto.exe"
$mqttEnabled = Select-String -Path (Join-Path $PSScriptRoot "mqtt.env") -Pattern '^MQTT_ENABLED=true\s*$' -Quiet -ErrorAction SilentlyContinue
$brokerReady = $false
if ($mqttEnabled) {
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        $client.Connect("127.0.0.1", 1883)
        $brokerReady = $true
    } catch { } finally { $client.Dispose() }

    if (-not $brokerReady -and (Test-Path -LiteralPath $brokerConfig) -and (Test-Path -LiteralPath $brokerExecutable)) {
        $brokerErrorLog = Join-Path $PSScriptRoot "mosquitto-startup-error.log"
        $brokerProcess = Start-Process -FilePath $brokerExecutable -ArgumentList ("-c `"$brokerConfig`"") -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -RedirectStandardError $brokerErrorLog -PassThru
        Start-Sleep -Seconds 1
        $brokerProcess.Refresh()
        if (-not $brokerProcess.HasExited) {
            $brokerReady = $true
            Write-Host "Broker Mosquitto local démarré sur le port 1883."
        } else {
            Write-Host "Mosquitto n’a pas démarré. Vérifie mosquitto-startup-error.log."
        }
    }
}

$previousEdgeHost = $env:EDGE_HOST
$env:EDGE_HOST = "0.0.0.0"
try {
    & $pythonExe -u app.py
} finally {
    if ($null -eq $previousEdgeHost) {
        Remove-Item Env:EDGE_HOST -ErrorAction SilentlyContinue
    } else {
        $env:EDGE_HOST = $previousEdgeHost
    }
    if ($brokerProcess -and (Get-Process -Id $brokerProcess.Id -ErrorAction SilentlyContinue)) {
        Stop-Process -Id $brokerProcess.Id -ErrorAction SilentlyContinue
    }
}
