# Сборка Ritm.exe: .\build.ps1   (результат — dist\Ritm.exe)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -q -r requirements.txt pyinstaller
# Python 3.13.0 в venv не находит Tcl/Tk — подсказываем путь к базовой установке
$base = (& .\.venv\Scripts\python.exe -c "import sys; print(sys.base_prefix)").Trim()
if (Test-Path "$base\tcl\tcl8.6") { $env:TCL_LIBRARY = "$base\tcl\tcl8.6"; $env:TK_LIBRARY = "$base\tcl\tk8.6" }
.\.venv\Scripts\python.exe tools\make_icon.py
.\.venv\Scripts\python.exe -m unittest tests.test_core
.\.venv\Scripts\pyinstaller.exe --noconfirm --clean --onefile --windowed --name Ritm `
    --icon assets\icon.ico --add-data "assets;assets" `
    --hidden-import tzdata --collect-data tzdata `
    --exclude-module unittest --exclude-module pydoc --exclude-module tests `
    --distpath dist --workpath build main.py
Remove-Item -Recurse -Force build -ErrorAction SilentlyContinue
Write-Host "Готово: dist\Ritm.exe"
