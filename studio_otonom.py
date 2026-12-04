import os
import sys
import json
import time
import asyncio
import subprocess
import requests
import edge_tts
from PIL import Image, ImageDraw, ImageFont
from moviepy.editor import ImageClip, AudioFileClip, CompositeVideoClip, concatenate_videoclips
from google import genai
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = str(os.environ["TELEGRAM_CHAT_ID"]).strip()

client = genai.Client(api_key=GEMINI_API_KEY)
HISTORY_FILE = "riwayat_topik.txt"
DRAFT_FILE = "draft_konten.json"
OFFSET_FILE = "telegram_offset.txt"
SKILL_DIR = os.path.join("skills", "motion-graphic-by-dmvtkn")


def baca_file_aman(path, default=""):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    return default


def muat_skill_render():
    skill_md = baca_file_aman(os.path.join(SKILL_DIR, "SKILL.md"))
    gaya_md = baca_file_aman(os.path.join(SKILL_DIR, "references", "gaya-visual.md"))
    render_md = baca_file_aman(os.path.join(SKILL_DIR, "references", "render.md"))
    return f"=== SKILL ===\n{skill_md}\n=== GAYA ===\n{gaya_md}\n=== RENDER ===\n{render_md}"


def baca_riwayat():
    isi = baca_file_aman(HISTORY_FILE)
    return [line.strip() for line in isi.splitlines() if line.strip()]


def simpan_riwayat(topik):
    with open(HISTORY_FILE, "a", encoding="utf-8") as f:
        f.write(topik + "\n")


def kirim_pesan_telegram(teks):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    requests.post(url, data={"chat_id": CHAT_ID, "text": teks}, timeout=30)


def kirim_video_telegram(video_path, caption):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendVideo"
    with open(video_path, "rb") as vid:
        resp = requests.post(
            url,
            data={"chat_id": CHAT_ID, "caption": caption[:1000]},
            files={"video": vid},
            timeout=180,
        )
        print("Telegram sendVideo:", resp.status_code)


def buat_atau_revisi_draf(panduan_skill, draf_lama=None, catatan_revisi=None):
    if draf_lama and catatan_revisi:
        prompt = f"""
        Kamu adalah tim produksi video edukasi pendek (< 60 detik).
        Perbaiki draf video berikut berdasarkan CATATAN REVISI dari bos:

        CATATAN REVISI:
        "{catatan_revisi}"

        DRAF SEBELUMNYA:
        {json.dumps(draf_lama, ensure_ascii=False, indent=2)}

        Pedoman gaya visual:
        {panduan_skill[:8000]}

        Balas HANYA JSON valid dengan struktur persis sama:
        {{
          "judul": "Judul Video",
          "deskripsi": "Deskripsi singkat untuk YouTube Shorts",
          "scenes": [
            {{
              "narasi": "Teks voice over adegan...",
              "image_prompt": "Clean flat vector motion graphic illustration, 9:16 vertical..."
            }}
          ]
        }}
        """
    else:
        riwayat = baca_riwayat()
        daftar_larangan = "\n".join(f"- {t}" for t in riwayat[-30:]) if riwayat else "Belum ada."
        prompt = f"""
        Kamu adalah tim studio konten & Divisi Render Motion Graphic (Edukasi / Explainer < 60 detik).
        Patuhi pedoman berikut:
        {panduan_skill[:10000]}

        TUGAS:
        1. Pilih 1 topik edukasi viral baru (WHAT IF?, KENAPA?, CARA KERJA, atau AWAL MULA) yang TIDAK ADA di daftar ini:
        {daftar_larangan}
        2. Tulis naskah voice over Bahasa Indonesia dengan hook kuat di kalimat pertama (total 40-50 detik, 5 adegan).
        3. Buat 'image_prompt' Bahasa Inggris (9:16 vertical) untuk tiap adegan.

        Balas HANYA JSON valid tanpa markdown:
        {{
          "judul": "Judul Video",
          "deskripsi": "Deskripsi singkat menarik untuk YouTube Shorts",
          "scenes": [
            {{
              "narasi": "Teks voice over adegan 1...",
              "image_prompt": "Clean flat vector motion graphic illustration, 9:16 vertical..."
            }}
          ]
        }}
        """

    response = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
    raw = response.text.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    return json.loads(raw)


async def buat_audio_vo(teks, output_path):
    communicate = edge_tts.Communicate(teks, voice="id-ID-ArdiNeural", rate="+6%")
    await communicate.save(output_path)


