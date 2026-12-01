"""Link same-hospitalization microbiology and antibiotic MAR rows to ICU stays."""

import argparse
import json
from pathlib import Path

import pandas as pd

from clif_io import ENCOUNTER, PROJECT_ROOT, STAY_KEY, write_output_bundle
from icu_event_linkage import (
    CONTINUOUS,
    CULTURE,
    INTERMITTENT,
    antibiotic_rows,
    antibiotic_vocabulary,
    cohort_events,
    link_events,
    read_stays,
)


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
    stays = read_stays(args.cohort_dir)
    encounter_ids = stays[ENCOUNTER].unique()

    culture_rows = cohort_events(directory, CULTURE, filetype, encounter_ids)
    cultures = link_events(culture_rows, stays, "collect_dttm")
    outputs = {"icu_culture_links": cultures}
    sources = {CULTURE: source_info(culture_rows, cultures)}

    vocabulary, categories, names, n_additional_categories = antibiotic_vocabulary(config)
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
        "n_additional_antibiotic_categories": n_additional_categories,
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
