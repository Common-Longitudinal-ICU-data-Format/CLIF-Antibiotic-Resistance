"""Link the CLIF source data for the mapped NIH variables."""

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
    write_output_bundle,
)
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
    source_rows,
    text_values,
    with_administration_status,
)
from nih_history import PATIENT, PRIOR, add_prior_icu_duration, history_index, prior_events, prior_hospitalizations


HOSPITALIZATION_FIELDS = [
    ENCOUNTER, PATIENT, "admission_dttm", "discharge_dttm", "hospitalization_joined_id",
    "age_at_admission", "admission_type_category", "admission_type_name", "discharge_category", "discharge_name",
]
DEMOGRAPHIC_FIELDS = ["race_category", "race_name", "ethnicity_category", "ethnicity_name", "sex_category", "sex_name"]
LAB_CATEGORIES = {"lactate", "creatinine", "bilirubin_total", "platelet_count"}
VASOACTIVE_GROUPS = {"vasoactives", "vasoactive", "vasopressors", "vasopressor"}
VASOACTIVE_CATEGORIES = {
    "angiotensin", "dobutamine", "dopamine", "epinephrine", "isoproterenol", "milrinone",
    "norepinephrine", "phenylephrine", "vasopressin",
}
AST = "microbiology_susceptibility"


def select_unique(frame, key, fields):
    selected = frame.reindex(columns=[key, *fields]).copy()
    selected[key] = normalize_id(frame[key])
    selected = selected.dropna(subset=[key]).drop_duplicates()
    if selected[key].duplicated().any():
        raise ValueError(f"Expected one distinct record per {key}.")
    return selected


def location_context(rows, keys, prefix):
    locations = rows[[*keys, *LOCATION_FIELDS]].drop_duplicates()
    n_matches = locations.groupby(keys).size().rename(f"n_{prefix}_locations").reset_index()
    unique = locations.loc[~locations.duplicated(keys, keep=False)].rename(
        columns={field: f"{prefix}_{field}" for field in LOCATION_FIELDS}
    )
    return n_matches.merge(unique, on=keys, how="left", validate="1:1")


def build_context(cohort, stays, hospitalization, adt, patient):
    attributes = [field for field in HOSPITALIZATION_FIELDS[1:] if field not in cohort]
    context = cohort.merge(hospitalization[[ENCOUNTER, *attributes]], on=ENCOUNTER, how="left", validate="1:1")
    context = context.merge(patient, on=PATIENT, how="left", validate="m:1")
    elapsed = context["discharge_dttm"] - context["admission_dttm"]
    context["hospital_los_days"] = elapsed.dt.total_seconds().div(86400).where(elapsed.ge(pd.Timedelta(0)))

    adt = adt.sort_values([ENCOUNTER, "adt_segment_number"])
    next_start = adt.groupby(ENCOUNTER)["in_dttm"].shift(-1)
    adt["location_end_dttm"] = adt["out_dttm"].fillna(next_start)
    admissions = adt.merge(cohort[[ENCOUNTER, "admission_dttm"]], on=ENCOUNTER, validate="m:1")
    admission_time = admissions["admission_dttm"]
    active = admissions["in_dttm"].le(admission_time) & (
        admission_time.lt(admissions["location_end_dttm"]) | admissions["location_end_dttm"].isna()
    )
    admission_locations = location_context(admissions.loc[active], [ENCOUNTER], "at_hospital_admission")
    context = context.merge(admission_locations, on=ENCOUNTER, how="left", validate="1:1")
    n_admission_locations = "n_at_hospital_admission_locations"
    context[n_admission_locations] = context[n_admission_locations].fillna(0).astype("Int64")

    icu_rows = adt.dropna(subset=["icu_stay_number"]).merge(stays, on=STAY_KEY, validate="m:1")
    entry_locations = location_context(
        icu_rows.loc[icu_rows["in_dttm"].eq(icu_rows["icu_admit_dttm"])], STAY_KEY, "at_icu_entry"
    )
    icu_context = stays.merge(context, on=ENCOUNTER, validate="m:1")
    icu_context = icu_context.merge(entry_locations, on=STAY_KEY, how="left", validate="1:1")
    n_icu_locations = "n_at_icu_entry_locations"
    icu_context[n_icu_locations] = icu_context[n_icu_locations].fillna(0).astype("Int64")
    return context, icu_context


