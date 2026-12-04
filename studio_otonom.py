import os
import re
import sys
import json
import time
import wave
import asyncio
import textwrap
import subprocess
import requests
import edge_tts
from PIL import Image, ImageDraw, ImageFont
from moviepy.editor import ImageClip, AudioFileClip, concatenate_videoclips
from google import genai
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# Setujui lisensi Coqui XTTS-v2 otomatis di environment server
os.environ["COQUI_TOS_AGREED"] = "1"

# ==========================================
# KONFIGURASI ENVIRONMENT & BOT TELEGRAM
# ==========================================
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
TELEGRAM_GROUP_ID = os.environ.get("TELEGRAM_GROUP_ID", "")

BOTS = {
    "nara": os.environ.get("BOT_NARA", ""),
    "bima": os.environ.get("BOT_BIMA", ""),
    "kirana": os.environ.get("BOT_KIRANA", ""),
    "raka": os.environ.get("BOT_RAKA", ""),
    "arka": os.environ.get("BOT_ARKA", ""),
    "sora": os.environ.get("BOT_SORA", ""),
    "dira": os.environ.get("BOT_DIRA", ""),
    "tari": os.environ.get("BOT_TARI", ""),
}

DEFAULT_CHANNEL_NAME = "Jadi Gini"
CONTENT_SERIES = ("WHAT IF?", "KENAPA?", "CARA KERJA", "AWAL MULA")
SEGMENT_BACKGROUNDS = ("#F3DFC1", "#EFE3CE", "#1E1F24")
SEGMENT_ACCENTS = ("#FFC107", "#FF8F00")
VO_STYLES = ("Promote", "Friendly", "Narration", "Podcast", "Whisper")
COMMON_PACKET_FIELDS = (
    "nama_channel", "seri", "topik", "judul_youtube", "hook", "jembatan",
    "naskah", "riset", "segmen", "arah_vo", "render_spec", "qc",
    "caption", "deskripsi_youtube", "hashtags", "draf_balasan_komentar",
    "status_upload", "status", "hasil_tim",
)
ROLE_PROMPTS = {
    "nara": "Kamu adalah Nara, Produser & Koordinator yang meriset ide edukasi viral. Pilih satu seri WHAT IF?, KENAPA?, CARA KERJA, atau AWAL MULA; hindari topik yang sudah dibuat.",
    "bima": "Kamu adalah Bima, Penulis Naskah / Scriptwriter video edukasi pendek. Tulis naskah Bahasa Indonesia yang kuat hook-nya, padat, natural, dan wajib memuat jembatan persis \"Nah, jadi gini...\".",
    "kirana": "Kamu adalah Kirana, Art Director & Referensi Visual Cutout. Pecah naskah menjadi 5-6 segmen; tiap segmen wajib punya arahan cutout berlapis, teks layar, warna palet Jadi Gini, dan teks VO tanpa mengubah naskah.",
    "raka": "Kamu adalah Raka, Voice Over & Pengarah Audio. Jaga karakter suara, tempo, jeda, dan pelafalan Indonesia tetap konsisten; prioritaskan kloning Coqui XTTS-v2 dari sampel Boss.",
    "arka": "Kamu adalah Arka, Render & Quality Control. Pastikan visual, VO, durasi di bawah 60 detik, dan spesifikasi render vertikal konsisten dengan palet Jadi Gini; berikan skor serta catatan QC.",
    "sora": "Kamu adalah Sora, Manajer Upload YouTube. Siapkan status paket upload Shorts dan jangan menerbitkan video sebelum Boss menyetujui preview dengan SETUJU.",
    "dira": "Kamu adalah Dira, Spesialis Caption, Deskripsi & Hashtag. Buat caption dan metadata YouTube berbahasa Indonesia yang akurat, ringkas, menarik, dan sesuai seri Jadi Gini.",
    "tari": "Kamu adalah Tari, Spesialis Balasan Komentar. Siapkan tiga contoh komentar dan balasan yang ramah, informatif, aman, dan tidak mengarang fakta; draf menunggu persetujuan.",
}

YT_CLIENT_ID = os.environ.get("YT_CLIENT_ID", "")
YT_CLIENT_SECRET = os.environ.get("YT_CLIENT_SECRET", "")
YT_REFRESH_TOKEN = os.environ.get("YT_REFRESH_TOKEN", "")
SKILL_DIR = "motion-graphic-by-dmvtkn"
DRAFT_FILE = "draft_konten.json"
HISTORY_FILE = "riwayat_topik.txt"
CHANNEL_FILE = "channel_info.json"
VOICE_DNA_FILE = "voice_dna.json"
VOICE_SAMPLE_CANDIDATES = ["suara_bos.mp3", "suara_bos.wav", "suara_bos.m4a", "suara_bos.ogg"]
OUTPUT_VIDEO = "final_shorts.mp4"
REPO_ROOT = os.path.dirname(os.path.abspath(__file__))

_XTTS_MODEL = None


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


