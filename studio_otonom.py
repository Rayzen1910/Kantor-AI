import asyncio
import base64
from datetime import datetime, timedelta, timezone
import json
import os
import re
import sys
import time
from uuid import uuid4
import edge_tts
import requests

# ================= KONFIGURASI =================
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

TEXT_MODEL = "gemini-3-flash-preview"
MAX_DAILY_VIDEOS = 2

WIB = timezone(timedelta(hours=7))
QUOTA_FILE = "kuota_harian.json"
HISTORY_FILE = "riwayat_topik.json"
OUTPUT_DIR = "output"
PALETTE = "Warm Cream #F3DFC1, Dark Charcoal #1E1F24, dan Amber #FFC107"
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
GITHUB_REPOSITORY = os.getenv("GITHUB_REPOSITORY", "").strip()
GITHUB_BRANCH = os.getenv("GITHUB_REF_NAME", "main").strip()
TELEGRAM_UPDATE_ID = os.getenv("TELEGRAM_UPDATE_ID", "").strip()
# ===============================================


def today_wib() -> str:
    return datetime.now(WIB).strftime("%Y-%m-%d")


def send_telegram_text(text: str) -> None:
    telegram_call("sendMessage", data={"chat_id": TELEGRAM_CHAT_ID, "text": text[:4000]})


def telegram_call(method: str, *, data=None, files=None, timeout=60):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise RuntimeError("TELEGRAM_BOT_TOKEN dan TELEGRAM_CHAT_ID wajib diatur.")
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}"
    response = requests.post(url, data=data or {}, files=files, timeout=timeout)
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram {method} gagal: {result.get('description', 'respons tidak valid')}"
        )
    return result.get("result", {})


def send_telegram_file(file_path: str, caption: str = "", as_audio: bool = False) -> None:
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"File Telegram tidak ditemukan: {file_path}")
    endpoint = "sendAudio" if as_audio else "sendDocument"
    field_name = "audio" if as_audio else "document"
    with open(file_path, "rb") as file:
        telegram_call(
            endpoint,
            data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption[:1000]},
            files={field_name: file},
            timeout=90,
        )


def load_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _normalize_quota(quota):
    today = today_wib()
    if quota.get("date") != today:
        return {"date": today, "count": 0, "requests": []}

    count = quota.get("count", 0)
    request_ids = quota.get("requests", [])
    if not isinstance(count, int) or count < 0:
        raise ValueError("File kuota memiliki nilai count yang tidak valid.")
    if not isinstance(request_ids, list) or not all(
        isinstance(item, str) for item in request_ids
    ):
        raise ValueError("File kuota memiliki daftar requests yang tidak valid.")
    return {"date": today, "count": count, "requests": request_ids}


def _quota_contents_url() -> str:
    if not GITHUB_TOKEN or not GITHUB_REPOSITORY:
        raise RuntimeError("GITHUB_TOKEN dan GITHUB_REPOSITORY wajib tersedia di GitHub Actions.")
    return f"https://api.github.com/repos/{GITHUB_REPOSITORY}/contents/{QUOTA_FILE}"


def _mutate_quota(mutator):
    url = _quota_contents_url()
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    for attempt in range(6):
        response = requests.get(
            url,
            headers=headers,
            params={"ref": GITHUB_BRANCH},
            timeout=30,
        )
        if response.status_code == 404:
            file_sha = None
            quota = {"date": today_wib(), "count": 0, "requests": []}
        else:
            response.raise_for_status()
            remote_file = response.json()
            file_sha = remote_file["sha"]
            encoded = re.sub(r"\s", "", remote_file["content"])
            quota = _normalize_quota(json.loads(base64.b64decode(encoded).decode("utf-8")))

        result, changed = mutator(quota)
        if not changed:
            return result

        content = json.dumps(quota, ensure_ascii=False, indent=2).encode("utf-8")
        payload = {
            "message": "chore: update daily video quota",
            "content": base64.b64encode(content).decode("ascii"),
            "branch": GITHUB_BRANCH,
        }
        if file_sha:
            payload["sha"] = file_sha
        save_response = requests.put(url, headers=headers, json=payload, timeout=30)
        if save_response.status_code in (409, 422) and attempt < 5:
            time.sleep(0.25 * (attempt + 1))
            continue
        save_response.raise_for_status()
        return result

    raise RuntimeError("Gagal memperbarui kuota setelah beberapa konflik GitHub Contents API.")


