@echo off
cd /d "%~dp0"
python -m pip install pyinstaller
python -m PyInstaller --onefile --name NexoDesk agente.py
copy config.json dist\
echo.
echo Pronto: dist\NexoDesk.exe (deixe o config.json na mesma pasta)
pause
