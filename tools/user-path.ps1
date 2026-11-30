# Adds or removes one folder in the USER Path (HKCU\Environment). Run by the installer (build/installer.nsh).
# It keeps %VARIABLES% in the existing value and the ExpandString type (SetEnvironmentVariable and setx would break both),
# and tells running programs to reload their environment. -Key / -NoBroadcast exist so tests never touch the real PATH.
param(
  [Parameter(Mandatory = $true)][ValidateSet('add', 'remove')][string]$Action,
  [Parameter(Mandatory = $true)][string]$Dir,
  [string]$Key = 'HKCU:\Environment',
  [switch]$NoBroadcast
)
$ErrorActionPreference = 'Stop'

$item = Get-Item -LiteralPath $Key
$raw = [string]$item.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
$norm = { param($p) $p.Trim().TrimEnd('\') }
$parts = @($raw -split ';' | Where-Object { $_ -ne '' })
$kept = @($parts | Where-Object { (& $norm $_) -ine (& $norm $Dir) })
if ($Action -eq 'add') { $kept = $kept + $Dir.TrimEnd('\') }
$new = $kept -join ';'

if ($new -ne $raw) {
  Set-ItemProperty -LiteralPath $Key -Name Path -Value $new -Type ExpandString
  if (-not $NoBroadcast) {
    Add-Type -Namespace StreamApp -Name Native -MemberDefinition '[DllImport("user32.dll", SetLastError=true, CharSet=CharSet.Auto)] public static extern IntPtr SendMessageTimeout(IntPtr hWnd, uint Msg, UIntPtr wParam, string lParam, uint fuFlags, uint uTimeout, out UIntPtr lpdwResult);'
    $result = [UIntPtr]::Zero
    [void][StreamApp.Native]::SendMessageTimeout([IntPtr]0xffff, 0x1A, [UIntPtr]::Zero, 'Environment', 2, 5000, [ref]$result)
  }
}
exit 0
