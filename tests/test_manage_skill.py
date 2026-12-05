import io
import json
import os
import tempfile
import unittest
import zipfile
from unittest.mock import patch

import manage_skill


def make_zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


class SkillArchiveTests(unittest.TestCase):
    def test_reads_text_files_and_prioritizes_skill_markdown(self):
        archive = make_zip({
            "notes.json": '{"tone":"clear"}',
            "SKILL.md": "# Nara\n\ndescription: Riset dengan sumber tepercaya.",
            "refs.txt": "Kutip fakta secara hati-hati.",
            "image.png": b"not included",
        })

        files, instruction = manage_skill.parse_skill_archive(archive)

        self.assertEqual(set(files), {"SKILL.md", "notes.json", "refs.txt"})
        self.assertTrue(instruction.startswith("--- SKILL.md ---"))
        self.assertIn("--- notes.json ---", instruction)

    def test_rejects_traversal_invalid_json_and_empty_archives(self):
        with self.assertRaisesRegex(ValueError, "Path ZIP tidak aman"):
            manage_skill.parse_skill_archive(make_zip({"../SKILL.md": "unsafe"}))
        with self.assertRaisesRegex(ValueError, "JSON tidak valid"):
            manage_skill.parse_skill_archive(make_zip({"config.json": "{invalid"}))
        with self.assertRaisesRegex(ValueError, "setidaknya satu"):
            manage_skill.parse_skill_archive(make_zip({"image.png": b"data"}))

    def test_installs_skill_into_agent_folder_and_config(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = os.path.join(directory, "skills_agen.json")
            skills_dir = os.path.join(directory, "skills")
            with patch.object(manage_skill, "SKILLS_FILE", config_path), patch.object(
                manage_skill, "SKILLS_DIR", skills_dir
            ):
                skill = manage_skill.install_skill(
                    "Kirana",
                    make_zip({"SKILL.md": "# Storyboard\n\ndescription: Visual yang konsisten."}),
                    "storyboard.zip",
                )
                with open(config_path, "r", encoding="utf-8") as file:
                    saved = json.load(file)
                with open(os.path.join(skills_dir, "kirana", "SKILL.md"), encoding="utf-8") as file:
                    installed = file.read()

            self.assertEqual(skill["nama_skill"], "storyboard")
            self.assertEqual(skill["deskripsi"], "Visual yang konsisten.")
            self.assertIn("kirana", saved)
            self.assertEqual(saved["kirana"]["instruksi_lengkap"], skill["instruksi_lengkap"])
            self.assertIn("# Storyboard", installed)


if __name__ == "__main__":
    unittest.main()
