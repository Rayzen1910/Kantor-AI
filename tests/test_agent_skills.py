import unittest
from unittest.mock import patch

import studio_otonom


class GeminiSkillInjectionTests(unittest.TestCase):
    def test_custom_skill_is_sent_as_agent_system_instruction(self):
        response_data = {
            "candidates": [{
                "content": {"parts": [{"text": '{"ok":true}'}]}
            }]
        }

        class Response:
            status_code = 200
            text = ""

            def raise_for_status(self):
                return None

            def json(self):
                return response_data

        with (
            patch.object(studio_otonom, "GEMINI_API_KEY", "test-key"),
            patch.dict(
                studio_otonom.AGENT_SKILLS,
                {"dira": {
                    "nama_skill": "Metadata",
                    "deskripsi": "Aturan metadata.",
                    "instruksi_lengkap": "Selalu tulis deskripsi akurat.",
                }},
            ),
            patch.object(studio_otonom.requests, "post", return_value=Response()) as post,
            patch.object(studio_otonom.time, "sleep"),
        ):
            result = studio_otonom.call_gemini_json(
                "Dira — Metadata",
                "Buat metadata video.",
                agent_name="Dira",
            )

        self.assertEqual(result, {"ok": True})
        system_instruction = post.call_args.kwargs["json"]["systemInstruction"]["parts"][0]["text"]
        self.assertIn("[CUSTOM SKILL & INSTRUKSI KHUSUS AGEN]", system_instruction)
        self.assertIn("Selalu tulis deskripsi akurat.", system_instruction)

    def test_agents_without_custom_instructions_keep_existing_system_prompt(self):
        response_data = {
            "candidates": [{
                "content": {"parts": [{"text": "OK"}]}
            }]
        }

        class Response:
            status_code = 200
            text = ""

            def raise_for_status(self):
                return None

            def json(self):
                return response_data

        with (
            patch.object(studio_otonom, "GEMINI_API_KEY", "test-key"),
            patch.object(studio_otonom, "AGENT_SKILLS", {}),
            patch.object(studio_otonom.requests, "post", return_value=Response()) as post,
            patch.object(studio_otonom.time, "sleep"),
        ):
            result = studio_otonom.call_gemini_text(
                "Tugas Nara",
                "Kamu adalah Nara.",
                agent_name="Nara",
            )

        self.assertEqual(result, "OK")
        system_instruction = post.call_args.kwargs["json"]["systemInstruction"]["parts"][0]["text"]
        self.assertEqual(system_instruction, "Kamu adalah Nara.")
        self.assertNotIn("[CUSTOM SKILL", system_instruction)


if __name__ == "__main__":
    unittest.main()
