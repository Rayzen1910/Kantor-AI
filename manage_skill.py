import argparse
from datetime import datetime, timezone, timedelta
import io
import json
import os
from pathlib import PurePosixPath
import re
import stat
import zipfile

import requests


AGENTS = ("nara", "bima", "kirana", "raka", "arka", "dira", "tari", "sora")
TEXT_EXTENSIONS = {".md", ".txt", ".json"}
MAX_ARCHIVE_BYTES = 10 * 1024 * 1024
MAX_FILES = 100
MAX_TOTAL_TEXT_BYTES = 100_000
MAX_INSTRUCTION_CHARS = 30_000
SKILLS_FILE = "skills_agen.json"
SKILLS_DIR = "skills"
WIB = timezone(timedelta(hours=7))


def default_agent_skill(agent_name):
    return {
        "nama_skill": "Default",
        "deskripsi": f"Instruksi bawaan agen {agent_name.title()}.",
        "instruksi_lengkap": "",
        "daftar_file": [],
        "updated_at": None,
    }


def validate_agent_name(agent_name):
    normalized = str(agent_name or "").strip().lower()
    if normalized not in AGENTS:
        raise ValueError(f"Agen tidak dikenal: {agent_name!r}.")
    return normalized


def _safe_archive_path(name):
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        not normalized
        or normalized.startswith("/")
        or re.match(r"^[A-Za-z]:", normalized)
        or any(part in {"", ".", ".."} for part in normalized.split("/"))
        or any(ord(char) < 32 for char in normalized)
    ):
        raise ValueError(f"Path ZIP tidak aman: {name!r}.")
    return path


def parse_skill_archive(archive_bytes):
    if not archive_bytes or len(archive_bytes) > MAX_ARCHIVE_BYTES:
        raise ValueError("File ZIP kosong atau lebih besar dari batas 10 MB.")

    extracted = {}
    total_bytes = 0
    try:
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
            members = archive.infolist()
            if len(members) > MAX_FILES:
                raise ValueError(f"ZIP melebihi batas {MAX_FILES} file.")
            for member in members:
                if member.is_dir():
                    continue
                path = _safe_archive_path(member.filename)
                mode = member.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise ValueError(f"ZIP tidak boleh berisi symlink: {member.filename}.")
                if path.suffix.lower() not in TEXT_EXTENSIONS:
                    continue
                if member.file_size > MAX_TOTAL_TEXT_BYTES:
                    raise ValueError(f"File skill terlalu besar: {member.filename}.")
                total_bytes += member.file_size
                if total_bytes > MAX_TOTAL_TEXT_BYTES:
                    raise ValueError("Isi teks ZIP melebihi batas 100 KB.")
                content = archive.read(member)
                try:
                    text = content.decode("utf-8-sig").strip()
                except UnicodeDecodeError as error:
                    raise ValueError(f"File harus menggunakan UTF-8: {member.filename}.") from error
                if not text:
                    raise ValueError(f"File teks kosong: {member.filename}.")
                if path.suffix.lower() == ".json":
                    try:
                        json.loads(text)
                    except json.JSONDecodeError as error:
                        raise ValueError(f"JSON tidak valid: {member.filename}.") from error
                safe_name = path.as_posix()
                if safe_name.casefold() in {item.casefold() for item in extracted}:
                    raise ValueError(f"Nama file duplikat di dalam ZIP: {safe_name}.")
                extracted[safe_name] = text
    except zipfile.BadZipFile as error:
        raise ValueError("Dokumen Telegram bukan arsip ZIP yang valid.") from error

    if not extracted:
        raise ValueError("ZIP harus berisi setidaknya satu file .md, .txt, atau .json.")

    ordered_names = sorted(
        extracted,
        key=lambda name: (name.casefold() != "skill.md", name.casefold()),
    )
    instruction = "\n\n".join(
        f"--- {name} ---\n{extracted[name]}" for name in ordered_names
    )
    if len(instruction) > MAX_INSTRUCTION_CHARS:
        raise ValueError(
            f"Instruksi gabungan terlalu panjang (maksimal {MAX_INSTRUCTION_CHARS} karakter)."
        )
    return extracted, instruction


def _load_config():
    if not os.path.exists(SKILLS_FILE):
        return {agent: default_agent_skill(agent) for agent in AGENTS}
    with open(SKILLS_FILE, "r", encoding="utf-8") as file:
        config = json.load(file)
    if not isinstance(config, dict):
        raise ValueError(f"{SKILLS_FILE} harus berupa objek JSON.")
    for agent in AGENTS:
        value = config.get(agent)
        if not isinstance(value, dict):
            config[agent] = default_agent_skill(agent)
        else:
            config[agent] = {
                **default_agent_skill(agent),
                **value,
            }
    return config


def _remove_previous_skill_files(agent_name, previous):
    listed_files = previous.get("daftar_file", [])
    if not isinstance(listed_files, list):
        raise ValueError(f"Daftar file skill {agent_name} tidak valid.")
    agent_root = os.path.abspath(os.path.join(SKILLS_DIR, agent_name))
    for relative_name in listed_files:
        if not isinstance(relative_name, str):
            raise ValueError(f"Path file skill {agent_name} tidak valid.")
        path = _safe_archive_path(relative_name)
        if path.suffix.lower() not in TEXT_EXTENSIONS:
            raise ValueError(f"Ekstensi file skill lama tidak diizinkan: {relative_name}.")
        target = os.path.abspath(os.path.join(agent_root, *path.parts))
        if os.path.commonpath((agent_root, target)) != agent_root:
            raise ValueError(f"Path file skill keluar dari folder agen: {relative_name}.")
        if os.path.isfile(target):
            os.remove(target)


