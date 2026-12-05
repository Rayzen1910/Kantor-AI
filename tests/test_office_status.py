import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import studio_otonom


class OfficeStatusTests(unittest.TestCase):
    def test_agent_status_metrics_and_log_limit_are_persisted(self):
        with tempfile.TemporaryDirectory() as directory:
            status_path = Path(directory) / "status_kantor.json"
            with (
                patch.object(studio_otonom, "OFFICE_STATUS_FILE", str(status_path)),
                patch.object(studio_otonom, "GITHUB_TOKEN", ""),
                patch.object(studio_otonom, "GITHUB_REPOSITORY", ""),
            ):
                studio_otonom.update_office_status(
                    system_status="BEKERJA",
                    stage="RISER",
                    topic="Topik uji",
                    agent="Nara",
                    agent_status="BEKERJA",
                    task="Riset topik",
                    message="Nara mulai riset.",
                )
                studio_otonom.update_office_status(
                    system_status="BEKERJA",
                    stage="NASKAH",
                    agent="Nara",
                    agent_status="SELESAI",
                    output="Ringkasan riset",
                    metric_delta={"riset": 1},
                    message="Riset selesai.",
                )
                for index in range(35):
                    studio_otonom.update_office_status(message=f"Log {index}")

            data = json.loads(status_path.read_text(encoding="utf-8"))
            self.assertEqual(data["status_sistem"], "BEKERJA")
            self.assertEqual(data["batch_aktif"]["tahap"], "NASKAH")
            self.assertEqual(data["agen"]["Nara"]["status"], "SELESAI")
            self.assertEqual(data["agen"]["Nara"]["output_terakhir"], "Ringkasan riset")
            self.assertEqual(data["statistik"]["riset"], 1)
            self.assertEqual(len(data["logs"]), 30)
            self.assertEqual(data["logs"][-1]["pesan"], "Log 34")


if __name__ == "__main__":
    unittest.main()
