@echo off
echo Removendo ambiente virtual antigo...
if exist .venv rmdir /s /q .venv

echo Criando ambiente virtual limpo com Python 3.12...
py -3.12 -m venv .venv

if errorlevel 1 (
    echo ERRO: Python 3.12 nao encontrado.
    pause
    exit /b 1
)

echo Instalando dependencias...
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements.txt

echo.
echo Pronto! Execute run.bat para iniciar.
pause