def link_ast(inpatient_cultures, prior_cultures, cultures, ast):
    key = ["source_row_number", "organism_id"]
    refs = pd.concat([inpatient_cultures[key], prior_cultures[key]], ignore_index=True)
    refs["organism_id"] = normalize_id(refs["organism_id"])
    refs = refs.dropna(subset=["organism_id"]).drop_duplicates()
    cultures = cultures.assign(organism_id=normalize_id(cultures["organism_id"]))
    checked = refs.merge(cultures[key], on="source_row_number", how="left", suffixes=("", "_source"))
    if not checked["organism_id"].eq(checked["organism_id_source"]).fillna(False).all():
        raise ValueError("Culture source row keys do not match. Use event linkage and CLIF tables from the same extract.")

    owner_fields = ["organism_id", ENCOUNTER, PATIENT, "collect_dttm", "organism_category"]
    owners = cultures.loc[cultures["organism_id"].isin(refs["organism_id"])].reindex(columns=owner_fields)
    for column in (PATIENT, "organism_category"):
        owners[column] = normalize_id(owners[column])
    owners = owners.drop_duplicates()
    ambiguous = owners.loc[owners["organism_id"].duplicated(keep=False), "organism_id"].unique()
    safe_refs = refs.loc[~refs["organism_id"].isin(ambiguous)].rename(columns={
        "source_row_number": "culture_source_row_number",
    })
    ast = ast.assign(organism_id=normalize_id(ast["organism_id"])).dropna(subset=["organism_id"])
    links = safe_refs.merge(ast.rename(columns={"source_row_number": "ast_source_row_number"}), on="organism_id")
    info = {
        "n_culture_rows_with_organism_id": refs["source_row_number"].nunique(),
        "n_ambiguous_organism_ids": len(ambiguous),
        "n_culture_rows_with_ast": links["culture_source_row_number"].nunique(),
    }
    return links, info