# ==========================================
# 1. SINKRONISASI FULL DATA CHANNEL YOUTUBE
# ==========================================
def sinkron_channel_youtube():
    data_lama = {}
    if os.path.exists(CHANNEL_FILE):
        try:
            with open(CHANNEL_FILE, "r", encoding="utf-8") as f:
                data_lama = json.load(f)
        except Exception:
            pass

    if not YT_REFRESH_TOKEN:
        return data_lama

    try:
        creds = Credentials(
            token=None,
            refresh_token=YT_REFRESH_TOKEN,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=YT_CLIENT_ID,
            client_secret=YT_CLIENT_SECRET,
            scopes=[
                "https://www.googleapis.com/auth/youtube.upload",
                "https://www.googleapis.com/auth/youtube.readonly",
            ],
        )
        youtube = build("youtube", "v3", credentials=creds)
        res = youtube.channels().list(
            part="snippet,statistics,contentDetails,brandingSettings",
            mine=True
        ).execute()
        items = res.get("items", [])
        if not items:
            return data_lama

        ch = items[0]
        snippet = ch.get("snippet", {})
        stats = ch.get("statistics", {})
        branding = ch.get("brandingSettings", {}).get("channel", {})
        uploads_id = ch.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")

        video_terbaru = []
        if uploads_id:
            pl_res = youtube.playlistItems().list(
                part="snippet",
                playlistId=uploads_id,
                maxResults=15
            ).execute()
            for item in pl_res.get("items", []):
                v_snip = item.get("snippet", {})
                video_terbaru.append({
                    "video_id": v_snip.get("resourceId", {}).get("videoId", ""),
                    "judul": v_snip.get("title", ""),
                    "deskripsi": v_snip.get("description", "")[:220],
                    "tanggal": v_snip.get("publishedAt", "")[:10],
                })

        data_channel = {
            "channel_id": ch["id"],
            "nama": snippet.get("title", "Jadi Gini"),
            "handle": snippet.get("customUrl", "@JadiGini"),
            "deskripsi": snippet.get("description", ""),
            "kata_kunci": branding.get("keywords", ""),
            "foto": snippet.get("thumbnails", {}).get("default", {}).get("url", ""),
            "subscriber": int(stats.get("subscriberCount", 0)),
            "total_views": int(stats.get("viewCount", 0)),
            "total_video": int(stats.get("videoCount", 0)),
            "video_terbaru": video_terbaru,
            "terakhir_update": time.strftime("%Y-%m-%d %H:%M WIB"),
        }

        with open(CHANNEL_FILE, "w", encoding="utf-8") as f:
            json.dump(data_channel, f, ensure_ascii=False, indent=2)
        return data_channel
    except Exception as e:
        print(f"[INFO sinkron_channel]: {e}")
        return data_lama


def bangun_konteks_channel(data_channel):
    if not data_channel:
        return "Kanal YouTube: Jadi Gini (Edukasi Shorts: WHAT IF?, KENAPA?, CARA KERJA, AWAL MULA)."

    daftar_vid = "\n".join(
        f"  - {v['judul']} ({v['tanggal']})"
        for v in data_channel.get("video_terbaru", [])[:12]
    ) or "  - Belum ada video terdata."

    return f"""=== PROFIL RESMI CHANNEL YANG HARUS DIIKUTI SEMUA DIVISI ===
- Nama Channel : {data_channel.get('nama', 'Jadi Gini')} ({data_channel.get('handle', '')})
- Tentang Channel : {data_channel.get('deskripsi', 'Kanal edukasi fakta unik dan sains populer')}
- Kata Kunci Utama : {data_channel.get('kata_kunci', 'fakta unik, edukasi, shorts')}
- Statistik Saat Ini : {data_channel.get('subscriber', 0):,} Subscriber | {data_channel.get('total_views', 0):,} Views | {data_channel.get('total_video', 0)} Video
- Daftar Video Terbaru di Channel (sesuaikan gaya judul, topik, dan ciri khasnya, JANGAN duplikat):
{daftar_vid}
==============================================================="""


# ==========================================
# 2. RAKA COQUI XTTS-v2 VOICE CLONING (GRATIS) + DNA GAYA BICARA
# ==========================================
def cari_file_sampel_suara():
    for nama in VOICE_SAMPLE_CANDIDATES:
        sample_path = os.path.join(REPO_ROOT, nama)
        if os.path.isfile(sample_path) and os.path.getsize(sample_path) > 1024:
            return sample_path
    return None


def siapkan_wav_referensi(sample_path, ref_wav):
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", sample_path, "-vn",
            "-ac", "1", "-ar", "22050", "-t", "20",
            "-sample_fmt", "s16", "-c:a", "pcm_s16le", ref_wav,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )
    return ref_wav


def muat_model_xtts():
    global _XTTS_MODEL
    if _XTTS_MODEL is not None:
        return _XTTS_MODEL
    from TTS.api import TTS
    print("[RAKA] Memuat model Coqui XTTS-v2 untuk kloning suara gratis...")
    _XTTS_MODEL = TTS("tts_models/multilingual/multi-dataset/xtts_v2", gpu=False)
    return _XTTS_MODEL


def pecah_kalimat_pendek(teks, maks_karakter=180):
    potongan_awal = re.split(r'(?<=[.!?])\s+', teks.strip())
    hasil = []
    for p in potongan_awal:
        p = p.strip()
        if not p:
            continue
        if len(p) <= maks_karakter:
            hasil.append(p)
        else:
            kata = p.split()
            baris = ""
            for k in kata:
                if len(baris) + len(k) + 1 <= maks_karakter:
                    baris = f"{baris} {k}".strip()
                else:
                    if baris:
                        hasil.append(baris)
                    if len(k) > maks_karakter:
                        hasil.extend(
                            k[indeks:indeks + maks_karakter]
                            for indeks in range(0, len(k), maks_karakter)
                        )
                        baris = ""
                    else:
                        baris = k
            if baris:
                hasil.append(baris)
    return hasil


