@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Transcritor de Atas
set PYTHONIOENCODING=utf-8
if not exist .venv\Scripts\python.exe (
  echo  Rode primeiro o instalar.bat
  pause & exit /b 1
)
.venv\Scripts\python.exe server.py
if errorlevel 1 pause
