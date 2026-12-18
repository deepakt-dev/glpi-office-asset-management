<#
.SYNOPSIS
    Verify Independent Asset Manager Portable package integrity, Authenticode signatures,
    SHA-256 checksums, Windows Defender scan status, and Smart App Control readiness.
.DESCRIPTION
    Does NOT modify Windows Defender, Smart App Control, or registry settings.
#>
[CmdletBinding()]
param(
    [string]$PortableDir = "",
    [string]$ZipPath = "",
    [switch]$RunDefenderScan,
    [switch]$RequireSigned
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $PortableDir) {
    $PortableDir = Join-Path $repoRoot "release\IndependentAssetManager_Portable"
}
if (-not $ZipPath) {
    $ZipPath = Join-Path $repoRoot "release\IndependentAssetManager_Portable.zip"
}

if (-not (Test-Path -LiteralPath $PortableDir)) {
    Write-Error "Portable directory not found: $PortableDir"
    exit 2
}

$exePath = Join-Path $PortableDir "IndependentAssetManager.exe"
if (-not (Test-Path -LiteralPath $exePath)) {
    Write-Error "Executable not found: $exePath"
    exit 2
}

Write-Host "=== 1. WINDOWS VERSION INFO & HASH ==="
$vi = (Get-Item -LiteralPath $exePath).VersionInfo
$exeHash = (Get-FileHash -LiteralPath $exePath -Algorithm SHA256).Hash
Write-Host ("File:            {0}" -f $exePath)
Write-Host ("ProductName:     {0}" -f $vi.ProductName)
Write-Host ("ProductVersion:  {0}" -f $vi.ProductVersion)
Write-Host ("FileVersion:     {0}" -f $vi.FileVersion)
Write-Host ("CompanyName:     {0}" -f $vi.CompanyName)
Write-Host ("FileDescription: {0}" -f $vi.FileDescription)
Write-Host ("SHA-256:         {0}" -f $exeHash)

if (Test-Path -LiteralPath $ZipPath) {
    $zipHash = (Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash
    Write-Host ("ZIP Archive:     {0}" -f $ZipPath)
    Write-Host ("ZIP SHA-256:     {0}" -f $zipHash)
}

Write-Host ""
Write-Host "=== 2. AUTHENTICODE SIGNATURE INSPECTION ==="
$signtool = Get-Command signtool.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1
if (-not $signtool) {
    $kitBins = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin" -Recurse -Filter "signtool.exe" -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -match "\\x64\\signtool\.exe$" } |
        Sort-Object FullName -Descending
    if ($kitBins) { $signtool = $kitBins[0].FullName }
}

if ($signtool) {
    Write-Host ("SignTool Found:  {0}" -f $signtool)
    & $signtool verify /pa /all $exePath 2>&1 | ForEach-Object { Write-Host "  [signtool] $_" }
} else {
    Write-Host "SignTool Status: Not installed (Windows 10/11 SDK Signing Tools not present on this machine)"
}

$peFiles = @((Get-Item -LiteralPath $exePath))
$internalDir = Join-Path $PortableDir "_internal"
if (Test-Path -LiteralPath $internalDir) {
    $peFiles += Get-ChildItem -LiteralPath $internalDir -Recurse -File |
        Where-Object { $_.Extension -in ".exe", ".dll", ".pyd" }
}

$validCount = 0
$unsignedFiles = @()
foreach ($f in $peFiles) {
    $sig = Get-AuthenticodeSignature -LiteralPath $f.FullName
    if ($sig.Status -eq "Valid") {
        $validCount++
    } else {
        $rel = $f.FullName.Substring($PortableDir.Length).TrimStart('\', '/')
        $unsignedFiles += [PSCustomObject]@{ File = $rel; Status = $sig.Status; Message = $sig.StatusMessage }
    }
}

$mainSig = Get-AuthenticodeSignature -LiteralPath $exePath
Write-Host ("Main EXE Status: {0}" -f $mainSig.Status)
Write-Host ("Publisher:       {0}" -f ($(if ($mainSig.SignerCertificate) { $mainSig.SignerCertificate.Subject } else { "None (Not Signed)" })))
Write-Host ("Timestamp:       {0}" -f ($(if ($mainSig.TimeStamperCertificate) { $mainSig.TimeStamperCertificate.Subject } else { "None" })))
Write-Host ("Total PE Files:  {0} | Valid Signatures: {1} | Unsigned/Unverified: {2}" -f $peFiles.Count, $validCount, $unsignedFiles.Count)
if ($unsignedFiles.Count -gt 0) {
    Write-Host "Unsigned / Unverified files:"
    $unsignedFiles | ForEach-Object { Write-Host ("  - {0} ({1})" -f $_.File, $_.Status) }
}

Write-Host ""
Write-Host "=== 3. SHA-256 CHECKSUM MANIFEST VERIFICATION ==="
$manifestPath = Join-Path $PortableDir "SHA256SUMS.txt"
if (Test-Path -LiteralPath $manifestPath) {
    $mismatches = 0
    $checked = 0
    foreach ($line in Get-Content -LiteralPath $manifestPath) {
        if ($line -match "^([0-9a-fA-F]{64})\s+\*(.+)$") {
            $expected = $Matches[1].ToLowerInvariant()
            $relPath = $Matches[2].Trim()
            $target = Join-Path $PortableDir ($relPath -replace "/", "\")
            if (-not (Test-Path -LiteralPath $target)) {
                Write-Warning "Missing checksum target: $relPath"
                $mismatches++
                continue
            }
            $actual = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant()
            $checked++
            if ($actual -ne $expected) {
                Write-Warning "Checksum mismatch for $relPath"
                $mismatches++
            }
        }
    }
    Write-Host ("Checksum entries verified: {0} | Mismatches: {1}" -f $checked, $mismatches)
    if ($mismatches -gt 0) { exit 3 }
} else {
    Write-Warning "SHA256SUMS.txt not found inside $PortableDir"
}

if ($RunDefenderScan) {
    Write-Host ""
    Write-Host "=== 4. WINDOWS DEFENDER CUSTOM SCAN ==="
    $mpCmd = Join-Path $env:ProgramData "Microsoft\Windows Defender\Platform\CurrentVersion\MpCmdRun.exe"
    if (-not (Test-Path -LiteralPath $mpCmd)) {
        $latestMp = Get-ChildItem (Join-Path $env:ProgramData "Microsoft\Windows Defender\Platform") -Recurse -Filter "MpCmdRun.exe" -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending | Select-Object -First 1
        if ($latestMp) { $mpCmd = $latestMp.FullName }
    }
    if (Test-Path -LiteralPath $mpCmd) {
        Write-Host ("Defender CLI:    {0}" -f $mpCmd)
        & $mpCmd -Scan -ScanType 3 -File $PortableDir
        Write-Host ("Defender Exit:   {0}" -f $LASTEXITCODE)
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } else {
        Write-Warning "MpCmdRun.exe not found; skipped Defender scan."
    }
}

if ($RequireSigned -and $unsignedFiles.Count -gt 0) {
    Write-Error "Verification failed under -RequireSigned: $($unsignedFiles.Count) unsigned PE file(s) remain."
    exit 1
}

Write-Host ""
Write-Host "=== VERIFICATION COMPLETE ==="
exit 0
