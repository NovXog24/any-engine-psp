# Lets devices on this computer's own hotspot reach the relay, and nobody else. allow-psp.bat starts it as administrator.
# TCP 8765, only on the hotspot's own address, only for the hotspot's own devices. Windows' Mobile hotspot
# uses 192.168.137.1 and 192.168.137.0/24 on every computer.
#   firewall-hotspot.ps1          add the rule        ends with 0, or with 3 when another rule blocks Python
#   firewall-hotspot.ps1 -Undo    take it away
param([switch]$Undo)
$ErrorActionPreference = 'Stop'
$name = 'ANY ENGINE relay (PSP hotspot)'
Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
if ($Undo) { exit 0 }
New-NetFirewallRule -DisplayName $name -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8765 `
    -LocalAddress 192.168.137.1 -RemoteAddress 192.168.137.0/24 -Profile Any | Out-Null
# Cancel in Windows' own question about Python writes a rule that blocks it, and a block always wins.
foreach ($rule in Get-NetFirewallRule -Direction Inbound -Action Block -Enabled True -ErrorAction SilentlyContinue) {
    if (($rule | Get-NetFirewallApplicationFilter).Program -like '*\python*.exe') { exit 3 }
}
exit 0
