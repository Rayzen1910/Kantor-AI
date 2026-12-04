import base64
from datetime import datetime, timedelta, timezone
import json
import os
import re
import sys
import time
import wave
import requests

# ================= KONFIGURASI =================
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

TEXT_MODEL = "gemini-3-flash-preview"
TTS_MODEL = "gemini-2.5-flash-preview-tts"
MAX_DAILY_VIDEOS = 2

WIB = timezone(timedelta(hours=7))
QUOTA_FILE = "kuota_harian.json"
HISTORY_FILE = "riwayat_topik.json"
OUTPUT_DIR = "output"
# ===============================================


def today_wib() -> str:
    return datetime.now(WIB).strftime("%Y-%m-%d")


def send_telegram_text(text: str) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("[Telegram Skip]", text)
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        requests.post(
            url,
            json={"chat_id": TELEGRAM_CHAT_ID, "text": text[:4000]},
            timeout=30,
        )
    except Exception as e:
        print("Gagal kirim pesan Telegram:", e)


def send_telegram_file(file_path: str, caption: str = "", as_audio: bool = False) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID or not os.path.exists(file_path):
        return
    endpoint = "sendAudio" if as_audio else "sendDocument"
    field_name = "audio" if as_audio else "document"
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{endpoint}"
    try:
        with open(file_path, "rb") as f:
            requests.post(
                url,
                data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption[:1000]},
                files={field_name: f},
                timeout=60,
            )
    except Exception as e:
        print(f"Gagal kirim file {file_path} ke Telegram:", e)


