# StreamClipper Local

Alternativa **100% local, gratuita y sin marcas de agua** a OpusClip / SupoClip, acelerada por GPU NVIDIA (CUDA + NVENC) y diseñada para streamers y creadores de contenido.

## Características principales (v1.0)
- **Ingesta flexible:** videos locales (`.mp4`, `.mkv`, `.mov`) o URLs de **YouTube, Twitch y Kick** (incluyendo descarga de chat de stream).
- **Transcripción GPU (`faster-whisper`):** timestamps exactos palabra por palabra + etiquetado de hablantes.
- **Señales multimodales:** picos de audio (RMS), silencios, explosiones de chat (`KEKW`, `LUL`, `CLIP`) y detección visual opcional de jugadas.
- **Tendencias crecientes:** analiza YouTube Shorts recientes por velocidad de vistas/día y Google Trends en alza para el juego o tema de tu video.
- **Rating de % de viralidad (0–100%):** evaluación desglosada con **Ollama local** (`qwen2.5:7b` / `qwen2.5:14b`), memoria de estilo propio y packs SEO para TikTok, Shorts y Reels.
- **Editor web + App de escritorio nativa (`StreamClipper`):** selector visual arrastrable de **Facecam + Gameplay** (presets OBS), modo Face-Tracking 9:16, subtítulos karaoke `.ass`, normalización LUFS -14, música con *auto-ducking*, Demucs anti-copyright, compilador horizontal 16:9 y cola de publicación programada (YouTube Shorts API + paquetes listos para TikTok/Reels).

## Novedades en v2.0
- **Jump Cuts automáticos:** recorta silencios muertos dentro del clip y re-sincroniza automáticamente los subtítulos.
- **Plantillas virales + vista previa en vivo:** estilos *Hormozi*, *MrBeast*, *Gamer Neón* y *Minimalista* previsualizados en tiempo real sobre el reproductor antes de renderizar.
- **SFX / Memes en línea de tiempo:** inserta sonidos de `assets/sfx/` en segundos exactos (con sugerencia automática en picos de audio).
- **Atajo global en vivo (`F9`):** marca momentos destacados mientras haces stream sin salir del juego.
- **B-Roll local / Pexels:** superposición de clips de apoyo desde `assets/broll/` o búsqueda directa en Pexels.
- **Doblaje local ES ↔ EN:** traducción + síntesis de voz local (clonación XTTS-v2 en GPU o respaldo offline).

## Inicio rápido (Windows + GPU NVIDIA)
1. Ejecuta `setup_env.ps1` para instalar FFmpeg portable, entorno `.venv` con PyTorch CUDA y carpetas de trabajo.
2. Descarga el modelo local de Ollama con `pull_model.bat`.
3. Abre **StreamClipper** (`desktop_app.pyw` o `start.bat`).

## Pruebas
```powershell
.\.venv\Scripts\python.exe -m pytest tests -v
```
