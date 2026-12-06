# Usage (PowerShell, from the project root):  . .\scripts\load_env.ps1
# Loads every KEY=VALUE line of .env into this PowerShell window. Run it in EVERY new window.
Get-Content .env | ForEach-Object {
  if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$') { Set-Item -Path "Env:$($Matches[1])" -Value $Matches[2].Trim() }
}
Write-Host "loaded .env  (SLUICE_ENV=$env:SLUICE_ENV, db=$env:SLUICE_DATABASE_URL)"
