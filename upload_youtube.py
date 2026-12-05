import base64
from datetime import datetime, timedelta, timezone
import json
import os
import re
import tempfile
import time
from uuid import uuid4

import requests


WIB = timezone(timedelta(hours=7))
YOUTUBE_PEAK_HOURS_WIB = (5, 9, 12, 17, 21)
SCHEDULE_FILE = "jadwal_upload.json"
PENDING_FILE = "pending_upload.json"
OFFICE_STATUS_FILE = "status_kantor.json"
GITHUB_API = "https://api.github.com"
TELEGRAM_API = "https://api.telegram.org"
YOUTUBE_SCOPE = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
BLOCKING_STATUSES = {"reserved", "uploading", "needs_review", "scheduled", "uploaded"}


def required_env(name):
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Environment variable {name} wajib diatur.")
    return value


def read_pending_upload():
    if not os.path.exists(PENDING_FILE):
        return {"judul": "", "deskripsi": "", "seri": "", "status": "IDLE"}
    with open(PENDING_FILE, "r", encoding="utf-8") as file:
        pending = json.load(file)
    if not isinstance(pending, dict):
        raise ValueError(f"{PENDING_FILE} harus berisi objek JSON.")
    for field in ("judul", "deskripsi", "seri"):
        if field not in pending:
            pending[field] = ""
        if not isinstance(pending[field], str):
            raise ValueError(f"{PENDING_FILE} field {field} harus berupa teks.")
    return pending


def _write_remote_json(file_name, data, message):
    token, repository, branch = _github_settings()
    url = f"{GITHUB_API}/repos/{repository}/contents/{file_name}"
    headers = _github_headers(token)
    content = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    for attempt in range(8):
        response = requests.get(
            url,
            headers=headers,
            params={"ref": branch},
            timeout=30,
        )
        if response.status_code == 404:
            sha = None
        else:
            response.raise_for_status()
            sha = response.json()["sha"]
        payload = {
            "message": message,
            "content": base64.b64encode(content).decode("ascii"),
            "branch": branch,
        }
        if sha:
            payload["sha"] = sha
        saved = requests.put(url, headers=headers, json=payload, timeout=30)
        if saved.status_code in (409, 422) and attempt < 7:
            time.sleep(0.25 * (attempt + 1))
            continue
        saved.raise_for_status()
        return
    raise RuntimeError(f"Gagal memperbarui {file_name} setelah beberapa konflik GitHub.")


def persist_pending_upload(pending):
    if os.getenv("GITHUB_TOKEN", "").strip() and os.getenv("GITHUB_REPOSITORY", "").strip():
        _write_remote_json(
            PENDING_FILE, pending, "chore: update pending YouTube approval"
        )
    else:
        with open(PENDING_FILE, "w", encoding="utf-8") as file:
            json.dump(pending, file, ensure_ascii=False, indent=2)


def validate_pending_approval(pending, request_id=""):
    if pending.get("status") != "WAITING_APPROVAL":
        raise RuntimeError("Tidak ada video yang sedang menunggu approval.")
    if not pending.get("telegram_file_id"):
        raise RuntimeError("Video menunggu approval tetapi file Telegram tidak tersedia.")
    if request_id and request_id != pending.get("request_id"):
        raise RuntimeError("Request approval tidak cocok dengan video yang sedang menunggu.")
    if not pending.get("request_id"):
        raise RuntimeError("Video pending tidak memiliki request_id untuk idempotensi.")


