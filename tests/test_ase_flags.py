import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
IDS = [f"{i:02}" for i in range(1, 12)]


def fixture():
    """Culture Practices boundary cases plus an invalid-boundary inpatient."""
    sources = {
        "hospitalization": pd.DataFrame({
            "hospitalization_id": IDS,
            "patient_id": IDS,
            "admission_dttm": "2020-01-01T12:00:00Z",
            "discharge_dttm": ["2020-01-03T12:00:00Z" if i == "08" else None if i == "11"
                               else "2020-01-10T12:00:00Z" for i in IDS],
            "discharge_category": ["expired" if i == "08" else "home" for i in IDS],
            "age_at_admission": [17 if i == "10" else 60 for i in IDS],
        }),
        "patient": pd.DataFrame({"patient_id": IDS, "death_dttm": pd.NaT}),
        "microbiology_culture": pd.DataFrame({
            "hospitalization_id": IDS[1:],
            "collect_dttm": ["2020-01-04T01:00:00Z" if i == "07" else "2020-01-02T01:00:00Z"
                             for i in IDS[1:]],
            "fluid_category": "blood_buffy",
            "method_category": "culture",
        }),
        "medication_admin_intermittent": pd.DataFrame(
            [(i, f"2020-01-{day:02}T13:00:00Z", "ceftriaxone", "CMS_sepsis_qualifying_antibiotics", "iv", 1,
              "not_administered" if i == "09" else "administered")
             for i in IDS[1:] for day in range(1, 4 if i == "08" else 5)]
            + [("07", "2019-12-31T13:00:00Z", "ceftriaxone", "CMS_sepsis_qualifying_antibiotics", "iv", 1,
                "administered")],
            columns="hospitalization_id admin_dttm med_category med_group med_route_category med_dose mar_action_group".split(),
        ),
        "medication_admin_continuous": pd.DataFrame(
            [("05", "2020-01-04T23:00:00Z", "norepinephrine", "vasoactives", 1, "administered"),
             ("08", "2020-01-02T01:00:00Z", "norepinephrine", "vasoactives", 1, "administered")],
            columns="hospitalization_id admin_dttm med_category med_group med_dose mar_action_group".split(),
        ),
        "labs": pd.DataFrame(
            [(i, "creatinine", str(day), day, f"2020-01-0{day}T14:00:00Z", None)
             for i in ("04", "06", "07", "09") for day in (1, 2)]
            + [("03", "lactate", "3", 3, "2020-01-02T14:00:00Z", None)],
            columns="hospitalization_id lab_category lab_value lab_value_numeric lab_result_dttm lab_order_dttm".split(),
        ),
        "adt": pd.DataFrame({
            "hospitalization_id": IDS[:-1],
            "in_dttm": "2020-01-01T12:00:00Z",
            "out_dttm": "2020-01-10T12:00:00Z",
            "location_category": "ward",
        }),
        "respiratory_support": pd.DataFrame({
            "hospitalization_id": ["02"], "recorded_dttm": ["2020-01-02T10:00:00Z"], "device_category": ["nippv"],
        }),
        "hospital_diagnosis": pd.DataFrame({"hospitalization_id": ["06"], "diagnosis_code": ["N18.6"]}),
    }
    return sources


class AseFlagsTest(unittest.TestCase):
    def run_workflow(self, root, filetype, omitted=()):
        config = root / "config.json"
        config.write_text(json.dumps({"data_directory": str(root), "output_directory": str(root), "filetype": filetype}))
        for table, frame in fixture().items():
            if table in omitted:
                continue
            path = root / f"clif_{table}.{filetype}"
            if filetype == "csv":
                frame.to_csv(path, index=False)
            else:
                frame.to_parquet(path, index=False)

        def run(script, prefix, *args):
            cmd = [sys.executable, str(ROOT / "code" / script), "--config", str(config), *args]
            completed = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            result, = (root / "intermediate_phi").glob(f"{prefix}_*")
            return result

        cohort = run("01_cohort_identification.py", "inpatient_cohort")
        self.assertTrue(pd.read_parquet(cohort / "icu_stays.parquet").empty)
        ase_dir = run("04_flag_ase.py", "inpatient_ase", "--cohort-dir", str(cohort))
        metadata = json.loads((ase_dir / "run_info.json").read_text())
        flags = pd.read_parquet(ase_dir / "hospitalization_ase_flags.parquet").set_index("hospitalization_id")
        self.assertEqual(flags.index.tolist(), IDS)
        return flags, metadata

    def test_clinical_boundary_cases_on_non_icu_inpatients(self):
        for filetype in ("csv", "parquet"):
            with self.subTest(filetype=filetype), TemporaryDirectory() as tmp:
                flags, _ = self.run_workflow(Path(tmp), filetype)
                self.assertEqual(flags["ase_group"].dropna().to_dict(), {
                    "01": "No presumed infection", "02": "Presumed infection without ASE",
                    "03": "Presumed infection without ASE", "04": "ASE", "05": "ASE",
                    "06": "Presumed infection without ASE", "07": "No presumed infection",
                    "08": "ASE", "09": "No presumed infection",
                })
                self.assertTrue(flags.loc["03", "ase_with_lactate"])
                self.assertFalse(flags.loc["03", "ase_without_lactate"])
                self.assertEqual(flags.loc["10", "ase_classification_status"], "below_adult_age")
                self.assertEqual(flags.loc["11", "ase_classification_status"], "invalid_hospitalization_boundaries")
                self.assertTrue(flags.loc[["10", "11"], "presumed_infection"].isna().all())

    def test_infection_flag_with_unavailable_organ_dysfunction_source(self):
        with TemporaryDirectory() as tmp:
            flags, metadata = self.run_workflow(Path(tmp), "csv", omitted={"labs"})
            self.assertTrue(flags.loc["04", "presumed_infection"])
            self.assertTrue(pd.isna(flags.loc["04", "ase_without_lactate"]))
            self.assertEqual(flags.loc["04", "ase_classification_status"], "organ_dysfunction_sources_unavailable")
            self.assertFalse(flags.loc["01", "ase_without_lactate"])
            self.assertEqual(metadata["sources"]["labs"]["status"], "missing_table")

    def test_unavailable_infection_source_never_sets_negative_flags(self):
        with TemporaryDirectory() as tmp:
            flags, metadata = self.run_workflow(Path(tmp), "csv", omitted={"microbiology_culture"})
            self.assertTrue(flags["presumed_infection"].isna().all())
            self.assertTrue(flags["ase_without_lactate"].isna().all())
            self.assertEqual(metadata["sources"]["microbiology_culture"]["status"], "missing_table")
