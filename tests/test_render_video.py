import unittest

from render_video import (
    estimate_video_bitrate,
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


if __name__ == "__main__":
    unittest.main()
