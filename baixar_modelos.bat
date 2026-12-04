@echo off
cd /d "%~dp0"
title Baixar modelos
if not exist .venv\Scripts\python.exe (
  echo  Rode primeiro o instalar.bat
  pause ^& exit /b 1
)
.venv\Scripts\python.exe baixar_modelos.py %*
pause
