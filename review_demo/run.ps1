param(
    [ValidateSet('Offline', 'Online', 'Custom', 'LocalLite')]
    [string]$Cvat = 'Offline',
    [ValidateRange(1024, 65535)]
    [int]$Port,
    [string]$CvatOrg,
    [string]$CvatLinkUrl
)

$ErrorActionPreference = 'Stop'
$m29Root = Split-Path -Parent $PSScriptRoot
$m29Venv = Join-Path $PSScriptRoot '.local/venv'
$m29Python = Join-Path $m29Venv 'Scripts/python.exe'
$m29Installed = Join-Path $m29Venv 'm29-requirements-installed'
if (-not (Test-Path -LiteralPath $m29Python)) {
    python -m venv $m29Venv
    if ($LASTEXITCODE -ne 0) { throw 'Cannot create virtual environment. Install Python 3.11 or newer.' }
}
if (-not (Test-Path -LiteralPath $m29Installed)) {
    & $m29Python -m pip install -r (Join-Path $PSScriptRoot 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Could not install Python dependencies.' }
    New-Item -ItemType File -Path $m29Installed | Out-Null
}

if ($Cvat -ne 'Offline') {
    if ($Cvat -eq 'Online') { $env:M29_CVAT_URL = 'https://app.cvat.ai' }
    elseif ($Cvat -eq 'LocalLite') { $env:M29_CVAT_URL = 'http://localhost:8080' }
    else { $env:M29_CVAT_URL = Read-Host 'CVAT base URL' }
    $env:M29_CVAT_ORG = if ($CvatOrg) { $CvatOrg } else { Read-Host 'CVAT Organization slug' }
    $env:M29_CVAT_MODE = if ($Cvat -eq 'LocalLite') { 'local-lite' } else { '' }
    $env:M29_CVAT_LINK_URL = $CvatLinkUrl
    $env:M29_CVAT_USERS = if ($Cvat -ne 'LocalLite') { Read-Host 'Three CVAT usernames separated by commas' }
    if (-not $env:M29_CVAT_TOKEN) {
        $m29Secret = Read-Host 'CVAT Personal Access Token' -AsSecureString
        $env:M29_CVAT_TOKEN = [pscredential]::new('cvat', $m29Secret).GetNetworkCredential().Password
    }
}

Push-Location -LiteralPath $m29Root
try {
    $m29Args = @('-B', '-m', 'review_demo.app')
    if ($PSBoundParameters.ContainsKey('Port')) { $m29Args += @('--port', $Port) }
    & $m29Python @m29Args
    if ($LASTEXITCODE -ne 0) { throw "The mini web exited with code $LASTEXITCODE." }
}
finally {
    if ($Cvat -ne 'Offline') { Remove-Item Env:M29_CVAT_TOKEN -ErrorAction SilentlyContinue }
    Pop-Location
}
