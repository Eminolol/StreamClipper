@echo off
title StreamClipper Local (F:\gemini\stream-clipper)
set ROOT=F:\gemini\stream-clipper
set OLLAMA_MODELS=%ROOT%\models\ollama
set HF_HOME=%ROOT%\models\huggingface
set TORCH_HOME=%ROOT%\models\torch
set PATH=%ROOT%\tools\ffmpeg\bin;%ROOT%\tools\ollama;%LOCALAPPDATA%\Programs\Ollama;%PATH%

echo Verificando servidor Ollama local (modelos en %OLLAMA_MODELS%)...
tasklist /FI "IMAGENAME eq ollama.exe" 2>NUL | find /I /N "ollama.exe">NUL
if "%ERRORLEVEL%"=="1" (
    if exist "%ROOT%\tools\ollama\ollama.exe" (
        start /B "" "%ROOT%\tools\ollama\ollama.exe" serve > "%ROOT%\models\ollama.log" 2>&1
    )
)

echo Iniciando StreamClipper Local en http://127.0.0.1:8765 ...
cd /d "%ROOT%"
start "" http://127.0.0.1:8765
"%ROOT%\.venv\Scripts\python.exe" -m uvicorn backend.api:app --host 127.0.0.1 --port 8765
pause
