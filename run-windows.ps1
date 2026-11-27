param(
    [ValidateSet("controls", "kimi")][string]$Mode = "controls",
    [ValidateRange(5, 10)][int]$Cases = 8,
    [string]$EnergyPlus = ""
)
$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    if (-not $EnergyPlus) {
        $onPath = Get-Command energyplus.exe -ErrorAction SilentlyContinue
        if ($onPath) { $EnergyPlus = $onPath.Source }
    }
    if (-not $EnergyPlus) {
        $release = "EnergyPlus-22.1.0-ed759b17ee-Windows-x86_64"
        $toolsDir = Join-Path $PSScriptRoot "runs/toolchain"
        $EnergyPlus = Join-Path $toolsDir "$release/energyplus.exe"
        if (-not (Test-Path -LiteralPath $EnergyPlus)) {
            New-Item -ItemType Directory -Force $toolsDir | Out-Null
            $zip = Join-Path $toolsDir "$release.zip"
            if (-not (Test-Path -LiteralPath $zip)) {
                $url = "https://github.com/NatLabRockies/EnergyPlus/releases/download/v22.1.0/$release.zip"
                curl.exe -fLsS --retry 2 --output "$zip.part" $url
                if ($LASTEXITCODE -ne 0) { throw "EnergyPlus download failed." }
                Move-Item -LiteralPath "$zip.part" -Destination $zip
            }
            $hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
            if ($hash -ne "6D2AA63F903595D7DA22E3ECCA6E74DFC0AE23A5F2F26B8E3870AB440D3E7BEF") { throw "Release archive digest mismatch." }
            Expand-Archive -LiteralPath $zip -DestinationPath $toolsDir -Force
        }
    }
    $runner = "python"
    if ($Mode -eq "kimi") {
        if (-not (Test-Path ".venv/Scripts/python.exe")) {
            python -m venv .venv
            if ($LASTEXITCODE -ne 0) { throw "Could not create Python environment." }
        }
        $runner = ".venv/Scripts/python.exe"
        & $runner -m pip install --disable-pip-version-check -q -r requirements.txt
        if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }
        if (-not $env:MOONSHOT_API_KEY) {
            $secret = Read-Host "Kimi API key (hidden)" -AsSecureString
            $env:MOONSHOT_API_KEY = [System.Net.NetworkCredential]::new("", $secret).Password
            $temporaryKey = $true
        }
    }
    & $runner pilot.py $Mode --energyplus $EnergyPlus --cases $Cases --budget-usd 10
    if ($LASTEXITCODE -ne 0) { throw "Pilot stopped. See the diagnostic above." }
} finally {
    if ($temporaryKey) { Remove-Item Env:MOONSHOT_API_KEY -ErrorAction SilentlyContinue }
    Pop-Location
}