def update_office_status(message, pending, increment_error=False):
    token, repository, branch = _github_settings()
    url = f"{GITHUB_API}/repos/{repository}/contents/{OFFICE_STATUS_FILE}"
    headers = _github_headers(token)
    for attempt in range(8):
        response = requests.get(
            url,
            headers=headers,
            params={"ref": branch},
            timeout=30,
        )
        if response.status_code == 404:
            status = {
                "status_sistem": "IDLE",
                "batch_aktif": {"judul": "", "seri": "", "tahap": ""},
                "agen": {},
                "statistik": {
                    "tanggal": datetime.now(WIB).date().isoformat(),
                    "riset": 0,
                    "naskah": 0,
                    "vo": 0,
                    "render": 0,
                    "waiting_approval": 0,
                    "error": 0,
                },
                "logs": [],
            }
            sha = None
        else:
            response.raise_for_status()
            remote = response.json()
            sha = remote["sha"]
            status = json.loads(
                base64.b64decode(re.sub(r"\s", "", remote["content"])).decode("utf-8")
            )
        if not isinstance(status, dict):
            raise ValueError(f"{OFFICE_STATUS_FILE} harus berisi objek JSON.")
        now = datetime.now(WIB).isoformat(timespec="seconds")
        status["updated_at"] = now
        status["status_sistem"] = "IDLE"
        status.setdefault("batch_aktif", {})
        status["batch_aktif"]["tahap"] = pending["status"]
        status["batch_aktif"]["judul"] = pending.get("judul", "")
        status["batch_aktif"]["seri"] = pending.get("seri", "")
        statistics = status.setdefault("statistik", {})
        if statistics.get("tanggal") != datetime.now(WIB).date().isoformat():
            statistics.update({
                "tanggal": datetime.now(WIB).date().isoformat(),
                "riset": 0,
                "naskah": 0,
                "vo": 0,
                "render": 0,
                "waiting_approval": 0,
                "error": 0,
            })
        statistics["waiting_approval"] = int(pending["status"] == "WAITING_APPROVAL")
        if increment_error:
            statistics["error"] = int(statistics.get("error", 0)) + 1
        logs = status.setdefault("logs", [])
        logs.append({"waktu": now, "agen": "Sora", "pesan": message[:300]})
        status["logs"] = logs[-30:]
        content = json.dumps(status, ensure_ascii=False, indent=2).encode("utf-8")
        payload = {
            "message": "chore: update YouTube approval status",
            "content": base64.b64encode(content).decode("ascii"),
            "branch": branch,
        }
        if sha:
            payload["sha"] = sha
        saved = requests.put(url, headers=headers, json=payload, timeout=30)
        if saved.status_code in (409, 422) and attempt < 7:
            time.sleep(0.25 * (attempt + 1))
            continue
        saved.raise_for_status()
        return
    raise RuntimeError("Gagal memperbarui status kantor setelah beberapa konflik GitHub.")


def _github_settings():
    token = required_env("GITHUB_TOKEN")
    repository = required_env("GITHUB_REPOSITORY")
    branch = os.getenv("GITHUB_REF_NAME", "main").strip() or "main"
    return token, repository, branch


def _github_headers(token):
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _schedule_url(repository):
    return f"{GITHUB_API}/repos/{repository}/contents/{SCHEDULE_FILE}"


def read_remote_schedule():
    token, repository, branch = _github_settings()
    response = requests.get(
        _schedule_url(repository),
        headers=_github_headers(token),
        params={"ref": branch},
        timeout=30,
    )
    if response.status_code == 404:
        return {"uploads": []}, None
    response.raise_for_status()
    remote_file = response.json()
    encoded = re.sub(r"\s", "", remote_file.get("content", ""))
    schedule = json.loads(base64.b64decode(encoded).decode("utf-8"))
    if not isinstance(schedule, dict) or not isinstance(schedule.get("uploads"), list):
        raise ValueError(f"{SCHEDULE_FILE} harus berisi objek JSON dengan array uploads.")
    return schedule, remote_file["sha"]


def write_remote_schedule(schedule, sha):
    token, repository, branch = _github_settings()
    content = json.dumps(schedule, ensure_ascii=False, indent=2).encode("utf-8")
    payload = {
        "message": "chore: update YouTube upload schedule",
        "content": base64.b64encode(content).decode("ascii"),
        "branch": branch,
    }
    if sha:
        payload["sha"] = sha
    response = requests.put(
        _schedule_url(repository),
        headers=_github_headers(token),
        json=payload,
        timeout=30,
    )
    if response.status_code in (409, 422):
        return False
    response.raise_for_status()
    return True


def _parse_publish_at(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=WIB)
    return parsed.astimezone(WIB)


def choose_publish_time(schedule, performance, now=None):
    now = now or datetime.now(WIB)
    if now.tzinfo is None:
        raise ValueError("Waktu sekarang harus memiliki zona waktu.")
    now = now.astimezone(WIB)

    occupied_dates = set()
    for upload in schedule["uploads"]:
        if not isinstance(upload, dict):
            raise ValueError(f"Entri dalam {SCHEDULE_FILE} harus berupa objek.")
        if upload.get("status") not in BLOCKING_STATUSES:
            continue
        publish_at = _parse_publish_at(upload.get("publish_at"))
        if not publish_at:
            raise ValueError("Entri jadwal aktif memiliki publish_at yang tidak valid.")
        occupied_dates.add(publish_at.date())

    slot_order = sorted(
        enumerate(YOUTUBE_PEAK_HOURS_WIB),
        key=lambda item: (-performance.get(item[1], 0), item[0]),
    )
    first_day = now.date()
    for day_offset in range(366):
        day = first_day + timedelta(days=day_offset)
        if day in occupied_dates:
            continue
        for _, hour in slot_order:
            candidate = datetime(
                day.year, day.month, day.day, hour, 0, tzinfo=WIB
            )
            if candidate >= now + timedelta(minutes=20):
                return candidate
    raise RuntimeError("Tidak ditemukan slot upload kosong dalam 366 hari.")


