import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import analyze_reference
import manage_voice_ref


class FakeResponse:
    def __init__(self, payload=None, chunks=None):
        self._payload = payload or {}
        self._chunks = chunks or []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload

    def iter_content(self, chunk_size=65536):
        yield from self._chunks


class VoiceAndReferenceTests(unittest.TestCase):
    def test_save_voice_reference_writes_audio_and_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            voice_dir = Path(tmp) / "assets"
            config_file = Path(tmp) / "config" / "voice_settings.json"

            def fake_get(url, **kwargs):
                if "getFile" in url:
                    return FakeResponse({"ok": True, "result": {"file_path": "voice/file_1.ogg"}})
                return FakeResponse(chunks=[b"OggS-fake-audio-data"])

            with (
                patch.object(manage_voice_ref, "VOICE_DIR", voice_dir),
                patch.object(manage_voice_ref, "VOICE_CONFIG_FILE", config_file),
                patch.object(manage_voice_ref, "record_office_event"),
                patch.object(manage_voice_ref, "telegram_send_message") as mock_tg,
                patch.object(manage_voice_ref.requests, "get", side_effect=fake_get),
            ):
                config = manage_voice_ref.save_voice_reference(
                    "file-id-1", api_key="", bot_token="bot", chat_id="123"
                )
            self.assertTrue(any(voice_dir.glob("voice_sample.*")))
            self.assertTrue(config_file.is_file())
            self.assertTrue(config["active"])
            self.assertEqual(config["rate_edge_tts"], "+2%")
            mock_tg.assert_called_once()

    def test_download_telegram_reference_image_saves_scrapbook_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            visual_dir = Path(tmp) / "referensi" / "visual"

            def fake_get(url, **kwargs):
                if "getFile" in url:
                    return FakeResponse({"ok": True, "result": {"file_path": "photos/ref.png"}})
                return FakeResponse(chunks=[b"\x89PNG\r\n\x1a\nfake"])

            with patch.object(analyze_reference.requests, "get", side_effect=fake_get):
                saved = analyze_reference.download_telegram_reference_image(
                    "img-id-1", "bot", target_dir=visual_dir
                )
            self.assertTrue(saved.is_file())
            self.assertEqual(saved.name, "referensi_scrapbook.png")


if __name__ == "__main__":
    unittest.main()
