from pathlib import Path
from typing import Any

import httpx

from .config import DEFAULT_OLLAMA_MODEL, OLLAMA_HOST

SUBTITLE_PRESETS: dict[str, dict[str, Any]] = {
    "hormozi": {
        "name": "Hormozi (Amarillo Viral)",
        "font": "Arial",
        "font_size": 70,
        "primary_color": "#FFFFFF",
        "highlight_color": "#FFD700",
        "outline_color": "#000000",
        "outline": 7,
        "shadow": 3,
        "position": "middle",
        "uppercase": True,
        "scale_pop": 115,
    },
    "mrbeast": {
        "name": "MrBeast (Verde Neón Bold)",
        "font": "Impact",
        "font_size": 76,
        "primary_color": "#FFFFFF",
        "highlight_color": "#00FF66",
        "outline_color": "#000000",
        "outline": 8,
        "shadow": 4,
        "position": "middle",
        "uppercase": True,
        "scale_pop": 118,
    },
    "gamer_neon": {
        "name": "Gamer Neón (Cian / Morado)",
        "font": "Arial",
        "font_size": 66,
        "primary_color": "#E0F2FE",
        "highlight_color": "#00E5FF",
        "outline_color": "#4C1D95",
        "outline": 6,
        "shadow": 4,
        "position": "middle",
        "uppercase": True,
        "scale_pop": 112,
    },
    "minimal": {
        "name": "Minimalista Limpio",
        "font": "Segoe UI",
        "font_size": 56,
        "primary_color": "#F8FAFC",
        "highlight_color": "#A855F7",
        "outline_color": "#0F172A",
        "outline": 3,
        "shadow": 1,
        "position": "bottom",
        "uppercase": False,
        "scale_pop": 106,
    },
}


def resolve_subtitle_style(style: dict[str, Any] | None = None) -> dict[str, Any]:
    st = dict(style or {})
    preset_key = st.get("preset", "hormozi")
    base = dict(SUBTITLE_PRESETS.get(preset_key, SUBTITLE_PRESETS["hormozi"]))
    for k, v in st.items():
        if v is not None and v != "":
            base[k] = v
    return base


def _hex_to_ass_bgr(hex_color: str) -> str:
    """Converts #RRGGBB to ASS &H00BBGGRR format."""
    h = hex_color.lstrip("#")
    if len(h) != 6:
        h = "FFFFFF"
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H00{b}{g}{r}".upper()


def _fmt_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def extract_clip_words(transcript: dict, start_sec: float, end_sec: float) -> list[dict]:
    """Extracts words within [start_sec, end_sec] shifted relative to clip start (0.0s)."""
    words = []
    for w in transcript.get("words") or []:
        ws, we = float(w["start"]), float(w["end"])
        if we < start_sec or ws > end_sec:
            continue
        words.append({
            "word": str(w["word"]).strip(),
            "start": round(max(0.0, ws - start_sec), 3),
            "end": round(max(0.05, min(end_sec - start_sec, we - start_sec)), 3),
            "speaker": int(w.get("speaker", 0)),
        })
    return words


def remap_words_for_jump_cuts(words: list[dict], keep_intervals: list[tuple[float, float]]) -> list[dict]:
    """Remaps clip-relative word timestamps after silence removal (jump cuts)."""
    if not keep_intervals:
        return words
    remapped = []
    out_cursor = 0.0
    for iv_start, iv_end in keep_intervals:
        iv_dur = max(0.0, iv_end - iv_start)
        for w in words:
            ws, we = float(w["start"]), float(w["end"])
            if we <= iv_start or ws >= iv_end:
                continue
            new_s = out_cursor + max(0.0, ws - iv_start)
            new_e = out_cursor + min(iv_dur, max(0.05, we - iv_start))
            if new_e <= new_s:
                new_e = new_s + 0.08
            remapped.append({
                "word": w["word"],
                "start": round(new_s, 3),
                "end": round(new_e, 3),
                "speaker": int(w.get("speaker", 0)),
            })
        out_cursor += iv_dur
    return remapped


