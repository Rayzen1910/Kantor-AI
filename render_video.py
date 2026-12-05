import argparse
import asyncio
import bisect
import json
import math
import os
import re
import subprocess
import tempfile
import wave
from pathlib import Path

import edge_tts
import numpy as np
from mutagen.mp3 import MP3
from PIL import Image, ImageDraw, ImageFilter, ImageFont


FRAME_WIDTH = 720
FRAME_HEIGHT = 1280
OUTPUT_WIDTH = 1080
OUTPUT_HEIGHT = 1920
FRAME_RATE = 24
MAX_VIDEO_BYTES = 15_000_000
VOICE_NAME = "id-ID-ArdiNeural"
VOICE_RATE = "+2%"
VOICE_PITCH = "+0Hz"
VOICE_REF_CONFIG = Path("config/voice_settings.json")
LEGACY_VOICE_REF_CONFIG = Path("referensi/suara/suara_raka.json")
VOICE_SAMPLE_DIR = Path("assets")
VISUAL_REF_DIR = Path("referensi/visual")
REFERENCE_STYLE_PATH = Path("config/reference_style.json")

SAFE_TOP = 88
SAFE_BOTTOM = 168
SAFE_SIDE = 44

DEFAULT_STYLE = {
    "palet": {
        "kertas": "#F3DFC1",
        "gelap": "#1E1F24",
        "kuning": "#FFC107",
        "merah": "#F04452",
        "grid": "#D9C9AC",
        "putih": "#FFFFFF",
    },
    "latar": "Kertas bertekstur dengan grid tipis.",
    "cutout": "Ilustrasi vektorial seperti stiker dengan outline putih, frame Polaroid, dan selotip kuning.",
    "tipografi": "Sans-serif tebal dengan kata kunci berwarna kontras.",
    "animasi": "Pop-in singkat dan Ken Burns zoom kamera halus.",
    "transisi": "Potongan cepat setiap 2-4 detik.",
    "pacing": "Satu gagasan visual per frasa.",
    "badge_seri": ["WHAT IF?", "KENAPA?", "CARA KERJA", "AWAL MULA"],
}

_LEAKED_PREFIX_RE = re.compile(
    r"^(?:prompt|visual|scene\s*\d*|debug|catatan|note|label|watermark)\s*[:\-]\s*",
    re.IGNORECASE,
)


