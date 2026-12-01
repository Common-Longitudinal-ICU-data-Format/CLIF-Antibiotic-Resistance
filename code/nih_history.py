"""Observed pre-admission history for the NIH variable crosswalk."""

import pandas as pd

from clif_io import ENCOUNTER, normalize_id


PATIENT = "patient_id"
PRIOR = "prior_hospitalization_id"
INDEX_ADMISSION = "index_admission_dttm"


def history_index(context):
    index = context[[ENCOUNTER, PATIENT, "admission_dttm"]].drop_duplicates().dropna()
    index = index.rename(columns={"admission_dttm": INDEX_ADMISSION})
    index["lookback_start_dttm"] = index[INDEX_ADMISSION] - pd.DateOffset(months=12)
    return index


def prior_hospitalizations(hospitalization, index):
    fields = [ENCOUNTER, PATIENT, "admission_dttm", "discharge_dttm"]
    prior = hospitalization[fields].dropna().rename(columns={
        ENCOUNTER: PRIOR,
        "admission_dttm": "prior_admission_dttm",
        "discharge_dttm": "prior_discharge_dttm",
    })
    links = prior.merge(index, on=PATIENT)
    start = links["prior_admission_dttm"]
    stop = links["prior_discharge_dttm"]
    selected = links[PRIOR].ne(links[ENCOUNTER]) & start.ge(links["lookback_start_dttm"]) & (
        start.lt(links[INDEX_ADMISSION]) & stop.ge(start) & stop.le(links[INDEX_ADMISSION])
    )
    links["prior_hospital_los_days"] = (stop - start).dt.total_seconds() / 86400
    return links.loc[selected].sort_values([ENCOUNTER, "prior_admission_dttm", PRIOR])


def add_prior_icu_duration(prior, adt):
    icu = adt.loc[adt["location_category"].astype("string").str.strip().str.casefold().eq("icu")].copy()
    for column in ("in_dttm", "out_dttm"):
        icu[column] = pd.to_datetime(icu[column], utc=True, format="mixed", errors="coerce")
    icu["untimed"] = icu["in_dttm"].isna() | icu["out_dttm"].isna() | icu["out_dttm"].lt(icu["in_dttm"])
    known = icu.loc[~icu["untimed"]].sort_values([PRIOR, "in_dttm", "out_dttm"])
    latest_end = known.groupby(PRIOR, sort=False)["out_dttm"].cummax()
    previous_end = latest_end.groupby(known[PRIOR], sort=False).shift()
    effective_start = known["in_dttm"].mask(previous_end.gt(known["in_dttm"]), previous_end)
    days = (known["out_dttm"] - effective_start).dt.total_seconds().clip(lower=0) / 86400
    observed = days.groupby(known[PRIOR], sort=False).sum()
    summary = adt.groupby(PRIOR, sort=False).size().rename("n_prior_adt_rows").to_frame()
    summary["n_untimed_prior_icu_rows"] = icu.groupby(PRIOR, sort=False)["untimed"].sum()
    summary["n_untimed_prior_icu_rows"] = summary["n_untimed_prior_icu_rows"].fillna(0).astype("Int64")
    summary["prior_observed_icu_los_days"] = observed.reindex(summary.index).fillna(0).mask(
        summary["n_untimed_prior_icu_rows"].gt(0)
    )
    return prior.merge(summary, on=PRIOR, how="left", validate="m:1")


def prior_events(events, hospitalization, index, time_column):
    events = events.rename(columns={ENCOUNTER: PRIOR}).copy()
    encounter_patients = hospitalization[[ENCOUNTER, PATIENT]].dropna().rename(
        columns={ENCOUNTER: PRIOR, PATIENT: "encounter_patient_id"}
    )
    events = events.merge(encounter_patients, on=PRIOR, how="left", validate="m:1")
    if PATIENT in events:
        events[PATIENT] = normalize_id(events[PATIENT])
        conflict = events[PATIENT].notna() & events["encounter_patient_id"].notna() & (
            events[PATIENT].ne(events["encounter_patient_id"]).fillna(False)
        )
        events = events.loc[~conflict].copy()
        events[PATIENT] = events[PATIENT].fillna(events["encounter_patient_id"])
    else:
        events[PATIENT] = events["encounter_patient_id"]
    events["prior_event_dttm"] = pd.to_datetime(events[time_column], utc=True, format="mixed", errors="coerce")
    candidates = events.loc[events["prior_event_dttm"].notna()].drop(
        columns="encounter_patient_id"
    ).merge(index, on=PATIENT)
    time = candidates["prior_event_dttm"]
    same_encounter = candidates[PRIOR].eq(candidates[ENCOUNTER]).fillna(False)
    within = time.ge(candidates["lookback_start_dttm"]) & time.lt(candidates[INDEX_ADMISSION])
    return candidates.loc[within & ~same_encounter].sort_values([ENCOUNTER, "prior_event_dttm", "source_row_number"])
