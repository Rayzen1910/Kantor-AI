import base64
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from google import genai
from google.genai import types


VOICE_DIR = Path("assets")
VOICE_CONFIG_FILE = Path("config/voice_settings.json")
MODEL = "gemini-2.5-flash"
MAX_AUDIO_BYTES = 20 * 1024 * 1024
ALLOWED_AUDIO_EXTENSIONS = {".ogg", ".oga", ".mp3", ".wav", ".m4a", ".aac", ".flac"}
WIB = timezone(timedelta(hours=7))

VOICE_ANALYSIS_PROMPT = """
Dengarkan sampel audio/voice note ini dan ekstrak karakteristik gaya bicara untuk voice-over kreator edukasi Indonesia.
Kembalikan HANYA JSON valid dengan field berikut:
{
  "gaya_bicara": "ringkasan karakter bicara (misal: hangat, antusias, conversational)",
  "kecepatan": "lambat | sedang | agak cepat | cepat",
  "intonasi": "deskripsi naik-turun nada dan penekanan kalimat",
  "jeda": "pola jeda napas dan pemenggalan frasa",
  "energi": "tenang | energik | tegas | ekspresif",
  "rate_edge_tts": "+2%",
  "pitch_edge_tts": "+0Hz",
  "catatan_gaya": "instruksi singkat untuk mengarahkan TTS agar mendekati gaya bicara sampel ini"
}
Pastikan rate_edge_tts dalam format seperti "+4%" atau "-5%" dan pitch_edge_tts dalam format seperti "+0Hz" atau "+2Hz".
"""


def required_env(name):
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Environment variable {name} wajib diatur.")
    return value


def telegram_send_message(token, chat_id, text):
    response = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data={"chat_id": chat_id, "text": text[:4000]},
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(
            f"Telegram gagal mengirim laporan: {payload.get('description', 'respons tidak valid')}"
        )


def record_office_event(message, increment_error=False):
    token = os.getenv("GITHUB_TOKEN", "").strip()
    repository = os.getenv("GITHUB_REPOSITORY", "").strip()
    if not token or not repository:
        return
    branch = os.getenv("GITHUB_REF_NAME", "main").strip() or "main"
    url = f"https://api.github.com/repos/{repository}/contents/status_kantor.json"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    today = datetime.now(WIB).date().isoformat()
    timestamp = datetime.now(WIB).isoformat(timespec="seconds")
    for attempt in range(6):
        response = requests.get(url, headers=headers, params={"ref": branch}, timeout=30)
        if response.status_code == 404:
            status = {"logs": [], "statistik": {"tanggal": today, "error": 0}}
            sha = None
        else:
            response.raise_for_status()
            remote = response.json()
            sha = remote["sha"]
            status = json.loads(
                base64.b64decode(re.sub(r"\s", "", remote["content"])).decode("utf-8")
            )
        if not isinstance(status, dict):
            raise ValueError("status_kantor.json harus berisi objek JSON.")
        statistics = status.setdefault("statistik", {})
        if statistics.get("tanggal") != today:
            statistics["tanggal"] = today
            statistics["error"] = 0
        if increment_error:
            statistics["error"] = int(statistics.get("error", 0)) + 1
        status["updated_at"] = timestamp
        logs = status.setdefault("logs", [])
        logs.append({"waktu": timestamp, "agen": "Raka", "pesan": message[:300]})
        status["logs"] = logs[-30:]
        content = json.dumps(status, ensure_ascii=False, indent=2).encode("utf-8")
        payload = {
            "message": "chore: update voice reference status",
            "content": base64.b64encode(content).decode("ascii"),
            "branch": branch,
        }
        if sha:
            payload["sha"] = sha
        saved = requests.put(url, headers=headers, json=payload, timeout=30)
        if saved.status_code in (409, 422) and attempt < 5:
            time.sleep(0.25 * (attempt + 1))
            continue
        saved.raise_for_status()
        return


def download_telegram_audio(file_id, bot_token, target_dir=None):
    target_dir = Path(target_dir) if target_dir is not None else VOICE_DIR
    meta_resp = requests.get(
        f"https://api.telegram.org/bot{bot_token}/getFile",
        params={"file_id": file_id},
        timeout=30,
    )
    meta_resp.raise_for_status()
    meta = meta_resp.json()
    if not meta.get("ok") or not meta.get("result", {}).get("file_path"):
        raise RuntimeError("Telegram getFile gagal mengambil path audio.")
    file_path = meta["result"]["file_path"]
    ext = Path(file_path).suffix.lower() or ".ogg"
    if ext not in ALLOWED_AUDIO_EXTENSIONS:
        ext = ".ogg"

    target_dir.mkdir(parents=True, exist_ok=True)
    for old_sample in target_dir.glob("voice_sample.*"):
        old_sample.unlink(missing_ok=True)

    raw_output_path = target_dir / f"voice_sample{ext}"
    download_url = f"https://api.telegram.org/file/bot{bot_token}/{file_path}"
    total = 0
    with requests.get(download_url, stream=True, timeout=60) as stream:
        stream.raise_for_status()
        with raw_output_path.open("wb") as file:
            for chunk in stream.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_AUDIO_BYTES:
                    raise ValueError("Ukuran audio sampel melebihi batas 20 MB.")
                file.write(chunk)
    if total == 0:
        raise RuntimeError("File audio sampel dari Telegram kosong.")

    mp3_path = target_dir / "voice_sample.mp3"
    if ext != ".mp3":
        import shutil
        import subprocess
        if shutil.which("ffmpeg"):
            try:
                subprocess.run(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(raw_output_path), "-codec:a", "libmp3lame", "-b:a", "128k", str(mp3_path)],
                    check=True,
                )
                raw_output_path.unlink(missing_ok=True)
                return mp3_path
            except Exception as error:
                print(f"Konversi audio ke MP3 dilewati ({error}); memakai file asli {raw_output_path.name}.")
    return raw_output_path