def clean_script_for_vo(script):
    cleaned = re.sub(r"\[[^\]]*\]", "", str(script or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        raise ValueError("Skrip VO kosong setelah arahan dalam kurung dihapus.")
    return cleaned


def sanitize_screen_text(text, max_words=None):
    cleaned = re.sub(r"\[[^\]]*\]", "", str(text or ""))
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    cleaned = re.sub(r"[@#]\S+", "", cleaned)
    cleaned = re.sub(r"[*_`~<>]+", "", cleaned)
    cleaned = _LEAKED_PREFIX_RE.sub("", cleaned.strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if max_words and cleaned:
        cleaned = " ".join(cleaned.split()[:max_words])
    return cleaned


def split_script_into_phrases(script, max_words=8):
    cleaned = clean_script_for_vo(script)
    phrases = []
    for sentence in re.split(r"(?<=[.!?])\s+", cleaned):
        words = sentence.split()
        while words:
            phrase_words = words[:max_words]
            words = words[max_words:]
            if words and phrase_words:
                phrase_words[-1] = phrase_words[-1].rstrip(",;:") + ","
            phrases.append(" ".join(phrase_words))
    return phrases


def scene_index_for_phrase(phrase_index, phrase_count, scene_count):
    if scene_count <= 0:
        raise ValueError("Storyboard membutuhkan setidaknya satu scene.")
    return min(scene_count - 1, phrase_index * scene_count // max(phrase_count, 1))


def estimate_video_bitrate(duration_seconds, audio_bitrate_kbps=64, max_bytes=MAX_VIDEO_BYTES):
    if duration_seconds <= 0:
        raise ValueError("Durasi video harus positif.")
    available_bits = max_bytes * 8 * 0.86
    total_kbps = available_bits / duration_seconds / 1000
    return max(120, min(2500, int(total_kbps - audio_bitrate_kbps)))


def align_phrases_to_audio(phrases, total_duration, word_boundaries=None):
    if not phrases:
        raise ValueError("Daftar frasa kosong.")
    if total_duration <= 0:
        raise ValueError("Durasi audio harus positif.")

    if word_boundaries:
        aligned = []
        cursor = 0
        prev_end = 0.0
        for idx, phrase in enumerate(phrases):
            word_count = max(1, len(phrase.split()))
            slice_end = min(len(word_boundaries), cursor + word_count)
            if idx == len(phrases) - 1:
                end_time = total_duration
            elif slice_end > cursor:
                last_word = word_boundaries[slice_end - 1]
                end_time = min(total_duration, max(prev_end + 0.15, last_word["end"]))
            else:
                remaining_phrases = len(phrases) - idx
                end_time = prev_end + max(0.15, (total_duration - prev_end) / remaining_phrases)
            duration = max(0.12, end_time - prev_end)
            aligned.append(duration)
            prev_end = prev_end + duration
            cursor = slice_end
        scale = total_duration / max(sum(aligned), 0.001)
        return [d * scale for d in aligned]

    weights = []
    for phrase in phrases:
        base = max(4, len(re.sub(r"\s+", "", phrase)))
        pause_bonus = 4 if phrase.rstrip().endswith((".", "!", "?")) else 1.5 if phrase.rstrip().endswith(",") else 0
        weights.append(base + pause_bonus)
    total_weight = sum(weights)
    return [total_duration * (w / total_weight) for w in weights]


def _hex_rgb(value, fallback):
    text = str(value or "").strip().lstrip("#")
    if len(text) != 6:
        text = fallback.lstrip("#")
    try:
        return tuple(int(text[index:index + 2], 16) for index in (0, 2, 4))
    except ValueError:
        return tuple(int(fallback[index:index + 2], 16) for index in (1, 3, 5))


def _load_style(path):
    target_path = path
    if path.name == "style_referensi.json" and REFERENCE_STYLE_PATH.exists():
        if not path.exists() or REFERENCE_STYLE_PATH.stat().st_mtime >= path.stat().st_mtime:
            target_path = REFERENCE_STYLE_PATH
    if not target_path.exists():
        return DEFAULT_STYLE.copy()
    with target_path.open("r", encoding="utf-8") as file:
        source = json.load(file)
    if not isinstance(source, dict):
        raise ValueError("File style referensi harus berupa objek JSON.")
    style = DEFAULT_STYLE.copy()
    style.update(source)
    palette = dict(DEFAULT_STYLE["palet"])
    candidate_palette = source.get("palet", source.get("palette", source.get("colors", {})))
    if isinstance(candidate_palette, dict):
        aliases = {
            "kertas": ("kertas", "paper_light", "light"),
            "gelap": ("gelap", "charcoal_dark", "dark"),
            "kuning": ("kuning", "accent_yellow", "yellow"),
            "merah": ("merah", "accent_red", "red"),
            "grid": ("grid", "grid_color"),
            "putih": ("putih", "white"),
        }
        for target, keys in aliases.items():
            for key in keys:
                if key in candidate_palette:
                    palette[target] = candidate_palette[key]
                    break
    style["palet"] = palette
    style["cutout"] = source.get("cutout", source.get("cutout_illustration", style["cutout"]))
    style["animasi"] = source.get("animasi", source.get("camera_animation", style["animasi"]))
    style["transisi"] = source.get("transisi", source.get("transitions", style["transisi"]))
    style["pacing"] = source.get("pacing", source.get("pacing_notes", style["pacing"]))
    return style


def _load_voice_reference():
    for candidate in (VOICE_REF_CONFIG, LEGACY_VOICE_REF_CONFIG):
        if not candidate.exists():
            continue
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            continue
    return {}


def _find_voice_sample(voice_config):
    if voice_config.get("active") is False:
        return None
    explicit = voice_config.get("sample_path")
    if isinstance(explicit, str) and explicit.strip():
        candidate = Path(explicit.strip())
        if candidate.is_file():
            return candidate
    if VOICE_SAMPLE_DIR.is_dir():
        for ext in (".mp3", ".wav", ".ogg", ".m4a"):
            candidate = VOICE_SAMPLE_DIR / f"voice_sample{ext}"
            if candidate.is_file():
                return candidate
    return None


def _find_reference_image(style):
    explicit = style.get("referensi_gambar")
    if isinstance(explicit, str) and explicit.strip():
        candidate = Path(explicit.strip())
        if candidate.is_file():
            return candidate
    if VISUAL_REF_DIR.is_dir():
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            candidate = VISUAL_REF_DIR / f"referensi_scrapbook{ext}"
            if candidate.is_file():
                return candidate
    return None


def _load_font(size, bold=True):
    candidates = []
    if os.name == "nt":
        candidates.extend(
            [
                r"C:\Windows\Fonts\Arialbd.ttf" if bold else r"C:\Windows\Fonts\Arial.ttf",
                r"C:\Windows\Fonts\Aptos-Display-Bold.ttf" if bold else r"C:\Windows\Fonts\Aptos.ttf",
            ]
        )
    candidates.extend(
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
            if bold
            else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"
            if bold
            else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        ]
    )
    for candidate in candidates:
        if os.path.exists(candidate):
            return ImageFont.truetype(candidate, size=size)
    return ImageFont.load_default()


def _make_background(style, scene_number):
    palette = style["palet"]
    is_dark = scene_number % 2 == 1
    base = _hex_rgb(palette["gelap"], "#1E1F24") if is_dark else _hex_rgb(palette["kertas"], "#F3DFC1")
    grid = _hex_rgb(palette["grid"], "#D9C9AC")
    rng = np.random.default_rng(scene_number + 701)
    vertical = np.linspace(0.0, 1.0, FRAME_HEIGHT, dtype=np.float32)[:, None, None]
    light = np.array([16, 17, 22] if is_dark else [255, 250, 240], dtype=np.float32)
    base_array = np.array(base, dtype=np.float32)[None, None, :]
    gradient = base_array * (1 - vertical * 0.08) + light * (vertical * 0.08)
    paper_grain = rng.normal(0, 2.2, (FRAME_HEIGHT, FRAME_WIDTH, 1)).astype(np.float32)
    pixels = np.clip(gradient + paper_grain, 0, 255).astype(np.uint8)
    image = Image.fromarray(pixels, "RGB")
    return image, grid, is_dark


def _draw_grid(image, grid_rgb, is_dark, time_seconds):
    draw = ImageDraw.Draw(image, "RGBA")
    alpha = 40 if is_dark else 58
    color = (*grid_rgb, alpha)
    step = 68
    offset = int(time_seconds * 12) % step
    for x in range(-step + offset, FRAME_WIDTH + step, step):
        draw.line((x, 0, x, FRAME_HEIGHT), fill=color, width=1)
    for y in range(-step + offset, FRAME_HEIGHT + step, step):
        draw.line((0, y, FRAME_WIDTH, y), fill=color, width=1)


def _draw_scrapbook_polaroid(style, scene, scene_number, ref_image_path=None):
    canvas_w, canvas_h = 560, 600
    card = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))

    # Soft drop shadow behind Polaroid frame
    shadow = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    shadow_draw = ImageDraw.Draw(shadow)
    shadow_draw.rounded_rectangle((62, 74, 498, 548), radius=16, fill=(0, 0, 0, 110))
    shadow = shadow.filter(ImageFilter.GaussianBlur(18))
    card.alpha_composite(shadow)

    draw = ImageDraw.Draw(card)
    palette = style["palet"]
    accent_key = "kuning" if scene_number % 2 == 0 else "merah"
    accent = _hex_rgb(palette[accent_key], "#FFC107" if accent_key == "kuning" else "#F04452")
    tape_rgb = _hex_rgb(palette["kuning"], "#FFC107")
    dark = _hex_rgb(palette["gelap"], "#1E1F24")
    paper = _hex_rgb(palette["kertas"], "#F3DFC1")

    # Polaroid outer white frame (wider bottom chin)
    draw.rounded_rectangle((52, 58, 492, 534), radius=14, fill=(255, 255, 255, 255))
    # Inner photo window
    inner_box = (78, 84, 466, 422)
    draw.rounded_rectangle(inner_box, radius=8, fill=(*paper, 255))

    # Optional subtle reference image integration inside Polaroid window
    if ref_image_path and ref_image_path.is_file():
        try:
            with Image.open(ref_image_path) as ref_img:
                ref_rgb = ref_img.convert("RGBA")
                iw = inner_box[2] - inner_box[0]
                ih = inner_box[3] - inner_box[1]
                ref_thumb = ref_rgb.resize((iw, ih), Image.Resampling.LANCZOS)
                ref_thumb.putalpha(62)
                card.alpha_composite(ref_thumb, (inner_box[0], inner_box[1]))
                draw = ImageDraw.Draw(card)
        except Exception:
            pass

    # Vector cutout sticker with thick white outline + drop shadow inside Polaroid
    sticker_shadow = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    ss_draw = ImageDraw.Draw(sticker_shadow)
    ss_draw.ellipse((168, 134, 376, 342), fill=(0, 0, 0, 90))
    sticker_shadow = sticker_shadow.filter(ImageFilter.GaussianBlur(10))
    card.alpha_composite(sticker_shadow)
    draw = ImageDraw.Draw(card)

    draw.ellipse((162, 126, 370, 334), fill=(255, 255, 255, 255))
    draw.ellipse((174, 138, 358, 322), fill=(*accent, 255))

    center_x, center_y = 266, 230
    for ray in range(8):
        angle = math.pi * ray / 4 + scene_number * 0.2
        x1 = center_x + math.cos(angle) * 62
        y1 = center_y + math.sin(angle) * 62
        x2 = center_x + math.cos(angle) * 82
        y2 = center_y + math.sin(angle) * 82
        draw.line((x1, y1, x2, y2), fill=(*dark, 255), width=7)
    draw.ellipse((228, 192, 304, 268), fill=(255, 255, 255, 255))
    draw.ellipse((241, 205, 291, 255), fill=(*dark, 255))

    # Clean short headline on Polaroid chin (NEVER raw visual prompt!)
    clean_title = sanitize_screen_text(scene.get("teks_layar", ""), max_words=4)
    if clean_title:
        title_font = _load_font(28)
        _draw_centered_in_box(draw, clean_title.upper(), 78, 466, 476, title_font, dark)

    # Yellow masking tape ("selotip kuning") at top of Polaroid
    tape = Image.new("RGBA", (170, 46), (0, 0, 0, 0))
    tape_draw = ImageDraw.Draw(tape)
    tape_draw.rectangle((4, 6, 166, 40), fill=(*tape_rgb, 215))
    for edge_y in range(8, 39, 7):
        tape_draw.polygon([(0, edge_y), (6, edge_y + 3), (0, edge_y + 6)], fill=(0, 0, 0, 0))
        tape_draw.polygon([(170, edge_y), (164, edge_y + 3), (170, edge_y + 6)], fill=(0, 0, 0, 0))
    rotated_tape = tape.rotate(-6 if scene_number % 2 == 0 else 5, expand=True, resample=Image.Resampling.BICUBIC)
    card.alpha_composite(rotated_tape, (190, 34))

    tilt = -2.4 if scene_number % 2 == 0 else 2.2
    return card.rotate(tilt, expand=True, resample=Image.Resampling.BICUBIC)


def _draw_centered_in_box(draw, text, left, right, center_y, font, fill):
    max_width = right - left
    words = str(text).split()
    lines = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if draw.textbbox((0, 0), trial, font=font)[2] <= max_width:
            current = trial
        elif current:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    if not lines:
        return
    line_height = font.getbbox("Ag")[3] - font.getbbox("Ag")[1] + 4
    start_y = center_y - (min(len(lines), 2) - 1) * line_height / 2
    for index, line in enumerate(lines[:2]):
        bounds = draw.textbbox((0, 0), line, font=font)
        x = left + (max_width - (bounds[2] - bounds[0])) / 2
        draw.text((x, start_y + index * line_height), line, font=font, fill=fill)


def _draw_badge(draw, series, style):
    labels = style.get("badge_seri") or DEFAULT_STYLE["badge_seri"]
    allowed = ["WHAT IF?", "KENAPA?", "CARA KERJA", "AWAL MULA"]
    text = str(series or "KENAPA?").upper()
    badge = next((label for label in allowed if label in text), "KENAPA?")
    if isinstance(labels, list):
        badge = next((str(label).upper() for label in labels if str(label).upper() in text), badge)
    fill = _hex_rgb(style["palet"]["kuning"], "#FFC107")
    foreground = (30, 31, 36)
    font = _load_font(24)
    bounds = draw.textbbox((0, 0), badge, font=font)
    badge_w = (bounds[2] - bounds[0]) + 44
    draw.rounded_rectangle((SAFE_SIDE, SAFE_TOP, SAFE_SIDE + badge_w, SAFE_TOP + 50), radius=18, fill=(*fill, 255))
    draw.text((SAFE_SIDE + 22, SAFE_TOP + 11), badge, font=font, fill=(*foreground, 255))


def _draw_subtitle(draw, phrase, progress, style, is_dark):
    clean_phrase = sanitize_screen_text(phrase)
    words = clean_phrase.split()
    if not words:
        return
    panel_fill = (20, 21, 25, 228) if not is_dark else (255, 249, 235, 238)
    text_fill = (255, 255, 255, 255) if not is_dark else (30, 31, 36, 255)
    accent = _hex_rgb(style["palet"]["kuning"], "#FFC107")
    if not is_dark:
        accent = _hex_rgb(style["palet"]["merah"], "#F04452")
    font = _load_font(38)
    word_index = min(len(words) - 1, int(progress * len(words)))
    lines = []
    current = []
    draw_measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    max_line_w = FRAME_WIDTH - (SAFE_SIDE * 2) - 48
    for word in words:
        trial = " ".join(current + [word])
        if draw_measure.textbbox((0, 0), trial, font=font)[2] < max_line_w:
            current.append(word)
        else:
            lines.append(current)
            current = [word]
    if current:
        lines.append(current)
    lines = lines[-3:]
    line_height = 50
    box_height = len(lines) * line_height + 40
    top = FRAME_HEIGHT - SAFE_BOTTOM - box_height
    draw.rounded_rectangle(
        (SAFE_SIDE, top, FRAME_WIDTH - SAFE_SIDE, top + box_height),
        radius=24,
        fill=panel_fill,
    )
    flat_index = 0
    for line_number, line in enumerate(lines):
        widths = [draw.textbbox((0, 0), word, font=font)[2] for word in line]
        spaces = draw.textbbox((0, 0), " ", font=font)[2]
        total_width = sum(widths) + spaces * max(0, len(line) - 1)
        x = (FRAME_WIDTH - total_width) / 2
        y = top + 18 + line_number * line_height
        for word, width in zip(line, widths):
            color = (*accent, 255) if flat_index == word_index else text_fill
            draw.text((x, y), word, font=font, fill=color)
            x += width + spaces
            flat_index += 1


def _render_frame(background, polaroid, grid_rgb, is_dark, style, phrase, series, local_time, duration):
    frame = background.copy().convert("RGBA")
    _draw_grid(frame, grid_rgb, is_dark, local_time)
    draw = ImageDraw.Draw(frame, "RGBA")
    _draw_badge(draw, series, style)

    progress = max(0.0, min(1.0, local_time / max(duration, 0.001)))
    pop = min(1.0, local_time / 0.22)
    bounce = 0.032 * math.sin(min(1.0, pop) * math.pi) * (1 - pop)
    ken_burns = 0.055 * progress
    scale = 0.86 + 0.14 * pop + bounce + ken_burns
    new_size = (max(1, int(polaroid.width * scale)), max(1, int(polaroid.height * scale)))
    animated = polaroid.resize(new_size, Image.Resampling.LANCZOS)
    y_center = 185 + (polaroid.height - new_size[1]) // 2
    frame.alpha_composite(animated, ((FRAME_WIDTH - new_size[0]) // 2, y_center))
    _draw_subtitle(draw, phrase, progress, style, is_dark)

    fade = min(1.0, local_time / 0.12)
    if fade < 1:
        overlay = Image.new("RGBA", frame.size, (0, 0, 0, int((1 - fade) * 165)))
        frame.alpha_composite(overlay)
    return frame.convert("RGB")


def _synthesize_gemini_tts(full_script, voice_config, wav_path):
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return False
    try:
        from google import genai
        from google.genai import types
    except ImportError:
        return False

    sample_path = _find_voice_sample(voice_config)
    style_note = str(voice_config.get("catatan_gaya", "")).strip()
    prompt_text = (
        f"Bacakan narasi Bahasa Indonesia berikut sebagai satu paragraf utuh yang natural, "
        f"hangat, ekspresif, dengan jeda napas alami ala kreator edukasi Indonesia. "
        f"{f'Arahan gaya: {style_note}. ' if style_note else ''}"
        f"Jangan tambahkan kata di luar naskah:\n{full_script}"
    )
    client = genai.Client(api_key=api_key)
    mime_by_ext = {
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".ogg": "audio/ogg",
        ".m4a": "audio/mp4",
    }
    content_variants = []
    if sample_path:
        audio_mime = mime_by_ext.get(sample_path.suffix.lower(), "audio/mpeg")
        audio_part = types.Part.from_bytes(data=sample_path.read_bytes(), mime_type=audio_mime)
        content_variants.append([
            audio_part,
            f"Tiru gaya bicara, tempo, dan intonasi dari sampel audio referensi ini. {prompt_text}",
        ])
    content_variants.append(prompt_text)

    for contents in content_variants:
        for model_name in ("gemini-2.5-flash-preview-tts",):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        response_modalities=["AUDIO"],
                        speech_config=types.SpeechConfig(
                            voice_config=types.VoiceConfig(
                                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Charon")
                            )
                        ),
                    ),
                )
                candidates = getattr(response, "candidates", None) or []
                for candidate in candidates:
                    parts = getattr(getattr(candidate, "content", None), "parts", None) or []
                    for part in parts:
                        inline = getattr(part, "inline_data", None)
                        data = getattr(inline, "data", None) if inline else None
                        if not data:
                            continue
                        mime = str(getattr(inline, "mime_type", "") or "").lower()
                        if "pcm" in mime or "l16" in mime:
                            with wave.open(str(wav_path), "wb") as wf:
                                wf.setnchannels(1)
                                wf.setsampwidth(2)
                                wf.setframerate(24000)
                                wf.writeframes(data)
                        else:
                            raw_path = wav_path.with_suffix(".gemini_raw")
                            raw_path.write_bytes(data)
                            _run_ffmpeg(["-i", str(raw_path), "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", str(wav_path)])
                        if wav_path.is_file() and _audio_duration(wav_path) > 0:
                            print("VO Raka berhasil dibuat menggunakan Gemini Audio TTS (1 paragraf utuh).", flush=True)
                            return True
            except Exception as error:
                print(f"Gemini TTS tidak tersedia ({error}); beralih ke fallback berikutnya.", flush=True)
    return False


async def _synthesize_edge_tts_paragraph(full_script, mp3_path, rate=VOICE_RATE, pitch=VOICE_PITCH):
    speaker = edge_tts.Communicate(full_script, voice=VOICE_NAME, rate=rate, pitch=pitch)
    word_boundaries = []
    audio_bytes = bytearray()
    try:
        async def _collect():
            async for chunk in speaker.stream():
                kind = chunk.get("type")
                if kind == "audio":
                    audio_bytes.extend(chunk["data"])
                elif kind == "WordBoundary":
                    start = float(chunk.get("offset", 0)) / 10_000_000.0
                    dur = float(chunk.get("duration", 0)) / 10_000_000.0
                    word_boundaries.append({"start": start, "end": start + dur, "text": chunk.get("text", "")})

        await asyncio.wait_for(_collect(), timeout=120)
    except asyncio.TimeoutError as error:
        raise TimeoutError("Edge TTS timeout saat membaca narasi paragraf utuh.") from error

    if not audio_bytes:
        raise RuntimeError("Edge TTS tidak menghasilkan data audio.")
    mp3_path.write_bytes(bytes(audio_bytes))
    duration = MP3(mp3_path).info.length
    if duration <= 0:
        raise RuntimeError("Durasi audio Edge TTS tidak valid.")
    return duration, word_boundaries


def _run_ffmpeg(args, cwd=None):
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"FFmpeg gagal: {result.stderr[-3000:].strip()}")