def load_json(path: str, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def save_json(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def check_and_increment_quota():
    today = today_wib()
    quota = load_json(QUOTA_FILE, {"date": today, "count": 0})
    if quota.get("date") != today:
        quota = {"date": today, "count": 0}

    if quota["count"] >= MAX_DAILY_VIDEOS:
        return False, quota["count"]

    quota["count"] += 1
    save_json(QUOTA_FILE, quota)
    return True, quota["count"]


def refund_quota() -> None:
    today = today_wib()
    quota = load_json(QUOTA_FILE, {"date": today, "count": 0})
    if quota.get("date") == today and quota["count"] > 0:
        quota["count"] -= 1
        save_json(QUOTA_FILE, quota)


def call_gemini_text(prompt: str, system_instruction: str = "") -> str:
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY belum diatur di GitHub Secrets.")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{TEXT_MODEL}:generateContent?key={GEMINI_API_KEY}"
    payload = {"contents": [{"parts": [{"text": prompt}]}]}
    if system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}

    for attempt in range(4):
        try:
            res = requests.post(url, json=payload, timeout=60)
            res.raise_for_status()
            data = res.json()
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            return text.strip()
        except Exception as e:
            if attempt == 3:
                raise RuntimeError(f"Gemini API gagal: {e}")
            time.sleep(2 ** attempt)
    return ""


def generate_raka_vo_wav(script_text: str, out_wav_path: str) -> bool:
    """Membuat file audio VO (.wav) menggunakan Gemini TTS."""
    clean_text = re.sub(r"\[[^\]]*\]", "", script_text).strip()
    if not clean_text:
        return False

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{TTS_MODEL}:generateContent?key={GEMINI_API_KEY}"
    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "text": (
                            "Bacakan naskah Bahasa Indonesia berikut dengan suara kreator edukasi "
                            "muda yang hangat, jelas, natural, dan bertempo pas untuk YouTube Shorts:\n\n"
                            f"{clean_text}"
                        )
                    }
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.25,
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": "Puck"}
                }
            },
        },
    }

    try:
        res = requests.post(url, json=payload, timeout=90)
        res.raise_for_status()
        data = res.json()
        parts = data["candidates"][0]["content"]["parts"]
        b64_data = next(
            (p["inlineData"]["data"] for p in parts if "inlineData" in p and p["inlineData"].get("data")),
            None,
        )
        if not b64_data:
            return False

        pcm_bytes = base64.b64decode(b64_data)
        with wave.open(out_wav_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(pcm_bytes)
        return True
    except Exception as e:
        print("Gagal membuat audio VO Gemini TTS:", e)
        return False


def main():
    requested_topic = " ".join(sys.argv[1:]).strip() if len(sys.argv) > 1 else ""

    allowed, used_count = check_and_increment_quota()
    if not allowed:
        send_telegram_text(
            f"🛑 Kuota harian sudah penuh ({used_count}/{MAX_DAILY_VIDEOS} video hari ini). "
            "Reset otomatis besok pukul 00:00 WIB."
        )
        return

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    history = load_json(HISTORY_FILE, [])
    forbidden = ", ".join(history[-30:]) if history else "Belum ada"

    try:
        send_telegram_text(
            f"⚙️ Tim 8 divisi 'Jadi Gini' mulai bekerja (Kuota hari ini: {used_count}/{MAX_DAILY_VIDEOS})..."
        )

        # 1. NARA — Riset Topik Viral (< 60 detik)
        if requested_topic:
            nara_out = call_gemini_text(
                f"Kembangkan topik pilihan operator berikut menjadi konsep video edukasi pendek (<60 detik) "
                f"untuk channel 'Jadi Gini' (seri WHAT IF?, KENAPA?, CARA KERJA, atau AWAL MULA):\n"
                f"Topik: {requested_topic}\nBerikan: 1. Seri & Judul Hook, 2. Alasan Menarik, 3. 3 Fakta Kunci.",
                "Kamu adalah Nara, Pencari Ide & Riset Video Viral untuk channel Jadi Gini.",
            )
        else:
            nara_out = call_gemini_text(
                f"Tentukan 1 topik video edukasi/explainer viral baru untuk channel 'Jadi Gini' (<60 detik, "
                f"seri WHAT IF?, KENAPA?, CARA KERJA, atau AWAL MULA). Hindari topik ini: [{forbidden}].\n"
                "Berikan: 1. Seri & Judul Hook, 2. Alasan Menarik, 3. 3 Fakta Kunci.",
                "Kamu adalah Nara, Pencari Ide & Riset Video Viral untuk channel Jadi Gini.",
            )

        topic_title = re.sub(r"^#+\s*|Judul:\s*", "", nara_out.splitlines()[0], flags=re.I).strip()[:80]

        # 2. BIMA — Naskah VO (< 60 detik)
        bima_out = call_gemini_text(
            f"Berdasarkan riset Nara:\n{nara_out}\n\n"
            "Tulis naskah voice over Bahasa Indonesia durasi 40–55 detik (95–120 kata) untuk 'Jadi Gini'. "
            "Langsung hook kuat di kalimat pertama, mengalir, dan tutup dengan kesimpulan singkat.",
            "Kamu adalah Bima, Scriptwriter channel Jadi Gini.",
        )

        # 3. KIRANA — Referensi Visual & Motion Graphic
        kirana_out = call_gemini_text(
            f"Dari naskah berikut:\n{bima_out}\n\n"
            "Pecah menjadi 5 scene motion graphic cutout vertikal (9:16) gaya 'Jadi Gini' "
            "(Warm Cream #F3DFC1 dengan grid tipis #DFD0B6, Dark Charcoal #1E1F24 untuk penekanan, "
            "aksen Amber #FFC107). Sertakan estimasi detik, gerakan objek, dan teks layar singkat.",
            "Kamu adalah Kirana, Art Director & Pembuat Referensi Video Jadi Gini.",
        )

        # 4. RAKA — Panduan & File Audio VO
        raka_out = call_gemini_text(
            f"Rapikan naskah berikut menjadi skrip siap baca VO (tambahkan penanda [JEDA] dan [TEKANAN]):\n{bima_out}",
            "Kamu adalah Raka, Voice Over Talent & Audio Director.",
        )
        vo_wav_path = os.path.join(OUTPUT_DIR, "vo_raka.wav")
        vo_created = generate_raka_vo_wav(bima_out, vo_wav_path)

        # 5. ARKA — Spesifikasi Timeline & QC
        arka_out = call_gemini_text(
            f"Susun spesifikasi timeline motion graphic 1080x1920 (9:16, <60 detik) & checklist QC "
            f"untuk disusun lanjut di Claude (mengacu pada motion-graphic-by-dmvtkn.zip):\n{kirana_out}",
            "Kamu adalah Arka, Lead Motion Graphic Spec & Quality Control.",
        )

        # 6. DIRA — Caption, Deskripsi & Hashtag
        dira_out = call_gemini_text(
            f"Buat caption Shorts singkat, deskripsi SEO ringkas, dan 5 hashtag relevan untuk topik "
            f"'{topic_title}' di channel YouTube Shorts 'Jadi Gini'.",
            "Kamu adalah Dira, Spesialis Caption, Deskripsi & Hashtag Jadi Gini.",
        )

        # 7. TARI — Balasan Komentar
        tari_out = call_gemini_text(
            f"Buat 1 komentar pin pemancing diskusi + 3 draf balasan komentar penonton yang ramah "
            f"untuk topik '{topic_title}' di channel 'Jadi Gini'.",
            "Kamu adalah Tari, Spesialis Balasan Komentar Penonton Jadi Gini.",
        )

        # 8. SORA — Ringkasan Upload & Paket Claude
        sora_out = call_gemini_text(
            f"Buat ringkasan kesiapan upload & catatan singkat untuk video '{topic_title}' (<60 detik).",
            "Kamu adalah Sora, Manajer Upload & Paket Produksi Jadi Gini.",
        )

        # Master Prompt Siap Pakai untuk Claude
        claude_prompt = (
            "Kamu adalah Motion Graphic & Video Assembly Director untuk channel YouTube Shorts 'Jadi Gini'.\n"
            "Gunakan paket skill & referensi dari `motion-graphic-by-dmvtkn.zip` (SKILL.md, "
            "references/gaya-visual.md, references/render.md, serta scripts/musik_latar.py, cek.sh, "
            "ekspor.sh, durasi.sh) bersama file audio VO `vo_raka.wav` yang dilampirkan.\n\n"
            "IDENTITAS VISUAL VIDEO:\n"
            "- Warm Cream (#F3DFC1) + grid tipis (#DFD0B6), Dark Charcoal (#1E1F24) untuk plot twist, "
            "aksen Amber (#FFC107 / #FF8F00), cutout ber-outline putih dinamis, teks layar 2-4 kata.\n\n"
            f"TOPIK: {topic_title}\n\n"
            f"=== NASKAH (BIMA) ===\n{bima_out}\n\n"
            f"=== REFERENSI VISUAL (KIRANA) ===\n{kirana_out}\n\n"
            f"=== PANDUAN VO (RAKA) ===\n{raka_out}\n\n"
            f"=== SPEC TIMELINE & QC (ARKA) ===\n{arka_out}\n"
        )

        packet_path = os.path.join(OUTPUT_DIR, "paket_jadi_gini_claude.txt")
        full_packet = (
            f"=== PAKET PRODUKSI OTONOM — JADI GINI ===\n"
            f"Topik: {topic_title}\n"
            f"Waktu: {datetime.now(WIB).strftime('%Y-%m-%d %H:%M WIB')}\n"
            f"Kuota Terpakai: {used_count}/{MAX_DAILY_VIDEOS}\n"
            f"===========================================\n\n"
            f"[1. NARA — IDE VIRAL]\n{nara_out}\n\n"
            f"[2. BIMA — NASKAH]\n{bima_out}\n\n"
            f"[3. KIRANA — REFERENSI VISUAL]\n{kirana_out}\n\n"
            f"[4. RAKA — VOICE OVER]\n{raka_out}\n\n"
            f"[5. ARKA — SPEC & QC]\n{arka_out}\n\n"
            f"[6. SORA — UPLOAD]\n{sora_out}\n\n"
            f"[7. DIRA — METADATA]\n{dira_out}\n\n"
            f"[8. TARI — KOMENTAR]\n{tari_out}\n\n"
            f"===========================================\n"
            f"=== MASTER PROMPT CLAUDE (SIAP TEMPEL) ===\n"
            f"===========================================\n\n"
            f"{claude_prompt}"
        )
        with open(packet_path, "w", encoding="utf-8") as f:
            f.write(full_packet)

        if topic_title and topic_title not in history:
            history.append(topic_title)
            save_json(HISTORY_FILE, history[-100:])

        # Kirim ke Telegram
        send_telegram_text(
            f"✅ Selesai! ({used_count}/{MAX_DAILY_VIDEOS} hari ini)\n"
            f"🎬 Topik: {topic_title}\n\n"
            f"{dira_out}\n\n"
            "📦 File paket naskah/prompt Claude dan audio VO dikirim di bawah ini. "
            "Lampirkan bersama `motion-graphic-by-dmvtkn.zip` ke Claude."
        )
        send_telegram_file(packet_path, caption=f"Paket Claude — {topic_title}", as_audio=False)
        if vo_created:
            send_telegram_file(vo_wav_path, caption=f"VO Raka — {topic_title}", as_audio=True)

    except Exception as e:
        refund_quota()
        send_telegram_text(f"❌ Produksi gagal (kuota dikembalikan): {e}")
        raise


if __name__ == "__main__":
    main()
