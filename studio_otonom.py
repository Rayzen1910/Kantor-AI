import base64
from datetime import datetime, timedelta, timezone
import json
import os
import re
import sys
import subprocess
import time
from uuid import uuid4
import requests

# ================= KONFIGURASI =================
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = (
    os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    or os.getenv("TELEGRAM_BOT_TOKEN_NARA", "").strip()
    or os.getenv("BOT_NARA", "").strip()
)
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
AGENT_BOT_TOKENS = {
    "nara": os.getenv("TELEGRAM_BOT_TOKEN_NARA", "").strip() or os.getenv("BOT_NARA", "").strip() or TELEGRAM_BOT_TOKEN,
    "bima": os.getenv("TELEGRAM_BOT_TOKEN_BIMA", "").strip() or os.getenv("BOT_BIMA", "").strip() or TELEGRAM_BOT_TOKEN,
    "kirana": os.getenv("TELEGRAM_BOT_TOKEN_KIRANA", "").strip() or os.getenv("BOT_KIRANA", "").strip() or TELEGRAM_BOT_TOKEN,
    "raka": os.getenv("TELEGRAM_BOT_TOKEN_RAKA", "").strip() or os.getenv("BOT_RAKA", "").strip() or TELEGRAM_BOT_TOKEN,
}

TEXT_MODEL = "gemini-3-flash-preview"
FALLBACK_TEXT_MODEL = "gemini-2.5-flash"
MAX_DAILY_VIDEOS = 2

WIB = timezone(timedelta(hours=7))
PRODUCTION_DIVISIONS = (
    "Nara",
    "Bima",
    "Kirana",
    "Raka",
    "Arka",
    "Dira",
    "Tari",
    "Sora",
)
YOUTUBE_PEAK_HOURS_WIB = (5, 9, 12, 17, 21)
QUOTA_FILE = "kuota_harian.json"
HISTORY_FILE = "riwayat_topik.json"
PENDING_UPLOAD_FILE = "pending_upload.json"
OFFICE_STATUS_FILE = "status_kantor.json"
AGENT_SKILLS_FILE = "skills_agen.json"
OUTPUT_DIR = "output"
STYLE_FILE = "style_referensi.json"
REFERENCE_STYLE_FILE = "config/reference_style.json"
VIDEO_OUTPUT_FILE = os.path.join(OUTPUT_DIR, "video_final.mp4")
MAX_VIDEO_FILE_BYTES = 15_000_000
PALETTE = "Warm Cream #F3DFC1, Dark Charcoal #1E1F24, dan Amber #FFC107"
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
GITHUB_REPOSITORY = os.getenv("GITHUB_REPOSITORY", "").strip()
GITHUB_BRANCH = os.getenv("GITHUB_REF_NAME", "main").strip()
TELEGRAM_UPDATE_ID = os.getenv("TELEGRAM_UPDATE_ID", "").strip()
# ===============================================


def load_reference_style() -> dict:
    candidates = [p for p in (REFERENCE_STYLE_FILE, STYLE_FILE) if os.path.exists(p)]
    if not candidates:
        return {}
    candidates.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    for path in candidates:
        try:
            with open(path, "r", encoding="utf-8") as file:
                data = json.load(file)
            if isinstance(data, dict):
                return data
        except Exception:
            continue
    return {}


def today_wib() -> str:
    return datetime.now(WIB).strftime("%Y-%m-%d")


def send_telegram_text(text: str, agent_name: str = "") -> None:
    telegram_call(
        "sendMessage",
        data={"chat_id": TELEGRAM_CHAT_ID, "text": text[:4000]},
        agent_name=agent_name,
    )


def send_agent_handoff(agent_name: str, text: str) -> None:
    try:
        action = "record_voice" if str(agent_name).lower() == "raka" else "typing"
        telegram_call(
            "sendChatAction",
            data={"chat_id": TELEGRAM_CHAT_ID, "action": action},
            agent_name=agent_name,
            timeout=15,
        )
        send_telegram_text(text, agent_name=agent_name)
    except Exception as error:
        print(f"Handoff Telegram {agent_name} dilewati: {error}")


def telegram_call(method: str, *, data=None, files=None, timeout=60, agent_name: str = ""):
    key = str(agent_name or "").strip().lower()
    token = AGENT_BOT_TOKENS.get(key) or TELEGRAM_BOT_TOKEN
    if not token or not TELEGRAM_CHAT_ID:
        raise RuntimeError("TELEGRAM_BOT_TOKEN dan TELEGRAM_CHAT_ID wajib diatur.")
    url = f"https://api.telegram.org/bot{token}/{method}"
    response = requests.post(url, data=data or {}, files=files, timeout=timeout)
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram {method} gagal: {result.get('description', 'respons tidak valid')}"
        )
    return result.get("result", {})


