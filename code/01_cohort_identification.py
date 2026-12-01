"""Build the all-ICU cohort and its full hospitalization ADT timeline."""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENCOUNTER = "hospitalization_id"
STAY_KEY = [ENCOUNTER, "icu_stay_number"]
LOCATION_FIELDS = ["hospital_id", "location_category", "location_name"]
HOSPITALIZATION_FIELDS = [ENCOUNTER, "patient_id", "admission_dttm", "discharge_dttm"]


def read_table(directory, name, filetype):
    path = directory / f"clif_{name}.{filetype}"
    if filetype == "parquet":
        return pd.read_parquet(path)
    if filetype == "csv":
        text_fields = [ENCOUNTER, "patient_id", "hospitalization_joined_id", *LOCATION_FIELDS]
        return pd.read_csv(path, dtype=dict.fromkeys(text_fields, "string"), keep_default_na=False, na_values=[""])
    raise ValueError("filetype must be parquet or csv.")


def utc_timestamps(df, column, required=False):
    raw = df[column]
    parsed = pd.to_datetime(raw, format="mixed", utc=True, errors="coerce")
    invalid = parsed.isna() if required else raw.notna() & parsed.isna()
    if invalid.any():
        raise ValueError(f"{column} has {invalid.sum()} missing or invalid timestamps.")
    return parsed


