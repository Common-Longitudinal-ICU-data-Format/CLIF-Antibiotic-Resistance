import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]


class EventLinkageTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cohort_dir = self.root / "cohort"
        self.cohort_dir.mkdir()
        (self.cohort_dir / "run_info.json").write_text(json.dumps({"population": "all_inpatients"}))
        pd.DataFrame({
            "hospitalization_id": ["001", "002", "003"],
            "admission_dttm": pd.Timestamp("2026-01-01T06:00Z"),
            "discharge_dttm": pd.Timestamp("2026-01-04T06:00Z"),
        }).to_parquet(self.cohort_dir / "hospitalizations.parquet", index=False)
        self.config_path = self.root / "config.json"
        self.config_path.write_text(json.dumps({
            "data_directory": str(self.root),
            "output_directory": str(self.root),
            "filetype": "csv",
            "additional_antibiotic_names": ["Local antibacterial product"],
        }))
        pd.DataFrame(
            [
                ("001", 1, "2026-01-01T08:00Z", "2026-01-01T12:00Z"),
                ("001", 2, "2026-01-02T08:00Z", None),
                ("002", 1, "2026-01-01T10:00Z", "2026-01-01T12:00Z"),
            ],
            columns=["hospitalization_id", "icu_stay_number", "icu_admit_dttm", "icu_exit_dttm"],
        ).to_parquet(self.cohort_dir / "icu_stays.parquet", index=False)

    def write_table(self, name, columns, rows):
        pd.DataFrame(rows, columns=columns).to_csv(self.root / f"clif_{name}.csv", index=False)

    def run_linker(self):
        completed = subprocess.run(
            [sys.executable, str(ROOT / "code/02_link_icu_events.py"),
             "--config", str(self.config_path), "--cohort-dir", str(self.cohort_dir)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result, = (self.root / "intermediate_phi").glob("inpatient_event_links_*")
        return result

    def test_repeat_stays_receive_the_full_hospitalization_event_history(self):
        self.write_table("microbiology_culture", [
            "hospitalization_id", "collect_dttm", "result_dttm", "organism_id",
        ], [
            ("001", "2026-01-01T07:00Z", "2026-01-01T11:00Z", "0007"),
            ("001", "2026-01-01T08:00Z", None, None),
            ("001", "2026-01-01T12:00Z", None, None),
            ("001", "2026-01-02T09:00Z", None, None),
            ("001", None, None, None),
            ("001", "invalid", None, None),
            ("003", "2026-01-01T07:00Z", None, "0008"),
        ])
        medication_columns = ["hospitalization_id", "admin_dttm", "med_category", "med_name", "mar_action_category"]
        self.write_table("medication_admin_intermittent", medication_columns, [
            ("001", "2026-01-01T06:00Z", "Meropenem ", None, "given"),
            ("001", "2026-01-01T06:00Z", "Meropenem ", None, "given"),
            ("001", "2026-01-01T09:00Z", "cefepime", None, "not_given"),
            ("001", "2026-01-01T10:00Z", "acyclovir", None, "given"),
            ("001", "2026-01-01T11:00Z", "fluconazole", None, "given"),
            ("001", None, None, " local antibacterial product ", None),
            ("003", "2026-01-01T07:00Z", "cefepime", None, "given"),
        ])
        self.write_table("medication_admin_continuous", medication_columns, [
            ("001", "2026-01-01T06:00Z", "piperacillin_tazobactam", None, "start"),
            ("001", "2026-01-01T10:00Z", "piperacillin_tazobactam", None, "stop"),
        ])
        result = self.run_linker()

        inpatient_cultures = pd.read_parquet(result / "inpatient_culture_events.parquet")
        self.assertEqual(inpatient_cultures["hospitalization_id"].tolist(), ["001"] * 6 + ["003"])
        self.assertEqual(inpatient_cultures.iloc[-1]["hours_from_hospital_admission"], 1)
        inpatient_counts = pd.read_parquet(result / "inpatient_event_counts.parquet")
        self.assertEqual(inpatient_counts["n_culture_rows"].tolist(), [6, 0, 1])
        self.assertEqual(inpatient_counts["n_documented_antibiotic_administrations"].tolist(), [3, 0, 1])

        cultures = pd.read_parquet(result / "icu_culture_links.parquet")
        self.assertEqual(len(cultures), 12)
        first_culture = cultures.loc[cultures["source_row_number"].eq(1)]
        self.assertEqual(first_culture["organism_id"].tolist(), ["0007", "0007"])
        self.assertEqual(first_culture["hours_from_icu_entry"].tolist(), [-1.0, -25.0])
        self.assertEqual(first_culture["result_dttm"].tolist(), ["2026-01-01T11:00Z"] * 2)
        self.assertEqual(cultures.loc[cultures["icu_stay_number"].eq(1), "icu_phase"].tolist(), [
            "before_icu", "during_icu", "after_icu", "after_icu", "event_time_unknown", "event_time_unknown",
        ])
        self.assertEqual(cultures.loc[cultures["source_row_number"].eq(4), "icu_phase"].tolist(),
                         ["after_icu", "icu_exit_unknown"])
        self.assertEqual(set(cultures["event_time_status"]), {"recorded", "missing", "invalid"})

        intermittent = pd.read_parquet(result / "icu_antibiotic_intermittent_mar_links.parquet")
        self.assertEqual(intermittent["source_row_number"].tolist(), [1, 2, 3, 6] * 2)
        self.assertEqual(intermittent["administration_status"].tolist(),
                         ["administered", "administered", "not_administered", "unknown"] * 2)
        continuous = pd.read_parquet(result / "icu_antibiotic_continuous_mar_links.parquet")
        self.assertEqual(continuous["administration_status"].tolist(),
                         ["administered", "not_administered"] * 2)
        counts = pd.read_parquet(result / "icu_stay_event_counts.parquet")
        self.assertEqual(counts["n_culture_rows"].tolist(), [6, 6, 0])
        self.assertEqual(counts["n_antibiotic_mar_rows"].tolist(), [6, 6, 0])
        self.assertEqual(counts["n_documented_antibiotic_administrations"].tolist(), [3, 3, 0])

    def test_empty_sources_and_absent_optional_continuous_table(self):
        self.write_table("microbiology_culture", ["hospitalization_id", "collect_dttm"], [])
        self.write_table("medication_admin_intermittent", ["hospitalization_id", "admin_dttm", "med_category"], [])
        result = self.run_linker()
        counts = pd.read_parquet(result / "icu_stay_event_counts.parquet")
        self.assertEqual(counts["n_culture_rows"].tolist(), [0, 0, 0])
        self.assertEqual(counts["n_antibiotic_mar_rows"].tolist(), [0, 0, 0])
        self.assertFalse((result / "icu_antibiotic_continuous_mar_links.parquet").exists())
        metadata = json.loads((result / "run_info.json").read_text())
        self.assertFalse(metadata["sources"]["medication_admin_continuous"]["available"])