def send_telegram_file(file_path: str, caption: str = "", as_audio: bool = False, agent_name: str = "") -> None:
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
            agent_name=agent_name,
        )


def send_telegram_video(file_path: str, caption: str = "", request_id: str = "") -> str:
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Video Telegram tidak ditemukan: {file_path}")
    if os.path.getsize(file_path) >= MAX_VIDEO_FILE_BYTES:
        raise ValueError("Ukuran video harus di bawah 15 MB sebelum dikirim.")
    reply_markup = None
    if request_id:
        reply_markup = {
            "inline_keyboard": [[
                {
                    "text": "✅ Approve & Jadwalkan YouTube",
                    "callback_data": f"approve_video:{request_id}"[:64],
                },
                {
                    "text": "❌ Tolak",
                    "callback_data": f"reject_video:{request_id}"[:64],
                },
            ]]
        }
    with open(file_path, "rb") as file:
        result = telegram_call(
            "sendVideo",
            data={
                "chat_id": TELEGRAM_CHAT_ID,
                "caption": caption[:1000],
                **(
                    {"reply_markup": json.dumps(reply_markup, ensure_ascii=False)}
                    if reply_markup
                    else {}
                ),
            },
            files={"video": file},
            timeout=180,
        )
    video = result.get("video", {})
    file_id = video.get("file_id")
    if not isinstance(file_id, str) or not file_id:
        raise RuntimeError("Telegram tidak mengembalikan file_id untuk video preview.")
    return file_id


def render_production_video(topic, series, script, scenes) -> str:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    manifest_path = os.path.join(OUTPUT_DIR, "render_manifest.json")
    voice_path = os.path.join(OUTPUT_DIR, "raka_vo.mp3")
    manifest = {
        "topik": topic,
        "seri": series,
        "skrip_vo": script,
        "scene": scenes,
    }
    save_json(manifest_path, manifest)
    subprocess.run(
        [
            sys.executable,
            "render_video.py",
            "--manifest",
            manifest_path,
            "--style",
            STYLE_FILE,
            "--output",
            VIDEO_OUTPUT_FILE,
            "--voice-output",
            voice_path,
        ],
        check=True,
        timeout=1200,
    )
    if not os.path.isfile(VIDEO_OUTPUT_FILE) or os.path.getsize(VIDEO_OUTPUT_FILE) == 0:
        raise RuntimeError("Renderer tidak menghasilkan output/video_final.mp4.")
    if os.path.getsize(VIDEO_OUTPUT_FILE) >= MAX_VIDEO_FILE_BYTES:
        raise RuntimeError("Ukuran output/video_final.mp4 harus di bawah 15 MB.")
    return voice_path


def load_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_agent_skills() -> dict:
    config = load_json(AGENT_SKILLS_FILE, {})
    if not isinstance(config, dict):
        raise ValueError(f"{AGENT_SKILLS_FILE} harus berupa objek JSON.")
    normalized = {}
    for agent in PRODUCTION_DIVISIONS:
        entry = config.get(agent.lower(), {})
        if not isinstance(entry, dict):
            raise ValueError(f"Konfigurasi skill agen {agent} tidak valid.")
        instruction = entry.get("instruksi_lengkap", "")
        if not isinstance(instruction, str):
            raise ValueError(f"Instruksi skill agen {agent} harus berupa teks.")
        if len(instruction) > 30_000:
            raise ValueError(f"Instruksi skill agen {agent} melebihi 30000 karakter.")
        normalized[agent.lower()] = {
            "nama_skill": str(entry.get("nama_skill") or "Default"),
            "deskripsi": str(entry.get("deskripsi") or ""),
            "instruksi_lengkap": instruction.strip(),
        }
    return normalized


AGENT_SKILLS = load_agent_skills()


def _default_office_status():
    return {
        "updated_at": datetime.now(WIB).isoformat(timespec="seconds"),
        "status_sistem": "IDLE",
        "batch_aktif": {"judul": "", "seri": "", "tahap": "IDLE"},
        "agen": {
            name: {"status": "IDLE", "tugas_terakhir": "Belum ada aktivitas", "output_terakhir": ""}
            for name in PRODUCTION_DIVISIONS
        },
        "statistik": {
            "tanggal": today_wib(),
            "riset": 0,
            "naskah": 0,
            "vo": 0,
            "render": 0,
            "waiting_approval": 0,
            "error": 0,
        },
        "logs": [],
    }