def analisis_gaya_bicara_bos():
    sample_path = cari_file_sampel_suara()
    dna_lama = {}
    if os.path.exists(VOICE_DNA_FILE):
        try:
            with open(VOICE_DNA_FILE, "r", encoding="utf-8") as f:
                dna_lama = json.load(f)
        except Exception:
            pass

    if not sample_path or not GEMINI_API_KEY:
        return dna_lama

    mtime = os.path.getmtime(sample_path)
    if dna_lama.get("source_file") == sample_path and dna_lama.get("mtime") == mtime:
        return dna_lama

    try:
        print(f"[RAKA] Menganalisis gaya bicara dari {sample_path}...")
        client = genai.Client(api_key=GEMINI_API_KEY)
        uploaded = client.files.upload(file=sample_path)

        prompt = """Dengarkan rekaman suara kreator ini dengan saksama. Tugasmu membedah CARA NGOMONG dan KARAKTER VOKAL kreator ini agar AI bisa menirunya persis:
1. Gaya bahasa, logat daerah/gaul, dan kata-kata ciri khas yang sering dipakai (contoh: 'nih', 'lho', 'bayangin deh', 'nah jadi gini', dll).
2. Pola kalimat & ritme jeda (apakah cepat-enerjik, santai seperti ngobrol sama teman, atau dramatis).
3. Estimasi setelan TTS Bahasa Indonesia cadangan:
   - rate_persen: angka antara "-5%" sampai "+15%"
   - pitch_hz: angka antara "-6Hz" sampai "+6Hz"
   - gaya_penulisan_vo: instruksi detail untuk penulis naskah agar kalimatnya terdengar 100% seperti orang di rekaman ini.

Keluarkan HANYA JSON valid tanpa markdown dengan format:
{
  "ringkasan_karakter": "...",
  "kosakata_khas": ["kata1", "kata2", "kata3"],
  "gaya_penulisan_vo": "...",
  "rate_persen": "+6%",
  "pitch_hz": "+0Hz"
}"""

        res = client.models.generate_content(
            model="gemini-3-flash-preview",
            contents=[uploaded, prompt],
        )
        raw = res.text.strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1].rsplit("```", 1)[0]

        dna = json.loads(raw.strip())
        dna["source_file"] = sample_path
        dna["mtime"] = mtime
        with open(VOICE_DNA_FILE, "w", encoding="utf-8") as f:
            json.dump(dna, f, ensure_ascii=False, indent=2)
        return dna
    except Exception as e:
        print(f"[INFO analisis_gaya_bicara_bos]: {e}")
        return dna_lama


def normalisasi_teks_vo(teks: str) -> str:
    pengganti = {
        r"\bAI\b": "E-Ai",
        r"\bYouTube\b": "Yutub",
        r"\bWiFi\b": "Wai-Fai",
        r"\bHP\b": "hape",
        r"\bgak\b": "nggak",
        r"%": " persen",
    }
    hasil = teks
    for pola, ganti in pengganti.items():
        hasil = re.sub(pola, ganti, hasil, flags=re.IGNORECASE)
    hasil = re.sub(r'[\"\*\(\)\[\]]', '', hasil)
    return hasil.strip()


def simpan_pcm_ke_wav(pcm_bytes, wav_path, rate=24000):
    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm_bytes)


