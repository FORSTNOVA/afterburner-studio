param([string]$Output = (Join-Path $PSScriptRoot 'build-qa/power'))
$ErrorActionPreference = 'Stop'
$vs = & "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -latest -prerelease -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (!$vs) { throw 'MSVC x64 build tools required' }
New-Item -Type Directory -Force -Path $Output | Out-Null
Push-Location $Output
try {
    $envScript = Join-Path $vs 'VC/Auxiliary/Build/vcvars64.bat'
    $source = Join-Path $PSScriptRoot 'nvml_power.cpp'
    & cmd.exe /d /c "call `"$envScript`" && cl.exe /nologo /O2 /MT /utf-8 `"$source`" /Fe:StudioPower.exe"
    if ($LASTEXITCODE) { throw "StudioPower build failed ($LASTEXITCODE)" }
} finally {
    Pop-Location
}
