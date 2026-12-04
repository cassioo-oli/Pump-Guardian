@echo off
setlocal
cd /d "%~dp0"
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "MARCA=%~dp0.venv\.dependencias_ok"

if exist "%VENV_PY%" if exist "%MARCA%" goto executar

if exist "%VENV_PY%" goto instalar

echo Ambiente .venv nao encontrado. Preparando na primeira execucao...
set "BASE_PY="
where py >nul 2>&1 && py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "BASE_PY=py -3"
if not defined BASE_PY (
  where python >nul 2>&1 && python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "BASE_PY=python"
)
if not defined BASE_PY goto sem_python

%BASE_PY% -m venv .venv
if errorlevel 1 goto falha_venv

:instalar
echo Instalando dependencias...
"%VENV_PY%" -m pip install -r backend\requirements.txt
if errorlevel 1 goto falha_pip
echo ok> "%MARCA%"

:executar
"%VENV_PY%" -u backend\server.py --abrir %*
if errorlevel 1 (
  echo Nao foi possivel iniciar. Confira a mensagem acima.
  if /I not "%~1"=="--teste" pause
  exit /b 1
)
exit /b 0

:sem_python
echo Python 3.10 ou superior nao foi encontrado.
echo Instale pelo site python.org e marque "Add python.exe to PATH" na instalacao.
pause
exit /b 1

:falha_venv
echo Nao foi possivel criar o ambiente .venv. Confira a mensagem acima.
pause
exit /b 1

:falha_pip
echo Falha ao instalar as dependencias. Verifique a internet e tente de novo.
pause
exit /b 1