def check_and_increment_quota(request_id: str):
    def reserve(quota):
        if request_id in quota["requests"]:
            return (False, quota["count"], True), False
        if quota["count"] >= MAX_DAILY_VIDEOS:
            return (False, quota["count"], False), False
        quota["count"] += 1
        quota["requests"].append(request_id)
        return (True, quota["count"], False), True

    return _mutate_quota(reserve)


def refund_quota(request_id: str) -> None:
    def refund(quota):
        if request_id not in quota["requests"]:
            return None, False
        quota["requests"].remove(request_id)
        quota["count"] = max(0, quota["count"] - 1)
        return None, True

    _mutate_quota(refund)


def _parse_model_json(raw: str):
    clean = re.sub(
        r"^\s*```(?:json)?\s*|\s*```\s*$",
        "",
        raw.strip(),
        flags=re.IGNORECASE | re.MULTILINE,
    )
    try:
        return json.loads(clean)
    except json.JSONDecodeError as error:
        raise RuntimeError("Respons model bukan JSON yang valid.") from error


def format_daftar_larangan(history: list) -> str:
    if not history:
        return "Belum ada riwayat video."
    baris = []
    for index, item in enumerate(history, 1):
        if isinstance(item, dict):
            keywords = item.get("kata_kunci", [])
            if not isinstance(keywords, list) or not all(
                isinstance(keyword, str) for keyword in keywords
            ):
                raise ValueError(f"Kata kunci riwayat topik nomor {index} tidak valid.")
            baris.append(
                f"{index}. [{item.get('seri', '-')}] {item.get('judul', '')} "
                f"(Inti: {item.get('inti_tema', '-')}; Kata kunci: "
                f"{', '.join(keywords)})"
            )
        elif isinstance(item, str):
            baris.append(f"{index}. {item}")
        else:
            raise ValueError(f"Format riwayat topik nomor {index} tidak valid.")
    return "\n".join(baris)


def ekstrak_info_tema(nara_out: str) -> dict:
    prompt = (
        "Ekstrak metadata ringkas dari konsep video berikut dalam format JSON valid SAJA "
        "(tanpa markdown):\n"
        '{"seri":"WHAT IF? / KENAPA? / CARA KERJA / AWAL MULA",'
        '"judul":"judul singkat","inti_tema":"1 kalimat tentang fenomena utama",'
        '"kata_kunci":["kata kunci 1","kata kunci 2"]}\n\n'
        f"Konsep:\n{nara_out}"
    )
    data = _parse_model_json(
        call_gemini_text(prompt, "Kamu adalah parser JSON yang akurat.")
    )
    if not isinstance(data, dict):
        raise RuntimeError("Metadata tema harus berupa objek JSON.")

    title = data.get("judul")
    theme = data.get("inti_tema")
    series = data.get("seri")
    keywords = data.get("kata_kunci")
    if not all(isinstance(value, str) and value.strip() for value in (title, theme, series)):
        raise RuntimeError("Metadata tema harus memuat seri, judul, dan inti_tema.")
    if not isinstance(keywords, list) or not all(
        isinstance(item, str) and item.strip() for item in keywords
    ):
        raise RuntimeError("Metadata kata_kunci tidak valid.")
    return {
        "seri": series.strip(),
        "judul": title.strip()[:80],
        "inti_tema": theme.strip()[:300],
        "kata_kunci": [item.strip()[:60] for item in keywords],
    }


