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
VOICE_RATE = "+4%"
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
    "cutout": "Ilustrasi vektorial seperti stiker dengan outline putih dan bayangan.",
    "tipografi": "Sans-serif tebal dengan kata kunci berwarna kontras.",
    "animasi": "Pop-in singkat dan zoom kamera halus.",
    "transisi": "Potongan cepat setiap 2-4 detik.",
    "pacing": "Satu gagasan visual per frasa.",
    "badge_seri": ["WHAT IF?", "KENAPA?", "CARA KERJA", "AWAL MULA"],
}


def split_script_into_phrases(script, max_words=8):
    cleaned = re.sub(r"\[[^\]]*\]", "", str(script))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        raise ValueError("Skrip VO kosong setelah arahan dalam kurung dihapus.")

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


def _hex_rgb(value, fallback):
    text = str(value or "").strip().lstrip("#")
    if len(text) != 6:
        text = fallback.lstrip("#")
    try:
        return tuple(int(text[index:index + 2], 16) for index in (0, 2, 4))
    except ValueError:
        return tuple(int(fallback[index:index + 2], 16) for index in (1, 3, 5))


def _load_style(path):
    if not path.exists():
        return DEFAULT_STYLE.copy()
    with path.open("r", encoding="utf-8") as file:
        source = json.load(file)
    if not isinstance(source, dict):
        raise ValueError("style_referensi.json harus berupa objek JSON.")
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
    light = np.array([14, 14, 18] if is_dark else [255, 249, 235], dtype=np.float32)
    base_array = np.array(base, dtype=np.float32)[None, None, :]
    gradient = base_array * (1 - vertical * 0.07) + light * (vertical * 0.07)
    noise = rng.normal(0, 1.7, (FRAME_HEIGHT, FRAME_WIDTH, 1)).astype(np.float32)
    pixels = np.clip(gradient + noise, 0, 255).astype(np.uint8)
    image = Image.fromarray(pixels, "RGB")
    return image, grid, is_dark


def _draw_grid(image, grid_rgb, is_dark, time_seconds):
    draw = ImageDraw.Draw(image, "RGBA")
    alpha = 45 if is_dark else 52
    color = (*grid_rgb, alpha)
    step = 72
    offset = int(time_seconds * 11) % step
    for x in range(-step + offset, FRAME_WIDTH + step, step):
        draw.line((x, 0, x, FRAME_HEIGHT), fill=color, width=1)
    for y in range(-step + offset, FRAME_HEIGHT + step, step):
        draw.line((0, y, FRAME_WIDTH, y), fill=color, width=1)


def _draw_sticker(style, scene, scene_number):
    size = (510, 480)
    shadow = Image.new("RGBA", size, (0, 0, 0, 0))
    shadow_draw = ImageDraw.Draw(shadow)
    shadow_draw.rounded_rectangle((35, 44, 475, 448), radius=54, fill=(0, 0, 0, 105))
    shadow = shadow.filter(ImageFilter.GaussianBlur(17))

    card = Image.new("RGBA", size, (0, 0, 0, 0))
    card.alpha_composite(shadow)
    draw = ImageDraw.Draw(card)
    palette = style["palet"]
    accent_key = "kuning" if scene_number % 2 == 0 else "merah"
    accent = _hex_rgb(palette[accent_key], "#FFC107" if accent_key == "kuning" else "#F04452")
    dark = _hex_rgb(palette["gelap"], "#1E1F24")
    paper = _hex_rgb(palette["kertas"], "#F3DFC1")
    draw.rounded_rectangle((25, 22, 465, 422), radius=54, fill=(255, 255, 255, 255))
    draw.rounded_rectangle((43, 40, 447, 404), radius=40, fill=(*paper, 255))
    draw.ellipse((157, 76, 353, 272), fill=(*accent, 255), outline=(255, 255, 255, 255), width=10)

    center_x, center_y = 255, 174
    for ray in range(8):
        angle = math.pi * ray / 4
        x1 = center_x + math.cos(angle) * 112
        y1 = center_y + math.sin(angle) * 112
        x2 = center_x + math.cos(angle) * 136
        y2 = center_y + math.sin(angle) * 136
        draw.line((x1, y1, x2, y2), fill=(*dark, 255), width=9)
    draw.ellipse((212, 129, 298, 215), fill=(255, 255, 255, 255))
    draw.ellipse((226, 143, 284, 201), fill=(*accent, 255))

    visual_text = str(scene.get("visual", "Gagasan utama"))
    title = str(scene.get("teks_layar", "")).strip() or visual_text
    title_font = _load_font(30)
    detail_font = _load_font(19, bold=False)
    _draw_centered_text(draw, title[:48], 300, title_font, dark, max_width=360)
    _draw_centered_text(draw, visual_text[:90], 354, detail_font, dark, max_width=350)
    return card


