$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    & $python -m PyInstaller --onefile --windowed --name Global_manager --specpath build --paths . --collect-all customtkinter --hidden-import win32com.client.makepy --hidden-import win32com.shell.shell --hidden-import win32com.shell.shellcon --log-level WARN main.py
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }
    Get-Item 'dist\Global_manager.exe'
} finally {
    Pop-Location
}
