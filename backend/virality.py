import json
import re
from typing import Any

import httpx

from .config import DEFAULT_OLLAMA_MODEL, OLLAMA_HOST
from .db import get_style_preferences_summary


def _format_transcript_for_llm(segments: list[dict], max_chars: int = 16000) -> str:
    lines = []
    total = 0
    for seg in segments:
        line = f"[{seg['start']:.1f}s - {seg['end']:.1f}s] {seg['text']}"
        if total + len(line) > max_chars:
            break
        lines.append(line)
        total += len(line) + 1
    return "\n".join(lines)


def _extract_json_block(text: str) -> dict[str, Any]:
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise


def _clamp_score(val: Any, default: int = 70) -> int:
    try:
        return max(0, min(100, int(round(float(val)))))
    except (TypeError, ValueError):
        return default


def normalize_clip_candidates(
    raw_clips: list[dict],
    duration: float,
    default_hashtags: list[str],
) -> list[dict[str, Any]]:
    normalized = []
    for idx, c in enumerate(raw_clips):
        try:
            start = max(0.0, float(c.get("start_sec", 0.0)))
            end = min(duration, float(c.get("end_sec", start + 30.0)))
        except (TypeError, ValueError):
            continue
        if end - start < 8.0:
            end = min(duration, start + 25.0)
        if end - start > 95.0:
            end = start + 60.0
        if end <= start + 3.0:
            continue

        hook_s = _clamp_score(c.get("hook_score"), 72)
        emo_s = _clamp_score(c.get("emotion_score"), 70)
        self_s = _clamp_score(c.get("self_contained_score"), 70)
        pace_s = _clamp_score(c.get("pacing_score"), 70)
        trend_s = _clamp_score(c.get("trend_alignment_score"), 65)
        overall = _clamp_score(
            c.get("virality_score"),
            int(round(hook_s * 0.28 + emo_s * 0.24 + self_s * 0.18 + pace_s * 0.15 + trend_s * 0.15)),
        )

        title = str(c.get("title") or f"Clip #{idx + 1}").strip()[:90]
        hook_title = str(c.get("hook_title") or title).strip()[:70]
        seo = c.get("seo") if isinstance(c.get("seo"), dict) else {}
        tags_str = " ".join(default_hashtags[:6])
        seo_clean = {
            "tiktok": seo.get("tiktok") or {"title": hook_title, "hashtags": tags_str},
            "youtube_shorts": seo.get("youtube_shorts") or {"title": title, "description": hook_title, "hashtags": tags_str},
            "instagram_reels": seo.get("instagram_reels") or {"caption": f"{hook_title}\n\n{tags_str}"},
        }

        normalized.append({
            "title": title,
            "hook_title": hook_title,
            "start_sec": round(start, 2),
            "end_sec": round(end, 2),
            "virality_score": overall,
            "hook_score": hook_s,
            "emotion_score": emo_s,
            "self_contained_score": self_s,
            "pacing_score": pace_s,
            "trend_alignment_score": trend_s,
            "reason": str(c.get("reason") or "Momento destacado por energía y gancho.").strip(),
            "seo": seo_clean,
        })

    normalized.sort(key=lambda x: x["virality_score"], reverse=True)
    return normalized


