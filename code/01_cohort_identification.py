"""Build the inpatient cohort, its ADT timeline, and observed ICU stays."""

import argparse
import json
from pathlib import Path

import pandas as pd

from clif_io import (
    ENCOUNTER,
    INPATIENT_POPULATION,
    LOCATION_FIELDS,
    PROJECT_ROOT,
    STAY_KEY,
    normalize_id,
    read_table,
    utc_timestamps,
    write_output_bundle,
)

HOSPITALIZATION_FIELDS = [ENCOUNTER, "patient_id", "admission_dttm", "discharge_dttm"]


def build_cohort(adt, hospitalization, gap_tolerance):
    adt = adt.copy()
    hospitalization = hospitalization.copy()
    for frame in (adt, hospitalization):
        frame[ENCOUNTER] = normalize_id(frame[ENCOUNTER])

    adt["location_category"] = adt["location_category"].astype("string").str.strip().str.lower()
    if hospitalization[ENCOUNTER].isna().any():
        raise ValueError("Inpatient hospitalization rows must have a hospitalization_id.")
    matched_adt = adt[ENCOUNTER].isin(hospitalization[ENCOUNTER])
    n_unmatched_adt = int((~matched_adt).sum())
    adt = adt.loc[matched_adt].copy()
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
    hospitalization = hospitalization[fields].copy()
    hospitalization["patient_id"] = normalize_id(hospitalization["patient_id"])
    for column in ("admission_dttm", "discharge_dttm"):
        hospitalization[column] = utc_timestamps(hospitalization, column)
    hospitalization = hospitalization.drop_duplicates()
    if hospitalization[ENCOUNTER].duplicated().any():
        raise ValueError("Eligible hospitalization IDs must have at most one distinct hospitalization record.")
    encounters = hospitalization.merge(counts.reset_index(), on=ENCOUNTER, how="left", validate="1:1")
    encounters[counts.columns] = encounters[counts.columns].fillna(0).astype("int64")
    encounters["has_adt_record"] = encounters["n_adt_segments"].gt(0)
    stays = stays.reset_index().merge(encounters[[ENCOUNTER, "patient_id"]], on=ENCOUNTER, validate="m:1")
    outputs = {"icu_stays": stays, "hospitalizations": encounters, "adt_timeline": adt}
    metadata = {
        "population": INPATIENT_POPULATION,
        "n_inpatient_hospitalizations": len(encounters),
        "n_hospitalizations_without_adt": int((~encounters["has_adt_record"]).sum()),
        "n_adt_rows_without_matching_hospitalization": n_unmatched_adt,
        "n_icu_stays": len(stays),
    }
    return outputs, metadata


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
    outputs, metadata = build_cohort(adt, hospitalization, gap_tolerance)
    output_dir = PROJECT_ROOT / config["output_directory"] / "intermediate_phi"
    run_dir = write_output_bundle(output_dir, "inpatient_cohort", outputs, metadata)
    print(f"Wrote {len(outputs['hospitalizations'])} inpatient hospitalizations and {len(outputs['icu_stays'])} ICU stays.")
    print(f"Local outputs: {run_dir}")


if __name__ == "__main__":
    main()
