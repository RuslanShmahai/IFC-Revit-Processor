Param(
    [switch]$Clean
)

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$venvPython = Join-Path $root '.venv\Scripts\python.exe'

if (-not (Test-Path $venvPython)) {
    throw "Python not found at $venvPython. Create .venv first."
}

& $venvPython -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('PyInstaller') else 1)"
if ($LASTEXITCODE -ne 0) {
    & $venvPython -m pip install pyinstaller
}

$buildDir = Join-Path $root 'build'
$distDir = Join-Path $root 'portable'
$portableRoot = Join-Path $distDir 'REVIT-IFC Processor'

if ($Clean) {
    Remove-Item $buildDir, $distDir, (Join-Path $root 'portable') -Recurse -Force -ErrorAction SilentlyContinue
}

if (Test-Path $portableRoot) {
    Remove-Item $portableRoot -Recurse -Force
}
New-Item -ItemType Directory -Force $portableRoot | Out-Null

$pyinstallerArgs = @(
    '--noconfirm'
    '--clean'
    '--windowed'
    '--name', 'REVIT-IFC Processor'
    '--icon', (Join-Path $root 'assets\app_icon.ico')
    '--distpath', $distDir
    '--workpath', $buildDir
    '--specpath', $buildDir
    (Join-Path $root 'process_ifc_qt.py')
)

& $venvPython -m PyInstaller @pyinstallerArgs

foreach ($item in @('assets', 'scripts', 'source', 'output')) {
    $source = Join-Path $root $item
    if (Test-Path $source) {
        Copy-Item $source -Destination $portableRoot -Recurse -Force
    }
}

foreach ($doc in @('README.md', 'CLAUDE.md')) {
    $source = Join-Path $root $doc
    if (Test-Path $source) {
        Copy-Item $source -Destination $portableRoot -Force
    }
}

if (Test-Path (Join-Path $root 'docs')) {
    Copy-Item (Join-Path $root 'docs') -Destination (Join-Path $portableRoot 'docs') -Recurse -Force
}

Copy-Item (Join-Path $root 'spatial_templates.json') $portableRoot -Force

$readme = @"
REVIT-IFC Processor Portable

Run: REVIT-IFC Processor.exe

This folder is self-contained. You can move it anywhere or pin a shortcut to the EXE.
"@
Set-Content -Path (Join-Path $portableRoot 'README.txt') -Value $readme -Encoding UTF8

Write-Host "Portable build is ready:"
Write-Host $portableRoot
