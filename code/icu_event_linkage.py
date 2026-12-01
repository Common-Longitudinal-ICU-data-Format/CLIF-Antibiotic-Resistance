"""Load cohort keys and link timestamped CLIF source rows."""

import json

import pandas as pd

from clif_io import ENCOUNTER, INPATIENT_POPULATION, PROJECT_ROOT, STAY_KEY, normalize_id, read_table, utc_timestamps


CULTURE = "microbiology_culture"
INTERMITTENT = "medication_admin_intermittent"
CONTINUOUS = "medication_admin_continuous"
STAY_TIMES = ["icu_admit_dttm", "icu_exit_dttm"]
MAR_ACTIONS = {
    INTERMITTENT: {"given": "administered", "bolus": "administered", "not_given": "not_administered"},
    CONTINUOUS: {
        "start": "administered", "going": "administered", "dose_change": "administered",
        "verify": "administered", "stop": "not_administered",
    },
}


def text_values(frame, column):
    if column in frame:
        return frame[column].astype("string").str.strip().str.casefold()
    return pd.Series(pd.NA, index=frame.index, dtype="string")


def config_values(config, key):
    values = config.get(key, [])
    if not isinstance(values, list) or any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError(f"{key} must be a list of nonempty strings.")
    return {value.strip().casefold() for value in values}


def source_rows(directory, table, filetype):
    events = read_table(directory, table, filetype).reset_index(drop=True)
    events[ENCOUNTER] = normalize_id(events[ENCOUNTER])
    events["source_row_number"] = events.index + 1
    return events


def cohort_events(directory, table, filetype, encounter_ids):
    events = source_rows(directory, table, filetype)
    return events.loc[events[ENCOUNTER].isin(encounter_ids)].copy()


def antibiotic_rows(events, table, categories, names):
    if "med_category" not in events and ("med_name" not in events or not names):
        raise ValueError(f"{table} needs med_category or a configured med_name mapping.")
    matches = text_values(events, "med_category").isin(categories) | text_values(events, "med_name").isin(names)
    return with_administration_status(events.loc[matches], table)


def with_administration_status(events, table):
    selected = events.copy()
    group = text_values(selected, "mar_action_group")
    action = text_values(selected, "mar_action_category").map(MAR_ACTIONS[table])
    selected["administration_status"] = group.where(group.isin(["administered", "not_administered"]), action)
    selected["administration_status"] = selected["administration_status"].fillna("unknown")
    return selected


def prepare_event_times(events, time_column):
    raw_time = events[time_column]
    events = events.assign(event_dttm=pd.to_datetime(raw_time, utc=True, format="mixed", errors="coerce"))
    status = pd.Series("recorded", index=events.index, dtype="string")
    status.loc[events["event_dttm"].isna()] = "invalid"
    status.loc[raw_time.isna() | raw_time.astype("string").str.strip().eq("").fillna(False)] = "missing"
    events["event_time_status"] = status
    return events


def link_inpatient_events(events, hospitalizations, time_column):
    events = prepare_event_times(events, time_column)
    anchors = hospitalizations[[ENCOUNTER, "admission_dttm", "discharge_dttm"]]
    links = events.merge(anchors, on=ENCOUNTER, how="inner", validate="m:1")
    links["hours_from_hospital_admission"] = (links["event_dttm"] - links["admission_dttm"]).dt.total_seconds() / 3600
    return links


def link_prepared_icu_events(events, stays):
    links = events.merge(stays, on=ENCOUNTER, how="inner")

    event_time = links["event_dttm"]
    entry, exit_time = (links[column] for column in STAY_TIMES)
    links["hours_from_icu_entry"] = (event_time - entry).dt.total_seconds() / 3600
    phase = pd.Series("during_icu", index=links.index, dtype="string")
    phase.loc[exit_time.isna() & event_time.gt(entry)] = "icu_exit_unknown"
    phase.loc[event_time.ge(exit_time)] = "after_icu"
    phase.loc[event_time.lt(entry)] = "before_icu"
    phase.loc[event_time.isna()] = "event_time_unknown"
    links["icu_phase"] = phase
    return links.sort_values([*STAY_KEY, "event_dttm", "source_row_number"], kind="stable").reset_index(drop=True)


def read_inpatient_encounters(directory):
    manifest = directory / "run_info.json"
    if not manifest.is_file() or json.loads(manifest.read_text()).get("population") != INPATIENT_POPULATION:
        raise ValueError("Use an all-inpatient cohort bundle. Rerun step 01 to create it.")
    hospitalizations = pd.read_parquet(directory / "hospitalizations.parquet")
    hospitalizations[ENCOUNTER] = normalize_id(hospitalizations[ENCOUNTER])
    if hospitalizations[ENCOUNTER].isna().any() or hospitalizations[ENCOUNTER].duplicated().any():
        raise ValueError("Inpatient cohort must have a complete and unique hospitalization_id.")
    return hospitalizations


def read_stays(directory):
    stays = pd.read_parquet(directory / "icu_stays.parquet", columns=[*STAY_KEY, *STAY_TIMES])
    stays[ENCOUNTER] = normalize_id(stays[ENCOUNTER])
    if stays[STAY_KEY].isna().any().any() or stays.duplicated(STAY_KEY).any():
        raise ValueError("ICU cohort must have a complete and unique hospitalization ID and stay number.")
    stays["icu_admit_dttm"] = utc_timestamps(stays, "icu_admit_dttm", required=True)
    stays["icu_exit_dttm"] = utc_timestamps(stays, "icu_exit_dttm")
    return stays


def antibiotic_vocabulary(config):
    vocabulary = json.loads((PROJECT_ROOT / "config/antibiotic_med_categories.json").read_text())
    additional_categories = config_values(config, "additional_antibiotic_categories")
    categories = set(vocabulary["med_categories"]) | additional_categories
    names = config_values(config, "additional_antibiotic_names")
    return vocabulary, categories, names, len(additional_categories)
