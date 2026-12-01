$ErrorActionPreference = 'Stop'
$rulesToCreate = @(
    [pscustomobject]@{ DisplayName = 'Jardin MQTT local subnet'; Port = 1883 },
    [pscustomobject]@{ DisplayName = 'Jardin interface téléphone local subnet'; Port = 8765 }
)
$results = foreach ($spec in $rulesToCreate) {
    $rule = @(Get-NetFirewallRule -DisplayName $spec.DisplayName -ErrorAction SilentlyContinue)
    if ($rule.Count -eq 0) {
        New-NetFirewallRule -DisplayName $spec.DisplayName -Direction Inbound -Action Allow -Protocol TCP -LocalPort $spec.Port -Profile Private -RemoteAddress LocalSubnet | Out-Null
        $rule = @(Get-NetFirewallRule -DisplayName $spec.DisplayName -ErrorAction Stop)
    }
    if ($rule.Count -ne 1) { throw "Plusieurs règles portent le nom '$($spec.DisplayName)'. Vérifie le Pare-feu Windows." }
    $portFilter = $rule | Get-NetFirewallPortFilter
    $addressFilter = $rule | Get-NetFirewallAddressFilter
    $valid = ($rule.Enabled -eq 'True') -and ($rule.Direction -eq 'Inbound') -and ($rule.Action -eq 'Allow') -and ($rule.Profile -contains 'Private') -and ($portFilter.Protocol -match '^(TCP|6)$') -and ($portFilter.LocalPort -contains [string]$spec.Port) -and ($addressFilter.RemoteAddress -match 'LocalSubnet')
    if (-not $valid) { throw "La règle '$($spec.DisplayName)' existe avec une portée différente. Aucune règle existante n’a été modifiée." }
    [pscustomobject]@{
        Name = $spec.DisplayName
        Enabled = $rule.Enabled
        Direction = $rule.Direction
        Action = $rule.Action
        Profile = ($rule.Profile -join ',')
        Protocol = $portFilter.Protocol
        LocalPort = ($portFilter.LocalPort -join ',')
        RemoteAddress = ($addressFilter.RemoteAddress -join ',')
    }
}
$results | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath (Join-Path $PSScriptRoot 'mqtt-firewall-result.json') -Encoding UTF8
$results | Format-Table -AutoSize
Write-Host 'Pare-feu prêt : TCP 1883 (MQTT) et TCP 8765 (interface), profil privé et LocalSubnet.'
