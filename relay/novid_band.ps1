# Lets this computer's own Wi-Fi rest for a moment, and with -Start brings it back (novid_band.py).
# Name and password stay as Windows has them. No test of the internet here.
param([switch]$Start)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$ask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
[void][Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager, Windows.Networking.NetworkOperators, ContentType = WindowsRuntime]
[void][Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType = WindowsRuntime]
$way = $null
foreach ($i in 1..60) {                        # right after a new connection Windows needs a moment
    $way = [Windows.Networking.Connectivity.NetworkInformation]::GetInternetConnectionProfile()
    if ($way) { break }
    Start-Sleep -Milliseconds 250
}
if (-not $way) { 'no internet connection'; exit 1 }
$own = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager]::CreateFromConnectionProfile($way)
$now = [string]$own.TetheringOperationalState
if ($now -eq $(if ($Start) { 'On' } else { 'Off' })) { "already $now"; exit 0 }
$op = if ($Start) { $own.StartTetheringAsync() } else { $own.StopTetheringAsync() }
$job = $ask.MakeGenericMethod([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]).Invoke($null, @($op))
if (-not $job.Wait(25000)) { 'no answer'; exit 2 }
"$($job.Result.Status)"
exit $(if ("$($job.Result.Status)" -eq 'Success') { 0 } else { 3 })
