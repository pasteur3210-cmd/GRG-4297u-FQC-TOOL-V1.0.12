$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$version = (Get-Content (Join-Path $root 'VERSION') -Raw).Trim()
if ([string]::IsNullOrWhiteSpace($version)) { throw 'VERSION file is empty.' }
$releaseRoot = Join-Path $root 'release'
$pkg = Join-Path $releaseRoot ("Router_Label_Verification_Tool_V$version")

Remove-Item $releaseRoot -Recurse -Force -ErrorAction SilentlyContinue
New-Item $pkg -ItemType Directory -Force | Out-Null
New-Item (Join-Path $root 'logs\test') -ItemType Directory -Force | Out-Null

$exe = Join-Path $root ("dist\Router Label Verification Tool V$version.exe")
if (!(Test-Path -LiteralPath $exe)) { throw "Required EXE is missing: $exe" }
Copy-Item -LiteralPath $exe -Destination $pkg -Force

# Tesseract runtime is normally resolved by the GitHub Actions step and persisted
# through GITHUB_ENV. Package release has its own resolver as a second independent
# safeguard and therefore does not depend on an external resolve_tesseract.ps1 file.
$tesseractExe = $env:TESSERACT_EXE
if ([string]::IsNullOrWhiteSpace($tesseractExe) -or !(Test-Path -LiteralPath $tesseractExe)) {
    Write-Warning 'TESSERACT_EXE is unavailable; resolving Tesseract inside package_release.ps1.'

    $candidates = New-Object System.Collections.Generic.List[string]
    function Add-TesseractCandidate([string]$Path) {
        if ([string]::IsNullOrWhiteSpace($Path)) { return }
        if (-not $candidates.Contains($Path)) { $candidates.Add($Path) }
    }

    Add-TesseractCandidate 'C:\Program Files\Tesseract-OCR\tesseract.exe'
    Add-TesseractCandidate 'C:\Program Files (x86)\Tesseract-OCR\tesseract.exe'
    Add-TesseractCandidate 'C:\tools\tesseract\tesseract.exe'
    Add-TesseractCandidate 'C:\tools\tesseract-ocr\tesseract.exe'

    $pathCommand = Get-Command tesseract.exe -ErrorAction SilentlyContinue
    if ($pathCommand) { Add-TesseractCandidate $pathCommand.Source }

    $chocoRoot = if ($env:ChocolateyInstall) { $env:ChocolateyInstall } else { 'C:\ProgramData\chocolatey' }
    $chocoLib = Join-Path $chocoRoot 'lib'
    if (Test-Path $chocoLib) {
        Get-ChildItem $chocoLib -Directory -Filter 'tesseract*' -ErrorAction SilentlyContinue |
            ForEach-Object {
                Get-ChildItem $_.FullName -Recurse -File -Filter 'tesseract.exe' -ErrorAction SilentlyContinue |
                    ForEach-Object { Add-TesseractCandidate $_.FullName }
            }
    }

    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            $tesseractExe = (Resolve-Path -LiteralPath $candidate).Path
            break
        }
    }
}
if ([string]::IsNullOrWhiteSpace($tesseractExe) -or !(Test-Path -LiteralPath $tesseractExe)) {
    throw 'Tesseract runtime was not found for release packaging.'
}

$tessRoot = Split-Path $tesseractExe -Parent
$eng = Join-Path $tessRoot 'tessdata\eng.traineddata'
if (!(Test-Path -LiteralPath $eng)) { throw "eng.traineddata is missing: $eng" }

& $tesseractExe --version 2>&1 | Out-File (Join-Path $root 'logs\test\tesseract_version.log') -Encoding utf8
if ($LASTEXITCODE -ne 0) { throw 'tesseract --version failed.' }

Copy-Item -LiteralPath $tessRoot -Destination (Join-Path $pkg 'Tesseract-OCR') -Recurse -Force

foreach ($f in @(
    'README.md','CHANGELOG.md',
    'docs\MODIFICATION_REPORT.md','docs\VERIFICATION_REPORT.md',
    'docs\TEST_REPORT.md','docs\KNOWN_ISSUES.md','docs\OCR_RUNTIME_FIX_REPORT.md',
    'docs\TESSERACT_GITHUB_FIX_REPORT.md',
    'docs\GPON_SN_FEATURE_REPORT.md','docs\MODIFICATION_REPORT_V1.0.2.md',
    'docs\VERIFICATION_REPORT_V1.0.2.md','docs\TEST_REPORT_V1.0.2.md'
)) {
    $p = Join-Path $root $f
    if (Test-Path -LiteralPath $p) { Copy-Item -LiteralPath $p -Destination $pkg -Force }
}

$checks = @(
    (Join-Path $pkg ("Router Label Verification Tool V$version.exe")),
    (Join-Path $pkg 'Tesseract-OCR\tesseract.exe'),
    (Join-Path $pkg 'Tesseract-OCR\tessdata\eng.traineddata')
)
foreach ($item in $checks) {
    if (!(Test-Path -LiteralPath $item)) { throw "Release integrity check failed: $item" }
}

$zip = Join-Path $releaseRoot ("Router_Label_Verification_Tool_V${version}_Windows.zip")
Compress-Archive -Path "$pkg\*" -DestinationPath $zip -Force
if (!(Test-Path -LiteralPath $zip)) { throw 'Release ZIP was not created.' }
Write-Host "Release package created: $zip"
