$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$entry = Join-Path $root 'universal_glb_grabber.py'
$dist = Join-Path $root 'dist'
$work = Join-Path $root 'build'

python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --console `
    --name UniversalGLBGrabber `
    --distpath $dist `
    --workpath $work `
    --specpath $root `
    $entry
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

Copy-Item -LiteralPath (Join-Path $root 'README.md') -Destination (Join-Path $dist 'README.md') -Force
Write-Host "Built: $(Join-Path $dist 'UniversalGLBGrabber.exe')"