async def generate_tts_cloned(teks, output_mp3, voice_dna=None, style_segmen="Friendly"):
    teks_bersih = normalisasi_teks_vo(teks)
    gaya_bos = (voice_dna or {}).get("gaya_penulisan_vo", "Santai, ekspresif, seperti ngobrol dengan teman")
    sample_path = cari_file_sampel_suara()

    # 1. PRIORITAS UTAMA: Coqui XTTS-v2 (Kloning pita suara asli Boss 100% gratis)
    if sample_path:
        output_stem = os.path.splitext(os.path.abspath(output_mp3))[0]
        ref_wav = f"{output_stem}_ref_bos_22k.wav"
        part_wavs = []
        list_txt = f"{output_stem}_xtts_concat.txt"
        merged_wav = f"{output_stem}_xtts_merged.wav"
        try:
            os.makedirs(os.path.dirname(output_stem), exist_ok=True)
            siapkan_wav_referensi(sample_path, ref_wav)
            tts = muat_model_xtts()
            potongan = pecah_kalimat_pendek(teks_bersih, maks_karakter=180)
            if not teks_bersih.strip() or not potongan or not potongan[0]:
                raise ValueError("Teks Voice Over kosong.")

            part_wavs = []
            for idx, kalimat in enumerate(potongan):
                p_wav = f"{output_stem}_xtts_{idx:03d}.wav"
                part_wavs.append(p_wav)
                tts.tts_to_file(
                    text=kalimat,
                    speaker_wav=ref_wav,
                    language="id",
                    file_path=p_wav,
                )

            with open(list_txt, "w", encoding="utf-8") as lf:
                for pw in part_wavs:
                    escaped_path = os.path.abspath(pw).replace("'", "'\\''")
                    lf.write(f"file '{escaped_path}'\n")

            subprocess.run(
                ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_txt, "-c", "copy", merged_wav],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )

            tempo_filter = "atempo=1.06" if style_segmen == "Promote" else ("atempo=0.96" if style_segmen == "Whisper" else "atempo=1.02")
            subprocess.run(
                ["ffmpeg", "-y", "-i", merged_wav, "-af", f"{tempo_filter},loudnorm=I=-14:TP=-1.5:LRA=11", output_mp3],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )

            print(f"[RAKA] Audio XTTS-v2 berhasil dibuat: {output_mp3}")
            return
        except Exception as e:
            print(f"[INFO Coqui XTTS-v2 fallback ke Gemini TTS]: {e}")
        finally:
            for temporary_path in [ref_wav, *part_wavs, list_txt, merged_wav]:
                if os.path.exists(temporary_path):
                    try:
                        os.remove(temporary_path)
                    except OSError as cleanup_error:
                        print(f"[INFO] Gagal membersihkan file sementara {temporary_path}: {cleanup_error}")
    else:
        print("[INFO] Sampel suara Boss tidak ditemukan; melewati XTTS-v2.")

    # 2. CADANGAN 1: Gemini Native TTS
    preset_style = {
        "Whisper": "Whisper quietly, mysterious and suspenseful tone",
        "Friendly": "Warm, friendly, natural Indonesian conversational delivery with micro-pauses",
        "Narration": "Commanding, rich vocal modulation, dramatic pauses",
        "Promote": "High energy, enthusiastic, fast-paced hook with punchy emphasis",
        "Podcast": "Calm, measured, storytelling podcast delivery",
    }
    instruksi_style = preset_style.get(style_segmen, style_segmen)

    if GEMINI_API_KEY:
        try:
            client = genai.Client(api_key=GEMINI_API_KEY)
            prompt_tts = (
                f"Bacakan teks Bahasa Indonesia berikut dengan gaya [{instruksi_style}] "
                f"dan karakter bicara [{gaya_bos}]. Jangan baca instruksinya, langsung bacakan teksnya saja:\n\n{teks_bersih}"
            )
            res = client.models.generate_content(
                model="gemini-2.5-flash-preview-tts",
                contents=prompt_tts,
                config={
                    "response_modalities": ["AUDIO"],
                    "speech_config": {
                        "voice_config": {
                            "prebuilt_voice_config": {"voice_name": "Puck"}
                        }
                    },
                },
            )
            part = res.candidates[0].content.parts[0]
            if getattr(part, "inline_data", None) and part.inline_data.data:
                output_stem = os.path.splitext(os.path.abspath(output_mp3))[0]
                raw_wav = f"{output_stem}_gemini.wav"
                try:
                    simpan_pcm_ke_wav(part.inline_data.data, raw_wav)
                    subprocess.run(
                        [
                            "ffmpeg", "-y", "-i", raw_wav,
                            "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", output_mp3,
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                        check=True,
                        text=True,
                    )
                finally:
                    if os.path.exists(raw_wav):
                        os.remove(raw_wav)
                print(f"[RAKA] Audio Gemini TTS berhasil dibuat: {output_mp3}")
                return
        except Exception as e:
            print(f"[INFO Gemini TTS fallback ke Edge-TTS]: {e}")

    # 3. CADANGAN 2: Edge-TTS terkalibrasi + EQ FFmpeg
    rate = (voice_dna or {}).get("rate_persen", "+6%")
    pitch = (voice_dna or {}).get("pitch_hz", "+0Hz")
    if style_segmen == "Promote":
        rate, pitch = "+10%", "+2Hz"
    elif style_segmen == "Whisper":
        rate, pitch = "-2%", "-2Hz"
    elif style_segmen == "Narration":
        rate, pitch = "+2%", "-1Hz"

    raw_mp3 = output_mp3.replace(".mp3", "_raw.mp3")
    communicate = edge_tts.Communicate(teks_bersih, voice="id-ID-ArdiNeural", rate=rate, pitch=pitch)
    await communicate.save(raw_mp3)

    subprocess.run(
        [
            "ffmpeg", "-y", "-i", raw_mp3,
            "-af", "highpass=f=85,equalizer=f=4800:width_type=h:width=1500:g=-3,loudnorm=I=-14:TP=-1.5:LRA=11",
            output_mp3,
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
    )
    if os.path.exists(raw_mp3):
        os.remove(raw_mp3)


def parse_model_json(raw, role_name):
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{role_name} tidak mengembalikan JSON.")
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end < start:
        raise ValueError(f"{role_name} tidak mengembalikan objek JSON.")
    try:
        parsed = json.loads(cleaned[start:end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(f"{role_name} mengembalikan JSON tidak valid: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"JSON dari {role_name} harus berupa objek.")
    return parsed


def required_text(data, field, role_name):
    value = data.get(field) if isinstance(data, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{role_name}: field '{field}' wajib berupa teks.")
    return value.strip()


def build_team_results(packet):
    def dump(value):
        return json.dumps(value, ensure_ascii=False, indent=2)

    return {
        "nara": dump({
            "seri": packet["seri"],
            "topik": packet["topik"],
            "alasan_viral": packet["riset"]["alasan_viral"],
            "poin_fakta": packet["riset"]["poin_fakta"],
        }),
        "bima": dump({
            "judul_youtube": packet["judul_youtube"],
            "hook": packet["hook"],
            "jembatan": packet["jembatan"],
            "naskah": packet["naskah"],
        }),
        "kirana": dump(packet["segmen"]),
        "raka": packet["arah_vo"],
        "arka": dump({"render_spec": packet["render_spec"], "qc": packet["qc"]}),
        "sora": packet["status_upload"],
        "dira": dump({
            "caption": packet["caption"],
            "deskripsi_youtube": packet["deskripsi_youtube"],
            "hashtags": packet["hashtags"],
        }),
        "tari": dump(packet["draf_balasan_komentar"]),
    }


def normalize_production_packet(draft, data_channel=None):
    if not isinstance(draft, dict):
        raise ValueError("Paket produksi dari Gemini harus berupa objek JSON.")

    seri = required_text(draft, "seri", "Nara")
    topik = required_text(draft, "topik", "Nara")
    if seri not in CONTENT_SERIES:
        raise ValueError(f"Nara: seri '{seri}' bukan seri resmi Jadi Gini.")

    riset_raw = draft.get("riset")
    if not isinstance(riset_raw, dict):
        raise ValueError("Nara: riset wajib berupa objek.")
    alasan_viral = required_text(riset_raw, "alasan_viral", "Nara")
    poin_fakta = riset_raw.get("poin_fakta")
    if not isinstance(poin_fakta, list) or len(poin_fakta) < 2 or any(
        not isinstance(item, str) or not item.strip() for item in poin_fakta
    ):
        raise ValueError("Nara: poin_fakta wajib berisi minimal dua fakta teks.")

    judul_youtube = required_text(draft, "judul_youtube", "Bima")
    hook = required_text(draft, "hook", "Bima")
    jembatan = required_text(draft, "jembatan", "Bima")
    script_text = required_text(draft, "naskah", "Bima")
    if jembatan != "Nah, jadi gini...":
        raise ValueError('Bima: jembatan harus persis "Nah, jadi gini...".')

    segments = draft.get("segmen")
    if not isinstance(segments, list) or not 5 <= len(segments) <= 6:
        raise ValueError("Kirana: segmen harus berjumlah 5 sampai 6.")
    normalized_segments = []
    for index, segment in enumerate(segments, start=1):
        role_name = f"Kirana segmen {index}"
        if not isinstance(segment, dict):
            raise ValueError(f"{role_name}: segmen harus berupa objek.")
        item = {
            field: required_text(segment, field, role_name)
            for field in ("style_vo", "teks_vo", "teks_layar", "visual_cutout", "warna_bg", "warna_aksen")
        }
        if item["style_vo"] not in VO_STYLES:
            raise ValueError(f"{role_name}: style_vo tidak dikenal.")
        item["warna_bg"] = item["warna_bg"].upper()
        item["warna_aksen"] = item["warna_aksen"].upper()
        if item["warna_bg"] not in SEGMENT_BACKGROUNDS:
            raise ValueError(f"{role_name}: warna latar di luar palet Jadi Gini.")
        if item["warna_aksen"] not in SEGMENT_ACCENTS:
            raise ValueError(f"{role_name}: warna aksen di luar palet Jadi Gini.")
        normalized_segments.append(item)

    naskah = " ".join(segment["teks_vo"].strip() for segment in normalized_segments)
    if "nah, jadi gini..." not in naskah.casefold():
        raise ValueError('Kirana: teks VO segmen wajib memuat "Nah, jadi gini...".')
    normalize_text = lambda text: re.sub(r"\s+", " ", text).strip().casefold()
    if hook.casefold() not in naskah.casefold() or hook.casefold() not in script_text.casefold():
        raise ValueError("Kirana/Bima: teks VO harus mempertahankan hook dari Bima.")
    if normalize_text(script_text) != normalize_text(naskah):
        raise ValueError("Kirana: gabungan teks VO segmen harus sama persis dengan naskah Bima.")

    arah_vo = required_text(draft, "arah_vo", "Raka")
    render_spec = required_text(draft, "render_spec", "Arka")
    qc_raw = draft.get("qc")
    if not isinstance(qc_raw, dict):
        raise ValueError("Arka: qc wajib berupa objek.")
    qc = {
        "status": required_text(qc_raw, "status", "Arka"),
        "skor": qc_raw.get("skor"),
        "catatan": required_text(qc_raw, "catatan", "Arka"),
    }
    if isinstance(qc["skor"], bool) or not isinstance(qc["skor"], (int, float)) or not 1 <= qc["skor"] <= 100:
        raise ValueError("Arka: skor QC harus berupa angka 1 sampai 100.")

    caption = required_text(draft, "caption", "Dira")
    deskripsi_youtube = required_text(draft, "deskripsi_youtube", "Dira")
    hashtags = draft.get("hashtags")
    if not isinstance(hashtags, list) or not 5 <= len(hashtags) <= 8 or any(
        not isinstance(tag, str) or not tag.strip().startswith("#") for tag in hashtags
    ):
        raise ValueError("Dira: hashtags wajib berisi 5 sampai 8 tag yang diawali #.")

    comments = draft.get("draf_balasan_komentar")
    if not isinstance(comments, list) or len(comments) != 3:
        raise ValueError("Tari: siapkan tepat tiga draf balasan komentar.")
    normalized_comments = []
    for index, comment in enumerate(comments, start=1):
        if not isinstance(comment, dict):
            raise ValueError(f"Tari: item komentar {index} harus berupa objek.")
        normalized_comments.append({
            "komentar": required_text(comment, "komentar", "Tari"),
            "balasan": required_text(comment, "balasan", "Tari"),
        })

    packet = {
        "nama_channel": (data_channel or {}).get("nama") or DEFAULT_CHANNEL_NAME,
        "seri": seri,
        "topik": topik,
        "judul_youtube": judul_youtube,
        "hook": hook,
        "jembatan": jembatan,
        "naskah": naskah,
        "riset": {"alasan_viral": alasan_viral, "poin_fakta": poin_fakta},
        "segmen": normalized_segments,
        "arah_vo": arah_vo,
        "render_spec": render_spec,
        "qc": qc,
        "caption": caption,
        "deskripsi_youtube": deskripsi_youtube,
        "hashtags": [tag.strip() for tag in hashtags],
        "draf_balasan_komentar": normalized_comments,
        "status_upload": required_text(draft, "status_upload", "Sora"),
        "status": "menunggu_persetujuan",
        "hasil_tim": {},
    }
    if not script_text:
        raise ValueError("Bima: naskah kosong.")
    packet["hasil_tim"] = build_team_results(packet)
    missing = [field for field in COMMON_PACKET_FIELDS if field not in packet]
    if missing:
        raise ValueError(f"Paket produksi tidak lengkap: {', '.join(missing)}.")
    return packet


# ==========================================
# 3. PEMBUATAN NASKAH & VISUAL PALET RESMI "JADI GINI"
# ==========================================
def buat_naskah_gemini(catatan_revisi=None, draft_lama=None, data_channel=None, voice_dna=None):
    client = genai.Client(api_key=GEMINI_API_KEY)
    riwayat = baca_riwayat()
    riwayat_teks = "\n".join(f"- {r}" for r in riwayat[-30:]) if riwayat else "Belum ada."
    konteks_channel = bangun_konteks_channel(data_channel)
    instruksi_peran = "\n".join(ROLE_PROMPTS.values())

    instruksi_gaya_suara = ""
    if voice_dna:
        instruksi_gaya_suara = f"""
=== DNA CARA NGOMONG BOSS (WAJIB DITIRU BIMA & RAKA) ===
- Karakter Bicara : {voice_dna.get('ringkasan_karakter', '')}
- Kosakata Khas    : {', '.join(voice_dna.get('kosakata_khas', []))}
- Aturan Naskah VO : {voice_dna.get('gaya_penulisan_vo', '')}
Gunakan bahasa lisan yang persis seperti cara Boss berbicara di atas (kalimat pendek 10-14 kata, natural, pakai koma/elipsis untuk jeda napas, BUKAN bahasa robot terjemahan).
=========================================================="""

    prompt = f"""
Kamu adalah tim produksi delapan orang untuk kanal YouTube Shorts edukasi "Jadi Gini".
Semua peran harus bekerja sesuai jobdesk; tidak ada figuran atau pekerja nonaktif.
Identitas channel: Jadi Gini. Seri resmi: {", ".join(CONTENT_SERIES)}.
Palet: Warm Cream #F3DFC1, Beige #EFE3CE, grid #DFD0B6, Dark Charcoal #1E1F24, Golden Yellow #FFC107, Amber #FF8F00.
Peran yang harus diikuti:
{instruksi_peran}
{konteks_channel}
{instruksi_gaya_suara}

Topik yang SUDAH PERNAH dibuat sistem (JANGAN diulang):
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
Buat satu topik baru yang segar. Naskah dibuka dengan hook tanpa salam, memuat persis jembatan "Nah, jadi gini...", dan terdiri dari 5-6 segmen.
"""

    prompt += """
Untuk tiap segmen, pertahankan teks VO dari naskah tanpa parafrasa. Isi arahan `visual_cutout` dengan ilustrasi cutout berlapis, subjek terisolasi, bayangan kertas halus, tanpa teks di ilustrasi. Gunakan warna_bg hanya "#F3DFC1", "#EFE3CE", atau "#1E1F24", warna_aksen hanya "#FFC107" atau "#FF8F00", dan style_vo hanya "Promote", "Friendly", "Narration", "Podcast", atau "Whisper".
Tulis caption maksimal 180 karakter, deskripsi maksimal 600 karakter, 5-8 hashtag yang diawali #, dan tepat 3 draf balasan komentar. Jangan mengarang fakta, jangan memakai brand lain, dan jangan menerbitkan komentar atau video.

Keluarkan HANYA JSON valid tanpa markdown dengan field bersama yang sama seperti paket web:
{
  "seri": "KENAPA?",
  "topik": "Judul Singkat Topik",
  "riset": {
    "alasan_viral": "Alasan topik menarik",
    "poin_fakta": ["Fakta satu", "Fakta dua", "Fakta tiga"]
  },
  "judul_youtube": "Judul Shorts menarik",
  "hook": "Kalimat hook yang muncul di awal naskah",
  "jembatan": "Nah, jadi gini...",
  "naskah": "Naskah VO lengkap, termasuk hook dan kalimat jembatan",
  "arah_vo": "Arahan karakter, intonasi, tempo, dan pelafalan untuk Raka",
  "render_spec": "Spesifikasi render vertikal 1080x1920, rasio 9:16, di bawah 60 detik",
  "qc": {
    "status": "LOLOS QC atau REVISI",
    "skor": 90,
    "catatan": "Catatan pemeriksaan Arka"
  },
  "caption": "Caption singkat",
  "deskripsi_youtube": "Deskripsi YouTube Shorts",
  "hashtags": ["#JadiGini", "#edukasi", "#shorts", "#sains", "#belajar"],
  "draf_balasan_komentar": [
    {"komentar": "Contoh komentar penonton", "balasan": "Balasan Tari"}
  ],
  "status_upload": "Paket siap; menunggu SETUJU dari Boss.",
  "segmen": [
    {
      "style_vo": "Promote",
      "teks_vo": "Potongan persis dari naskah VO",
      "teks_layar": "POIN UTAMA DI LAYAR (MAKS 4 KATA)",
      "visual_cutout": "Isolated layered cutout illustration, ...",
      "warna_bg": "#EFE3CE",
      "warna_aksen": "#FF8F00"
    }
  ]
}
"""
    response = client.models.generate_content(
        model="gemini-3-flash-preview",
        contents=prompt,
    )
    return normalize_production_packet(
        parse_model_json(response.text, "Tim Jadi Gini"),
        data_channel=data_channel,
    )


def buat_slide_gambar(segmen, idx, total, img_path, nama_channel=DEFAULT_CHANNEL_NAME):
    width, height = 1080, 1920
    bg_color = segmen.get("warna_bg", "#F3DFC1")
    accent_color = segmen.get("warna_aksen", "#FFC107")
    is_dark = bg_color.upper() == "#1E1F24"
    text_primary = "#EFE3CE" if is_dark else "#1E1F24"
    text_secondary = "#DFD0B6" if is_dark else "#514333"

    img = Image.new("RGB", (width, height), color=bg_color)
    draw = ImageDraw.Draw(img)

    # Tekstur grid kotak-kotak tipis ala @nahhjadi saat latar cream
    if not is_dark:
        for gx in range(0, width, 60):
            draw.line([(gx, 0), (gx, height)], fill="#DFD0B6", width=2)
        for gy in range(0, height, 60):
            draw.line([(0, gy), (width, gy)], fill="#DFD0B6", width=2)

    draw.rectangle([50, 120, width - 50, height - 180], outline=accent_color, width=8)
    draw.rectangle([90, 180, 440, 255], fill=accent_color)

    try:
        font_badge = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 34)
        font_main = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 76)
        font_sub = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 44)
    except Exception:
        font_badge = ImageFont.load_default()
        font_main = ImageFont.load_default()
        font_sub = ImageFont.load_default()

    draw.text((115, 196), f"{nama_channel.upper()} • {idx + 1}/{total}", fill="#1E1F24", font=font_badge)

    teks_layar = segmen.get("teks_layar", "").upper()
    wrapped = textwrap.fill(teks_layar, width=16)
    bbox = draw.multiline_textbbox((0, 0), wrapped, font=font_main, align="center")
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.multiline_text(
        ((width - tw) / 2, (height - th) / 2 - 80),
        wrapped,
        fill=text_primary,
        font=font_main,
        align="center",
        spacing=22,
    )

    teks_vo = segmen.get("teks_vo", "")
    wrapped_vo = textwrap.fill(teks_vo, width=34)
    bbox_vo = draw.multiline_textbbox((0, 0), wrapped_vo, font=font_sub, align="center")
    vw, vh = bbox_vo[2] - bbox_vo[0], bbox_vo[3] - bbox_vo[1]
    draw.multiline_text(
        ((width - vw) / 2, height - vh - 320),
        wrapped_vo,
        fill=text_secondary,
        font=font_sub,
        align="center",
        spacing=14,
    )

    img.save(img_path)


def render_video_lengkap(draft, voice_dna=None, nama_channel=DEFAULT_CHANNEL_NAME):
    clips = []
    temp_files = []
    segmen_list = draft.get("segmen", [])
    total = len(segmen_list)

    for i, seg in enumerate(segmen_list):
        mp3_path = f"temp_vo_{i}.mp3"
        img_path = f"temp_slide_{i}.png"
        temp_files.extend([mp3_path, img_path])

        style_seg = seg.get("style_vo", "Friendly")
        asyncio.run(generate_tts_cloned(seg["teks_vo"], mp3_path, voice_dna=voice_dna, style_segmen=style_seg))
        buat_slide_gambar(seg, i, total, img_path, nama_channel=nama_channel)

        audio_clip = AudioFileClip(mp3_path)
        durasi = audio_clip.duration + 0.22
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
    for f in temp_files + ["temp_ref_bos_22k.wav"]:
        if os.path.exists(f):
            os.remove(f)


def upload_ke_youtube(video_path, judul, deskripsi, nama_channel=DEFAULT_CHANNEL_NAME, hashtags=None):
    creds = Credentials(
        token=None,
        refresh_token=YT_REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=YT_CLIENT_ID,
        client_secret=YT_CLIENT_SECRET,
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    youtube = build("youtube", "v3", credentials=creds)

    tags = [nama_channel.replace(" ", ""), "JadiGini", "Edukasi", "Shorts"]
    for hashtag in hashtags or []:
        tag = hashtag.strip().lstrip("#").strip()
        if tag and tag not in tags:
            tags.append(tag)

    body = {
        "snippet": {
            "title": judul[:100],
            "description": deskripsi,
            "tags": tags[:30],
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
    return f"https://youtube.com/shorts/{response['id']}"


def mode_produksi(catatan_revisi=None):
    data_channel = sinkron_channel_youtube()
    nama_ch = (data_channel or {}).get("nama") or DEFAULT_CHANNEL_NAME
    voice_dna = analisis_gaya_bicara_bos()
    punya_sampel = cari_file_sampel_suara() is not None

    draft_lama = None
    if catatan_revisi and os.path.exists(DRAFT_FILE):
        with open(DRAFT_FILE, "r", encoding="utf-8") as f:
            draft_lama = json.load(f)
        kirim_pesan("nara", f"🛠️ *Nara (Produser):* Catatan revisi diterima. Tim *{nama_ch}* menyusun ulang paket.")
    else:
        info_dna = " Coqui XTTS-v2 dan DNA Boss aktif." if punya_sampel else ""
        kirim_pesan("nara", f"🎬 *Nara:* Rapat produksi *{nama_ch}* dimulai.{info_dna} Seri: WHAT IF?, KENAPA?, CARA KERJA, AWAL MULA.")

    time.sleep(2)
    draft = buat_naskah_gemini(
        catatan_revisi=catatan_revisi,
        draft_lama=draft_lama,
        data_channel=data_channel,
        voice_dna=voice_dna,
    )
    kirim_pesan(
        "nara",
        f"📚 *Nara — Riset:* Seri *{draft['seri']}* · _{draft['topik']}_\n"
        f"{draft['riset']['alasan_viral']}\n"
        + "\n".join(f"• {fact}" for fact in draft["riset"]["poin_fakta"]),
    )
    kirim_pesan(
        "bima",
        f"✍️ *Bima — Naskah:*\n*Judul:* {draft['judul_youtube']}\n"
        f"*Hook:* {draft['hook']}\n*Jembatan:* {draft['jembatan']}\n\n{draft['naskah']}",
    )
    visual_summary = "\n".join(
        f"{index}. *{segment['teks_layar']}:* {segment['visual_cutout'][:180]}"
        for index, segment in enumerate(draft["segmen"], start=1)
    )
    kirim_pesan("kirana", f"🎨 *Kirana — Visual Cutout:*\n{visual_summary}")
    mode_suara = "Coqui XTTS-v2" if punya_sampel else "Gemini Native TTS / Edge-TTS"
    kirim_pesan("raka", f"🎙️ *Raka — VO & Audio:* {mode_suara}. {draft['arah_vo']}")
    kirim_pesan("sora", f"📺 *Sora — Upload YouTube:* {draft['status_upload']}")
    kirim_pesan(
        "dira",
        f"📝 *Dira — Metadata:*\n*Caption:* {draft['caption']}\n"
        f"*Deskripsi:* {draft['deskripsi_youtube']}\n"
        f"*Hashtag:* {' '.join(draft['hashtags'])}",
    )
    kirim_pesan(
        "tari",
        "💬 *Tari — Draf Balasan Komentar:*\n"
        + "\n".join(
            f"• Komentar: {item['komentar']}\n  Balasan: {item['balasan']}"
            for item in draft["draf_balasan_komentar"]
        ),
    )

    render_video_lengkap(draft, voice_dna=voice_dna, nama_channel=nama_ch)

    kirim_pesan(
        "arka",
        f"✅ *Arka — Render & QC:* {draft['qc']['status']} "
        f"({draft['qc']['skor']}/100). {draft['qc']['catatan']}\n"
        f"{draft['render_spec']}",
    )
    caption = (
        f"🎥 *PREVIEW VIDEO ({nama_ch})*\n"
        f"• *Seri:* {draft['seri']}\n"
        f"• *Judul:* {draft['judul_youtube']}\n"
        f"• *Caption:* {draft['caption']}\n"
        f"• *Hashtag:* {' '.join(draft['hashtags'])}\n\n"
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

    token_nara = BOTS.get("nara")
    last_update_id = draft.get("last_update_id", 0)
    url = f"https://api.telegram.org/bot{token_nara}/getUpdates?offset={last_update_id + 1}"

    try:
        res = requests.get(url, timeout=20).json()
    except Exception as e:
        print(f"Gagal cek Telegram: {e}")
        return

    updates = res.get("result", [])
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
        elif teks_upper == "/CHANNEL":
            info = sinkron_channel_youtube()
            if info:
                kirim_pesan(
                    "sora",
                    f"📺 *DATA CHANNEL TERHUBUNG*\n"
                    f"• *Nama:* {info.get('nama')} ({info.get('handle')})\n"
                    f"• *Subscriber:* {info.get('subscriber', 0):,}\n"
                    f"• *Total Views:* {info.get('total_views', 0):,}\n"
                    f"• *Total Video:* {info.get('total_video', 0)}\n"
                    f"• *Video Terbaca Tim:* {len(info.get('video_terbaru', []))} video terakhir"
                )

    draft["last_update_id"] = max_uid

    if keputusan == "SETUJU" and draft.get("status") == "menunggu_persetujuan":
        data_channel = sinkron_channel_youtube()
        nama_ch = (data_channel or {}).get("nama") or DEFAULT_CHANNEL_NAME
        voice_dna = analisis_gaya_bicara_bos()
        kirim_pesan("sora", f"🚀 *Sora (Upload):* Perintah `SETUJU` diterima! Mengunggah video ke *{nama_ch}*...")
        if not os.path.exists(OUTPUT_VIDEO):
            render_video_lengkap(draft, voice_dna=voice_dna, nama_channel=nama_ch)
        deskripsi = f"{draft['deskripsi_youtube']}\n\n{' '.join(draft['hashtags'])}"
        link_yt = upload_ke_youtube(
            OUTPUT_VIDEO,
            draft["judul_youtube"],
            deskripsi,
            nama_channel=nama_ch,
            hashtags=draft["hashtags"],
        )
        sinkron_channel_youtube()
        kirim_pesan("sora", f"🎉 *UPLOAD BERHASIL!*\nVideo sudah tayang di *{nama_ch}*:\n{link_yt}")
        draft["status"] = "selesai"
        with open(DRAFT_FILE, "w", encoding="utf-8") as f:
            json.dump(draft, f, ensure_ascii=False, indent=2)

    elif keputusan == "REVISI" and draft.get("status") == "menunggu_persetujuan":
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