def reserve_publish_time(request_id, custom_title, performance):
    for attempt in range(8):
        schedule, sha = read_remote_schedule()
        existing = next(
            (
                upload
                for upload in schedule["uploads"]
                if upload.get("request_id") == request_id
            ),
            None,
        )
        if existing:
            if existing.get("status") in {"scheduled", "uploaded"}:
                return existing, False
            raise RuntimeError(
                "Permintaan upload ini sudah memiliki slot yang sedang diproses; "
                "periksa jadwal sebelum mencoba ulang."
            )

        publish_at = choose_publish_time(schedule, performance)
        reservation = {
            "request_id": request_id,
            "custom_title": custom_title,
            "publish_at": publish_at.isoformat(timespec="seconds"),
            "status": "reserved",
        }
        schedule["uploads"].append(reservation)
        if write_remote_schedule(schedule, sha):
            return reservation, True
        time.sleep(0.25 * (attempt + 1))
    raise RuntimeError("Gagal mengunci slot jadwal setelah beberapa konflik GitHub.")


def update_reservation(request_id, updates):
    for attempt in range(8):
        schedule, sha = read_remote_schedule()
        reservation = next(
            (
                upload
                for upload in schedule["uploads"]
                if upload.get("request_id") == request_id
            ),
            None,
        )
        if reservation is None:
            raise RuntimeError("Reservasi jadwal upload tidak ditemukan.")
        reservation.update(updates)
        if write_remote_schedule(schedule, sha):
            return reservation
        time.sleep(0.25 * (attempt + 1))
    raise RuntimeError("Gagal memperbarui jadwal setelah beberapa konflik GitHub.")


def download_telegram_video(file_id, token):
    try:
        metadata_response = requests.get(
            f"{TELEGRAM_API}/bot{token}/getFile",
            params={"file_id": file_id},
            timeout=30,
        )
    except requests.RequestException:
        raise RuntimeError("Tidak dapat menghubungi Telegram getFile API.") from None
    metadata = metadata_response.json()
    if not metadata_response.ok or not metadata.get("ok"):
        description = str(metadata.get("description", ""))
        if "too big" in description.lower() or "20 mb" in description.lower():
            raise RuntimeError(
                "Telegram tidak mengizinkan bot mengunduh file video di atas 20 MB. "
                "Kompres video atau gunakan local Bot API server."
            )
        raise RuntimeError(
            f"Telegram getFile gagal dengan HTTP {metadata_response.status_code}: "
            f"{description or 'respons tidak valid'}"
        )
    file_path = metadata.get("result", {}).get("file_path")
    if not metadata.get("ok") or not isinstance(file_path, str):
        raise RuntimeError("Telegram tidak mengembalikan file_path video.")
    if not file_path.lower().endswith(".mp4"):
        raise ValueError("Video Telegram harus berformat .mp4.")

    temp_file = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
    temp_path = temp_file.name
    try:
        with temp_file:
            try:
                download_response = requests.get(
                    f"{TELEGRAM_API}/file/bot{token}/{file_path}",
                    stream=True,
                    timeout=(30, 180),
                )
            except requests.RequestException:
                raise RuntimeError("Tidak dapat mengunduh file video dari Telegram.") from None
            with download_response as response:
                if not response.ok:
                    raise RuntimeError(
                        f"Unduhan video Telegram gagal dengan HTTP {response.status_code}."
                    )
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        temp_file.write(chunk)
        if os.path.getsize(temp_path) == 0:
            raise RuntimeError("File video yang diunduh kosong.")
        return temp_path
    except Exception:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
        raise


def resolve_upload_file(local_file, file_id, token):
    if local_file:
        path = os.path.abspath(local_file)
        if not os.path.isfile(path) or not path.lower().endswith(".mp4"):
            raise ValueError("UPLOAD_LOCAL_FILE harus menunjuk ke file MP4 yang tersedia.")
        if os.path.getsize(path) == 0:
            raise ValueError("File MP4 lokal kosong.")
        return path, False
    if not file_id:
        raise RuntimeError("UPLOAD_LOCAL_FILE atau UPLOAD_FILE_ID wajib diatur.")
    return download_telegram_video(file_id, token), True


