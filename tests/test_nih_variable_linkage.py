import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]


class NihVariableLinkageTest(unittest.TestCase):
    def test_context_history_and_ast_through_all_three_steps(self):
        with TemporaryDirectory() as temporary:
            self.check_workflow(Path(temporary))

    def check_workflow(self, root):
        def write(table, columns, rows):
            pd.DataFrame(rows, columns=columns.split()).to_csv(root / f"clif_{table}.csv", index=False)

        config = root / "config.json"
        config.write_text(json.dumps({
            "data_directory": str(root), "output_directory": str(root), "filetype": "csv",
        }))
        write("hospitalization", "hospitalization_id patient_id admission_dttm discharge_dttm age_at_admission", [
            ("001", "09", "2026-01-01T06:00Z", "2026-01-04T06:00Z", 65),
            ("002", "09", "2025-06-01T00:00Z", "2025-06-04T00:00Z", 64),
            ("003", "08", "2025-06-01T00:00Z", "2025-06-04T00:00Z", 65),
            ("004", "08", "2026-01-03T00:00Z", "2026-01-04T00:00Z", 66),
        ])
        write("patient", "patient_id race_category ethnicity_category sex_category", [
            ("09", "Unknown", "Unknown", "Female"),
        ])
        write("adt", "hospitalization_id in_dttm out_dttm hospital_id location_category location_name", [
            ("001", "2026-01-01T06:00Z", "2026-01-01T08:00Z", "01", "ward", "Ward A"),
            ("001", "2026-01-01T08:00Z", "2026-01-01T18:00Z", "01", "icu", "ICU A"),
            ("001", "2026-01-01T18:00Z", "2026-01-02T08:00Z", "01", "ward", "Ward A"),
            ("001", "2026-01-02T08:00Z", "2026-01-03T08:00Z", "01", "icu", "ICU B"),
            ("002", "2025-06-01T00:00Z", "2025-06-02T12:00Z", "01", "icu", "ICU A"),
            ("002", "2025-06-02T00:00Z", "2025-06-03T00:00Z", "01", "icu", "ICU B"),
            ("003", "2025-06-01T00:00Z", "2025-06-04T00:00Z", "01", "ward", "Ward B"),
        ])
        write("microbiology_culture", "hospitalization_id patient_id collect_dttm organism_id", [
            ("001", "09", "2026-01-01T07:00Z", "0001"),
            ("001", "09", "2026-01-01T07:30Z", "0002"),
            ("002", None, "2025-06-01T05:00Z", "0003"),
            (None, "09", "2025-09-01T09:00Z", "0004"),
            ("003", "08", "2025-06-01T08:00Z", "0002"),
            ("001", "09", "2026-01-01T05:00Z", None),
            (None, "09", "2024-12-31T09:00Z", "0005"),
            ("004", "08", "2026-01-03T05:00Z", "0006"),
        ])
        write("microbiology_susceptibility", "organism_id antimicrobial_category susceptibility_name sensitivity_name", [
            ("0001", "meropenem", "Intermediate", "<=2"),
            ("0001", "cefepime", "Resistant", ">16"),
            ("0002", "meropenem", "Susceptible", "1"),
            ("0003", "meropenem", "Susceptible", "1"),
            ("0006", "meropenem", "Intermediate", "<=4"),
        ])
        write("medication_admin_intermittent", "hospitalization_id admin_dttm med_category mar_action_category", [
            ("002", "2025-06-02T12:00Z", "cefepime", "given"),
            ("001", "2026-01-01T09:00Z", "phenylephrine", "given"),
        ])
        write("respiratory_support", "hospitalization_id recorded_dttm device_category", [
            ("001", "2026-01-01T09:00Z", "IMV"),
            ("004", "2026-01-03T07:00Z", "nippv"),
        ])
        write("labs", "hospitalization_id lab_collect_dttm lab_result_dttm lab_category", [
            ("001", "2026-01-01T07:00Z", "2026-01-01T09:00Z", "lactate"),
            ("001", "2026-01-01T07:00Z", "2026-01-01T09:00Z", "potassium"),
        ])
        write("hospital_diagnosis", "hospitalization_id diagnosis_code diagnosis_code_format poa_present", [
            ("001", "A41.9", "ICD10CM", 1),
            ("002", "E11.9", "ICD10CM", 1),
        ])

        def run(step, prefix, *args):
            completed = subprocess.run(
                [sys.executable, str(ROOT / "code" / step), "--config", str(config), *args],
                capture_output=True, text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            result, = (root / "intermediate_phi").glob(f"{prefix}_*")
            return str(result)

        cohort = run("01_cohort_identification.py", "inpatient_cohort")
        events = run("02_link_icu_events.py", "inpatient_event_links", "--cohort-dir", cohort)
        result = Path(run(
            "03_link_nih_variables.py", "inpatient_nih_variables", "--cohort-dir", cohort, "--event-dir", events
        ))

        inpatients = pd.read_parquet(result / "inpatient_nih_context.parquet").set_index("hospitalization_id")
        self.assertEqual(inpatients["n_icu_stays"].to_dict(), {"001": 2, "002": 1, "003": 0, "004": 0})
        self.assertTrue(inpatients.loc["003", "has_adt_record"])
        self.assertFalse(inpatients.loc["004", "has_adt_record"])
        self.assertEqual(inpatients.loc["003", "at_hospital_admission_location_name"], "Ward B")
        self.assertEqual(inpatients.loc["004", "age_at_admission"], 66)
        self.assertTrue(pd.isna(inpatients.loc["004", "at_hospital_admission_location_name"]))
        context = pd.read_parquet(result / "icu_nih_context.parquet").query("hospitalization_id == '001'")
        self.assertEqual(context["at_icu_entry_location_name"].tolist(), ["ICU A", "ICU B"])
        self.assertEqual(context["at_hospital_admission_hospital_id"].tolist(), ["01", "01"])
        self.assertEqual(context["age_at_admission"].tolist(), [65, 65])
        self.assertEqual(context["hospital_los_days"].tolist(), [3, 3])
        history = pd.read_parquet(result / "prior_hospitalizations.parquet")
        self.assertEqual(history["prior_hospitalization_id"].tolist(), ["002", "003"])
        self.assertEqual(history["prior_observed_icu_los_days"].tolist(), [2, 0])
        prior_cultures = pd.read_parquet(result / "prior_culture_links.parquet")
        self.assertEqual(prior_cultures.query("hospitalization_id == '001'")["organism_id"].tolist(), ["0003", "0004"])
        self.assertEqual(prior_cultures.query("hospitalization_id == '002'")["organism_id"].tolist(), ["0005"])
        antibiotics = pd.read_parquet(result / "prior_medication_admin_intermittent_antibiotic_links.parquet")
        self.assertEqual(antibiotics["med_category"].tolist(), ["cefepime"])
        ast = pd.read_parquet(result / "culture_ast_links.parquet")
        self.assertEqual(ast["organism_id"].tolist(), ["0001", "0001", "0003", "0006"])
        self.assertEqual(ast["sensitivity_name"].tolist(), ["<=2", ">16", "1", "<=4"])
        labs = pd.read_parquet(result / "icu_labs_links.parquet")
        self.assertEqual(labs["lab_category"].tolist(), ["lactate", "lactate"])
        self.assertEqual(labs["icu_phase"].tolist(), ["before_icu", "before_icu"])
        self.assertEqual(labs["lab_result_dttm"].tolist(), ["2026-01-01T09:00Z"] * 2)
        respiratory = pd.read_parquet(result / "icu_respiratory_support_links.parquet")
        self.assertEqual(respiratory["icu_phase"].tolist(), ["during_icu", "before_icu"])
        inpatient_respiratory = pd.read_parquet(result / "inpatient_respiratory_support_events.parquet")
        self.assertEqual(inpatient_respiratory["hospitalization_id"].tolist(), ["001", "004"])
        vasoactive = pd.read_parquet(result / "icu_medication_admin_intermittent_vasoactive_links.parquet")
        self.assertEqual(vasoactive["administration_status"].tolist(), ["administered", "administered"])
        diagnoses = pd.read_parquet(result / "prior_hospital_diagnosis.parquet")
        self.assertEqual(diagnoses["diagnosis_code"].tolist(), ["E11.9"])
        metadata = json.loads((result / "run_info.json").read_text())
        self.assertEqual(metadata["susceptibility_linkage"]["n_ambiguous_organism_ids"], 1)
        self.assertFalse(metadata["source_available"]["ecmo_mcs"])
