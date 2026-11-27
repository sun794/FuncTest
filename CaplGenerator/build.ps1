$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$appName = "CAPL" + [char]0x7528 + [char]0x4F8B + [char]0x751F + [char]0x6210 + [char]0x5668
Push-Location $root
try {
    python -c "import openpyxl, cantools" 2>$null
    if ($LASTEXITCODE -ne 0) {
        python -m pip install -r requirements.txt
    }
    python -m PyInstaller `
        --noconfirm `
        --clean `
        --onefile `
        --windowed `
        --name $appName `
        app.py
    Write-Host ("EXE: " + (Join-Path $root ("dist\" + $appName + ".exe")))
}
finally {
    Pop-Location
}
