param([string]$DistPath = (Join-Path $PSScriptRoot 'dist'))
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $work = Join-Path ([IO.Path]::GetTempPath()) ('studio-build-' + [guid]::NewGuid().ToString('N'))
    New-Item -Type Directory -Path $work | Out-Null
    & (Join-Path $PSScriptRoot build_power.ps1) -Output $work
    python -m PyInstaller --noconfirm --clean --onefile --windowed --uac-admin --name AfterburnerStudio --icon (Join-Path $PSScriptRoot static/studio.ico) --specpath $work --workpath $work --distpath $DistPath --add-binary "$(Join-Path $work StudioPower.exe);." --add-data "$(Join-Path $PSScriptRoot static/studio.ico);static" --add-data "$(Join-Path $PSScriptRoot vendor/PresentMon);vendor/PresentMon" --add-data "$(Join-Path $PSScriptRoot vendor/PawnIO);vendor/PawnIO" --add-data "$(Join-Path $PSScriptRoot vendor/SourceCodePro);vendor/SourceCodePro" (Join-Path $PSScriptRoot standalone.py)
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed ($LASTEXITCODE)" }
} finally {
    Pop-Location
}
