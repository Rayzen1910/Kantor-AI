import os
import sys
import json
import time
import asyncio
import textwrap
import requests
import edge_tts
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from moviepy.editor import ImageClip, AudioFileClip, concatenate_videoclips
from google import genai
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# ==========================================
# KONFIGURASI ENVIRONMENT & 6 BOT TELEGRAM
# ==========================================
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
TELEGRAM_GROUP_ID = os.environ.get("TELEGRAM_GROUP_ID", "")

BOTS = {
    "nara": os.environ.get("BOT_NARA", ""),     # Produser & Koordinator
    "bima": os.environ.get("BOT_BIMA", ""),     # Riset & Penulis Naskah
    "kirana": os.environ.get("BOT_KIRANA", ""), # Voice Over & Audio
    "raka": os.environ.get("BOT_RAKA", ""),     # Desainer & Motion Graphic
    "arka": os.environ.get("BOT_ARKA", ""),     # Quality Control & Revisi
    "sora": os.environ.get("BOT_SORA", ""),     # Manajer Upload YouTube
}

YT_CLIENT_ID = os.environ.get("YT_CLIENT_ID", "")
YT_CLIENT_SECRET = os.environ.get("YT_CLIENT_SECRET", "")
YT_REFRESH_TOKEN = os.environ.get("YT_REFRESH_TOKEN", "")

SKILL_DIR = "motion-graphic-by-dmvtkn"
DRAFT_FILE = "draft_konten.json"
HISTORY_FILE = "riwayat_topik.txt"
OUTPUT_VIDEO = "final_shorts.mp4"


def kirim_pesan(bot_key, teks, reply_to=None):
    token = BOTS.get(bot_key)
    if not token or not TELEGRAM_GROUP_ID:
        print(f"[SKIP] Token {bot_key} atau GROUP_ID kosong.")
        return None
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_GROUP_ID,
        "text": teks,
        "parse_mode": "Markdown",
    }
    if reply_to:
        payload["reply_to_message_id"] = reply_to
    try:
        res = requests.post(url, json=payload, timeout=20).json()
        return res.get("result", {}).get("message_id")
    except Exception as e:
        print(f"[ERROR kirim_pesan {bot_key}]: {e}")
        return None


def kirim_video(bot_key, video_path, caption):
    token = BOTS.get(bot_key)
    if not token or not TELEGRAM_GROUP_ID:
        return None
    url = f"https://api.telegram.org/bot{token}/sendVideo"
    try:
        with open(video_path, "rb") as vid:
            res = requests.post(
                url,
                data={"chat_id": TELEGRAM_GROUP_ID, "caption": caption, "parse_mode": "Markdown"},
                files={"video": vid},
                timeout=120,
            ).json()
        return res.get("result", {}).get("message_id")
    except Exception as e:
        print(f"[ERROR kirim_video {bot_key}]: {e}")
        return None


def baca_riwayat():
    if not os.path.exists(HISTORY_FILE):
        return []
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


def simpan_riwayat(topik):
    with open(HISTORY_FILE, "a", encoding="utf-8") as f:
        f.write(topik.strip() + "\n")


def buat_naskah_gemini(catatan_revisi=None, draft_lama=None):
    client = genai.Client(api_key=GEMINI_API_KEY)
    riwayat = baca_riwayat()
    riwayat_teks = "\n".join(f"- {r}" for r in riwayat[-30:]) if riwayat else "Belum ada."

    prompt = f"""
Kamu adalah tim kreatif kanal YouTube Shorts edukasi 'Jadi Gini' (seri: WHAT IF?, KENAPA?, CARA KERJA, AWAL MULA).
Gaya bahasa santai, cerdas, engaging, langsung ke inti (hook kuat di 3 detik pertama), durasi sekitar 30-45 detik (5-6 segmen).

Topik yang SUDAH PERNAH dibahas (JANGAN diulang):
{riwayat_teks}
"""
    if catatan_revisi and draft_lama:
        prompt += f"""
Naskah sebelumnya:
{json.dumps(draft_lama, ensure_ascii=False)}

PERBAIKI naskah di atas berdasarkan catatan revisi dari Boss:
"{catatan_revisi}"
"""
    else:
        prompt += """
Buat 1 ide topik baru yang segar, unik, dan bikin penasaran untuk YouTube Shorts.
"""

    prompt += """
Keluarkan HANYA format JSON valid tanpa markdown ```json dengan struktur persis seperti ini:
{
  "seri": "KENAPA?",
  "topik": "Judul Singkat Topik",
  "judul_youtube": "Judul YouTube Shorts Menarik #shorts",
  "deskripsi_youtube": "Deskripsi singkat menarik + hashtag edukasi",
  "segmen": [
    {
      "teks_vo": "Kalimat narasi yang dibacakan voice over (natural, tanpa simbol aneh).",
      "teks_layar": "POIN UTAMA DI LAYAR (MAKS 6 KATA)",
      "warna_bg": "#111827",
      "warna_aksen": "#38BDF8"
    }
  ]
}
"""
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    raw = response.text.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1]
        if raw.endswith("```"):
            raw = raw.rsplit("```", 1)[0]
    return json.loads(raw.strip())


