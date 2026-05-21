@echo off
echo Instalando PyInstaller...
.venv\Scripts\python -m pip install pyinstaller --quiet

echo.
echo Construindo executavel...
.venv\Scripts\pyinstaller ^
    --onedir ^
    --noconsole ^
    --name "DigitacaoVoz" ^
    --collect-all ctranslate2 ^
    --collect-all faster_whisper ^
    --collect-all tokenizers ^
    --collect-all huggingface_hub ^
    --collect-all sounddevice ^
    --collect-all av ^
    --hidden-import=pystray._win32 ^
    --hidden-import=PIL._tkinter_finder ^
    --hidden-import=numpy ^
    --hidden-import=pyperclip ^
    --hidden-import=keyboard ^
    main.py

echo.
echo Compactando para distribuicao...
powershell -Command "Compress-Archive -Path dist\DigitacaoVoz -DestinationPath dist\DigitacaoVoz-windows.zip -Force"

echo.
echo Pronto!
echo   Pasta:   dist\DigitacaoVoz\DigitacaoVoz.exe
echo   ZIP:     dist\DigitacaoVoz-windows.zip  (para GitHub Releases)
echo.
pause