def update_office_status(
    *,
    system_status=None,
    stage=None,
    topic=None,
    series=None,
    agent=None,
    agent_status=None,
    task=None,
    output=None,
    metric_delta=None,
    metric_values=None,
    message=None,
    reset_agents=False,
):
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    remote_url = (
        f"https://api.github.com/repos/{GITHUB_REPOSITORY}/contents/"
        f"{OFFICE_STATUS_FILE}"
    )
    use_github = bool(GITHUB_TOKEN and GITHUB_REPOSITORY)

    for attempt in range(6):
        file_sha = None
        if use_github:
            response = requests.get(
                remote_url,
                headers=headers,
                params={"ref": GITHUB_BRANCH},
                timeout=30,
            )
            if response.status_code == 404:
                status = _default_office_status()
            else:
                response.raise_for_status()
                remote_file = response.json()
                file_sha = remote_file["sha"]
                encoded = re.sub(r"\s", "", remote_file["content"])
                status = json.loads(base64.b64decode(encoded).decode("utf-8"))
        else:
            status = load_json(OFFICE_STATUS_FILE, _default_office_status())

        if not isinstance(status, dict):
            raise ValueError(f"{OFFICE_STATUS_FILE} harus berisi objek JSON.")
        defaults = _default_office_status()
        for key, value in defaults.items():
            status.setdefault(key, value)
        if not isinstance(status["agen"], dict) or not isinstance(status["logs"], list):
            raise ValueError(f"Struktur {OFFICE_STATUS_FILE} tidak valid.")
        if reset_agents:
            for name in PRODUCTION_DIVISIONS:
                agent_data = status["agen"].setdefault(name, {})
                agent_data["status"] = "IDLE"
                agent_data.setdefault("tugas_terakhir", "Belum ada aktivitas")
                agent_data.setdefault("output_terakhir", "")

        now = datetime.now(WIB).isoformat(timespec="seconds")
        status["updated_at"] = now
        if system_status:
            status["status_sistem"] = system_status
        if topic is not None:
            status["batch_aktif"]["judul"] = str(topic)[:200]
        if series is not None:
            status["batch_aktif"]["seri"] = str(series)[:80]
        if stage is not None:
            status["batch_aktif"]["tahap"] = str(stage)[:80]
        if agent:
            if agent not in PRODUCTION_DIVISIONS:
                raise ValueError(f"Divisi tidak dikenal: {agent}")
            agent_data = status["agen"].setdefault(
                agent,
                {"status": "IDLE", "tugas_terakhir": "", "output_terakhir": ""},
            )
            if agent_status:
                agent_data["status"] = agent_status
            if task is not None:
                agent_data["tugas_terakhir"] = str(task)[:200]
            if output is not None:
                agent_data["output_terakhir"] = str(output)[:500]

        stats = status["statistik"]
        if not isinstance(stats, dict) or stats.get("tanggal") != today_wib():
            stats = defaults["statistik"].copy()
            status["statistik"] = stats
        for metric, delta in (metric_delta or {}).items():
            if metric not in stats or metric == "tanggal":
                raise ValueError(f"Metrik status tidak dikenal: {metric}")
            stats[metric] = max(0, int(stats[metric]) + int(delta))
        for metric, value in (metric_values or {}).items():
            if metric not in stats or metric == "tanggal":
                raise ValueError(f"Metrik status tidak dikenal: {metric}")
            stats[metric] = max(0, int(value))
        if message:
            status["logs"].append(
                {"waktu": now, "agen": agent or "Sistem", "pesan": str(message)[:300]}
            )
            status["logs"] = status["logs"][-30:]

        if not use_github:
            save_json(OFFICE_STATUS_FILE, status)
            return status

        content = json.dumps(status, ensure_ascii=False, indent=2).encode("utf-8")
        payload = {
            "message": "chore: update live production status",
            "content": base64.b64encode(content).decode("ascii"),
            "branch": GITHUB_BRANCH,
        }
        if file_sha:
            payload["sha"] = file_sha
        save_response = requests.put(
            remote_url, headers=headers, json=payload, timeout=30
        )
        if save_response.status_code in (409, 422) and attempt < 5:
            time.sleep(0.25 * (attempt + 1))
            continue
        save_response.raise_for_status()
        return status

    raise RuntimeError("Gagal memperbarui status kantor setelah beberapa konflik GitHub.")


def set_agent_status(
    agent, status, task, *, topic=None, series=None, stage=None, output=None,
    metric_delta=None, message=None,
):
    return update_office_status(
        system_status="BEKERJA" if status == "BEKERJA" else None,
        stage=stage,
        topic=topic,
        series=series,
        agent=agent,
        agent_status=status,
        task=task,
        output=output,
        metric_delta=metric_delta,
        message=message or f"{agent}: {task}",
    )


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


