@echo off
title Descargar modelo local Ollama en F:\gemini\stream-clipper\models\ollama
set ROOT=F:\gemini\stream-clipper
set OLLAMA_MODELS=%ROOT%\models\ollama
set PATH=%ROOT%\tools\ollama;%PATH%

tasklist /FI "IMAGENAME eq ollama.exe" 2>NUL | find /I /N "ollama.exe">NUL
if "%ERRORLEVEL%"=="1" (
    start /B "" "%ROOT%\tools\ollama\ollama.exe" serve > "%ROOT%\models\ollama.log" 2>&1
    timeout /t 3 /nobreak >nul
)

echo Descargando qwen2.5:7b (~4.7 GB) en %OLLAMA_MODELS% ...
"%ROOT%\tools\ollama\ollama.exe" pull qwen2.5:7b
echo.
echo Listo! Si tambien quieres la version mas grande (9 GB), ejecuta:
echo   ollama pull qwen2.5:14b
pause