def cek_apakah_tema_duplikat(kandidat: dict, history: list):
    if not history:
        return False, ""

    prompt = (
        "Bandingkan KANDIDAT VIDEO BARU dengan DAFTAR VIDEO LAMA berikut. "
        "Tandai duplikat bila fenomena, pertanyaan inti, atau tema utama sama/terlalu mirip, "
        "termasuk bila judulnya hanya diparafrase.\n\n"
        f"KANDIDAT BARU:\n- Seri: {kandidat['seri']}\n- Judul: {kandidat['judul']}\n"
        f"- Inti tema: {kandidat['inti_tema']}\n"
        f"- Kata kunci: {', '.join(kandidat['kata_kunci'])}\n\n"
        f"DAFTAR VIDEO LAMA:\n{format_daftar_larangan(history)}\n\n"
        'Jawab hanya JSON valid: {"duplikat": true/false, "alasan": "alasan singkat"}'
    )
    result = _parse_model_json(
        call_gemini_text(prompt, "Kamu adalah quality gatekeeper anti-konten duplikat.")
    )
    if not isinstance(result, dict) or not isinstance(result.get("duplikat"), bool):
        raise RuntimeError("Hasil pemeriksaan duplikat tidak memiliki nilai boolean yang valid.")
    reason = result.get("alasan", "")
    if not isinstance(reason, str):
        raise RuntimeError("Alasan pemeriksaan duplikat tidak valid.")
    return result["duplikat"], reason


def load_topic_history() -> list:
    history = load_json(HISTORY_FILE, None)
    if history is None:
        legacy_path = "riwayat_topik.txt"
        if not os.path.exists(legacy_path):
            return []
        with open(legacy_path, "r", encoding="utf-8") as file:
            history = [line.strip() for line in file if line.strip()]
    if not isinstance(history, list):
        raise ValueError(f"{HISTORY_FILE} harus berisi array JSON.")
    return history


def persist_topic_history(history: list, entry: dict) -> None:
    if not GITHUB_TOKEN or not GITHUB_REPOSITORY:
        history.append(entry)
        save_json(HISTORY_FILE, history)
        return

    url = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/contents/{HISTORY_FILE}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    for attempt in range(6):
        response = requests.get(
            url,
            headers=headers,
            params={"ref": GITHUB_BRANCH},
            timeout=30,
        )
        if response.status_code == 404:
            file_sha = None
            latest_history = list(history)
        else:
            response.raise_for_status()
            remote_file = response.json()
            file_sha = remote_file["sha"]
            encoded = re.sub(r"\s", "", remote_file["content"])
            latest_history = json.loads(base64.b64decode(encoded).decode("utf-8"))
            if not isinstance(latest_history, list):
                raise ValueError(f"{HISTORY_FILE} harus berisi array JSON.")

        if any(
            isinstance(item, dict) and item.get("request_id") == entry["request_id"]
            for item in latest_history
        ):
            return

        latest_history.append(entry)
        content = json.dumps(latest_history, ensure_ascii=False, indent=2).encode("utf-8")
        payload = {
            "message": "chore: record completed video topic",
            "content": base64.b64encode(content).decode("ascii"),
            "branch": GITHUB_BRANCH,
        }
        if file_sha:
            payload["sha"] = file_sha
        save_response = requests.put(url, headers=headers, json=payload, timeout=30)
        if save_response.status_code in (409, 422) and attempt < 5:
            time.sleep(0.25 * (attempt + 1))
            continue
        save_response.raise_for_status()
        return

    raise RuntimeError("Gagal menyimpan riwayat topik setelah beberapa konflik GitHub Contents API.")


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


def call_gemini_json(role: str, prompt: str) -> dict:
    response = call_gemini_text(
        f"Ikuti tugas berikut dan keluarkan hanya satu objek JSON valid tanpa markdown:\n{prompt}",
        f"Kamu adalah {role} dalam tim produksi Shorts edukasi Indonesia Jadi Gini.",
    )
    result = _parse_model_json(response)
    if not isinstance(result, dict):
        raise RuntimeError(f"Output {role} harus berupa objek JSON.")
    return result


