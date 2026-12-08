@echo off
setlocal
cd /d "%~dp0"
set "RUN_PY="
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "CODEX_PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"

if not exist "%VENV_PY%" goto procurar
"%VENV_PY%" -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
if errorlevel 1 goto procurar
set RUN_PY="%VENV_PY%"
goto dependencias

:procurar
where py >nul 2>&1
if errorlevel 1 goto tentar_python
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
if errorlevel 1 goto tentar_python
set "RUN_PY=py -3"
goto dependencias

:tentar_python
where python >nul 2>&1
if errorlevel 1 goto tentar_codex
python -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
if errorlevel 1 goto tentar_codex
set "RUN_PY=python"
goto dependencias

:tentar_codex
if not exist "%CODEX_PY%" goto sem_python
"%CODEX_PY%" -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
if errorlevel 1 goto sem_python
set RUN_PY="%CODEX_PY%"

:dependencias
%RUN_PY% -c "import openpyxl; assert (3,1) <= tuple(map(int,openpyxl.__version__.split('.')[:2])) < (4,0)" >nul 2>&1
if not errorlevel 1 goto executar
echo Preparando as dependencias na pasta .venv...
%RUN_PY% -m venv "%~dp0.venv"
if errorlevel 1 goto falha
set RUN_PY="%VENV_PY%"
%RUN_PY% -m pip install -r "%~dp0backend\requirements.txt"
if errorlevel 1 goto falha

:executar
echo Iniciando Pump Guardian...
rem O npm mostra o link. O duplo clique tambem abre o navegador.
set "MODO=--abrir"
if /I "%~1"=="--dev" set "MODO="
%RUN_PY% -u "%~dp0backend\server.py" %MODO% %*
if errorlevel 1 goto falha
exit /b 0

:sem_python
echo Python 3.10 ou superior nao foi encontrado.
echo Instale o Python e marque Add python.exe to PATH.
goto falha

:falha
echo.
echo Nao foi possivel iniciar. A mensagem do erro esta acima.
if "%~1"=="" pause
exit /b 1
