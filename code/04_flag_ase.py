"""Apply the Culture Practices ASE surveillance phenotype to the inpatient roster."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
import pandas as pd

from clif_io import ENCOUNTER, INPATIENT_POPULATION, PROJECT_ROOT, write_output_bundle
from icu_event_linkage import read_inpatient_encounters


ASE_DIR = Path(__file__).resolve().parent / "ase"
CULTURE_PRACTICES_REVISION = "c4bc74707c866171e8bdf3f634121fcaf7d35d02"
FLAGS = ["presumed_infection", "ase_without_lactate", "ase_with_lactate"]
STATUS = "ase_classification_status"
REQUIRED_COLUMNS = {
    "hospitalization": (
        ENCOUNTER, "patient_id", "admission_dttm", "discharge_dttm", "discharge_category", "age_at_admission",
    ),
    "patient": ("patient_id", "death_dttm"),
    "microbiology_culture": (ENCOUNTER, "collect_dttm", "fluid_category", "method_category"),
    "medication_admin_intermittent": (
        ENCOUNTER, "admin_dttm", "med_category", "med_group", "med_route_category", "med_dose", "mar_action_group",
    ),
    "adt": (ENCOUNTER, "in_dttm", "out_dttm", "location_category"),
    "labs": (ENCOUNTER, "lab_category", "lab_value", "lab_value_numeric", "lab_result_dttm", "lab_order_dttm"),
    "medication_admin_continuous": (ENCOUNTER, "admin_dttm", "med_category", "med_group", "med_dose", "mar_action_group"),
    "respiratory_support": (ENCOUNTER, "recorded_dttm", "device_category"),
    "hospital_diagnosis": (ENCOUNTER, "diagnosis_code"),
}
INFECTION_SOURCES = {"hospitalization", "patient", "microbiology_culture", "medication_admin_intermittent"}
ORGAN_SOURCES = REQUIRED_COLUMNS.keys() - INFECTION_SOURCES
ACTIVITY = {
    "antimicrobials": (
        "medication_admin_intermittent",
        "med_group = 'cms_sepsis_qualifying_antibiotics' AND mar_action_group = 'administered'",
    ),
    "vasopressors": (
        "medication_admin_continuous", "med_group = 'vasoactives' AND mar_action_group = 'administered'",
    ),
    "labs": ("labs", "lab_category IN ('creatinine', 'bilirubin_total', 'platelet_count')"),
    "respiratory": ("respiratory_support", "device_category IS NOT NULL"),
}


def sql(name):
    return (ASE_DIR / "sql" / f"{name}.sql").read_text()


def canonical_column(column):
    if column.endswith("_dttm"):
        expression = f"TRY_CAST({column} AS TIMESTAMPTZ)::TIMESTAMP"
    elif column in {"age_at_admission", "med_dose", "lab_value_numeric"}:
        expression = f"TRY_CAST({column} AS DOUBLE)"
    elif column.endswith(("_category", "_group")):
        expression = f"lower(trim(CAST({column} AS VARCHAR)))"
    elif column.endswith("_id"):
        expression = f"nullif(trim(CAST({column} AS VARCHAR)), '')"
    else:
        expression = f"CAST({column} AS VARCHAR)"
    return f"{expression} AS {column}"


def register_sources(con, directory, filetype):
    if filetype not in {"csv", "parquet"}:
        raise ValueError("filetype must be parquet or csv.")
    sources = {}
    for table, columns in REQUIRED_COLUMNS.items():
        path = directory / f"clif_{table}.{filetype}"
        if not path.exists():
            sources[table] = {"status": "missing_table"}
            continue
        if filetype == "parquet":
            raw_path = path / "**/*.parquet" if path.is_dir() else path
            relation = con.read_parquet(str(raw_path))
        else:
            relation = con.read_csv(str(path), header=True, all_varchar=True)
        missing = set(columns) - set(relation.columns)
        if missing:
            sources[table] = {"status": "missing_columns", "columns": sorted(missing)}
            continue
        relation.create_view(f"raw_{table}")
        selection = ", ".join(map(canonical_column, columns))
        query = f"SELECT {selection} FROM raw_{table}"
        if table != "patient":
            query = f"SELECT * FROM ({query}) SEMI JOIN cohort_ids USING (hospitalization_id)"
        con.execute(f"CREATE VIEW src_{table} AS {query}")
        sources[table] = {"status": "available"}
    return sources


def initialize_flags(con, cohort, available):
    flags = cohort[[ENCOUNTER]].set_index(ENCOUNTER)
    for column in FLAGS:
        flags[column] = pd.Series(pd.NA, index=flags.index, dtype="boolean")
    flags[STATUS] = "infection_sources_unavailable"
    if "hospitalization" not in available:
        return flags

    con.execute("CREATE TABLE hospitalization_source AS SELECT DISTINCT * FROM src_hospitalization")
    if con.execute("SELECT count(*) != count(DISTINCT hospitalization_id) FROM hospitalization_source").fetchone()[0]:
        raise ValueError("The ASE source must have one distinct hospitalization record per cohort ID.")
    statuses = con.execute("""
        SELECT c.hospitalization_id,
            CASE
                WHEN h.hospitalization_id IS NULL THEN 'hospitalization_record_missing'
                WHEN h.age_at_admission IS NULL THEN 'missing_age'
                WHEN h.age_at_admission < 18 THEN 'below_adult_age'
                WHEN h.admission_dttm IS NULL OR h.discharge_dttm IS NULL OR h.discharge_dttm <= h.admission_dttm
                    THEN 'invalid_hospitalization_boundaries'
                ELSE 'eligible'
            END AS status
        FROM cohort_ids c
        LEFT JOIN hospitalization_source h USING (hospitalization_id)
    """).df().set_index(ENCOUNTER)
    flags[STATUS] = statuses["status"]
    con.execute("""
        CREATE TABLE hospitalizations AS
        SELECT * FROM hospitalization_source
        WHERE age_at_admission >= 18 AND admission_dttm IS NOT NULL AND discharge_dttm > admission_dttm
    """)
    return flags


def compute_infection(con):
    con.execute("""
        CREATE VIEW patient AS
        SELECT * FROM src_patient WHERE patient_id IN (SELECT patient_id FROM hospitalizations);

        CREATE TABLE blood_cultures AS
        SELECT m.hospitalization_id, m.collect_dttm AS culture_time, CAST(m.collect_dttm AS DATE) AS culture_day,
            row_number() OVER (PARTITION BY m.hospitalization_id ORDER BY m.collect_dttm) AS bc_id
        FROM (
            SELECT DISTINCT hospitalization_id, collect_dttm
            FROM src_microbiology_culture
            WHERE fluid_category = 'blood_buffy' AND method_category = 'culture' AND collect_dttm IS NOT NULL
        ) m
        JOIN hospitalizations h USING (hospitalization_id)
        WHERE CAST(m.collect_dttm AS DATE) >= CAST(h.admission_dttm AS DATE) - 2
            AND m.collect_dttm <= h.discharge_dttm;

        CREATE VIEW antibiotics AS
        SELECT m.*, CAST(admin_dttm AS DATE) AS med_admin_day,
            CASE WHEN med_route_category IN ('iv', 'im', 'intravenous', 'intramuscular') THEN 1 ELSE 0 END AS is_iv_im
        FROM src_medication_admin_intermittent m
        WHERE med_group = 'cms_sepsis_qualifying_antibiotics' AND mar_action_group = 'administered'
            AND med_dose > 0 AND med_category IS NOT NULL;
    """)
    # Match the source project's admission-day and pre-admission ED handling.
    qad = sql("qad_query").replace(
        "a.med_admin_day >= h.admission_dttm", "a.med_admin_day >= CAST(h.admission_dttm AS DATE) - 2"
    ).replace("a.med_admin_day <= h.discharge_dttm", "a.med_admin_day <= CAST(h.discharge_dttm AS DATE)")
    con.execute("CREATE TABLE qad_results AS " + qad)
    con.execute("CREATE TABLE final_qad AS " + sql("qad_censoring_query"))
    con.execute("""
        CREATE TABLE bc_episodes AS
        SELECT b.hospitalization_id, b.bc_id, b.culture_time AS blood_culture_dttm, b.culture_day AS blood_culture_day,
            COALESCE(q.meets_qad_with_censoring, 0) AS meets_qad_with_censoring,
            q.anchor_meds_in_window, q.anchor_parenteral_meds_in_window, q.run_meds
        FROM blood_cultures b LEFT JOIN final_qad q USING (hospitalization_id, bc_id)
    """)
    return con.execute("""
        SELECT hospitalization_id, bool_or(meets_qad_with_censoring = 1) AS presumed_infection
        FROM bc_episodes
        GROUP BY hospitalization_id
    """).df().set_index(ENCOUNTER)["presumed_infection"]


def compute_organ_flags(con):
    con.execute("""
        CREATE VIEW labs AS SELECT * FROM src_labs;
        CREATE TABLE esrd_patients AS
        SELECT DISTINCT hospitalization_id, 1 AS has_esrd FROM src_hospital_diagnosis
        WHERE lower(replace(trim(diagnosis_code), '.', '')) = 'n186';
        CREATE VIEW med_continuous AS
        SELECT * FROM src_medication_admin_continuous WHERE mar_action_group = 'administered'
            AND med_category IN ('norepinephrine', 'dopamine', 'epinephrine', 'phenylephrine', 'vasopressin');
        CREATE VIEW adt AS SELECT * FROM src_adt;
        CREATE VIEW respiratory AS SELECT * FROM src_respiratory_support;
        CREATE VIEW blood_cultures_temp AS
        SELECT hospitalization_id, bc_id, culture_time AS blood_culture_dttm FROM blood_cultures;
    """)
    con.execute("CREATE TABLE lab_dysfunction AS " + sql("lab_dysfunction_query"))
    con.execute("CREATE TABLE vasopressor_df AS " + sql("vasopressor_query"))
    con.execute("CREATE TABLE imv_df AS " + sql("imv_query"))
    con.execute(sql("component_b_inputs"))
    return con.execute("""
        WITH criteria AS (
            SELECT hospitalization_id, presumed_infection = 1 AS infection, lactate_dttm IS NOT NULL AS lactate,
                (vasopressor_dttm IS NOT NULL OR imv_dttm IS NOT NULL OR aki_dttm IS NOT NULL
                 OR hyperbilirubinemia_dttm IS NOT NULL OR thrombocytopenia_dttm IS NOT NULL) AS dysfunction
            FROM component_b_inputs
        )
        SELECT hospitalization_id, bool_or(infection AND dysfunction) AS ase_without_lactate,
            bool_or(infection AND (dysfunction OR lactate)) AS ase_with_lactate
        FROM criteria GROUP BY hospitalization_id
    """).df().set_index(ENCOUNTER)


def classify(con, cohort, directory, filetype):
    con.register("cohort_ids", cohort[[ENCOUNTER]])
    sources = register_sources(con, directory, filetype)
    available = {name for name, info in sources.items() if info["status"] == "available"}
    activity = {
        component: con.execute(f"SELECT count(*) FROM src_{table} WHERE {where}").fetchone()[0]
        if table in available else None
        for component, (table, where) in ACTIVITY.items()
    }
    flags = initialize_flags(con, cohort, available)
    eligible = flags[STATUS].eq("eligible")
    if not INFECTION_SOURCES <= available:
        flags.loc[eligible, STATUS] = "infection_sources_unavailable"
    elif not activity["antimicrobials"]:
        flags.loc[eligible, STATUS] = "infection_coverage_unverified"
    elif eligible.any():
        infection = compute_infection(con).reindex(flags.index[eligible], fill_value=False)
        flags.loc[eligible, "presumed_infection"] = infection
        negative = flags["presumed_infection"].eq(False).fillna(False)
        flags.loc[negative, FLAGS[1:]] = False
        flags.loc[negative, STATUS] = "classified"
        positive = flags["presumed_infection"].eq(True).fillna(False)
        if not ORGAN_SOURCES <= available:
            flags.loc[positive, STATUS] = "organ_dysfunction_sources_unavailable"
        elif not all(activity[component] for component in ("vasopressors", "labs", "respiratory")):
            flags.loc[positive, STATUS] = "organ_dysfunction_coverage_unverified"
        elif positive.any():
            organ_flags = compute_organ_flags(con).reindex(flags.index[positive], fill_value=False)
            flags.loc[positive, FLAGS[1:]] = organ_flags
            flags.loc[positive, STATUS] = "classified"

    flags["ase_group"] = pd.Series(pd.NA, index=flags.index, dtype="string")
    flags.loc[flags["presumed_infection"].eq(False).fillna(False), "ase_group"] = "No presumed infection"
    presumed_only = flags["presumed_infection"] & ~flags["ase_without_lactate"]
    flags.loc[presumed_only.fillna(False), "ase_group"] = "Presumed infection without ASE"
    flags.loc[flags["ase_without_lactate"].fillna(False), "ase_group"] = "ASE"
    return flags.reset_index(), sources, activity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "config/config.json")
    parser.add_argument("--cohort-dir", type=Path, required=True, help="Output directory from inpatient step 01.")
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    cohort = read_inpatient_encounters(args.cohort_dir)
    directory = PROJECT_ROOT / config["data_directory"]
    output_dir = PROJECT_ROOT / config["output_directory"] / "intermediate_phi"
    output_dir.mkdir(parents=True, exist_ok=True)

    with TemporaryDirectory(dir=output_dir, prefix="ase_duckdb_") as work_dir, duckdb.connect() as con:
        con.execute("SET TimeZone = 'UTC'")
        con.execute("SET memory_limit = '2GB'")
        con.execute("SET threads = 4")
        con.execute("SET temp_directory = ?", [work_dir])
        flags, sources, activity = classify(con, cohort, directory, config["filetype"])

    metadata = {
        "population": INPATIENT_POPULATION,
        "cohort_run": args.cohort_dir.resolve().name,
        "culture_practices_revision": CULTURE_PRACTICES_REVISION,
        "upstream": json.loads((ASE_DIR / "upstream.json").read_text()),
        "calendar_timezone": "UTC",
        "n_inpatient_hospitalizations": len(flags),
        "classification_status_counts": flags[STATUS].value_counts().to_dict(),
        "ase_group_counts": flags["ase_group"].value_counts().to_dict(),
        "sources": sources,
        "component_activity": activity,
    }
    run_dir = write_output_bundle(output_dir, "inpatient_ase", {"hospitalization_ase_flags": flags}, metadata)
    print(f"Wrote one ASE flag row for each of {len(flags)} inpatient hospitalizations.")
    print(f"Local outputs: {run_dir}")


if __name__ == "__main__":
    main()