def _draw_centered_text(draw, text, y, font, fill, max_width):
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
    line_height = font.getbbox("Ag")[3] - font.getbbox("Ag")[1] + 3
    start_y = y - (len(lines) - 1) * line_height / 2
    for index, line in enumerate(lines[:2]):
        bounds = draw.textbbox((0, 0), line, font=font)
        draw.text(((FRAME_WIDTH - (bounds[2] - bounds[0])) / 2, start_y + index * line_height), line, font=font, fill=fill)


def _draw_badge(draw, series, style, is_dark):
    labels = style.get("badge_seri") or DEFAULT_STYLE["badge_seri"]
    allowed = ["WHAT IF?", "KENAPA?", "CARA KERJA", "AWAL MULA"]
    text = str(series or "KENAPA?").upper()
    badge = next((label for label in allowed if label in text), "KENAPA?")
    if isinstance(labels, list):
        badge = next((label for label in labels if str(label).upper() in text), badge)
    fill = _hex_rgb(style["palet"]["kuning"], "#FFC107")
    foreground = (30, 31, 36) if is_dark else (30, 31, 36)
    font = _load_font(25)
    draw.rounded_rectangle((38, 42, 310, 94), radius=20, fill=(*fill, 255))
    draw.text((57, 53), badge, font=font, fill=(*foreground, 255))


def _draw_subtitle(draw, phrase, progress, style, is_dark):
    words = phrase.split()
    if not words:
        return
    panel_fill = (20, 21, 25, 224) if not is_dark else (255, 249, 235, 238)
    text_fill = (255, 255, 255, 255) if not is_dark else (30, 31, 36, 255)
    accent = _hex_rgb(style["palet"]["kuning"], "#FFC107")
    if not is_dark:
        accent = _hex_rgb(style["palet"]["merah"], "#F04452")
    font = _load_font(42)
    word_index = min(len(words) - 1, int(progress * len(words)))
    lines = []
    current = []
    draw_measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    for word in words:
        trial = " ".join(current + [word])
        if draw_measure.textbbox((0, 0), trial, font=font)[2] < FRAME_WIDTH - 100:
            current.append(word)
        else:
            lines.append(current)
            current = [word]
    if current:
        lines.append(current)
    lines = lines[-3:]
    line_height = 56
    box_height = len(lines) * line_height + 46
    top = FRAME_HEIGHT - box_height - 82
    draw.rounded_rectangle((36, top, FRAME_WIDTH - 36, top + box_height), radius=28, fill=panel_fill)
    flat_index = 0
    for line_number, line in enumerate(lines):
        widths = [draw.textbbox((0, 0), word, font=font)[2] for word in line]
        spaces = draw.textbbox((0, 0), " ", font=font)[2]
        total_width = sum(widths) + spaces * max(0, len(line) - 1)
        x = (FRAME_WIDTH - total_width) / 2
        y = top + 20 + line_number * line_height
        for word, width in zip(line, widths):
            color = (*accent, 255) if flat_index == word_index else text_fill
            draw.text((x, y), word, font=font, fill=color)
            x += width + spaces
            flat_index += 1