async def generate_tts(teks, output_mp3):
    communicate = edge_tts.Communicate(teks, voice="id-ID-ArdiNeural", rate="+8%")
    await communicate.save(output_mp3)


def buat_slide_gambar(segmen, idx, total, img_path):
    width, height = 1080, 1920
    bg_color = segmen.get("warna_bg", "#0F172A")
    accent_color = segmen.get("warna_aksen", "#38BDF8")

    img = Image.new("RGB", (width, height), color=bg_color)
    draw = ImageDraw.Draw(img)

    # Bingkai & aksen motion graphic minimalis
    draw.rectangle([50, 120, width - 50, height - 180], outline=accent_color, width=6)
    draw.rectangle([90, 180, 360, 250], fill=accent_color)

    try:
        font_badge = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 36)
        font_main = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 74)
        font_sub = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 42)
    except Exception:
        font_badge = ImageFont.load_default()
        font_main = ImageFont.load_default()
        font_sub = ImageFont.load_default()

    draw.text((115, 195), f"BAGIAN {idx + 1}/{total}", fill="#0F172A", font=font_badge)

    # Teks utama di tengah layar
    teks_layar = segmen.get("teks_layar", "").upper()
    wrapped = textwrap.fill(teks_layar, width=18)
    bbox = draw.multiline_textbbox((0, 0), wrapped, font=font_main, align="center")
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.multiline_text(
        ((width - tw) / 2, (height - th) / 2 - 80),
        wrapped,
        fill="#FFFFFF",
        font=font_main,
        align="center",
        spacing=20,
    )

    # Subtitle VO di bagian bawah
    teks_vo = segmen.get("teks_vo", "")
    wrapped_vo = textwrap.fill(teks_vo, width=36)
    bbox_vo = draw.multiline_textbbox((0, 0), wrapped_vo, font=font_sub, align="center")
    vw, vh = bbox_vo[2] - bbox_vo[0], bbox_vo[3] - bbox_vo[1]
    draw.multiline_text(
        ((width - vw) / 2, height - vh - 300),
        wrapped_vo,
        fill="#E2E8F0",
        font=font_sub,
        align="center",
        spacing=12,
    )

    img.save(img_path)


def render_video_lengkap(draft):
    clips = []
    temp_files = []
    segmen_list = draft.get("segmen", [])
    total = len(segmen_list)

    for i, seg in enumerate(segmen_list):
        mp3_path = f"temp_vo_{i}.mp3"
        img_path = f"temp_slide_{i}.png"
        temp_files.extend([mp3_path, img_path])

        asyncio.run(generate_tts(seg["teks_vo"], mp3_path))
        buat_slide_gambar(seg, i, total, img_path)

        audio_clip = AudioFileClip(mp3_path)
        durasi = audio_clip.duration + 0.25
        img_clip = ImageClip(img_path).set_duration(durasi).set_audio(audio_clip)
        clips.append(img_clip)

    final_video = concatenate_videoclips(clips, method="compose")
    final_video.write_videofile(
        OUTPUT_VIDEO,
        fps=24,
        codec="libx264",
        audio_codec="aac",
        verbose=False,
        logger=None,
    )

    for c in clips:
        c.close()
    for f in temp_files:
        if os.path.exists(f):
            os.remove(f)


