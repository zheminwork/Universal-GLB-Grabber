param(
    [string]$OutputDirectory = (Join-Path $PSScriptRoot 'release-local')
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$entry = Join-Path $root 'universal_glb_grabber.py'
$dist = $OutputDirectory
$work = Join-Path $root 'build'
$icon = Join-Path $root 'assets\UniversalGLBGrabber.ico'

python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --console `
    --name UniversalGLBGrabber `
    --icon $icon `
    --distpath $dist `
    --workpath $work `
    --specpath (Join-Path $root '.build-spec') `
    $entry
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

Copy-Item -LiteralPath (Join-Path $root 'README.md') -Destination (Join-Path $dist 'README.md') -Force
Write-Host "Built: $(Join-Path $dist 'UniversalGLBGrabber.exe')"
