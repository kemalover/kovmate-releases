@echo off
rem kovmate - Windows kurulumu: bu dosyaya cift tiklayin; kurulum tarayicida acilir.
rem Komut satiri: powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1
cd /d "%~dp0"
start "" powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0scripts\install-windows.ps1" -Web
