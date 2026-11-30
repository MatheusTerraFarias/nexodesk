@echo off
cd /d "%~dp0"
python -m pip install -r requirements.txt
echo.
echo Instalado! Agora edite o config.json e rode iniciar_agente.bat
pause
