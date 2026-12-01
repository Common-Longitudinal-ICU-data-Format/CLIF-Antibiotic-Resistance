"""Link microbiology and antibiotic MAR rows to inpatients and observed ICU stays."""

import argparse
import json
from pathlib import Path

import pandas as pd

from clif_io import ENCOUNTER, INPATIENT_POPULATION, PROJECT_ROOT, STAY_KEY, write_output_bundle
from icu_event_linkage import (
    CONTINUOUS,
    CULTURE,
    INTERMITTENT,
    antibiotic_rows,
    antibiotic_vocabulary,
    cohort_events,
    link_inpatient_events,
    link_prepared_icu_events,
    read_inpatient_encounters,
    read_stays,
)


def event_counts(cohort, cultures, medication_links, keys):
    counts = cohort.set_index(keys).copy()
    counts["n_culture_rows"] = cultures.groupby(keys).size()
    mar = pd.concat([links[[*keys, "administration_status"]] for links in medication_links])
    mar["documented_administration"] = mar["administration_status"].eq("administered")
    mar_counts = mar.groupby(keys).agg(
        n_antibiotic_mar_rows=("administration_status", "size"),
        n_documented_antibiotic_administrations=("documented_administration", "sum"),
    )
    counts = counts.join(mar_counts)
    count_columns = ["n_culture_rows", *mar_counts.columns]
    counts[count_columns] = counts[count_columns].fillna(0).astype("int64")
    return counts.reset_index()


def source_info(events, inpatient_links, icu_links):
    return {
        "available": True,
        "rows_in_inpatient_hospitalizations": len(events),
        "source_rows_linked": len(inpatient_links),
        "source_rows_with_missing_or_invalid_time": int(inpatient_links["event_time_status"].ne("recorded").sum()),
        "stay_event_links": len(icu_links),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "config/config.json")
    parser.add_argument("--cohort-dir", type=Path, required=True, help="Output directory from step 01.")
    args = parser.parse_args()

    config = json.loads(args.config.read_text())
    filetype = config["filetype"]
    directory = PROJECT_ROOT / config["data_directory"]
    hospitalizations = read_inpatient_encounters(args.cohort_dir)
    stays = read_stays(args.cohort_dir)
    encounter_ids = hospitalizations[ENCOUNTER].unique()

    culture_rows = cohort_events(directory, CULTURE, filetype, encounter_ids)
    inpatient_cultures = link_inpatient_events(culture_rows, hospitalizations, "collect_dttm")
    icu_cultures = link_prepared_icu_events(inpatient_cultures, stays)
    outputs = {"inpatient_culture_events": inpatient_cultures, "icu_culture_links": icu_cultures}
    sources = {CULTURE: source_info(culture_rows, inpatient_cultures, icu_cultures)}

    vocabulary, categories, names, n_additional_categories = antibiotic_vocabulary(config)
    inpatient_medications = []
    icu_medications = []
    for table in (INTERMITTENT, CONTINUOUS):
        if table == CONTINUOUS and not (directory / f"clif_{table}.{filetype}").exists():
            sources[table] = {"available": False}
            print(f"Optional source missing: clif_{table}.{filetype}")
            continue
        events = cohort_events(directory, table, filetype, encounter_ids)
        antibiotics = antibiotic_rows(events, table, categories, names)
        inpatient_links = link_inpatient_events(antibiotics, hospitalizations, "admin_dttm")
        icu_links = link_prepared_icu_events(inpatient_links, stays)
        administration_type = table.rsplit("_", 1)[-1]
        outputs[f"inpatient_antibiotic_{administration_type}_mar_events"] = inpatient_links
        outputs[f"icu_antibiotic_{administration_type}_mar_links"] = icu_links
        inpatient_medications.append(inpatient_links)
        icu_medications.append(icu_links)
        sources[table] = source_info(events, inpatient_links, icu_links)

    outputs["inpatient_event_counts"] = event_counts(
        hospitalizations[[ENCOUNTER, "admission_dttm", "discharge_dttm"]],
        inpatient_cultures, inpatient_medications, [ENCOUNTER],
    )
    outputs["icu_stay_event_counts"] = event_counts(stays, icu_cultures, icu_medications, STAY_KEY)
    metadata = {
        "population": INPATIENT_POPULATION,
        "cohort_run": args.cohort_dir.resolve().name,
        "n_inpatient_hospitalizations": len(hospitalizations),
        "n_icu_stays": len(stays),
        "antibiotic_vocabulary_source": vocabulary["source"],
        "n_additional_antibiotic_categories": n_additional_categories,
        "n_additional_antibiotic_names": len(names),
        "sources": sources,
    }
    output_dir = PROJECT_ROOT / config["output_directory"] / "intermediate_phi"
    run_dir = write_output_bundle(output_dir, "inpatient_event_links", outputs, metadata)
    print(f"Linked {len(inpatient_cultures)} microbiology rows and "
          f"{sum(map(len, inpatient_medications))} antibiotic MAR rows to the inpatient cohort.")
    print(f"Local outputs: {run_dir}")


if __name__ == "__main__":
    main()