def build_nih_links(cohort_dir, event_dir, config):
    directory = PROJECT_ROOT / config["data_directory"]
    filetype = config["filetype"]
    event_run = json.loads((event_dir / "run_info.json").read_text())
    if event_run.get("population") != INPATIENT_POPULATION or event_run["cohort_run"] != cohort_dir.resolve().name:
        raise ValueError("Rerun step 02 with the supplied all-inpatient step 01 cohort.")
    cohort = read_inpatient_encounters(cohort_dir)
    stays = read_stays(cohort_dir)
    encounter_ids = cohort[ENCOUNTER].unique()

    sources = {
        table: (directory / f"clif_{table}.{filetype}").exists()
        for table in (
            "hospitalization", "adt", "patient", CULTURE, AST, INTERMITTENT, CONTINUOUS,
            "hospital_diagnosis", "labs", "respiratory_support", "crrt_therapy", "ecmo_mcs",
        )
    }
    hospitalizations = select_unique(
        read_table(directory, "hospitalization", filetype), ENCOUNTER, HOSPITALIZATION_FIELDS[1:]
    )
    hospitalizations[PATIENT] = normalize_id(hospitalizations[PATIENT])
    for column in ("admission_dttm", "discharge_dttm"):
        hospitalizations[column] = pd.to_datetime(
            hospitalizations[column], utc=True, format="mixed", errors="coerce"
        )
    patient = (
        select_unique(read_table(directory, "patient", filetype), PATIENT, DEMOGRAPHIC_FIELDS)
        if sources["patient"] else pd.DataFrame(columns=[PATIENT, *DEMOGRAPHIC_FIELDS])
    )
    context, icu_context = build_context(
        cohort, stays, hospitalizations, pd.read_parquet(cohort_dir / "adt_timeline.parquet"), patient
    )
    index = history_index(context)
    prior = prior_hospitalizations(hospitalizations, index)
    prior_ids = prior[PRIOR].unique()
    prior_adt = cohort_events(directory, "adt", filetype, prior_ids).rename(columns={ENCOUNTER: PRIOR})
    outputs = {
        "inpatient_nih_context": context,
        "icu_nih_context": icu_context,
        "prior_hospitalizations": add_prior_icu_duration(prior, prior_adt),
        "prior_adt": prior_adt,
    }

    cultures = source_rows(directory, CULTURE, filetype)
    previous_cultures = prior_events(cultures, hospitalizations, index, "collect_dttm")
    outputs["prior_culture_links"] = previous_cultures
    ast_info = {}
    if sources[AST]:
        inpatient_cultures = pd.read_parquet(event_dir / "inpatient_culture_events.parquet", columns=[
            "source_row_number", "organism_id"
        ])
        ast = read_table(directory, AST, filetype).reset_index(drop=True)
        ast["source_row_number"] = ast.index + 1
        outputs["culture_ast_links"], ast_info = link_ast(inpatient_cultures, previous_cultures, cultures, ast)

    _, antibiotic_categories, antibiotic_names, _ = antibiotic_vocabulary(config)
    for table in (INTERMITTENT, CONTINUOUS):
        if sources[table]:
            medication = source_rows(directory, table, filetype)
            antibiotics = antibiotic_rows(medication, table, antibiotic_categories, antibiotic_names)
            outputs[f"prior_{table}_antibiotic_links"] = prior_events(
                antibiotics, hospitalizations, index, "admin_dttm"
            )
            current = medication.loc[medication[ENCOUNTER].isin(encounter_ids)]
            vasoactive = text_values(current, "med_group").isin(VASOACTIVE_GROUPS) | text_values(
                current, "med_category"
            ).isin(VASOACTIVE_CATEGORIES)
            rows = with_administration_status(current.loc[vasoactive], table)
            inpatient_links = link_inpatient_events(rows, cohort, "admin_dttm")
            outputs[f"inpatient_{table}_vasoactive_events"] = inpatient_links
            outputs[f"icu_{table}_vasoactive_links"] = link_prepared_icu_events(inpatient_links, stays)

    for table, time_column in {
        "respiratory_support": "recorded_dttm",
        "crrt_therapy": "recorded_dttm",
        "ecmo_mcs": "recorded_dttm",
        "labs": "lab_collect_dttm",
    }.items():
        if sources[table]:
            rows = cohort_events(directory, table, filetype, encounter_ids)
            if table == "labs":
                rows = rows.loc[text_values(rows, "lab_category").isin(LAB_CATEGORIES)]
            inpatient_links = link_inpatient_events(rows, cohort, time_column)
            outputs[f"inpatient_{table}_events"] = inpatient_links
            outputs[f"icu_{table}_links"] = link_prepared_icu_events(inpatient_links, stays)

    if sources["hospital_diagnosis"]:
        diagnoses = cohort_events(directory, "hospital_diagnosis", filetype, set(encounter_ids) | set(prior_ids))
        current = diagnoses.loc[diagnoses[ENCOUNTER].isin(encounter_ids)]
        outputs["inpatient_hospital_diagnosis_events"] = current
        outputs["icu_hospital_diagnosis_links"] = current.merge(stays[STAY_KEY], on=ENCOUNTER)
        outputs["prior_hospital_diagnosis"] = diagnoses.loc[diagnoses[ENCOUNTER].isin(prior_ids)].rename(
            columns={ENCOUNTER: PRIOR}
        )

    metadata = {
        "population": INPATIENT_POPULATION,
        "cohort_run": cohort_dir.resolve().name,
        "event_linkage_run": event_dir.resolve().name,
        "prior_lookback_calendar_months": 12,
        "n_index_hospitalizations_with_history_anchor": len(index),
        "source_available": sources,
        "susceptibility_linkage": ast_info,
        "output_rows": {name: len(table) for name, table in outputs.items()},
    }
    return outputs, metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "config/config.json")
    parser.add_argument("--cohort-dir", type=Path, required=True, help="Output directory from step 01.")
    parser.add_argument("--event-dir", type=Path, required=True, help="Output directory from step 02.")
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    outputs, metadata = build_nih_links(args.cohort_dir, args.event_dir, config)
    output_dir = PROJECT_ROOT / config["output_directory"] / "intermediate_phi"
    run_dir = write_output_bundle(output_dir, "inpatient_nih_variables", outputs, metadata)
    print(f"Wrote NIH source linkage for {len(outputs['inpatient_nih_context'])} inpatient hospitalizations "
          f"and {len(outputs['icu_nih_context'])} ICU stays.")
    print(f"Local outputs: {run_dir}")


if __name__ == "__main__":
    main()