def persist_pending_upload(metadata: dict) -> None:
    if not GITHUB_TOKEN or not GITHUB_REPOSITORY:
        save_json(PENDING_UPLOAD_FILE, metadata)
        return

    url = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/contents/{PENDING_UPLOAD_FILE}"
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
        else:
            response.raise_for_status()
            file_sha = response.json()["sha"]

        content = json.dumps(metadata, ensure_ascii=False, indent=2).encode("utf-8")
        payload = {
            "message": "chore: update pending YouTube upload",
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
        save_json(PENDING_UPLOAD_FILE, metadata)
        return

    raise RuntimeError("Gagal menyimpan metadata upload setelah beberapa konflik GitHub.")


def call_gemini_text(
    prompt: str,
    system_instruction: str = "",
    agent_name: str = "",
) -> str:
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY belum diatur di GitHub Secrets.")

    skill = AGENT_SKILLS.get(agent_name.strip().lower(), {}) if agent_name else {}
    skill_instruction = skill.get("instruksi_lengkap", "").strip()
    if skill_instruction:
        system_instruction = (
            f"[CUSTOM SKILL & INSTRUKSI KHUSUS AGEN]\n{skill_instruction}\n"
            "[AKHIR CUSTOM SKILL]\n"
            "Terapkan instruksi khusus ini sebagai prioritas tertinggi di antara instruksi "
            "aplikasi dan tugas agen. Tetap patuhi kebijakan keselamatan sistem.\n\n"
            f"{system_instruction}"
        )

    payload = {"contents": [{"parts": [{"text": prompt}]}]}
    if system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}

    def request_model(model_name: str):
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent"
        )
        last_error = None
        for attempt in range(4):
            try:
                response = requests.post(
                    url,
                    headers={"x-goog-api-key": GEMINI_API_KEY},
                    json=payload,
                    timeout=60,
                )
                error_text = response.text.lower()
                quota_limited = response.status_code == 429 or (
                    response.status_code == 403
                    and ("quota" in error_text or "resource_exhausted" in error_text)
                )
                if quota_limited:
                    last_error = RuntimeError(
                        f"HTTP {response.status_code}: Gemini quota/rate limit."
                    )
                    if attempt < 3:
                        time.sleep(20 * (attempt + 1))
                        continue
                    return None, True

                response.raise_for_status()
                data = response.json()
                text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                if not text:
                    raise RuntimeError("Gemini mengembalikan teks kosong.")
                time.sleep(5)
                return text, False
            except Exception as error:
                last_error = error
                if attempt < 3:
                    time.sleep(2 ** attempt)

        raise RuntimeError(
            f"Gemini API model {model_name} gagal setelah 4 percobaan: {last_error}"
        ) from last_error

    text, quota_limited = request_model(TEXT_MODEL)
    if text is not None:
        return text
    if quota_limited:
        print(
            f"{TEXT_MODEL} tetap terkena limit setelah retry; "
            f"beralih ke {FALLBACK_TEXT_MODEL}."
        )
        fallback_text, fallback_quota_limited = request_model(FALLBACK_TEXT_MODEL)
        if fallback_text is not None:
            return fallback_text
        if fallback_quota_limited:
            raise RuntimeError(
                f"Gemini quota/rate limit pada {TEXT_MODEL} dan "
                f"{FALLBACK_TEXT_MODEL} setelah seluruh percobaan."
            )
    raise RuntimeError(f"Gemini API gagal pada model {TEXT_MODEL}.")


def call_gemini_json(role: str, prompt: str, agent_name: str = "") -> dict:
    response = call_gemini_text(
        f"Ikuti tugas berikut dan keluarkan hanya satu objek JSON valid tanpa markdown:\n{prompt}",
        f"Kamu adalah {role} dalam tim produksi Shorts edukasi Indonesia Jadi Gini.",
        agent_name=agent_name,
    )
    result = _parse_model_json(response)
    if not isinstance(result, dict):
        raise RuntimeError(f"Output {role} harus berupa objek JSON.")
    return result


