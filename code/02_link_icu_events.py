"""Link same-hospitalization microbiology and antibiotic MAR rows to ICU stays."""

import argparse
import json
from pathlib import Path

import pandas as pd

from clif_io import (
    ENCOUNTER,
    PROJECT_ROOT,
    STAY_KEY,
    normalize_id,
    read_table,
    utc_timestamps,
    write_output_bundle,
)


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


def cohort_events(directory, table, filetype, encounter_ids):
    events = read_table(directory, table, filetype).reset_index(drop=True)
    events[ENCOUNTER] = normalize_id(events[ENCOUNTER])
    events = events.loc[events[ENCOUNTER].isin(encounter_ids)].copy()
    events["source_row_number"] = events.index + 1
    return events


def antibiotic_rows(events, table, categories, names):
    if "med_category" not in events and ("med_name" not in events or not names):
        raise ValueError(f"{table} needs med_category or a configured med_name mapping.")
    matches = text_values(events, "med_category").isin(categories) | text_values(events, "med_name").isin(names)
    selected = events.loc[matches].copy()
    group = text_values(selected, "mar_action_group")
    action = text_values(selected, "mar_action_category").map(MAR_ACTIONS[table])
    selected["administration_status"] = group.where(group.isin(["administered", "not_administered"]), action)
    selected["administration_status"] = selected["administration_status"].fillna("unknown")
    return selected


def link_events(events, stays, time_column):
    raw_time = events[time_column]
    events = events.assign(event_dttm=pd.to_datetime(raw_time, utc=True, format="mixed", errors="coerce"))
    status = pd.Series("recorded", index=events.index, dtype="string")
    status.loc[events["event_dttm"].isna()] = "invalid"
    status.loc[raw_time.isna() | raw_time.astype("string").str.strip().eq("").fillna(False)] = "missing"
    events["event_time_status"] = status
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


def stay_counts(stays, cultures, medication_links):
    counts = stays.set_index(STAY_KEY).copy()
    counts["n_culture_rows"] = cultures.groupby(STAY_KEY).size()
    mar = pd.concat([links[[*STAY_KEY, "administration_status"]] for links in medication_links])
    mar["documented_administration"] = mar["administration_status"].eq("administered")
    mar_counts = mar.groupby(STAY_KEY).agg(
        n_antibiotic_mar_rows=("administration_status", "size"),
        n_documented_antibiotic_administrations=("documented_administration", "sum"),
    )
    counts = counts.join(mar_counts)
    count_columns = ["n_culture_rows", *mar_counts.columns]
    counts[count_columns] = counts[count_columns].fillna(0).astype("int64")
    return counts.reset_index()


def source_info(events, links):
    return {
        "available": True,
        "rows_in_icu_hospitalizations": len(events),
        "source_rows_linked": int(links["source_row_number"].nunique()),
        "source_rows_with_missing_or_invalid_time": int(
            links.loc[links["event_time_status"].ne("recorded"), "source_row_number"].nunique()
        ),
        "stay_event_links": len(links),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "config/config.json")
    parser.add_argument("--cohort-dir", type=Path, required=True, help="Output directory from step 01.")
    args = parser.parse_args()

    config = json.loads(args.config.read_text())
    filetype = config["filetype"]
    directory = PROJECT_ROOT / config["data_directory"]
    stays = pd.read_parquet(args.cohort_dir / "icu_stays.parquet", columns=[*STAY_KEY, *STAY_TIMES])
    stays[ENCOUNTER] = normalize_id(stays[ENCOUNTER])
    if stays[STAY_KEY].isna().any().any() or stays.duplicated(STAY_KEY).any():
        raise ValueError("ICU cohort must have a complete and unique hospitalization ID and stay number.")
    stays["icu_admit_dttm"] = utc_timestamps(stays, "icu_admit_dttm", required=True)
    stays["icu_exit_dttm"] = utc_timestamps(stays, "icu_exit_dttm")
    encounter_ids = stays[ENCOUNTER].unique()

    culture_rows = cohort_events(directory, CULTURE, filetype, encounter_ids)
    cultures = link_events(culture_rows, stays, "collect_dttm")
    outputs = {"icu_culture_links": cultures}
    sources = {CULTURE: source_info(culture_rows, cultures)}

    vocabulary = json.loads((PROJECT_ROOT / "config/antibiotic_med_categories.json").read_text())
    additional_categories = config_values(config, "additional_antibiotic_categories")
    categories = set(vocabulary["med_categories"]) | additional_categories
    names = config_values(config, "additional_antibiotic_names")
    medication_links = []
    for table in (INTERMITTENT, CONTINUOUS):
        if table == CONTINUOUS and not (directory / f"clif_{table}.{filetype}").exists():
            sources[table] = {"available": False}
            print(f"Optional source missing: clif_{table}.{filetype}")
            continue
        events = cohort_events(directory, table, filetype, encounter_ids)
        antibiotics = antibiotic_rows(events, table, categories, names)
        links = link_events(antibiotics, stays, "admin_dttm")
        outputs[f"icu_antibiotic_{table.rsplit('_', 1)[-1]}_mar_links"] = links
        medication_links.append(links)
        sources[table] = source_info(events, links)

    outputs["icu_stay_event_counts"] = stay_counts(stays, cultures, medication_links)
    metadata = {
        "cohort_run": args.cohort_dir.resolve().name,
        "n_icu_stays": len(stays),
        "antibiotic_vocabulary_source": vocabulary["source"],
        "n_additional_antibiotic_categories": len(additional_categories),
        "n_additional_antibiotic_names": len(names),
        "sources": sources,
    }
    output_dir = PROJECT_ROOT / config["output_directory"] / "intermediate_phi"
    run_dir = write_output_bundle(output_dir, "icu_event_links", outputs, metadata)
    print(f"Linked {len(cultures)} microbiology rows and {sum(map(len, medication_links))} antibiotic MAR rows "
          f"across {len(stays)} ICU stays.")
    print(f"Local outputs: {run_dir}")


if __name__ == "__main__":
    main()
