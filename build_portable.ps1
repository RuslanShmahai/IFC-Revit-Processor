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
    Remove-Item $buildDir, $distDir -Recurse -Force -ErrorAction SilentlyContinue
}

if (Test-Path $portableRoot) {
    Remove-Item $portableRoot -Recurse -Force
}
New-Item -ItemType Directory -Force $portableRoot | Out-Null
New-Item -ItemType Directory -Force $buildDir | Out-Null

# --- Version: single source of truth is pyproject.toml [project] version. ---
$versionLine = Select-String -Path (Join-Path $root 'pyproject.toml') -Pattern '^version\s*=\s*"(.+)"' | Select-Object -First 1
if (-not $versionLine) { throw 'Cannot read version from pyproject.toml' }
$version = $versionLine.Matches[0].Groups[1].Value
$versionParts = ($version -split '[^0-9]+' | Where-Object { $_ -ne '' }) + @('0', '0', '0', '0')
$fileVers = ($versionParts[0..3] -join ', ')

$versionFile = Join-Path $buildDir 'version_info.txt'
@"
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=($fileVers),
    prodvers=($fileVers),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        StringStruct('ProductName', 'REVIT-IFC Processor'),
        StringStruct('FileDescription', 'REVIT-IFC Processor - IFC cleanup before coordination'),
        StringStruct('FileVersion', '$version'),
        StringStruct('ProductVersion', '$version')])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"@ | Set-Content -Path $versionFile -Encoding utf8

$pyinstallerArgs = @(
    '--noconfirm'
    '--clean'
    '--windowed'
    '--name', 'REVIT-IFC Processor'
    '--icon', (Join-Path $root 'assets\app_icon.ico')
    '--version-file', $versionFile
    '--distpath', $distDir
    '--workpath', $buildDir
    '--specpath', $buildDir
    (Join-Path $root 'process_ifc_qt.py')
)

& $venvPython -m PyInstaller @pyinstallerArgs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }

# --- Payload: application assets only. NEVER copy source/, output/, .cache/ ---
# (real client IFC/XLSX data lived there and previously shipped inside the
# distribution - see reports/EXTERNAL_PILOT_AUDIT_2026-07-17.md, blocker #1).
foreach ($item in @('assets', 'scripts')) {
    $sourcePath = Join-Path $root $item
    if (Test-Path $sourcePath) {
        Copy-Item $sourcePath -Destination $portableRoot -Recurse -Force
    }
}
Get-ChildItem (Join-Path $portableRoot 'scripts') -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force

# User-facing docs only. Internal engineering docs (docs/, CLAUDE.md, audit
# reports, DECISIONS) must never ship to end users.
Copy-Item (Join-Path $root 'README.md') $portableRoot -Force
foreach ($doc in @('QUICK_START.md', 'KNOWN_LIMITATIONS.md', 'RELEASE_NOTES.md', 'FEEDBACK_FORM.md')) {
    $docPath = Join-Path $root "docs\dist\$doc"
    if (Test-Path $docPath) {
        Copy-Item $docPath $portableRoot -Force
    }
}

Copy-Item (Join-Path $root 'spatial_templates.json') $portableRoot -Force
Copy-Item (Join-Path $root 'manufacturer_catalog.json') $portableRoot -Force

# Empty working folders the app expects next to the EXE.
New-Item -ItemType Directory -Force (Join-Path $portableRoot 'source') | Out-Null
New-Item -ItemType Directory -Force (Join-Path $portableRoot 'output') | Out-Null

$readme = @"
REVIT-IFC Processor Portable v$version

Run: REVIT-IFC Processor.exe
Quick start: QUICK_START.md
Known limitations: KNOWN_LIMITATIONS.md
Demo model: assets\demo\demo_building.ifc

This folder is self-contained. You can move it anywhere or pin a shortcut to the EXE.
"@
Set-Content -Path (Join-Path $portableRoot 'README.txt') -Value $readme -Encoding UTF8

# --- Post-build privacy gate: fail the build if anything that looks like ---
# --- project data is inside the distribution. -----------------------------
$allowedDataFiles = @((Join-Path $portableRoot 'assets\demo\demo_building.ifc'))
$violations = @()

$dataFiles = Get-ChildItem $portableRoot -Recurse -File -Include *.ifc, *.ifczip, *.ifcxml, *.xlsx, *.xls -ErrorAction SilentlyContinue
foreach ($f in $dataFiles) {
    if ($allowedDataFiles -notcontains $f.FullName) {
        $violations += "data file: $($f.FullName)"
    }
}
foreach ($forbidden in @('.cache', 'CLAUDE.md', 'docs', 'NVIDIA Corporation', 'reports', 'graphify-out', '.tmp')) {
    $p = Join-Path $portableRoot $forbidden
    if (Test-Path $p) { $violations += "forbidden item: $p" }
}
$reportFiles = Get-ChildItem $portableRoot -Recurse -File -Include *.report.json, *.report.md, *.report.txt, *_import_report.*, *_export_report.* -ErrorAction SilentlyContinue
foreach ($f in $reportFiles) { $violations += "report file: $($f.FullName)" }

if ($violations.Count -gt 0) {
    $violations | ForEach-Object { Write-Host "PRIVACY VIOLATION: $_" -ForegroundColor Red }
    throw "Portable build contains data that must not ship ($($violations.Count) violations). Build aborted."
}

$totalBytes = (Get-ChildItem $portableRoot -Recurse -File | Measure-Object Length -Sum).Sum
$totalMb = [math]::Round($totalBytes / 1MB, 1)
if ($totalBytes -gt 1500MB) {
    throw "Portable build is unexpectedly large ($totalMb MB > 1500 MB) - inspect contents before shipping."
}

$exe = Get-Item (Join-Path $portableRoot 'REVIT-IFC Processor.exe')
if (-not $exe.VersionInfo.FileVersion) {
    throw 'EXE has no FileVersion - version resource was not applied.'
}

Write-Host "Portable build is ready: $portableRoot"
Write-Host "Version: $($exe.VersionInfo.FileVersion), size: $totalMb MB, privacy gate: PASSED"