def create_youtube_service():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    credentials = Credentials(
        token=None,
        refresh_token=required_env("YT_REFRESH_TOKEN"),
        token_uri="https://oauth2.googleapis.com/token",
        client_id=required_env("YT_CLIENT_ID"),
        client_secret=required_env("YT_CLIENT_SECRET"),
        scopes=YOUTUBE_SCOPE,
    )
    return build("youtube", "v3", credentials=credentials, cache_discovery=False)


def analyze_hourly_views(youtube):
    channels = youtube.channels().list(part="contentDetails", mine=True).execute()
    items = channels.get("items", [])
    if not items:
        raise RuntimeError("YouTube tidak menemukan channel untuk kredensial OAuth ini.")
    uploads_playlist = (
        items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    )

    video_ids = []
    page_token = None
    while len(video_ids) < 200:
        result = youtube.playlistItems().list(
            part="contentDetails",
            playlistId=uploads_playlist,
            maxResults=min(50, 200 - len(video_ids)),
            pageToken=page_token,
        ).execute()
        video_ids.extend(
            item["contentDetails"]["videoId"]
            for item in result.get("items", [])
            if item.get("contentDetails", {}).get("videoId")
        )
        page_token = result.get("nextPageToken")
        if not page_token:
            break

    views_by_hour = {hour: [] for hour in YOUTUBE_PEAK_HOURS_WIB}
    for start in range(0, len(video_ids), 50):
        result = youtube.videos().list(
            part="snippet,statistics",
            id=",".join(video_ids[start : start + 50]),
        ).execute()
        for video in result.get("items", []):
            published_at = video.get("snippet", {}).get("publishedAt")
            if not published_at:
                continue
            published = datetime.fromisoformat(
                published_at.replace("Z", "+00:00")
            ).astimezone(WIB)
            if published.hour in views_by_hour:
                view_count = int(video.get("statistics", {}).get("viewCount") or 0)
                views_by_hour[published.hour].append(view_count)

    return {
        hour: (
            sum(counts) / len(counts)
            if counts
            else 0
        )
        for hour, counts in views_by_hour.items()
    }


def upload_video(youtube, file_path, pending, title, publish_at):
    from googleapiclient.http import MediaFileUpload

    title = normalize_video_title(title)
    description = pending.get("deskripsi", "").strip()[:5000]

    request = youtube.videos().insert(
        part="snippet,status",
        body={
            "snippet": {
                "title": title,
                "description": description,
                "tags": ["Shorts", pending.get("seri", "")[:100]],
                "categoryId": "27",
            },
            "status": {
                "privacyStatus": "private",
                "publishAt": publish_at.isoformat(timespec="seconds"),
                "selfDeclaredMadeForKids": False,
            },
        },
        media_body=MediaFileUpload(
            file_path,
            mimetype="video/mp4",
            chunksize=8 * 1024 * 1024,
            resumable=True,
        ),
    )
    result = request.execute()
    video_id = result.get("id")
    if not video_id:
        raise RuntimeError("YouTube tidak mengembalikan ID video setelah upload.")
    return video_id


def normalize_video_title(title):
    title = title.strip()
    if not title:
        raise ValueError("Judul upload YouTube tidak boleh kosong.")
    if "#shorts" not in title.lower():
        return f"{title[:92].rstrip()} #Shorts"
    return title[:100]


def send_telegram_message(token, chat_id, text):
    try:
        response = requests.post(
            f"{TELEGRAM_API}/bot{token}/sendMessage",
            data={"chat_id": chat_id, "text": text[:4000]},
            timeout=30,
        )
    except requests.RequestException:
        raise RuntimeError("Tidak dapat menghubungi Telegram sendMessage API.") from None
    if not response.ok:
        raise RuntimeError(
            f"Telegram sendMessage gagal dengan HTTP {response.status_code}."
        )
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram sendMessage gagal: {result.get('description', 'respons tidak valid')}"
        )


