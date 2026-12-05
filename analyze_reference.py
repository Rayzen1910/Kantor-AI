import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from google import genai
from google.genai import types

from upload_youtube import download_telegram_video


STYLE_FILE = Path("style_referensi.json")
MODEL = "gemini-2.5-flash"
ANALYSIS_PROMPT = """
Analyze the uploaded reference video and describe its visual direction as a reusable,
original production guide. Do not identify or imitate any named creator. Return only
valid JSON with these fields:
{
  "nama": "short neutral style name",
  "palet": {
    "kertas": "#RRGGBB", "gelap": "#RRGGBB", "kuning": "#RRGGBB",
    "merah": "#RRGGBB", "grid": "#RRGGBB", "putih": "#RRGGBB"
  },
  "latar": "background palette, texture, grid and contrast",
  "cutout": "illustration and sticker construction, outline and shadow",
  "tipografi": "font weight, hierarchy and keyword highlight treatment",
  "animasi": "camera movement, pop-in and zoom behavior",
  "transisi": "transition types and observed transition intervals",
  "pacing": "visual rhythm and approximate scene duration",
  "badge_seri": ["WHAT IF?", "KENAPA?", "CARA KERJA", "AWAL MULA"]
}
Describe observable general traits rather than copying logos, characters, exact layouts,
or a creator's signature. Be specific enough to guide an original motion-graphic render.
"""


def required_env(name):
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Environment variable {name} wajib diatur.")
    return value


def parse_json_response(text):
    cleaned = str(text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    result = json.loads(cleaned)
    if not isinstance(result, dict):
        raise ValueError("Gemini harus mengembalikan objek JSON.")
    required = ("palet", "latar", "cutout", "tipografi", "animasi", "transisi", "pacing")
    for key in required:
        if key not in result:
            raise ValueError(f"Hasil analisis Gemini tidak memiliki field {key}.")
    if not isinstance(result["palet"], dict):
        raise ValueError("Field palet hasil analisis harus berupa objek.")
    for color in ("kertas", "gelap", "kuning", "merah", "grid", "putih"):
        value = result["palet"].get(color)
        if not isinstance(value, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
            raise ValueError(f"Warna {color} harus berupa kode #RRGGBB.")
    for key in ("latar", "cutout", "tipografi", "animasi", "transisi", "pacing"):
        if not isinstance(result[key], str) or not result[key].strip():
            raise ValueError(f"Field {key} hasil analisis harus berupa teks.")
    badges = result.get("badge_seri", ["WHAT IF?", "KENAPA?", "CARA KERJA", "AWAL MULA"])
    if not isinstance(badges, list) or not all(isinstance(item, str) for item in badges):
        raise ValueError("badge_seri harus berupa array teks.")
    result["badge_seri"] = badges
    result["sumber"] = "video referensi Telegram"
    result["dianalisis_pada"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return result


def telegram_send_message(token, chat_id, text):
    import requests

    response = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data={"chat_id": chat_id, "text": text[:4000]},
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram gagal mengirim laporan: {payload.get('description', 'respons tidak valid')}")


def analyze_reference(file_id):
    api_key = required_env("GEMINI_API_KEY")
    bot_token = required_env("TELEGRAM_BOT_TOKEN")
    chat_id = required_env("TELEGRAM_CHAT_ID")
    client = genai.Client(api_key=api_key)
    uploaded = None
    local_video = None
    try:
        local_video = download_telegram_video(file_id, bot_token)
        uploaded = client.files.upload(file=local_video)
        deadline = time.monotonic() + 300
        while getattr(uploaded, "state", None) and uploaded.state.name == "PROCESSING":
            if time.monotonic() >= deadline:
                raise TimeoutError("Gemini File API masih memproses video setelah 5 menit.")
            time.sleep(3)
            uploaded = client.files.get(name=uploaded.name)
        state_name = getattr(getattr(uploaded, "state", None), "name", "ACTIVE")
        if state_name not in {"ACTIVE", ""}:
            raise RuntimeError(f"Gemini File API gagal memproses video (state: {state_name}).")

        response = client.models.generate_content(
            model=MODEL,
            contents=[uploaded, ANALYSIS_PROMPT],
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        style = parse_json_response(response.text)
        with STYLE_FILE.open("w", encoding="utf-8") as file:
            json.dump(style, file, ensure_ascii=False, indent=2)
            file.write("\n")

        palette = style["palet"]
        report = (
            "✅ DNA visual referensi berhasil dianalisis dan disimpan.\n"
            f"Nama: {style.get('nama', 'Cutout Motion Explainer')}\n"
            f"Palet: kertas {palette['kertas']}, gelap {palette['gelap']}, "
            f"kuning {palette['kuning']}, merah {palette['merah']}\n"
            f"Ilustrasi: {style['cutout'][:500]}\n"
            f"Tipografi: {style['tipografi'][:400]}\n"
            f"Animasi: {style['animasi'][:400]}\n"
            f"Transisi: {style['transisi'][:400]}\n"
            f"Pacing: {style['pacing'][:400]}"
        )
        telegram_send_message(bot_token, chat_id, report)
        print("DNA visual tersimpan ke style_referensi.json.")
    finally:
        if uploaded is not None:
            try:
                client.files.delete(name=uploaded.name)
            except Exception as error:
                print(f"Peringatan: file sementara Gemini tidak terhapus: {error}")
        if local_video and os.path.exists(local_video):
            os.unlink(local_video)


def main():
    analyze_reference(required_env("REFERENCE_FILE_ID"))


if __name__ == "__main__":
    main()
