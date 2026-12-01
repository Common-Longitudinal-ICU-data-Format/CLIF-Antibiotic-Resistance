"""Shared input and output for the ICU cohort workflow."""

import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENCOUNTER = "hospitalization_id"
INPATIENT_POPULATION = "all_inpatients"
STAY_KEY = [ENCOUNTER, "icu_stay_number"]
LOCATION_FIELDS = ["hospital_id", "location_category", "location_name"]


def read_table(directory, name, filetype):
    path = directory / f"clif_{name}.{filetype}"
    if filetype == "parquet":
        return pd.read_parquet(path)
    if filetype == "csv":
        text_fields = [
            ENCOUNTER, "patient_id", "hospitalization_joined_id", "organism_id",
            "diagnosis_code", "lab_loinc_code", "lab_value", "sensitivity_name",
            "med_category", "med_name", "med_order_id", *LOCATION_FIELDS,
        ]
        return pd.read_csv(path, dtype=dict.fromkeys(text_fields, "string"), keep_default_na=False, na_values=[""])
    raise ValueError("filetype must be parquet or csv.")


def normalize_id(values):
    return values.astype("string").str.strip().replace("", pd.NA)


def utc_timestamps(df, column, required=False):
    raw = df[column]
    parsed = pd.to_datetime(raw, format="mixed", utc=True, errors="coerce")
    invalid = parsed.isna() if required else raw.notna() & parsed.isna()
    if invalid.any():
        raise ValueError(f"{column} has {invalid.sum()} missing or invalid timestamps.")
    return parsed


def write_output_bundle(output_dir, prefix, tables, metadata=None):
    output_dir.mkdir(parents=True, exist_ok=True)
    run_time = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    run_dir = output_dir / f"{prefix}_{run_time}"
    with TemporaryDirectory(dir=output_dir) as staging:
        bundle = Path(staging) / "bundle"
        bundle.mkdir()
        for name, frame in tables.items():
            frame.to_parquet(bundle / f"{name}.parquet", index=False)
        if metadata is not None:
            (bundle / "run_info.json").write_text(json.dumps(metadata, indent=2) + "\n")
        bundle.rename(run_dir)
    return run_dir