def generate_karaoke_ass(
    words: list[dict],
    ass_path: Path,
    style: dict[str, Any] | None = None,
    hook_title: str = "",
    words_per_line: int = 3,
    speaker_colors: bool = False,
) -> Path:
    """Generates a 1080x1920 .ass subtitle file with viral presets & active word pop-up."""
    st = resolve_subtitle_style(style)
    font = st.get("font", "Arial")
    font_size = int(st.get("font_size", 68))
    primary_ass = _hex_to_ass_bgr(st.get("primary_color", "#FFFFFF"))
    highlight_ass = _hex_to_ass_bgr(st.get("highlight_color", "#FFD700"))
    outline_ass = _hex_to_ass_bgr(st.get("outline_color", "#000000"))
    outline_px = int(st.get("outline", 6))
    shadow_px = int(st.get("shadow", 3))
    position = st.get("position", "middle")
    uppercase = bool(st.get("uppercase", True))
    scale_pop = int(st.get("scale_pop", 112))

    margin_v = {"top": 380, "middle": 820, "bottom": 340}.get(position, 820)
    alignment = 2

    speaker_palette = [
        _hex_to_ass_bgr("#FFD700"),
        _hex_to_ass_bgr("#00E5FF"),
        _hex_to_ass_bgr("#FF6EC7"),
    ]

    header = f"""[Script Info]
Title: StreamClipper Karaoke
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Karaoke,{font},{font_size},{primary_ass},{highlight_ass},{outline_ass},&H80000000,-1,0,0,0,100,100,0,0,1,{outline_px},{shadow_px},{alignment},60,60,{margin_v},1
Style: Hook,{font},58,&H00FFFFFF,&H0000D7FF,&H00000000,&HB0000000,-1,0,0,0,100,100,1,0,3,14,0,8,70,70,150,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []

    if hook_title and hook_title.strip():
        clean_hook = hook_title.strip().replace("\n", " ")
        events.append(
            f"Dialogue: 2,0:00:00.00,0:00:03.20,Hook,,0,0,0,,{{\\fad(150,250)}}{clean_hook}"
        )

    chunks = [words[i : i + words_per_line] for i in range(0, len(words), words_per_line)]
    for chunk in chunks:
        if not chunk:
            continue
        for active_idx, active_w in enumerate(chunk):
            t_start = active_w["start"]
            t_end = chunk[active_idx + 1]["start"] if active_idx + 1 < len(chunk) else active_w["end"]
            if t_end <= t_start:
                t_end = t_start + 0.12

            hl_color = (
                speaker_palette[active_w.get("speaker", 0) % len(speaker_palette)]
                if speaker_colors
                else highlight_ass
            )

            parts = []
            for j, w in enumerate(chunk):
                raw_txt = str(w["word"]).replace("{", "").replace("}", "")
                txt = raw_txt.upper() if uppercase else raw_txt
                if j == active_idx:
                    parts.append(
                        f"{{\\c{hl_color}\\fscx{scale_pop}\\fscy{scale_pop}}}{txt}{{\\c{primary_ass}\\fscx100\\fscy100}}"
                    )
                else:
                    parts.append(txt)
            line_text = " ".join(parts)
            events.append(
                f"Dialogue: 1,{_fmt_ass_time(t_start)},{_fmt_ass_time(t_end)},Karaoke,,0,0,0,,{line_text}"
            )

    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return ass_path


def translate_words_via_ollama(
    words: list[dict],
    target_lang: str = "English",
    model_name: str = DEFAULT_OLLAMA_MODEL,
) -> list[dict]:
    """Translates subtitle words in small phrases keeping approximate timing."""
    if not words:
        return words
    chunk_size = 8
    translated: list[dict] = []
    for i in range(0, len(words), chunk_size):
        chunk = words[i : i + chunk_size]
        phrase = " ".join(w["word"] for w in chunk)
        try:
            resp = httpx.post(
                f"{OLLAMA_HOST}/api/chat",
                json={
                    "model": model_name,
                    "stream": False,
                    "messages": [
                        {
                            "role": "system",
                            "content": f"Translate the short spoken phrase naturally into {target_lang}. Return ONLY the translated text, no quotes or notes.",
                        },
                        {"role": "user", "content": phrase},
                    ],
                },
                timeout=30.0,
            )
            resp.raise_for_status()
            new_tokens = resp.json()["message"]["content"].strip().split()
        except Exception:
            new_tokens = [w["word"] for w in chunk]

        if not new_tokens:
            new_tokens = [w["word"] for w in chunk]

        t0 = chunk[0]["start"]
        t1 = chunk[-1]["end"]
        step = max(0.05, (t1 - t0) / len(new_tokens))
        spk = chunk[0].get("speaker", 0)
        for j, tok in enumerate(new_tokens):
            translated.append({
                "word": tok,
                "start": round(t0 + j * step, 3),
                "end": round(t0 + (j + 1) * step, 3),
                "speaker": spk,
            })
    return translated