def _audio_duration(path):
    with wave.open(str(path), "rb") as audio:
        return audio.getnframes() / float(audio.getframerate())


def _send_frames_to_ffmpeg(output_path, audio_path, segments, style, series, duration, bitrate_kbps, ref_image_path=None):
    cumulative = []
    total = 0.0
    for segment in segments:
        total += segment["duration"]
        cumulative.append(total)

    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-pix_fmt", "rgb24", "-s:v", f"{FRAME_WIDTH}x{FRAME_HEIGHT}",
        "-r", str(FRAME_RATE), "-i", "pipe:0",
        "-i", str(audio_path),
        "-vf", f"scale={OUTPUT_WIDTH}:{OUTPUT_HEIGHT}:flags=lanczos",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-crf", "23", "-b:v", f"{bitrate_kbps}k",
        "-maxrate", f"{bitrate_kbps}k", "-bufsize", f"{bitrate_kbps * 2}k",
        "-c:a", "aac", "-b:a", "64k", "-shortest",
        "-movflags", "+faststart", str(output_path),
    ]
    frame_count = int(math.ceil(duration * FRAME_RATE))
    backgrounds = {}
    polaroids = {}
    stderr_file = tempfile.TemporaryFile()
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=stderr_file)
    try:
        for frame_number in range(frame_count):
            timestamp = frame_number / FRAME_RATE
            segment_index = min(bisect.bisect_right(cumulative, timestamp), len(segments) - 1)
            segment_start = cumulative[segment_index - 1] if segment_index else 0.0
            segment = segments[segment_index]
            scene_number = segment["scene_index"]
            if scene_number not in backgrounds:
                backgrounds[scene_number] = _make_background(style, scene_number)
                polaroids[scene_number] = _draw_scrapbook_polaroid(
                    style, segment["scene"], scene_number, ref_image_path=ref_image_path
                )
            background, grid_rgb, is_dark = backgrounds[scene_number]
            local_time = timestamp - segment_start
            frame = _render_frame(
                background,
                polaroids[scene_number],
                grid_rgb,
                is_dark,
                style,
                segment["text"],
                series,
                local_time,
                segment["duration"],
            )
            process.stdin.write(frame.tobytes())
            if frame_number and frame_number % (FRAME_RATE * 10) == 0:
                print(f"Render {timestamp:.0f}/{duration:.0f} detik.")
        process.stdin.close()
        return_code = process.wait()
    except Exception:
        if process.stdin and not process.stdin.closed:
            process.stdin.close()
        process.kill()
        process.wait()
        raise
    finally:
        stderr_file.seek(0)
        stderr_text = stderr_file.read().decode("utf-8", errors="replace")
        stderr_file.close()
    if return_code:
        raise RuntimeError(f"FFmpeg render gagal: {stderr_text[-3000:].strip()}")


