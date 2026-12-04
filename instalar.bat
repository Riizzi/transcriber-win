@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Transcritor de Atas - instalacao
set PYTHONIOENCODING=utf-8

rem --- 1. Encontrar Python (3.10 a 3.13) ---
set "PY="
where py >nul 2>nul && (py -3.12 -c "1" >nul 2>nul && set "PY=py -3.12")
if not defined PY where py >nul 2>nul && (py -3 -c "import sys; exit(0 if (3,10)<=sys.version_info[:2]<=(3,13) else 1)" >nul 2>nul && set "PY=py -3")
if not defined PY where python >nul 2>nul && (python -c "import sys; exit(0 if (3,10)<=sys.version_info[:2]<=(3,13) else 1)" >nul 2>nul && set "PY=python")

if exist .venv\Scripts\python.exe goto :run
if defined PY goto :venv

rem --- Sem Python: tenta o uv (instala sem precisar de administrador) ---
echo.
echo  Python nao encontrado. Tentando instalar automaticamente (sem admin)...
where uv >nul 2>nul || powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where uv >nul 2>nul || goto :nopython
uv venv .venv --python 3.12 --seed || goto :nopython
goto :run

:venv
%PY% -m venv .venv || (echo  Falha ao criar o ambiente Python. & pause & exit /b 1)

:run
.venv\Scripts\python.exe instalar.py
pause
exit /b

:nopython
echo.
echo  Nao consegui instalar o Python automaticamente (a rede pode estar bloqueando).
echo  Instale o Python 3.12 por um destes caminhos e rode este arquivo de novo:
echo    - Portal da Empresa / Central de Software da TI (procure "Python")
echo    - python.org/downloads, marcando "Add python.exe to PATH" e "Install for me only"
pause
exit /b 1
