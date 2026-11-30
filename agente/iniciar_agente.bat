@echo off
title NexoDesk - PC disponivel para acesso remoto
cd /d "%~dp0"
echo Verificando dependencias...
python -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo.
  echo Erro ao instalar dependencias. Confira se o Python esta instalado e no PATH.
  pause
  exit /b 1
)
python agente.py
pause