def render_video(manifest_path, style_path, output_path, voice_output_path):
    manifest_path = Path(manifest_path)
    style_path = Path(style_path)
    output_path = Path(output_path)
    voice_output_path = Path(voice_output_path)
    with manifest_path.open("r", encoding="utf-8") as file:
        manifest = json.load(file)
    if not isinstance(manifest, dict):
        raise ValueError("Manifest render harus berupa objek JSON.")

    script = manifest.get("skrip_vo")
    full_script = clean_script_for_vo(script)
    phrases = split_script_into_phrases(full_script)
    raw_scenes = manifest.get("scene", manifest.get("scenes", []))
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise ValueError("Manifest render membutuhkan array scene dari Kirana.")
    scenes = [scene if isinstance(scene, dict) else {"teks_layar": ""} for scene in raw_scenes]
    style = _load_style(style_path)
    voice_config = _load_voice_reference()
    ref_image_path = _find_reference_image(style)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    voice_output_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="render-video-") as temp_name:
        workdir = Path(temp_name)
        wav_path = workdir / "raka_vo.wav"
        word_boundaries = []

        print("Membuat VO Raka sebagai 1 paragraf utuh...", flush=True)
        used_gemini = _synthesize_gemini_tts(full_script, voice_config, wav_path)
        if not used_gemini:
            rate = str(voice_config.get("rate_edge_tts") or VOICE_RATE)
            pitch = str(voice_config.get("pitch_edge_tts") or VOICE_PITCH)
            edge_mp3 = workdir / "raka_edge.mp3"
            _, word_boundaries = asyncio.run(
                _synthesize_edge_tts_paragraph(full_script, edge_mp3, rate=rate, pitch=pitch)
            )
            _run_ffmpeg(["-i", str(edge_mp3), "-c:a", "pcm_s16le", str(wav_path)])

        actual_duration = _audio_duration(wav_path)
        print(f"Audio VO utuh berdurasi {actual_duration:.2f} detik.", flush=True)
        if actual_duration <= 0 or actual_duration >= 60:
            raise RuntimeError(f"Durasi audio gabungan {actual_duration:.1f} detik tidak valid.")
        _run_ffmpeg(["-i", str(wav_path), "-c:a", "libmp3lame", "-b:a", "96k", str(voice_output_path)])

        durations = align_phrases_to_audio(phrases, actual_duration, word_boundaries=word_boundaries)
        segments = []
        for index, (phrase, duration) in enumerate(zip(phrases, durations)):
            scene_index = scene_index_for_phrase(index, len(phrases), len(scenes))
            segments.append(
                {
                    "text": phrase,
                    "duration": duration,
                    "scene_index": scene_index,
                    "scene": scenes[scene_index],
                }
            )

        bitrate = estimate_video_bitrate(actual_duration)
        for attempt in range(4):
            _send_frames_to_ffmpeg(
                output_path,
                wav_path,
                segments,
                style,
                manifest.get("seri", "KENAPA?"),
                actual_duration,
                bitrate,
                ref_image_path=ref_image_path,
            )
            file_size = output_path.stat().st_size
            print(f"Video render {OUTPUT_WIDTH}x{OUTPUT_HEIGHT}: {file_size / 1_000_000:.2f} MB.")
            if file_size < MAX_VIDEO_BYTES:
                break
            if attempt == 3:
                raise RuntimeError(
                    f"Ukuran MP4 {file_size} byte melebihi batas {MAX_VIDEO_BYTES} byte."
                )
            bitrate = max(120, int(bitrate * 0.72))

    if not voice_output_path.is_file() or voice_output_path.stat().st_size == 0:
        raise RuntimeError("File VO MP3 tidak berhasil dibuat.")
    return output_path


def main():
    parser = argparse.ArgumentParser(description="Render video edukasi vertikal dengan VO tersinkron.")
    parser.add_argument("--manifest", default="output/render_manifest.json")
    parser.add_argument("--style", default="style_referensi.json")
    parser.add_argument("--output", default="output/video_final.mp4")
    parser.add_argument("--voice-output", default="output/raka_vo.mp3")
    args = parser.parse_args()
    result = render_video(args.manifest, args.style, args.output, args.voice_output)
    print(f"Video siap: {result}")


if __name__ == "__main__":
    main()
