import os
import tempfile
import unittest

from upload_youtube import resolve_upload_file


class UploadSourceTests(unittest.TestCase):
    def test_local_mp4_is_used_without_marking_it_for_cleanup(self):
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as file:
            file.write(b"synthetic mp4")
            path = file.name
        try:
            resolved, downloaded = resolve_upload_file(path, "", "")
            self.assertEqual(resolved, os.path.abspath(path))
            self.assertFalse(downloaded)
            self.assertTrue(os.path.exists(path))
        finally:
            os.unlink(path)

    def test_missing_source_is_reported(self):
        with self.assertRaisesRegex(RuntimeError, "UPLOAD_LOCAL_FILE atau UPLOAD_FILE_ID"):
            resolve_upload_file("", "", "")

    def test_invalid_local_video_is_rejected(self):
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as file:
            file.write(b"not an mp4")
            path = file.name
        try:
            with self.assertRaisesRegex(ValueError, "file MP4"):
                resolve_upload_file(path, "", "")
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