def generate_raka_vo_mp3(script_text: str, out_mp3_path: str) -> bool:
    """Membuat audio VO Bahasa Indonesia menggunakan Edge TTS."""
    clean_text = re.sub(r"\[[^\]]*\]", "", script_text).strip()
    if not clean_text:
        raise RuntimeError("Naskah VO Raka kosong.")

    async def render_audio():
        speaker = edge_tts.Communicate(
            clean_text,
            voice="id-ID-ArdiNeural",
            rate="+4%",
        )
        await speaker.save(out_mp3_path)

    asyncio.run(render_audio())
    if not os.path.exists(out_mp3_path) or os.path.getsize(out_mp3_path) == 0:
        raise RuntimeError("Edge TTS tidak menghasilkan file audio VO.")

    from mutagen.mp3 import MP3

    duration = MP3(out_mp3_path).info.length
    if duration >= 60:
        raise RuntimeError(f"Durasi VO {duration:.1f} detik; harus kurang dari 60 detik.")
    return True


def main():
    arguments = sys.argv[1:]
    if arguments and arguments[0].lower() == "buat_video":
        arguments = arguments[1:]
    elif arguments and arguments[0].lower() in {"setuju", "revisi"}:
        raise ValueError(f"Aksi {arguments[0]!r} tidak didukung oleh pipeline produksi saat ini.")
    requested_topic = os.getenv("DISPATCH_TOPIC", "").strip() or " ".join(arguments).strip()
    request_id = TELEGRAM_UPDATE_ID or os.getenv("GITHUB_RUN_ID", "").strip() or str(uuid4())

    allowed, used_count, duplicate_request = check_and_increment_quota(request_id)
    if not allowed:
        if duplicate_request:
            send_telegram_text("Permintaan ini sudah pernah diproses; produksi duplikat dibatalkan.")
            return
        send_telegram_text(
            f"🛑 Kuota harian sudah penuh ({used_count}/{MAX_DAILY_VIDEOS} video hari ini). "
            "Reset otomatis besok pukul 00:00 WIB."
        )
        return

    production_complete = False
    try:
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        history = load_topic_history()
        send_telegram_text(
            f"⚙️ Tim 8 divisi 'Jadi Gini' mulai bekerja (Kuota hari ini: {used_count}/{MAX_DAILY_VIDEOS})..."
        )

        # 1. NARA — Riset Topik Viral + pemeriksaan tema berulang
        forbidden = format_daftar_larangan(history)
        nara_out = ""
        info_tema = {}
        catatan_tolak = ""
        for percobaan in range(1, 4):
            if requested_topic:
                nara_out = call_gemini_text(
                    f"Kembangkan topik pilihan operator berikut menjadi konsep video edukasi pendek (<60 detik) "
                    f"untuk channel 'Jadi Gini' (seri WHAT IF?, KENAPA?, CARA KERJA, atau AWAL MULA):\n"
                    f"Topik: {requested_topic}\nBerikan: 1. Seri & Judul Hook, 2. Alasan Menarik, 3. 3 Fakta Kunci.",
                    "Kamu adalah Nara, Pencari Ide & Riset Video Viral untuk channel Jadi Gini.",
                )
            else:
                catatan = (
                    f"Catatan penolakan sebelumnya: {catatan_tolak}\n"
                    if catatan_tolak
                    else ""
                )
                nara_out = call_gemini_text(
                    f"Tentukan 1 topik video edukasi/explainer viral BARU untuk channel 'Jadi Gini' "
                    f"(<60 detik, seri WHAT IF?, KENAPA?, CARA KERJA, atau AWAL MULA).\n"
                    f"DILARANG memilih topik atau inti tema yang sama/mirip dengan:\n{forbidden}\n"
                    f"{catatan}\n"
                    "Berikan: 1. Seri & Judul Hook, 2. Alasan Menarik, 3. 3 Fakta Kunci.",
                    "Kamu adalah Nara, Pencari Ide & Riset Video Viral untuk channel Jadi Gini.",
                )

            info_tema = ekstrak_info_tema(nara_out)
            if requested_topic:
                break

            is_duplicate, reason = cek_apakah_tema_duplikat(info_tema, history)
            if not is_duplicate:
                break
            catatan_tolak = (
                f"'{info_tema['judul']}' ditolak karena mirip video lama ({reason})."
            )
        else:
            raise RuntimeError(
                f"Nara gagal menemukan tema baru setelah 3 percobaan. {catatan_tolak}"
            )

        topic_title = info_tema["judul"]

        # 2. BIMA — Naskah VO (< 60 detik)
        bima_data = call_gemini_json(
            "Bima — Penulis Naskah",
            f"Tulis naskah Shorts Bahasa Indonesia berdasarkan riset Nara berikut:\n{nara_out}\n"
            "Durasi 40–55 detik dan 95–120 kata untuk narasi. Hook kuat di awal, "
            "bahasa lisan natural, tanpa salam, dan sertakan jembatan 'Nah, jadi gini...'. "
            'Keluarkan JSON {"naskah":"narasi lengkap","hook":"hook","poin_fakta":["fakta"]}.',
        )
        bima_out = str(bima_data.get("naskah", "")).strip()
        if not bima_out:
            raise RuntimeError("Bima menghasilkan naskah kosong.")
        word_count = len(bima_out.split())
        if word_count < 95 or word_count > 120:
            raise RuntimeError(
                f"Naskah Bima harus 95–120 kata; hasilnya {word_count} kata."
            )

        # 3. KIRANA — Referensi Visual & Motion Graphic
        kirana_data = call_gemini_json(
            "Kirana — Referensi Motion Graphic",
            f"Buat tepat 5 scene referensi motion graphic untuk topik {topic_title}, "
            f"berdasarkan naskah: {bima_out}. Gunakan palet {PALETTE}; tiap scene memiliki "
            "nomor, durasi_detik, visual, teks_layar (maksimal 4 kata), warna_latar, "
            "warna_aksen, dan transisi. Total durasi harus di bawah 60 detik. "
            'Keluarkan JSON {"scene":[{"nomor":1,"durasi_detik":8,"visual":"..."}]}.',
        )
        scenes = kirana_data.get("scene")
        if not isinstance(scenes, list) or len(scenes) != 5:
            raise RuntimeError("Kirana wajib menghasilkan tepat 5 scene.")
        durations = [scene.get("durasi_detik") for scene in scenes if isinstance(scene, dict)]
        if len(durations) != 5 or any(
            not isinstance(duration, (int, float))
            or isinstance(duration, bool)
            or duration <= 0
            for duration in durations
        ):
            raise RuntimeError("Durasi setiap scene Kirana harus berupa angka positif.")
        if sum(durations) >= 60:
            raise RuntimeError("Total durasi scene Kirana harus kurang dari 60 detik.")
        if any(
            not isinstance(scene.get("teks_layar"), str)
            or len(scene["teks_layar"].split()) > 4
            for scene in scenes
        ):
            raise RuntimeError("Teks layar Kirana wajib maksimal 4 kata per scene.")
        kirana_out = json.dumps(kirana_data, ensure_ascii=False, indent=2)

        # 4. RAKA — Skrip dan File Audio VO
        raka_data = call_gemini_json(
            "Raka — Skrip Voice Over",
            f"Rapikan naskah Bima berikut menjadi skrip siap baca VO. Pertahankan fakta "
            f"dan durasi di bawah 60 detik; tambahkan arahan jeda dan tekanan pada gaya_baca.\n"
            f"Naskah: {bima_out}\n"
            'Keluarkan JSON {"skrip_vo":"teks VO final","gaya_baca":"arahan intonasi singkat"}.',
        )
        raka_script = str(raka_data.get("skrip_vo", "")).strip()
        if not raka_script:
            raise RuntimeError("Raka menghasilkan skrip VO kosong.")
        raka_out = json.dumps(raka_data, ensure_ascii=False, indent=2)
        vo_mp3_path = os.path.join(OUTPUT_DIR, "raka_vo.mp3")
        vo_created = generate_raka_vo_mp3(raka_script, vo_mp3_path)

        # 5. ARKA — Spesifikasi Timeline & QC
        arka_data = call_gemini_json(
            "Arka — Timeline dan Quality Control",
            f"Buat spesifikasi timeline dan checklist QC untuk 5 scene berikut:\n{kirana_out}\n"
            f"Audio VO: {raka_script}. Total durasi harus di bawah 60 detik; format vertikal "
            "9:16, 1080x1920. Periksa keterbacaan teks, konsistensi palet, sinkronisasi VO, "
            'dan akurasi fakta. Keluarkan JSON {"timeline":[...],"qc":["..."],"durasi_total_detik":40}.',
        )
        arka_out = json.dumps(arka_data, ensure_ascii=False, indent=2)
        timeline = arka_data.get("timeline")
        qc_items = arka_data.get("qc")
        total_duration = arka_data.get("durasi_total_detik")
        if not isinstance(timeline, list) or not timeline:
            raise RuntimeError("Arka wajib menghasilkan timeline.")
        if not isinstance(qc_items, list) or not qc_items:
            raise RuntimeError("Arka wajib menghasilkan checklist QC.")
        if (
            not isinstance(total_duration, (int, float))
            or isinstance(total_duration, bool)
            or total_duration <= 0
            or total_duration >= 60
        ):
            raise RuntimeError("Durasi total Arka harus berupa angka di bawah 60 detik.")

        # 6. DIRA — Caption, Deskripsi & Hashtag
        dira_data = call_gemini_json(
            "Dira — Metadata Publikasi",
            f"Buat metadata YouTube Shorts untuk topik {topic_title} dan naskah: {bima_out}. "
            'Keluarkan JSON {"caption":"...","deskripsi":"...","hashtag":["#1","#2","#3","#4","#5"]}. '
            "Caption harus menarik, deskripsi akurat, dan hashtag relevan.",
        )
        caption = dira_data.get("caption")
        description = dira_data.get("deskripsi")
        hashtags = dira_data.get("hashtag")
        if not isinstance(caption, str) or not caption.strip():
            raise RuntimeError("Dira menghasilkan caption kosong.")
        if not isinstance(description, str) or not description.strip():
            raise RuntimeError("Dira menghasilkan deskripsi kosong.")
        if (
            not isinstance(hashtags, list)
            or len(hashtags) != 5
            or not all(isinstance(tag, str) and tag.strip() for tag in hashtags)
        ):
            raise RuntimeError("Dira wajib menghasilkan tepat 5 hashtag.")
        dira_out = json.dumps(dira_data, ensure_ascii=False, indent=2)

        # 7. TARI — Balasan Komentar
        tari_data = call_gemini_json(
            "Tari — Komunitas",
            f"Buat satu komentar pin dan tepat tiga balasan komentar yang ramah untuk topik "
            f"{topic_title}. Ajak diskusi dengan natural dan sopan. Keluarkan JSON "
            '{"pin_komentar":"...","balasan":["...","...","..."]}.',
        )
        pin_comment = tari_data.get("pin_komentar")
        replies = tari_data.get("balasan")
        if not isinstance(pin_comment, str) or not pin_comment.strip():
            raise RuntimeError("Tari wajib menghasilkan komentar pin.")
        if (
            not isinstance(replies, list)
            or len(replies) != 3
            or not all(isinstance(reply, str) and reply.strip() for reply in replies)
        ):
            raise RuntimeError("Tari wajib menghasilkan tepat 3 balasan.")
        tari_out = json.dumps(tari_data, ensure_ascii=False, indent=2)

        # 8. SORA — Ringkasan Upload & Paket Claude
        sora_data = call_gemini_json(
            "Sora — Ringkasan Upload",
            f"Buat ringkasan paket siap upload channel Jadi Gini dari metadata berikut: "
            f"{dira_out}; topik {topic_title}; seri {info_tema['seri']}. Keluarkan JSON "
            '{"ringkasan_upload":"...","judul":"...","catatan":"..."}.',
        )
        if not all(
            isinstance(sora_data.get(field), str) and sora_data[field].strip()
            for field in ("ringkasan_upload", "judul", "catatan")
        ):
            raise RuntimeError("Sora wajib melengkapi ringkasan, judul, dan catatan upload.")
        sora_out = json.dumps(sora_data, ensure_ascii=False, indent=2)

        # Master Prompt Siap Pakai untuk Claude
        claude_prompt = (
            "Kamu adalah Motion Graphic & Video Assembly Director untuk channel YouTube Shorts 'Jadi Gini'.\n"
            "Gunakan paket skill & referensi dari `motion-graphic-by-dmvtkn.zip` (SKILL.md, "
            "references/gaya-visual.md, references/render.md, serta scripts/musik_latar.py, cek.sh, "
            "ekspor.sh, durasi.sh) bersama file audio VO `raka_vo.mp3` yang dilampirkan.\n\n"
            "IDENTITAS VISUAL VIDEO:\n"
            "- Warm Cream (#F3DFC1) + grid tipis (#DFD0B6), Dark Charcoal (#1E1F24) untuk plot twist, "
            "aksen Amber (#FFC107 / #FF8F00), cutout ber-outline putih dinamis, teks layar 2-4 kata.\n\n"
            f"TOPIK: {topic_title}\n\n"
            f"=== NASKAH (BIMA) ===\n{bima_out}\n\n"
            f"=== REFERENSI VISUAL (KIRANA) ===\n{kirana_out}\n\n"
            f"=== PANDUAN VO (RAKA) ===\n{raka_out}\n\n"
            f"=== SPEC TIMELINE & QC (ARKA) ===\n{arka_out}\n"
        )

        packet_path = os.path.join(OUTPUT_DIR, "paket_jadi_gini.txt")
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

        persist_topic_history(
            history,
            {
                "tanggal": today_wib(),
                "seri": info_tema["seri"],
                "judul": topic_title,
                "inti_tema": info_tema["inti_tema"],
                "kata_kunci": info_tema["kata_kunci"],
                "request_id": request_id,
            },
        )
        production_complete = True

        # Kirim ke Telegram
        send_telegram_file(packet_path, caption=f"Paket Claude — {topic_title}", as_audio=False)
        if vo_created:
            send_telegram_file(vo_mp3_path, caption=f"VO Raka — {topic_title}", as_audio=True)
        send_telegram_text(
            f"✅ Selesai! ({used_count}/{MAX_DAILY_VIDEOS} hari ini)\n"
            f"🎬 Topik: {topic_title}\n\n"
            f"{caption}\n{' '.join(hashtags)}\n\n"
            "📦 File paket produksi dan audio VO telah dikirim ke chat ini."
        )

    except Exception as e:
        refund_error = None
        if not production_complete:
            try:
                refund_quota(request_id)
            except Exception as error:
                refund_error = error

        if production_complete:
            failure_message = (
                f"⚠️ Produksi '{topic_title}' selesai dan tercatat, tetapi pengiriman Telegram gagal. "
                f"Kuota tetap digunakan. Error: {e}"
            )
        elif refund_error:
            failure_message = (
                f"❌ Produksi gagal: {e}\n"
                f"⚠️ Pengembalian kuota juga gagal; periksa kuota GitHub Actions: {refund_error}"
            )
        else:
            failure_message = f"❌ Produksi gagal (kuota dikembalikan): {e}"
        try:
            send_telegram_text(failure_message)
        except Exception as notification_error:
            print(f"Gagal mengirim notifikasi error ke Telegram: {notification_error}")

        if refund_error:
            raise RuntimeError(
                f"Produksi gagal ({e}) dan pengembalian kuota gagal ({refund_error})."
            ) from e
        raise


if __name__ == "__main__":
    main()
