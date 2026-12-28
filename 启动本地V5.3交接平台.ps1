param([ValidateRange(1024,65535)][int]$Port=8053)
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
$python=Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) {throw "Missing .venv. See V5.3 README."}
$runtime=Join-Path $PSScriptRoot '.runtime'
New-Item -ItemType Directory -Force -Path $runtime | Out-Null
$env:OPS_MODE='demo'
$env:OPS_ENV='test'
$env:OPS_SEED_DEMO='1'
$env:OPS_DB_PATH=Join-Path $runtime 'v53-demo.sqlite3'
$env:HOST='127.0.0.1'
$env:PORT="$Port"
$env:PYTHONUTF8='1'
$env:NO_PROXY='127.0.0.1,localhost'
$url="http://127.0.0.1:$Port/"
if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $Port) {
  Write-Host "Port $Port already in use. Check $url"
  return
}
Write-Host "OPS V5.3 demo   $url"
& $python 'scripts/run_local_win.py'
