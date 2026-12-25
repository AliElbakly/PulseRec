# PulseRec — Build Native Engines & Optional DeepFilterNet3 AI Binary
# Requires: MinGW-w64 (g++ + windres) on PATH and Python 3.10+

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$native = Join-Path $root "app\native"

Write-Host "[1/3] Compiling wasapi_capture.exe..." -ForegroundColor Cyan
g++ -O2 -std=c++17 "$native\wasapi_capture.cpp" -o "$native\wasapi_capture.exe" -lole32 -loleaut32 -luuid -lksuser

Write-Host "[2/3] Compiling PulseRec.exe with embedded icon..." -ForegroundColor Cyan
windres "$native\resource.rc" -O coff -o "$native\resource.res"
g++ -O2 -std=c++17 -mwindows "$native\launcher.cpp" "$native\resource.res" -o "$root\PulseRec.exe"
Remove-Item -Force "$native\resource.res" -ErrorAction SilentlyContinue

Write-Host "[3/3] Checking DeepFilterNet3 AI binary (deep-filter.exe)..." -ForegroundColor Cyan
$dfExe = Join-Path $native "deep-filter.exe"
if (-not (Test-Path $dfExe)) {
    Write-Host "Downloading official Rikorose/DeepFilterNet v0.5.6 Windows binary..." -ForegroundColor Yellow
    Invoke-WebRequest -Uri "https://github.com/Rikorose/DeepFilterNet/releases/download/v0.5.6/deep-filter-0.5.6-x86_64-pc-windows-msvc.exe" -OutFile $dfExe
}

Write-Host "`n[DONE] Build complete. Double-click PulseRec.exe to launch." -ForegroundColor Green