def install_skill(agent_name, archive_bytes, archive_name):
    agent = validate_agent_name(agent_name)
    files, instruction = parse_skill_archive(archive_bytes)
    config = _load_config()
    previous = config[agent]
    _remove_previous_skill_files(agent, previous)

    agent_root = os.path.abspath(os.path.join(SKILLS_DIR, agent))
    for relative_name, text in files.items():
        path = _safe_archive_path(relative_name)
        target = os.path.abspath(os.path.join(agent_root, *path.parts))
        if os.path.commonpath((agent_root, target)) != agent_root:
            raise ValueError(f"Path file skill keluar dari folder agen: {relative_name}.")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\n") as file:
            file.write(text + "\n")

    skill_name = os.path.basename(archive_name or "custom-skill.zip")
    skill_name = re.sub(r"\.zip$", "", skill_name, flags=re.IGNORECASE).strip()[:80]
    if not skill_name:
        skill_name = "Custom Skill"
    skill_md = next(
        (text for name, text in files.items() if name.casefold() == "skill.md"),
        "",
    )
    description_match = re.search(
        r"(?im)^\s*description\s*:\s*(.+?)\s*$", skill_md
    )
    description = (
        description_match.group(1).strip()[:500]
        if description_match
        else f"Skill khusus untuk agen {agent.title()}."
    )
    config[agent] = {
        "nama_skill": skill_name,
        "deskripsi": description,
        "instruksi_lengkap": instruction,
        "daftar_file": sorted(files),
        "updated_at": datetime.now(WIB).isoformat(timespec="seconds"),
    }
    with open(SKILLS_FILE, "w", encoding="utf-8", newline="\n") as file:
        json.dump(config, file, ensure_ascii=False, indent=2)
        file.write("\n")
    return config[agent]


def download_telegram_file(file_id, token):
    if not token:
        raise RuntimeError("BOT_NARA belum diatur.")
    response = requests.get(
        f"https://api.telegram.org/bot{token}/getFile",
        params={"file_id": file_id},
        timeout=30,
    )
    response.raise_for_status()
    result = response.json()
    if not result.get("ok") or not result.get("result", {}).get("file_path"):
        raise RuntimeError("Telegram tidak mengembalikan lokasi dokumen ZIP.")
    file_details = result["result"]
    if int(file_details.get("file_size", 0)) > MAX_ARCHIVE_BYTES:
        raise ValueError("File ZIP lebih besar dari batas 10 MB.")
    file_path = file_details["file_path"]
    download = requests.get(
        f"https://api.telegram.org/file/bot{token}/{file_path}",
        timeout=60,
        stream=True,
    )
    download.raise_for_status()
    content_length = download.headers.get("Content-Length")
    if content_length and int(content_length) > MAX_ARCHIVE_BYTES:
        raise ValueError("File ZIP lebih besar dari batas 10 MB.")
    chunks = []
    total_bytes = 0
    for chunk in download.iter_content(chunk_size=64 * 1024):
        if not chunk:
            continue
        total_bytes += len(chunk)
        if total_bytes > MAX_ARCHIVE_BYTES:
            raise ValueError("File ZIP lebih besar dari batas 10 MB.")
        chunks.append(chunk)
    content = b"".join(chunks)
    if not content:
        raise ValueError("File ZIP kosong atau lebih besar dari batas 10 MB.")
    return content


def send_confirmation(token, chat_id, agent_name, file_names):
    if not token or not chat_id:
        raise RuntimeError("BOT_NARA dan TELEGRAM_CHAT_ID wajib untuk konfirmasi.")
    file_list = "\n".join(f"• {name}" for name in file_names)
    response = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data={
            "chat_id": chat_id,
            "text": (
                f"Skill untuk {agent_name.title()} berhasil dipasang.\n"
                f"File:\n{file_list}"
            )[:4000],
        },
        timeout=30,
    )
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram gagal mengirim konfirmasi: {result.get('description', 'respons tidak valid')}."
        )


def main():
    parser = argparse.ArgumentParser(description="Memasang custom skill ZIP untuk agen.")
    parser.add_argument("--notify-only", action="store_true")
    arguments = parser.parse_args()
    token = (
        os.getenv("BOT_NARA", "").strip()
        or os.getenv("TELEGRAM_BOT_TOKEN_NARA", "").strip()
        or os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    )
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if arguments.notify_only:
        agent = validate_agent_name(os.getenv("SKILL_AGENT", ""))
        file_names = json.loads(os.getenv("SKILL_FILES_JSON", "[]"))
        if not isinstance(file_names, list) or not all(
            isinstance(name, str) for name in file_names
        ):
            raise ValueError("Daftar file untuk konfirmasi tidak valid.")
        send_confirmation(token, chat_id, agent, file_names)
        return

    agent = validate_agent_name(os.getenv("SKILL_AGENT", ""))
    file_id = os.getenv("SKILL_FILE_ID", "").strip()
    if not file_id:
        raise RuntimeError("SKILL_FILE_ID wajib diisi dari repository_dispatch.")
    archive_name = os.getenv("SKILL_FILE_NAME", "custom-skill.zip")
    archive_bytes = download_telegram_file(file_id, token)
    skill = install_skill(agent, archive_bytes, archive_name)
    output = os.getenv("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as file:
            file.write(f"skill_name={skill['nama_skill']}\n")
            file.write(f"files_json={json.dumps(skill['daftar_file'], ensure_ascii=False)}\n")
    print(f"Installed {skill['nama_skill']} for {agent}: {', '.join(skill['daftar_file'])}")


if __name__ == "__main__":
    main()