def build_cohort(adt, hospitalization, gap_tolerance):
    adt = adt.copy()
    hospitalization = hospitalization.copy()
    for frame in (adt, hospitalization):
        frame[ENCOUNTER] = frame[ENCOUNTER].astype("string").str.strip().replace("", pd.NA)

    adt["location_category"] = adt["location_category"].astype("string").str.strip().str.lower()
    icu_rows = adt["location_category"].eq("icu").fillna(False)
    if adt.loc[icu_rows, ENCOUNTER].isna().any():
        raise ValueError("ICU ADT rows must have a hospitalization_id.")

    eligible_ids = adt.loc[icu_rows, ENCOUNTER].unique()
    adt = adt.loc[adt[ENCOUNTER].isin(eligible_ids)].copy()
    for column in ("hospital_id", "location_name"):
        if column not in adt:
            adt[column] = pd.NA
        adt[column] = adt[column].astype("string").str.strip().replace("", pd.NA)
    adt["location_category"] = adt["location_category"].replace("", pd.NA)
    adt["in_dttm"] = utc_timestamps(adt, "in_dttm", required=True)
    adt["out_dttm"] = utc_timestamps(adt, "out_dttm")
    if adt["out_dttm"].lt(adt["in_dttm"]).any():
        raise ValueError("An ADT segment ends before it starts in an eligible hospitalization.")

    ordering = [ENCOUNTER, "in_dttm", "out_dttm", *LOCATION_FIELDS]
    adt = adt.drop_duplicates().sort_values(ordering, kind="stable").reset_index(drop=True)
    by_encounter = adt.groupby(ENCOUNTER, sort=False)
    adt["adt_segment_number"] = by_encounter.cumcount() + 1
    previous_location = by_encounter[LOCATION_FIELDS].shift()
    adt["adt_location_change"] = adt[LOCATION_FIELDS].ne(previous_location).fillna(False).any(axis=1)

    is_icu = adt["location_category"].eq("icu").fillna(False)
    first_segment = adt["adt_segment_number"].eq(1)
    new_run = first_segment | is_icu.ne(is_icu.shift(fill_value=False))
    run = new_run.cumsum()
    # Use the latest known end since entering ICU so nested ADT rows do not create false gaps.
    run_end = adt["out_dttm"].groupby(run).cummax().groupby(run).ffill()
    previous_run_end = run_end.groupby(run).shift()
    gap = adt["in_dttm"] - previous_run_end
    new_stay = is_icu & (new_run | (adt["out_dttm"].shift().notna() & gap.gt(gap_tolerance)))
    stay_numbers = new_stay.groupby(adt[ENCOUNTER], sort=False).cumsum()
    adt["icu_stay_number"] = stay_numbers.where(is_icu).astype("Int64")

    known_end = by_encounter["out_dttm"].cummax().groupby(adt[ENCOUNTER], sort=False).ffill()
    prior_end = known_end.groupby(adt[ENCOUNTER], sort=False).shift()
    adt["adt_overlap"] = adt["in_dttm"].lt(prior_end)
    adt["adt_tied_start"] = adt.duplicated([ENCOUNTER, "in_dttm"], keep=False)

    icu = adt.loc[is_icu]
    stays = icu.groupby(STAY_KEY, sort=False).agg(
        icu_admit_dttm=("in_dttm", "min"),
        icu_exit_dttm=("out_dttm", "max"),
        n_icu_adt_segments=("in_dttm", "size"),
    )
    final_segment = icu.drop_duplicates(STAY_KEY, keep="last").set_index(STAY_KEY)
    stays.loc[final_segment["out_dttm"].isna(), "icu_exit_dttm"] = pd.NaT

    counts = adt.groupby(ENCOUNTER, sort=False).agg(
        n_icu_stays=("icu_stay_number", "nunique"),
        n_adt_segments=("adt_segment_number", "size"),
        n_adt_location_changes=("adt_location_change", "sum"),
        n_overlapping_adt_segments=("adt_overlap", "sum"),
        n_adt_segments_with_tied_start=("adt_tied_start", "sum"),
    )
    fields = HOSPITALIZATION_FIELDS.copy()
    if "hospitalization_joined_id" in hospitalization:
        fields.append("hospitalization_joined_id")
        hospitalization["hospitalization_joined_id"] = hospitalization["hospitalization_joined_id"].astype("string")
    hospitalization = hospitalization.loc[hospitalization[ENCOUNTER].isin(eligible_ids), fields].copy()
    hospitalization["patient_id"] = hospitalization["patient_id"].astype("string")
    for column in ("admission_dttm", "discharge_dttm"):
        hospitalization[column] = utc_timestamps(hospitalization, column)
    hospitalization = hospitalization.drop_duplicates()
    if hospitalization[ENCOUNTER].duplicated().any():
        raise ValueError("Eligible hospitalization IDs must have at most one distinct hospitalization record.")
    hospitalization["has_hospitalization_record"] = True
    encounters = counts.reset_index().merge(hospitalization, on=ENCOUNTER, how="left", validate="1:1")
    encounters["has_hospitalization_record"] = encounters["has_hospitalization_record"].eq(True)
    stays = stays.reset_index().merge(encounters[[ENCOUNTER, "patient_id"]], on=ENCOUNTER, validate="m:1")
    return {"icu_stays": stays, "hospitalizations": encounters, "adt_timeline": adt}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "config/config.json")
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    gap_tolerance = pd.to_timedelta(config.get("icu_gap_minutes", 0), unit="min")
    if pd.isna(gap_tolerance) or gap_tolerance < pd.Timedelta(0):
        raise ValueError("icu_gap_minutes must be a nonnegative number.")

    directory = PROJECT_ROOT / config["data_directory"]
    adt = read_table(directory, "adt", config["filetype"])
    hospitalization = read_table(directory, "hospitalization", config["filetype"])
    outputs = build_cohort(adt, hospitalization, gap_tolerance)
    output_dir = PROJECT_ROOT / config["output_directory"] / "intermediate_phi"
    output_dir.mkdir(parents=True, exist_ok=True)

    run_time = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    run_dir = output_dir / f"icu_cohort_{run_time}"
    with TemporaryDirectory(dir=output_dir) as staging:
        bundle = Path(staging) / "cohort"
        bundle.mkdir()
        for name, frame in outputs.items():
            frame.to_parquet(bundle / f"{name}.parquet", index=False)
        bundle.rename(run_dir)
    print(f"Wrote {len(outputs['icu_stays'])} ICU stays across {len(outputs['hospitalizations'])} hospitalizations.")
    print(f"Local outputs: {run_dir}")


if __name__ == "__main__":
    main()
