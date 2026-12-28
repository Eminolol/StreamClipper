$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Root = "F:\gemini\stream-clipper"

# 1. Create folder layout on F:
$dirs = @(
    "$Root\tools\ffmpeg",
    "$Root\models\ollama",
    "$Root\models\huggingface",
    "$Root\models\torch",
    "$Root\assets\sfx",
    "$Root\assets\music",
    "$Root\assets\fonts",
    "$Root\workspace\watch_obs",
    "$Root\workspace\projects",
    "$Root\workspace\presets",
    "$Root\backend\publishers",
    "$Root\frontend",
    "$Root\tests"
)
foreach ($d in $dirs) {
    if (-not (Test-Path $d)) { New-Item -ItemType Directory -Path $d -Force | Out-Null }
}
Write-Output "Directorios creados en $Root"

# 2. Download portable FFmpeg (gyan.dev essentials with NVENC + libass) into F:
$ffmpegExe = "$Root\tools\ffmpeg\bin\ffmpeg.exe"
if (-not (Test-Path $ffmpegExe)) {
    Write-Output "Descargando FFmpeg portable en $Root\tools\ffmpeg..."
    $zipPath = "$Root\tools\ffmpeg.zip"
    $url = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
    curl.exe -L -sS --fail -o $zipPath $url
    if ($LASTEXITCODE -ne 0) { throw "curl.exe failed downloading FFmpeg" }
    $extractTmp = "$Root\tools\ffmpeg_tmp"
    if (Test-Path $extractTmp) { Remove-Item $extractTmp -Recurse -Force }
    Expand-Archive -Path $zipPath -DestinationPath $extractTmp -Force
    $inner = Get-ChildItem $extractTmp -Directory | Select-Object -First 1
    Copy-Item -Path "$($inner.FullName)\*" -Destination "$Root\tools\ffmpeg" -Recurse -Force
    Remove-Item $extractTmp -Recurse -Force
    Remove-Item $zipPath -Force
    Write-Output "FFmpeg portable instalado en $ffmpegExe"
} else {
    Write-Output "FFmpeg ya existe en $ffmpegExe"
}

# 3. Set user environment variables for model caches on F:
[Environment]::SetEnvironmentVariable("OLLAMA_MODELS", "$Root\models\ollama", "User")
$env:OLLAMA_MODELS = "$Root\models\ollama"
$env:HF_HOME = "$Root\models\huggingface"
$env:TORCH_HOME = "$Root\models\torch"

# 4. Install Ollama if missing (models stay on F: via OLLAMA_MODELS)
$ollamaCmd = Get-Command ollama -ErrorAction SilentlyContinue
if (-not $ollamaCmd) {
    $ollamaLocal = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe"
    if (-not (Test-Path $ollamaLocal)) {
        Write-Output "Instalando Ollama via winget (modelos iran a $Root\models\ollama)..."
        winget install --id Ollama.Ollama -e --silent --accept-package-agreements --accept-source-agreements
    }
}

# 5. Create Python venv on F:
$venvPython = "$Root\.venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Output "Creando entorno virtual Python en $Root\.venv..."
    python -m venv "$Root\.venv"
}

Write-Output "Setup base completado."