def main():
    bot_token = (
        os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        or os.getenv("TELEGRAM_BOT_TOKEN_NARA", "").strip()
        or os.getenv("BOT_NARA", "").strip()
    )
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    file_path = None
    downloaded_file = False
    pending = {"status": "IDLE"}
    approval_mode = os.getenv("UPLOAD_APPROVAL", "").strip().lower() == "true"
    try:
        if not bot_token:
            raise RuntimeError("Environment variable TELEGRAM_BOT_TOKEN / BOT_NARA wajib diatur.")
        chat_id = required_env("TELEGRAM_CHAT_ID")
        local_file = os.getenv("UPLOAD_LOCAL_FILE", "").strip()
        file_id = os.getenv("UPLOAD_FILE_ID", "").strip()
        request_id = (
            os.getenv("UPLOAD_REQUEST_ID", "").strip()
            or os.getenv("GITHUB_RUN_ID", "").strip()
            or str(uuid4())
        )
        custom_title = os.getenv("UPLOAD_CUSTOM_TITLE", "").strip()
        pending = read_pending_upload()
        if approval_mode:
            requested_id = os.getenv("UPLOAD_REQUEST_ID", "").strip()
            validate_pending_approval(pending, requested_id)
            file_id = pending["telegram_file_id"]
            request_id = pending["request_id"]

        youtube = create_youtube_service()
        performance = analyze_hourly_views(youtube)
        file_path, downloaded_file = resolve_upload_file(local_file, file_id, bot_token)

        reservation, is_new = reserve_publish_time(
            request_id, custom_title, performance
        )
        if not is_new:
            video_id = reservation.get("video_id")
            link = f"https://www.youtube.com/watch?v={video_id}" if video_id else ""
            message = (
                f"Upload ini sudah dijadwalkan untuk "
                f"{reservation['publish_at']} WIB."
            )
            if link:
                message += f"\n{link}"
            if approval_mode:
                pending.update({
                    "status": "SCHEDULED",
                    "video_id": video_id,
                    "url": link,
                    "publish_at": reservation["publish_at"],
                })
                persist_pending_upload(pending)
                update_office_status(
                    "Video sudah dijadwalkan sebelumnya; approval diproses idempoten.",
                    pending,
                )
            send_telegram_message(bot_token, chat_id, message)
            return

        title = normalize_video_title(custom_title or pending.get("judul") or "Video Jadi Gini")
        try:
            video_id = upload_video(
                youtube,
                file_path,
                pending,
                title,
                _parse_publish_at(reservation["publish_at"]),
            )
        except Exception as error:
            update_reservation(
                request_id,
                {
                    "status": "needs_review",
                    "error": str(error)[:500],
                },
            )
            raise RuntimeError(
                "Upload YouTube gagal setelah slot dicadangkan; slot tetap dikunci "
                "agar tidak terjadi upload ganda. Periksa Actions dan YouTube Studio."
            ) from error

        link = f"https://www.youtube.com/watch?v={video_id}"
        update_reservation(
            request_id,
            {
                "status": "scheduled",
                "video_id": video_id,
                "url": link,
                "judul": title,
                "seri": pending["seri"],
            },
        )
        if approval_mode:
            pending.update({
                "status": "SCHEDULED",
                "video_id": video_id,
                "url": link,
                "publish_at": reservation["publish_at"],
            })
            persist_pending_upload(pending)
            update_office_status(
                f"Approval diterima; video dijadwalkan untuk {reservation['publish_at']}.",
                pending,
            )
        publish_at = _parse_publish_at(reservation["publish_at"])
        send_telegram_message(
            bot_token,
            chat_id,
            "✅ Video berhasil dijadwalkan.\n"
            f"Tayang: {publish_at.strftime('%Y-%m-%d %H:%M WIB')}\n"
            f"Judul: {title[:100]}\n{link}",
        )
    except Exception as error:
        print(f"Penjadwalan YouTube gagal: {error}")
        if os.getenv("GITHUB_TOKEN", "").strip() and os.getenv("GITHUB_REPOSITORY", "").strip():
            try:
                update_office_status(
                    f"Penjadwalan YouTube gagal: {str(error)[:200]}",
                    pending,
                    increment_error=True,
                )
            except Exception as status_error:
                print(f"Gagal memperbarui status kantor setelah error upload: {status_error}")
        if bot_token and chat_id:
            try:
                send_telegram_message(
                    bot_token,
                    chat_id,
                    f"❌ Penjadwalan YouTube gagal: {str(error)[:1500]}",
                )
            except Exception as notification_error:
                print(f"Gagal mengirim notifikasi error ke Telegram: {notification_error}")
        raise
    finally:
        if downloaded_file and file_path and os.path.exists(file_path):
            os.unlink(file_path)


if __name__ == "__main__":
    main()