def _render_frame(background, sticker, grid_rgb, is_dark, style, scene, phrase, series, scene_number, local_time, duration):
    frame = background.copy().convert("RGBA")
    _draw_grid(frame, grid_rgb, is_dark, local_time)
    draw = ImageDraw.Draw(frame, "RGBA")
    _draw_badge(draw, series, style, is_dark)

    progress = max(0.0, min(1.0, local_time / max(duration, 0.001)))
    pop = min(1.0, local_time / 0.22)
    bounce = 0.035 * math.sin(min(1.0, pop) * math.pi) * (1 - pop)
    scale = 0.84 + 0.16 * pop + bounce + 0.025 * math.sin(local_time * 1.7)
    new_size = (max(1, int(sticker.width * scale)), max(1, int(sticker.height * scale)))
    animated = sticker.resize(new_size, Image.Resampling.LANCZOS)
    frame.alpha_composite(animated, ((FRAME_WIDTH - new_size[0]) // 2, 270 + (sticker.height - new_size[1]) // 2))
    _draw_subtitle(draw, phrase, progress, style, is_dark)

    fade = min(1.0, local_time / 0.12)
    if fade < 1:
        overlay = Image.new("RGBA", frame.size, (0, 0, 0, int((1 - fade) * 170)))
        frame.alpha_composite(overlay)
    return frame.convert("RGB")


async def _synthesize_phrases(phrases, directory):
    durations = []
    files = []
    for index, phrase in enumerate(phrases):
        path = directory / f"segment_{index:03d}.mp3"
        speaker = edge_tts.Communicate(phrase, voice=VOICE_NAME, rate=VOICE_RATE)
        try:
            await asyncio.wait_for(speaker.save(str(path)), timeout=90)
        except asyncio.TimeoutError as error:
            raise TimeoutError(f"Edge TTS timeout pada segmen VO {index + 1}.") from error
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError(f"Edge TTS tidak menghasilkan audio untuk segmen {index + 1}.")
        duration = MP3(path).info.length
        if duration <= 0:
            raise RuntimeError(f"Durasi audio segmen {index + 1} tidak valid.")
        files.append(path)
        durations.append(duration)
        print(
            f"VO segmen {index + 1}/{len(phrases)} selesai ({duration:.2f} detik).",
            flush=True,
        )
    return files, durations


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


def _concat_audio(segment_files, workdir, wav_path):
    concat_file = workdir / "audio_concat.txt"
    with concat_file.open("w", encoding="utf-8") as file:
        for path in segment_files:
            file.write(f"file '{path.name}'\n")
    _run_ffmpeg(
        [
            "-f", "concat", "-safe", "0", "-i", concat_file.name,
            "-c:a", "pcm_s16le", str(wav_path),
        ],
        cwd=workdir,
    )


def _audio_duration(path):
    with wave.open(str(path), "rb") as audio:
        return audio.getnframes() / float(audio.getframerate())


def _send_frames_to_ffmpeg(output_path, audio_path, segments, style, series, duration, bitrate_kbps):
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
    stickers = {}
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
                stickers[scene_number] = _draw_sticker(style, segment["scene"], scene_number)
            background, grid_rgb, is_dark = backgrounds[scene_number]
            local_time = timestamp - segment_start
            frame = _render_frame(
                background,
                stickers[scene_number],
                grid_rgb,
                is_dark,
                style,
                segment["scene"],
                segment["text"],
                series,
                scene_number,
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
    phrases = split_script_into_phrases(script)
    raw_scenes = manifest.get("scene", manifest.get("scenes", []))
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise ValueError("Manifest render membutuhkan array scene dari Kirana.")
    scenes = [scene if isinstance(scene, dict) else {"visual": str(scene)} for scene in raw_scenes]
    style = _load_style(style_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    voice_output_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="render-video-") as temp_name:
        workdir = Path(temp_name)
        print(f"Membuat VO Raka per frasa ({len(phrases)} segmen)...", flush=True)
        segment_files, durations = asyncio.run(_synthesize_phrases(phrases, workdir))
        print("VO per frasa selesai; menggabungkan audio.", flush=True)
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

        measured_duration = sum(durations)
        if measured_duration >= 60:
            raise RuntimeError(f"Durasi VO {measured_duration:.1f} detik; harus kurang dari 60 detik.")

        wav_path = workdir / "raka_vo.wav"
        _concat_audio(segment_files, workdir, wav_path)
        actual_duration = _audio_duration(wav_path)
        print(f"Audio gabungan berdurasi {actual_duration:.2f} detik.", flush=True)
        if actual_duration <= 0 or actual_duration >= 60:
            raise RuntimeError(f"Durasi audio gabungan {actual_duration:.1f} detik tidak valid.")
        _run_ffmpeg(
            [
                "-i", str(wav_path), "-c:a", "libmp3lame", "-b:a", "96k",
                str(voice_output_path),
            ]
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