def _heuristic_fallback_clips(
    transcript: dict,
    signals: dict,
    trend_report: dict,
    max_clips: int = 6,
) -> list[dict[str, Any]]:
    """Fallback clip generator using audio peaks + chat spikes when Ollama is unavailable."""
    duration = float(signals.get("duration") or transcript.get("duration") or 60.0)
    peaks = signals.get("audio_peaks") or []
    chat = signals.get("chat_spikes") or []
    anchors = []

    for c in chat[:max_clips]:
        anchors.append((c["start"], c["intensity"] + 1.5, "Explosión en el chat + reacción"))
    for p in peaks[: max_clips * 2]:
        anchors.append((p["start"], p["intensity"], "Pico fuerte de audio / reacción"))

    if not anchors:
        # Slice evenly across the video
        step = max(25.0, duration / max(1, min(max_clips, int(duration // 25) or 1)))
        t = 0.0
        while t + 10.0 < duration and len(anchors) < max_clips:
            anchors.append((t, 1.0, "Segmento principal del video"))
            t += step

    anchors.sort(key=lambda x: x[1], reverse=True)
    chosen = []
    for t, intensity, why in anchors:
        start = max(0.0, t - 8.0)
        end = min(duration, t + 27.0)
        if any(not (end < ex["start_sec"] or start > ex["end_sec"]) for ex in chosen):
            continue
        score = min(94, max(58, int(65 + intensity * 8)))
        chosen.append({
            "title": f"Momento destacado ({int(start)}s)",
            "hook_title": "¡NO TE PIERDAS ESTA REACCIÓN!",
            "start_sec": start,
            "end_sec": end,
            "virality_score": score,
            "hook_score": score,
            "emotion_score": min(98, score + 5),
            "self_contained_score": 70,
            "pacing_score": 75,
            "trend_alignment_score": 65,
            "reason": f"{why} (generado en modo heurístico sin Ollama).",
        })
        if len(chosen) >= max_clips:
            break

    return normalize_clip_candidates(chosen, duration, trend_report.get("suggested_hashtags") or [])


def select_and_score_clips(
    transcript: dict,
    signals: dict,
    trend_report: dict,
    game_or_topic: str = "",
    max_clips: int = 6,
    model_name: str = DEFAULT_OLLAMA_MODEL,
) -> list[dict[str, Any]]:
    """Uses local Ollama LLM to pick top viral clips, score 0-100%, and craft SEO packs."""
    duration = float(signals.get("duration") or transcript.get("duration") or 60.0)
    transcript_txt = _format_transcript_for_llm(transcript.get("segments") or [])
    style_memory = get_style_preferences_summary()

    peaks_summary = ", ".join(
        f"{p['start']}s(z={p['intensity']})" for p in (signals.get("audio_peaks") or [])[:15]
    ) or "Ninguno destacado"
    chat_summary = ", ".join(
        f"{c['start']}s({c['messages']} msgs)" for c in (signals.get("chat_spikes") or [])[:10]
    ) or "Sin chat"
    trends_summary = ", ".join(
        [s["title"] for s in (trend_report.get("youtube_rising_shorts") or [])[:5]]
        + [g["query"] for g in (trend_report.get("google_rising_queries") or [])[:5]]
    ) or "Sin tendencias externas"

    system_prompt = (
        "Eres un editor experto en viralidad de TikTok, YouTube Shorts e Instagram Reels para streamers. "
        "Debes devolver ÚNICAMENTE JSON válido con la clave 'clips' (lista de objetos). "
        "Cada clip debe durar entre 15 y 60 segundos, tener un gancho fuerte al inicio y puntuación realista 0-100."
    )

    user_prompt = f"""Analiza este video/stream (duración total: {duration:.1f}s, tema/juego: '{game_or_topic or 'General'}').

PICOS DE AUDIO (risas/gritos/reacciones):
{peaks_summary}

PICOS DEL CHAT:
{chat_summary}

TENDENCIAS CRECIENTES ACTUALES RELACIONADAS:
{trends_summary}

PREFERENCIAS HISTÓRICAS DEL CREADOR:
{style_memory}

TRANSCRIPCIÓN CON TIMESTAMPS:
{transcript_txt or '(Sin diálogo claro; apóyate en los picos de audio/chat)'}

Elige hasta {max_clips} clips con mayor potencial viral y responde SOLO en JSON con este formato exacto:
{{
  "clips": [
    {{
      "title": "Título atractivo del clip",
      "hook_title": "TEXTO CORTO GANCHO EN MAYÚSCULAS (máx 6 palabras)",
      "start_sec": 12.5,
      "end_sec": 45.0,
      "virality_score": 88,
      "hook_score": 90,
      "emotion_score": 92,
      "self_contained_score": 84,
      "pacing_score": 85,
      "trend_alignment_score": 82,
      "reason": "Explicación corta en español de por qué este clip puede hacerse viral",
      "seo": {{
        "tiktok": {{"title": "Texto gancho TikTok", "hashtags": "#tag1 #tag2 #tag3"}},
        "youtube_shorts": {{"title": "Título SEO Shorts", "description": "Descripción corta", "hashtags": "#Shorts #tag1"}},
        "instagram_reels": {{"caption": "Caption para Reels con llamada a comentar + hashtags"}}
      }}
    }}
  ]
}}"""

    try:
        resp = httpx.post(
            f"{OLLAMA_HOST}/api/chat",
            json={
                "model": model_name,
                "format": "json",
                "stream": False,
                "options": {"temperature": 0.35, "num_ctx": 8192},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=180.0,
        )
        resp.raise_for_status()
        content = resp.json()["message"]["content"]
        parsed = _extract_json_block(content)
        raw_clips = parsed.get("clips") or []
        clips = normalize_clip_candidates(raw_clips, duration, trend_report.get("suggested_hashtags") or [])
        if clips:
            return clips[:max_clips]
    except Exception:
        pass

    return _heuristic_fallback_clips(transcript, signals, trend_report, max_clips=max_clips)