def unduh_gambar_adegan(prompt_inggris, output_path):
    url = f"https://image.pollinations.ai/prompt/{requests.utils.quote(prompt_inggris)}?width=1080&height=1920&nologo=true"
    try:
        resp = requests.get(url, timeout=60)
        if resp.status_code == 200 and len(resp.content) > 1000:
            with open(output_path, "wb") as f:
                f.write(resp.content)
            return
    except Exception:
        pass
    Image.new("RGB", (1080, 1920), color=(18, 24, 38)).save(output_path)


def buat_kartu_subtitle(teks, output_path):
    img = Image.new("RGBA", (960, 260), (15, 23, 42, 215))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 40)
    except Exception:
        font = ImageFont.load_default()

    kata = teks.split()
    baris, curr = [], ""
    for k in kata:
        if len(curr + " " + k) <= 32:
            curr = (curr + " " + k).strip()
        else:
            baris.append(curr)
            curr = k
    if curr:
        baris.append(curr)

    y_text = 35
    for b in baris[:4]:
        draw.text((480, y_text), b, fill=(255, 255, 255, 255), font=font, anchor="ma")
        y_text += 52
    img.save(output_path)


def render_video_dari_paket(paket, output_mp4="video_siap_upload.mp4"):
    os.makedirs("temp_assets", exist_ok=True)
    scenes = paket["scenes"]

    with open("temp_assets/naskah.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(s["narasi"] for s in scenes))

    for idx, scene in enumerate(scenes):
        print(f"Menyiapkan aset adegan {idx + 1}/{len(scenes)}...")
        asyncio.run(buat_audio_vo(scene["narasi"], f"temp_assets/vo_{idx:02d}.mp3"))
        unduh_gambar_adegan(scene["image_prompt"], f"temp_assets/scene_{idx:02d}.png")
        time.sleep(1.5)

    scripts_dir = os.path.join(SKILL_DIR, "scripts")
    for sh_name in ["durasi.sh", "ekspor.sh", "cek.sh"]:
        sh_path = os.path.join(scripts_dir, sh_name)
        if os.path.exists(sh_path):
            os.chmod(sh_path, 0o755)

    if os.path.exists(output_mp4):
        os.remove(output_mp4)

    if os.path.exists(os.path.join(scripts_dir, "durasi.sh")):
        subprocess.run(["bash", os.path.join(scripts_dir, "durasi.sh"), "temp_assets"])
    if os.path.exists(os.path.join(scripts_dir, "musik_latar.py")):
        subprocess.run(["python", os.path.join(scripts_dir, "musik_latar.py")])
    if os.path.exists(os.path.join(scripts_dir, "ekspor.sh")):
        subprocess.run(["bash", os.path.join(scripts_dir, "ekspor.sh"), "temp_assets", output_mp4])

    if not os.path.exists(output_mp4):
        clips = []
        for idx, scene in enumerate(scenes):
            audio_clip = AudioFileClip(f"temp_assets/vo_{idx:02d}.mp3")
            durasi = audio_clip.duration + 0.25
            sub_path = f"temp_assets/sub_{idx:02d}.png"
            buat_kartu_subtitle(scene["narasi"], sub_path)

            bg_clip = (
                ImageClip(f"temp_assets/scene_{idx:02d}.png")
                .resize((1080, 1920))
                .resize(lambda t: 1 + 0.04 * (t / max(durasi, 0.1)))
                .set_position("center")
                .set_duration(durasi)
            )
            sub_clip = ImageClip(sub_path).set_position(("center", 1420)).set_duration(durasi)
            clips.append(CompositeVideoClip([bg_clip, sub_clip], size=(1080, 1920)).set_audio(audio_clip))

        final_video = concatenate_videoclips(clips, method="compose")
        final_video.write_videofile(output_mp4, fps=30, codec="libx264", audio_codec="aac")

    return output_mp4


def upload_ke_youtube(video_path, paket):
    if not os.environ.get("YT_REFRESH_TOKEN"):
        kirim_pesan_telegram("⚠️ Secret YouTube API belum diisi di GitHub Secrets, jadi upload YouTube dilewati.")
        return None

    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    youtube = build("youtube", "v3", credentials=creds)

    judul = paket.get("judul", "Fakta Menarik Edukasi")
    deskripsi = paket.get("deskripsi", "")
    body = {
        "snippet": {
            "title": f"{judul[:88]} #Shorts",
            "description": f"{deskripsi}\n\n#Shorts #Edukasi #JadiGini",
            "categoryId": "27",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(video_path, chunksize=-1, resumable=True, mimetype="video/mp4")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = request.execute()
    video_id = response.get("id")
    return f"https://youtube.com/shorts/{video_id}" if video_id else None


def mode_produksi_baru():
    panduan = muat_skill_render()
    paket = buat_atau_revisi_draf(panduan)
    paket["status"] = "menunggu_persetujuan"

    with open(DRAFT_FILE, "w", encoding="utf-8") as f:
        json.dump(paket, f, ensure_ascii=False, indent=2)

    video_mp4 = render_video_dari_paket(paket)
    naskah = "\n".join(s["narasi"] for s in paket["scenes"])[:550]
    caption = (
        f"🎬 PREVIEW VIDEO BARU\n"
        f"Judul: {paket['judul']}\n\n"
        f"📝 Naskah:\n{naskah}\n\n"
        f"👉 Balas SETUJU untuk upload ke YouTube\n"
        f"✏️ Atau balas REVISI: [catatanmu]"
    )
    kirim_video_telegram(video_mp4, caption)


def mode_cek_balasan():
    if not os.path.exists(DRAFT_FILE):
        print("Belum ada draf video yang menunggu persetujuan.")
        return

    with open(DRAFT_FILE, "r", encoding="utf-8") as f:
        paket = json.load(f)

    if paket.get("status") != "menunggu_persetujuan":
        print("Status draf saat ini:", paket.get("status"))
        return

    last_offset = int(baca_file_aman(OFFSET_FILE, "0").strip() or "0")
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates"
    resp = requests.get(url, params={"offset": last_offset + 1, "timeout": 10}, timeout=20).json()

    updates = resp.get("result", [])
    if not updates:
        print("Belum ada pesan balasan baru di Telegram.")
        return

    perintah_terakhir = None
    max_update_id = last_offset

    for item in updates:
        uid = item["update_id"]
        if uid > max_update_id:
            max_update_id = uid
        msg = item.get("message", {})
        if str(msg.get("chat", {}).get("id")) == CHAT_ID and msg.get("text"):
            perintah_terakhir = msg["text"].strip()

    with open(OFFSET_FILE, "w", encoding="utf-8") as f:
        f.write(str(max_update_id))

    if not perintah_terakhir:
        return

    teks_upper = perintah_terakhir.upper()

    if teks_upper.startswith("SETUJU") or teks_upper in ["OK", "GAS", "UPLOAD"]:
        kirim_pesan_telegram("✅ Siap! Sedang merender final & mengunggah video ke YouTube...")
        video_mp4 = render_video_dari_paket(paket)
        yt_link = upload_ke_youtube(video_mp4, paket)
        paket["status"] = "terupload"
        with open(DRAFT_FILE, "w", encoding="utf-8") as f:
            json.dump(paket, f, ensure_ascii=False, indent=2)
        simpan_riwayat(paket["judul"])
        if yt_link:
            kirim_pesan_telegram(f"🚀 Berhasil tayang di YouTube!\nLink: {yt_link}")

    elif teks_upper.startswith("REVISI"):
        catatan = perintah_terakhir.split(":", 1)[1].strip() if ":" in perintah_terakhir else perintah_terakhir[6:].strip()
        if not catatan:
            kirim_pesan_telegram("✏️ Tulis catatan revisinya ya, contoh: REVISI: ganti judul dan kalimat pembukanya")
            return

        kirim_pesan_telegram(f"🛠️ Oke, tim AI sedang merevisi video sesuai catatan:\n\"{catatan}\"")
        panduan = muat_skill_render()
        paket_revisi = buat_atau_revisi_draf(panduan, draf_lama=paket, catatan_revisi=catatan)
        paket_revisi["status"] = "menunggu_persetujuan"

        with open(DRAFT_FILE, "w", encoding="utf-8") as f:
            json.dump(paket_revisi, f, ensure_ascii=False, indent=2)

        video_mp4 = render_video_dari_paket(paket_revisi)
        naskah = "\n".join(s["narasi"] for s in paket_revisi["scenes"])[:550]
        caption = (
            f"🔄 HASIL REVISI VIDEO\n"
            f"Judul: {paket_revisi['judul']}\n\n"
            f"📝 Naskah Baru:\n{naskah}\n\n"
            f"👉 Balas SETUJU untuk upload ke YouTube\n"
            f"✏️ Atau balas REVISI: [catatanmu]"
        )
        kirim_video_telegram(video_mp4, caption)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "produksi"
    if mode == "cek_telegram":
        mode_cek_balasan()
    else:
        mode_produksi_baru()
