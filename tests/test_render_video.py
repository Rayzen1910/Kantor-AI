import unittest

from render_video import (
    align_phrases_to_audio,
    clean_script_for_vo,
    estimate_video_bitrate,
    sanitize_screen_text,
    scene_index_for_phrase,
    split_script_into_phrases,
)


class RenderVideoTests(unittest.TestCase):
    def test_phrase_split_removes_direction_and_preserves_sentence_end(self):
        phrases = split_script_into_phrases(
            "[jeda] Bumi berputar sangat cepat setiap hari. Ini fakta kedua."
        )
        self.assertEqual(phrases, ["Bumi berputar sangat cepat setiap hari.", "Ini fakta kedua."])

    def test_long_sentence_is_split_into_readable_voice_segments(self):
        phrases = split_script_into_phrases(
            "Satu dua tiga empat lima enam tujuh delapan sembilan sepuluh."
        )
        self.assertEqual(len(phrases), 2)
        self.assertTrue(phrases[0].endswith(","))
        self.assertTrue(phrases[1].endswith("."))

    def test_phrase_scene_mapping_stays_inside_storyboard(self):
        self.assertEqual(scene_index_for_phrase(0, 12, 5), 0)
        self.assertEqual(scene_index_for_phrase(11, 12, 5), 4)

    def test_bitrate_is_positive_and_respects_minimum_fallback(self):
        self.assertGreaterEqual(estimate_video_bitrate(45), 120)
        self.assertEqual(estimate_video_bitrate(120, audio_bitrate_kbps=2000), 120)

    def test_sanitize_screen_text_blocks_prompt_and_debug_leaks(self):
        self.assertEqual(sanitize_screen_text("Prompt: [jeda] Cahaya *Biru* #tags https://x.test"), "Cahaya Biru")
        self.assertEqual(sanitize_screen_text("Visual: Satu dua tiga empat lima", max_words=3), "Satu dua tiga")

    def test_clean_script_for_vo_returns_single_paragraph(self):
        result = clean_script_for_vo("[jeda] Kalimat satu.\n\nKalimat dua [tegas]!")
        self.assertEqual(result, "Kalimat satu. Kalimat dua !")

    def test_align_phrases_to_audio_matches_total_duration(self):
        phrases = ["Satu dua.", "Tiga empat lima."]
        durations = align_phrases_to_audio(phrases, 4.0)
        self.assertEqual(len(durations), 2)
        self.assertAlmostEqual(sum(durations), 4.0, places=4)
        wb = [
            {"start": 0.0, "end": 0.7, "text": "Satu"},
            {"start": 0.7, "end": 1.5, "text": "dua."},
            {"start": 1.5, "end": 2.3, "text": "Tiga"},
            {"start": 2.3, "end": 3.1, "text": "empat"},
            {"start": 3.1, "end": 4.0, "text": "lima."},
        ]
        wb_durations = align_phrases_to_audio(phrases, 4.0, word_boundaries=wb)
        self.assertAlmostEqual(sum(wb_durations), 4.0, places=4)
        self.assertAlmostEqual(wb_durations[0], 1.5, places=3)


if __name__ == "__main__":
    unittest.main()