def _normalize_rate(value):
    text = str(value or "").strip()
    if re.fullmatch(r"[+-]?\d{1,2}%", text):
        return text if text.startswith(("+", "-")) else f"+{text}"
    return "+2%"


def _normalize_pitch(value):
    text = str(value or "").strip()
    if re.fullmatch(r"[+-]?\d{1,2}Hz", text):
        return text if text.startswith(("+", "-")) else f"+{text}"
    return "+0Hz"


def analyze_voice_sample(audio_path, api_key):
    defaults = {
        "gaya_bicara": "Hangat, jelas, dan mengalir seperti pencerita edukasi.",
        "kecepatan": "sedang",
        "intonasi": "Naik pada hook, stabil informatif di isi, tegas di penutup.",
        "jeda": "Jeda napas natural antar kalimat tanpa memotong alur.",
        "energi": "ekspresif",
        "rate_edge_tts": "+2%",
        "pitch_edge_tts": "+0Hz",
        "catatan_gaya": "Baca sebagai satu paragraf utuh yang natural dan konsisten.",
    }
    if not api_key:
        return defaults

    client = genai.Client(api_key=api_key)
    uploaded = None
    try:
        uploaded = client.files.upload(file=str(audio_path))
        deadline = time.monotonic() + 120
        while getattr(uploaded, "state", None) and uploaded.state.name == "PROCESSING":
            if time.monotonic() >= deadline:
                raise TimeoutError("Gemini File API timeout memproses sampel suara.")
            time.sleep(2)
            uploaded = client.files.get(name=uploaded.name)
        response = client.models.generate_content(
            model=MODEL,
            contents=[uploaded, VOICE_ANALYSIS_PROMPT],
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(response.text or "").strip(), flags=re.I)
        parsed = json.loads(cleaned)
        if not isinstance(parsed, dict):
            return defaults
        for key in ("gaya_bicara", "kecepatan", "intonasi", "jeda", "energi", "catatan_gaya"):
            val = parsed.get(key)
            if isinstance(val, str) and val.strip():
                defaults[key] = val.strip()[:400]
        defaults["rate_edge_tts"] = _normalize_rate(parsed.get("rate_edge_tts"))
        defaults["pitch_edge_tts"] = _normalize_pitch(parsed.get("pitch_edge_tts"))
        return defaults
    except Exception as error:
        print(f"Analisis Gemini untuk sampel suara dilewati ({error}); memakai profil default.")
        return defaults
    finally:
        if uploaded is not None:
            try:
                client.files.delete(name=uploaded.name)
            except Exception:
                pass


def save_voice_reference(file_id, api_key="", bot_token="", chat_id=""):
    bot_token = (
        bot_token
        or os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        or os.getenv("TELEGRAM_BOT_TOKEN_NARA", "").strip()
        or os.getenv("BOT_NARA", "").strip()
    )
    if not bot_token:
        raise RuntimeError("Environment variable TELEGRAM_BOT_TOKEN / BOT_NARA wajib diatur.")
    chat_id = chat_id or required_env("TELEGRAM_CHAT_ID")
    api_key = api_key or os.getenv("GEMINI_API_KEY", "").strip()

    record_office_event("Menyimpan dan menganalisis sampel suara VO Raka.")
    try:
        audio_path = download_telegram_audio(file_id, bot_token)
        style = analyze_voice_sample(audio_path, api_key)
        config = {
            "active": True,
            "nama_sampel": audio_path.name,
            "file_name": audio_path.name,
            "sample_path": audio_path.as_posix(),
            "updated_at": datetime.now(WIB).isoformat(timespec="seconds"),
            **style,
        }
        VOICE_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with VOICE_CONFIG_FILE.open("w", encoding="utf-8") as file:
            json.dump(config, file, ensure_ascii=False, indent=2)
            file.write("\n")

        report = (
            "✅ Sampel suara VO Raka berhasil disimpan.\n"
            f"File: {config['sample_path']}\n"
            f"Gaya bicara: {config['gaya_bicara']}\n"
            f"Kecepatan / Energi: {config['kecepatan']} / {config['energi']}\n"
            f"Parameter fallback Edge TTS: rate {config['rate_edge_tts']}, pitch {config['pitch_edge_tts']}"
        )
        telegram_send_message(bot_token, chat_id, report)
        record_office_event("Sampel suara VO Raka berhasil diperbarui.")
        return config
    except Exception as error:
        try:
            record_office_event(f"Gagal memproses sampel suara: {str(error)[:200]}", increment_error=True)
        except Exception:
            pass
        try:
            telegram_send_message(bot_token, chat_id, f"❌ Gagal menyimpan sampel suara: {error}")
        except Exception:
            pass
        raise


def main():
    file_id = required_env("VOICE_FILE_ID")
    save_voice_reference(file_id)


if __name__ == "__main__":
    main()