def main():
    arguments = sys.argv[1:]
    if arguments and arguments[0].lower() == "buat_video":
        arguments = arguments[1:]
    elif arguments and arguments[0].lower() in {"setuju", "revisi"}:
        raise ValueError(f"Aksi {arguments[0]!r} tidak didukung oleh pipeline produksi saat ini.")
    requested_topic = os.getenv("DISPATCH_TOPIC", "").strip() or " ".join(arguments).strip()
    request_id = TELEGRAM_UPDATE_ID or os.getenv("GITHUB_RUN_ID", "").strip() or str(uuid4())

    pending = load_json(PENDING_UPLOAD_FILE, {})
    if isinstance(pending, dict) and pending.get("status") == "WAITING_APPROVAL":
        message = (
            f"Video '{pending.get('judul', 'tanpa judul')}' masih menunggu approval. "
            "Balas /approve atau /reject sebelum membuat video berikutnya."
        )
        update_office_status(
            system_status="IDLE",
            stage="WAITING_APPROVAL",
            topic=pending.get("judul", ""),
            series=pending.get("seri", ""),
            metric_values={"waiting_approval": 1},
            message=message,
        )
        send_telegram_text(message)
        return

    allowed, used_count, duplicate_request = check_and_increment_quota(request_id)
    if not allowed:
        message = (
            "Permintaan ini sudah pernah diproses; produksi duplikat dibatalkan."
            if duplicate_request
            else f"Kuota harian penuh ({used_count}/{MAX_DAILY_VIDEOS})."
        )
        update_office_status(
            system_status="IDLE",
            stage="KUOTA_PENUH" if not duplicate_request else "DUPLIKAT_DIBATALKAN",
            topic=requested_topic,
            message=message,
        )
        if duplicate_request:
            send_telegram_text(message)
            return
        send_telegram_text(
            f"🛑 Kuota harian sudah penuh ({used_count}/{MAX_DAILY_VIDEOS} video hari ini). "
            "Reset otomatis besok pukul 00:00 WIB."
        )
        return

    production_complete = False
    active_agent = None
    topic_title = requested_topic or "Menentukan topik baru"
    try:
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        history = load_topic_history()
        update_office_status(
            system_status="BEKERJA",
            stage="RISER",
            topic=topic_title,
            message=f"Produksi dimulai. Kuota hari ini {used_count}/{MAX_DAILY_VIDEOS}.",
            reset_agents=True,
        )
        send_telegram_text(
            f"⚙️ Tim {len(PRODUCTION_DIVISIONS)} divisi "
            f"({' → '.join(PRODUCTION_DIVISIONS)}) mulai bekerja "
            f"(Kuota hari ini: {used_count}/{MAX_DAILY_VIDEOS})..."
        )

        # 1. NARA — Riset Topik Viral + pemeriksaan tema berulang
        active_agent = "Nara"
        set_agent_status(
            active_agent,
            "BEKERJA",
            "Riset topik dan pemeriksaan anti-duplikat",
            topic=topic_title,
            stage="RISER",
            message="Nara memulai riset topik dan pemeriksaan riwayat.",
        )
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
                    agent_name="Nara",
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
                    agent_name="Nara",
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
        if requested_topic:
            is_duplicate, reason = cek_apakah_tema_duplikat(info_tema, history)
            if is_duplicate:
                warning = (
                    f"⚠️ Topik manual '{topic_title}' mirip dengan riwayat ({reason}); "
                    "produksi tetap dilanjutkan."
                )
                print(warning)
                send_telegram_text(warning)
        set_agent_status(
            "Nara",
            "SELESAI",
            "Riset topik dan pemeriksaan anti-duplikat",
            topic=topic_title,
            series=info_tema["seri"],
            stage="NASKAH",
            output=nara_out,
            metric_delta={"riset": 1},
            message=f"Nara menyelesaikan riset: {topic_title}.",
        )

        # 2. BIMA — Naskah VO (< 60 detik)
        active_agent = "Bima"
        set_agent_status(
            active_agent,
            "BEKERJA",
            "Menulis naskah Shorts",
            topic=topic_title,
            series=info_tema["seri"],
            stage="NASKAH",
        )
        bima_data = call_gemini_json(
            "Bima — Penulis Naskah",
            f"Tulis naskah Shorts Bahasa Indonesia berdasarkan riset Nara berikut:\n{nara_out}\n"
            "Durasi 40–55 detik dan 95–120 kata untuk narasi. Hook kuat di awal, "
            "bahasa lisan natural, tanpa salam, dan sertakan jembatan 'Nah, jadi gini...'. "
            'Keluarkan JSON {"naskah":"narasi lengkap","hook":"hook","poin_fakta":["fakta"]}.',
            agent_name="Bima",
        )
        bima_out = str(bima_data.get("naskah", "")).strip()
        if not bima_out:
            raise RuntimeError("Bima menghasilkan naskah kosong.")
        word_count = len(bima_out.split())
        if word_count < 95 or word_count > 120:
            raise RuntimeError(
                f"Naskah Bima harus 95–120 kata; hasilnya {word_count} kata."
            )
        set_agent_status(
            "Bima",
            "SELESAI",
            "Menulis naskah Shorts",
            stage="REFERENSI VISUAL",
            output=bima_out,
            metric_delta={"naskah": 1},
            message="Bima menyelesaikan naskah.",
        )

        # 3. KIRANA — Referensi Visual & Motion Graphic
        active_agent = "Kirana"
        set_agent_status(
            active_agent,
            "BEKERJA",
            "Menyusun storyboard dan referensi visual",
            stage="REFERENSI VISUAL",
        )
        ref_style = load_reference_style()
        ref_style_hint = ""
        if ref_style:
            palet_str = json.dumps(ref_style.get("palet", {}), ensure_ascii=False)
            ref_style_hint = (
                f" Ikuti gaya referensi aktif: palet {palet_str}, "
                f"latar '{ref_style.get('latar', '')}', "
                f"cutout '{ref_style.get('cutout', '')}', "
                f"tipografi '{ref_style.get('tipografi', '')}', "
                f"animasi '{ref_style.get('animasi', '')}', "
                f"transisi '{ref_style.get('transisi', '')}'."
            )
        kirana_data = call_gemini_json(
            "Kirana — Referensi Motion Graphic",
            f"Buat tepat 5 scene referensi motion graphic untuk topik {topic_title}, "
            f"berdasarkan naskah: {bima_out}. Gunakan palet {PALETTE};{ref_style_hint} tiap scene memiliki "
            "nomor, durasi_detik, visual, teks_layar (maksimal 4 kata), warna_latar, "
            "warna_aksen, dan transisi. Total durasi harus di bawah 60 detik. "
            'Keluarkan JSON {"scene":[{"nomor":1,"durasi_detik":8,"visual":"..."}]}.',
            agent_name="Kirana",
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
        set_agent_status(
            "Kirana",
            "SELESAI",
            "Menyusun storyboard dan referensi visual",
            stage="VOICE OVER",
            output=kirana_out,
            message="Kirana menyelesaikan 5 scene storyboard.",
        )

        # 4. RAKA — Skrip dan File Audio VO
        active_agent = "Raka"
        set_agent_status(
            active_agent,
            "BEKERJA",
            "Menyiapkan naskah voice-over",
            stage="VOICE OVER",
        )
        raka_data = call_gemini_json(
            "Raka — Skrip Voice Over",
            f"Rapikan naskah Bima berikut menjadi skrip siap baca VO. Pertahankan fakta "
            f"dan durasi di bawah 60 detik; tambahkan arahan jeda dan tekanan pada gaya_baca.\n"
            f"Naskah: {bima_out}\n"
            'Keluarkan JSON {"skrip_vo":"teks VO final","gaya_baca":"arahan intonasi singkat"}.',
            agent_name="Raka",
        )
        raka_script = str(raka_data.get("skrip_vo", "")).strip()
        if not raka_script:
            raise RuntimeError("Raka menghasilkan skrip VO kosong.")
        raka_out = json.dumps(raka_data, ensure_ascii=False, indent=2)
        vo_mp3_path = os.path.join(OUTPUT_DIR, "raka_vo.mp3")
        vo_created = False
        set_agent_status(
            "Raka",
            "SELESAI",
            "Menyiapkan naskah voice-over",
            stage="TIMELINE & QC",
            output=raka_script,
            message="Raka menyelesaikan skrip voice-over.",
        )

        # 5. ARKA — Spesifikasi Timeline & QC
        active_agent = "Arka"
        set_agent_status(
            active_agent,
            "BEKERJA",
            "Menyusun timeline dan checklist QC",
            stage="TIMELINE & QC",
        )
        arka_data = call_gemini_json(
            "Arka — Timeline dan Quality Control",
            f"Buat spesifikasi timeline dan checklist QC untuk 5 scene berikut:\n{kirana_out}\n"
            f"Audio VO: {raka_script}. Total durasi harus di bawah 60 detik; format vertikal "
            "9:16, 1080x1920. Periksa keterbacaan teks, konsistensi palet, sinkronisasi VO, "
            'dan akurasi fakta. Keluarkan JSON {"timeline":[...],"qc":["..."],"durasi_total_detik":40}.',
            agent_name="Arka",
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
        set_agent_status(
            "Arka",
            "SELESAI",
            "Menyusun timeline dan checklist QC",
            stage="METADATA",
            output=arka_out,
            message="Arka menyelesaikan timeline dan quality checklist.",
        )

        # 6. DIRA — Caption, Deskripsi & Hashtag
        active_agent = "Dira"
        set_agent_status(
            active_agent,
            "BEKERJA",
            "Menulis caption dan metadata publikasi",
            stage="METADATA",
        )
        dira_data = call_gemini_json(
            "Dira — Metadata Publikasi",
            f"Buat metadata YouTube Shorts untuk topik {topic_title} dan naskah: {bima_out}. "
            'Keluarkan JSON {"caption":"...","deskripsi":"...","hashtag":["#1","#2","#3","#4","#5"]}. '
            "Caption harus menarik, deskripsi akurat, dan hashtag relevan.",
            agent_name="Dira",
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
        set_agent_status(
            "Dira",
            "SELESAI",
            "Menulis caption dan metadata publikasi",
            stage="KOMUNITAS",
            output=dira_out,
            message="Dira menyelesaikan metadata publikasi.",
        )

        # 7. TARI — Balasan Komentar
        active_agent = "Tari"
        set_agent_status(
            active_agent,
            "BEKERJA",
            "Menyiapkan komentar pin dan balasan komunitas",
            stage="KOMUNITAS",
        )
        tari_data = call_gemini_json(
            "Tari — Komunitas",
            f"Buat satu komentar pin dan tepat tiga balasan komentar yang ramah untuk topik "
            f"{topic_title}. Ajak diskusi dengan natural dan sopan. Keluarkan JSON "
            '{"pin_komentar":"...","balasan":["...","...","..."]}.',
            agent_name="Tari",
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
        set_agent_status(
            "Tari",
            "SELESAI",
            "Menyiapkan komentar pin dan balasan komunitas",
            stage="UPLOAD",
            output=tari_out,
            message="Tari menyelesaikan paket komunitas.",
        )

        # 8. SORA — Ringkasan Upload Otomatis
        active_agent = "Sora"
        set_agent_status(
            active_agent,
            "BEKERJA",
            "Menyiapkan ringkasan upload dan jadwal",
            stage="UPLOAD",
        )
        sora_data = call_gemini_json(
            "Sora — Ringkasan Upload",
            f"Buat ringkasan paket siap upload channel Jadi Gini dari metadata berikut: "
            f"{dira_out}; topik {topic_title}; seri {info_tema['seri']}. Keluarkan JSON "
            '{"ringkasan_upload":"...","judul":"...","catatan":"..."}. '
            f"Slot jadwal WIB yang tersedia: "
            f"{', '.join(f'{hour:02d}:00' for hour in YOUTUBE_PEAK_HOURS_WIB)}; "
            "penentuan jam terbaik dilakukan scheduler dari data views channel.",
            agent_name="Sora",
        )
        if not all(
            isinstance(sora_data.get(field), str) and sora_data[field].strip()
            for field in ("ringkasan_upload", "judul", "catatan")
        ):
            raise RuntimeError("Sora wajib melengkapi ringkasan, judul, dan catatan upload.")
        sora_out = json.dumps(sora_data, ensure_ascii=False, indent=2)
        set_agent_status(
            "Sora",
            "SELESAI",
            "Menyiapkan ringkasan upload dan jadwal",
            stage="RENDER",
            output=sora_out,
            message="Sora menyiapkan metadata; upload menunggu persetujuan manusia.",
        )

        active_agent = "Raka"
        set_agent_status(
            "Raka",
            "BEKERJA",
            "Membuat audio voice-over 1 paragraf utuh",
            stage="VOICE OVER",
            message="Raka mulai membuat audio VO utuh yang disinkronkan dengan storyboard.",
        )
        active_agent = "Sora"
        set_agent_status(
            "Sora",
            "BEKERJA",
            "Merender video vertikal dan menyiapkan preview",
            stage="RENDER",
            topic=topic_title,
            series=info_tema["seri"],
        )
        print("Renderer otomatis memproses VO dan storyboard ke MP4 vertikal...")
        vo_mp3_path = render_production_video(
            topic_title,
            info_tema["seri"],
            raka_script,
            scenes,
        )
        vo_created = True
        set_agent_status(
            "Raka",
            "SELESAI",
            "Membuat audio voice-over 1 paragraf utuh",
            stage="RENDER",
            output=f"Audio VO selesai: {vo_mp3_path}",
            metric_delta={"vo": 1},
            message="Audio voice-over Raka selesai.",
        )
        set_agent_status(
            "Sora",
            "SELESAI",
            "Merender video vertikal dan menyiapkan preview",
            stage="MENUNGGU APPROVAL",
            output=f"Render MP4 selesai: {VIDEO_OUTPUT_FILE}",
            metric_delta={"render": 1},
            message="Render MP4 selesai; menunggu persetujuan sebelum upload.",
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
            f"[6. DIRA — METADATA]\n{dira_out}\n\n"
            f"[7. TARI — KOMENTAR]\n{tari_out}\n\n"
            f"[8. SORA — UPLOAD]\n{sora_out}\n\n"
            f"===========================================\n"
            f"=== HASIL RENDER OTOMATIS ===\n"
            f"MP4: {VIDEO_OUTPUT_FILE} (1080x1920, maksimal 15 MB)\n"
            f"Voice over Raka: {vo_mp3_path}\n"
            f"Render MP4 dan assembly sudah selesai otomatis.\n"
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
        video_title = sora_data["judul"].strip()
        if "#shorts" not in video_title.lower():
            video_title = f"{video_title[:92].rstrip()} #Shorts"
        else:
            video_title = video_title[:100]
        upload_metadata = {
            "judul": video_title,
            "deskripsi": description.strip(),
            "seri": info_tema["seri"],
            "dibuat_pada": datetime.now(WIB).isoformat(timespec="seconds"),
            "status": "WAITING_APPROVAL",
            "request_id": request_id,
        }
        production_complete = True

        delivery_errors = []
        try:
            telegram_file_id = send_telegram_video(
                VIDEO_OUTPUT_FILE,
                caption=f"{video_title}\n{caption}\n\nBalas /approve untuk menjadwalkan atau /reject untuk menolak.",
                request_id=request_id,
            )
            upload_metadata["telegram_file_id"] = telegram_file_id
            persist_pending_upload(upload_metadata)
            update_office_status(
                system_status="IDLE",
                stage="WAITING_APPROVAL",
                topic=topic_title,
                series=info_tema["seri"],
                metric_values={"waiting_approval": 1},
                message=f"Preview {topic_title} terkirim dan menunggu persetujuan.",
            )
        except Exception as error:
            delivery_errors.append(f"Telegram MP4: {error}")
            print(f"Gagal mengirim MP4 ke Telegram: {error}")
            upload_metadata["status"] = "DELIVERY_FAILED"
            upload_metadata["error"] = str(error)[:500]
            persist_pending_upload(upload_metadata)
            update_office_status(
                system_status="IDLE",
                stage="DELIVERY_FAILED",
                topic=topic_title,
                series=info_tema["seri"],
                metric_values={"waiting_approval": 0},
                message=f"Gagal mengirim preview Telegram: {str(error)[:200]}",
            )
        try:
            send_telegram_file(packet_path, caption=f"Paket produksi — {topic_title}", as_audio=False)
        except Exception as error:
            delivery_errors.append(f"Paket produksi: {error}")
            print(f"Gagal mengirim paket produksi: {error}")
        if vo_created:
            try:
                send_telegram_file(vo_mp3_path, caption=f"VO Raka — {topic_title}", as_audio=True, agent_name="raka")
            except Exception as error:
                delivery_errors.append(f"VO Raka: {error}")
                print(f"Gagal mengirim audio VO: {error}")

        delivery_status = (
            "MP4, paket produksi, dan audio VO telah dikirim ke Telegram."
            if not delivery_errors
            else "Ada kendala pengiriman Telegram: " + "; ".join(delivery_errors)
        )
        approval_status = (
            "⏸️ Video menunggu approval. Gunakan tombol pada preview atau balas /approve; "
            "balas /reject untuk menolak."
            if upload_metadata["status"] == "WAITING_APPROVAL"
            else "Preview gagal dikirim; cek log GitHub Actions sebelum mencoba lagi."
        )
        send_telegram_text(
            f"✅ Selesai! ({used_count}/{MAX_DAILY_VIDEOS} hari ini)\n"
            f"🎬 Topik: {topic_title}\n\n"
            f"{caption}\n{' '.join(hashtags)}\n\n"
            f"📦 {delivery_status}\n{approval_status}"
        )

    except Exception as e:
        refund_error = None
        try:
            update_office_status(
                system_status="IDLE",
                stage="ERROR",
                topic=topic_title,
                agent=active_agent,
                agent_status="SELESAI" if active_agent else None,
                task=f"Gagal pada tahap {active_agent or 'produksi'}",
                output=f"Error: {str(e)[:400]}",
                metric_delta={"error": 1},
                metric_values={"waiting_approval": 0} if not production_complete else None,
                message=f"Error produksi: {str(e)[:200]}",
            )
        except Exception as status_error:
            print(f"Gagal memperbarui status kantor setelah error: {status_error}")
        if not production_complete:
            try:
                refund_quota(request_id)
            except Exception as error:
                refund_error = error

        if production_complete:
            failure_message = (
                f"⚠️ Produksi '{topic_title}' dan render MP4 selesai serta tercatat, "
                f"tetapi ada kendala setelah produksi. Kuota tetap digunakan. Error: {e}"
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