def upload_ke_youtube(video_path, judul, deskripsi):
    creds = Credentials(
        token=None,
        refresh_token=YT_REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=YT_CLIENT_ID,
        client_secret=YT_CLIENT_SECRET,
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    youtube = build("youtube", "v3", credentials=creds)

    body = {
        "snippet": {
            "title": judul[:100],
            "description": deskripsi,
            "tags": ["JadiGini", "FaktaUnik", "Edukasi", "Shorts"],
            "categoryId": "27",  # Education
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(video_path, chunksize=-1, resumable=True, mimetype="video/mp4")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = request.execute()
    return f"https://youtube.com/shorts/{response['id']}"


def mode_produksi(catatan_revisi=None):
    draft_lama = None
    if catatan_revisi and os.path.exists(DRAFT_FILE):
        with open(DRAFT_FILE, "r", encoding="utf-8") as f:
            draft_lama = json.load(f)
        kirim_pesan("arka", f"🛠️ *Arka (QC):* Siap Boss! Catatan revisi diterima: _{catatan_revisi}_. Tim langsung perbaiki sekarang.")
    else:
        kirim_pesan("nara", "🎬 *Nara (Produser):* Rapat produksi dimulai! Bima, tolong siapkan ide & naskah segar hari ini.")

    time.sleep(2)
    draft = buat_naskah_gemini(catatan_revisi=catatan_revisi, draft_lama=draft_lama)
    kirim_pesan("bima", f"✍️ *Bima (Naskah):* Naskah beres! Seri *{draft['seri']}* — _{draft['topik']}_ ({len(draft['segmen'])} segmen).")

    time.sleep(2)
    kirim_pesan("kirana", "🎙️ *Kirana (VO):* Siap, aku rekam narasi & atur tempo audionya sekarang.")
    kirim_pesan("raka", "🎨 *Raka (Visual):* Oke, aku susun layout motion graphic vertikal 9:16-nya.")

    render_video_lengkap(draft)

    kirim_pesan("arka", "✅ *Arka (QC):* Audio sinkron, resolusi 1080x1920 aman. Mengirim preview ke Boss...")
    caption = (
        f"🎥 *PREVIEW VIDEO SIAP REVIEW*\n"
        f"• *Seri:* {draft['seri']}\n"
        f"• *Judul:* {draft['judul_youtube']}\n\n"
        f"Balas **`SETUJU`** untuk langsung upload ke YouTube, atau balas **`REVISI: [catatanmu]`** jika ingin diubah."
    )
    msg_id = kirim_video("nara", OUTPUT_VIDEO, caption)

    draft["status"] = "menunggu_persetujuan"
    draft["preview_msg_id"] = msg_id
    with open(DRAFT_FILE, "w", encoding="utf-8") as f:
        json.dump(draft, f, ensure_ascii=False, indent=2)

    if not catatan_revisi:
        simpan_riwayat(draft["topik"])


def cek_balasan_telegram():
    if not os.path.exists(DRAFT_FILE):
        print("Belum ada draft_konten.json.")
        return

    with open(DRAFT_FILE, "r", encoding="utf-8") as f:
        draft = json.load(f)

    if draft.get("status") != "menunggu_persetujuan":
        print("Tidak ada video yang menunggu persetujuan.")
        return

    token_nara = BOTS.get("nara")
    last_update_id = draft.get("last_update_id", 0)
    url = f"https://api.telegram.org/bot{token_nara}/getUpdates?offset={last_update_id + 1}"

    try:
        res = requests.get(url, timeout=20).json()
    except Exception as e:
        print(f"Gagal cek Telegram: {e}")
        return

    updates = res.get("result", [])
    if not updates:
        print("Belum ada balasan baru di grup.")
        return

    keputusan = None
    catatan_revisi = None
    max_uid = last_update_id

    for upd in updates:
        uid = upd.get("update_id", 0)
        if uid > max_uid:
            max_uid = uid
        msg = upd.get("message", {})
        if str(msg.get("chat", {}).get("id")) != str(TELEGRAM_GROUP_ID):
            continue
        if msg.get("from", {}).get("is_bot"):
            continue

        teks = msg.get("text", "").strip()
        teks_upper = teks.upper()

        if teks_upper == "SETUJU":
            keputusan = "SETUJU"
        elif teks_upper.startswith("REVISI"):
            keputusan = "REVISI"
            catatan_revisi = teks.split(":", 1)[1].strip() if ":" in teks else teks[6:].strip()

    draft["last_update_id"] = max_uid

    if keputusan == "SETUJU":
        kirim_pesan("sora", "🚀 *Sora (Upload):* Perintah `SETUJU` diterima! Merender ulang & mengunggah video ke YouTube sekarang...")
        if not os.path.exists(OUTPUT_VIDEO):
            render_video_lengkap(draft)
        link_yt = upload_ke_youtube(OUTPUT_VIDEO, draft["judul_youtube"], draft["deskripsi_youtube"])
        kirim_pesan("sora", f"🎉 *UPLOAD BERHASIL!*\nVideo sudah tayang di YouTube:\n{link_yt}")
        draft["status"] = "selesai"
        with open(DRAFT_FILE, "w", encoding="utf-8") as f:
            json.dump(draft, f, ensure_ascii=False, indent=2)

    elif keputusan == "REVISI":
        with open(DRAFT_FILE, "w", encoding="utf-8") as f:
            json.dump(draft, f, ensure_ascii=False, indent=2)
        mode_produksi(catatan_revisi=catatan_revisi or "Perbaiki agar lebih menarik dan jelas.")
    else:
        with open(DRAFT_FILE, "w", encoding="utf-8") as f:
            json.dump(draft, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "cek_telegram":
        cek_balasan_telegram()
    else:
        mode_produksi()
