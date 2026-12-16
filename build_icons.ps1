param(
    [string]$FullIcon = (Join-Path $PSScriptRoot 'assets\Icon.png'),
    [string]$ToolbarIcon = (Join-Path $PSScriptRoot 'assets\Toolbar.png')
)

$ErrorActionPreference = 'Stop'
$assets = Join-Path $PSScriptRoot 'assets'
$chrome = Join-Path $PSScriptRoot 'chrome-extension\icons'
New-Item -ItemType Directory -Path $chrome -Force | Out-Null

function Convert-Icon {
    param([string[]]$Arguments)
    & magick @Arguments
    if ($LASTEXITCODE -ne 0) { throw "ImageMagick exited with code $LASTEXITCODE" }
}

function Write-PngIcon {
    param([string]$Source, [string]$Name, [int]$Size, [int]$ContentSize)
    Convert-Icon -Arguments @($Source, '+repage', '-trim', '+repage', '-filter', 'Lanczos',
        '-resize', "${ContentSize}x${ContentSize}", '-background', 'none', '-gravity', 'center',
        '-extent', "${Size}x${Size}", '-strip', ('PNG32:' + (Join-Path $chrome "$Name-$Size.png")))
}

foreach ($size in @(16, 24, 32)) {
    Write-PngIcon $ToolbarIcon 'toolbar' $size ($size - 2)
}
foreach ($size in @(48, 128)) {
    Write-PngIcon $FullIcon 'full' $size ([int]($size * 0.91))
}
Convert-Icon -Arguments @($FullIcon, '+repage', '-trim', '+repage', '-filter', 'Lanczos',
    '-resize', '232x232', '-background', 'none', '-gravity', 'center', '-extent', '256x256',
    '-strip', '-define', 'icon:auto-resize=256,128,64,48,32,24,16', (Join-Path $assets 'UniversalGLBGrabber.ico'))
