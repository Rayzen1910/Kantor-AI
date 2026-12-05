import base64
import json
import os
import re
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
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
WIB = timezone(timedelta(hours=7))


def record_office_event(message, increment_error=False):
    token = required_env("GITHUB_TOKEN")
    repository = required_env("GITHUB_REPOSITORY")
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
        response = requests.get(
            url, headers=headers, params={"ref": branch}, timeout=30
        )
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
        logs.append({"waktu": timestamp, "agen": "Sistem", "pesan": message[:300]})
        status["logs"] = logs[-30:]
        content = json.dumps(status, ensure_ascii=False, indent=2).encode("utf-8")
        payload = {
            "message": "chore: update reference analysis status",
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
    raise RuntimeError("Gagal menyimpan aktivitas analisis referensi ke status kantor.")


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
    record_office_event("Analisis video referensi dimulai.")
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
        record_office_event("Analisis DNA video referensi selesai.")
        print("DNA visual tersimpan ke style_referensi.json.")
    except Exception as error:
        try:
            record_office_event(
                f"Analisis video referensi gagal: {str(error)[:200]}",
                increment_error=True,
            )
        except Exception as status_error:
            print(f"Gagal memperbarui log status referensi: {status_error}")
        raise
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
