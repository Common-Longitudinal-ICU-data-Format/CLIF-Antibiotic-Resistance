## Code directory

### Build the ICU cohort

Install the cohort dependencies in your Python environment, then run the synthetic demo from the repo root.

```sh
python -m pip install -r requirements.txt
python code/01_cohort_identification.py --config config/config_template.json
```

For site data, copy `config/config_template.json` to `config/config.json`, set the local paths, and
run `python code/01_cohort_identification.py`. The builder reads `clif_adt` and
`clif_hospitalization` in the configured CSV or Parquet format. CLIF timestamps are UTC.
Timezone-naive timestamps are interpreted as UTC. An unparseable timestamp, missing ADT start, or
end before start in an eligible hospitalization is a data quality error.

**Stay and movement rules**

- Every ADT segment with `location_category = icu` contributes to a stay. Touching or overlapping
  consecutive ICU segments form one stay, including transfers between ICU units. An intervening
  segment outside the ICU starts a new stay on the next ICU entry. An unknown location category
  also breaks ICU continuity.
- A gap between consecutive ICU segments starts a new stay when it exceeds `icu_gap_minutes`.
  The default is zero. If the preceding ICU segment has no end time, adjacent ICU rows are treated
  as continuous. A stay whose final ICU segment has no recorded end keeps a missing exit time.
- `hospitalization_id` defines the hospitalization. An optional `hospitalization_joined_id` is
  retained for linkage. A missing hospitalization record is flagged and the ICU stay remains in
  the cohort.
- The timeline keeps location intervals throughout the hospitalization after exact duplicates
  are removed. A detectable move is a change in a known hospital ID, location category, or
  location name from the immediately preceding segment. Counts omit the first segment. Conflicting
  overlaps and tied starts are flagged for review.

Each run writes three site-local Parquet files under `<output_directory>/intermediate_phi/icu_cohort_<run>/`.

| File | Grain and contents |
| --- | --- |
| `icu_stays.parquet` | One row per `hospitalization_id` and `icu_stay_number`, with patient linkage, ICU entry and exit times, and number of ICU ADT segments. |
| `hospitalizations.parquet` | One row per hospitalization with an ICU stay, with hospital admission and discharge times and counts of ICU stays, ADT segments, location changes, overlaps, and tied starts. |
| `adt_timeline.parquet` | One row per ADT segment for each included hospitalization, with its sequence number, location changes, timing flags, and ICU stay number for ICU segments. |

The hospitalization counts summarize the full admission and are intended for cohort description and
quality checks. Any later predictor based on ADT movement must use events available by the agreed
scoring time.

### Link ICU stays to culture and antibiotic events

Use the site configuration and pass the directory printed by step 01 for the same CLIF extract.

```sh
python code/02_link_icu_events.py --cohort-dir /path/to/icu_cohort_run
```

Step 02 reads `clif_microbiology_culture` and `clif_medication_admin_intermittent`, plus
`clif_medication_admin_continuous` when available. The bundled demo has no microbiology table.
The script links every row in the culture table and every mapped antibacterial MAR row to
each ICU stay in the same `hospitalization_id`. It keeps the full hospitalization timeline,
including rows before entry and after exit, with no timing window. A row can link to multiple ICU
stays. Each link retains the source fields and a one-based `source_row_number` within that
extract and table. The linked culture rows can include companion records such as Gram stains.
`organism_id` remains available for a later susceptibility join.

Culture timing uses `collect_dttm` and medication timing uses `admin_dttm`. Each link has the parsed
UTC `event_dttm`, signed `hours_from_icu_entry`, and `icu_phase`. A known stay runs from ICU entry
up to, and excluding, ICU exit. When exit time is missing, events after entry receive
`icu_exit_unknown`. Missing or invalid event times retain their links with `event_time_unknown`.
Culture order and result times are retained as supplied. Use scoring-time availability to decide
which results can enter a later model.

The [bundled medication mapping](../config/antibiotic_med_categories.json) selects CLIF
antibacterials from the sepsis qualifying medication group. Sites can add locally reviewed drug
categories or exact raw medication names through the [config](../config/README.md). MAR records are
retained with `administration_status` of `administered`, `not_administered`, or `unknown`, using
the CLIF action group with a fallback to the source-specific action category. This preserves
not-given doses and infusion stops for later review. Continuous records reflect charted MAR actions.

Outputs are written under `<output_directory>/intermediate_phi/icu_event_links_<run>/`.

| File | Contents |
| --- | --- |
| `icu_culture_links.parquet` | One row per ICU stay and linked source microbiology row. |
| `icu_antibiotic_intermittent_mar_links.parquet` | One row per ICU stay and linked intermittent antibiotic MAR row. |
| `icu_antibiotic_continuous_mar_links.parquet` | Continuous antibiotic MAR links when the continuous source is available. |
| `icu_stay_event_counts.parquet` | Counts of culture rows, antibiotic MAR rows, and MAR rows marked administered. Includes stays with zero linked events. |
| `run_info.json` | Cohort run, medication vocabulary source, and source coverage and linkage counts. |

For hospitalization-level event counts, count distinct source rows per table. Stay-link counts
can include the same event for multiple stays.

### Link the mapped NIH variables

Use the output directories printed by steps 01 and 02 and the same CLIF extract.

```sh
python code/03_link_nih_variables.py --cohort-dir /path/to/icu_cohort_run --event-dir /path/to/icu_event_links_run
```

Outputs are site-local Parquet files under `<output_directory>/intermediate_phi/icu_nih_variables_<run>/`.
`run_info.json` records source availability, the input runs, AST linkage quality, and row counts.

| Output | Grain and contents |
| --- | --- |
| `icu_nih_context.parquet` | One row per ICU stay. Age at hospital admission, race, ethnicity, recorded sex, admission type, hospital admission and discharge times, discharge disposition, hospital length of stay, and ADT locations at hospital admission and ICU entry. Location fields are populated when the recorded location is unambiguous. |
| `icu_*_links.parquet` | Separate stay-linked tables for respiratory support, CRRT, ECMO/MCS, vasoactive MAR actions, selected labs (lactate, creatinine, total bilirubin, platelet count), and hospital diagnosis codes. Timestamped rows use the same timing columns as step 02. Diagnosis rows retain source coding and present-on-admission fields. |
| `culture_ast_links.parquet` | Antimicrobial, raw susceptibility interpretation, and original sensitivity/MIC text as captured, for current or historical cultures with an unambiguous `organism_id`. Join `culture_source_row_number` to `source_row_number` in the step 02 culture file or step 03 prior culture file. Each culture can have multiple test rows. |
| `prior_hospitalizations.parquet` | Candidate prior stays per index `hospitalization_id`, with `prior_hospitalization_id`, prior admission and discharge, hospital length of stay, and observed ICU duration. |
| `prior_adt.parquet`, `prior_hospital_diagnosis.parquet` | Source rows for candidate prior hospitalizations, keyed by `prior_hospitalization_id`. |
| `prior_culture_links.parquet`, `prior_medication_admin_*_antibiotic_links.parquet` | Prior culture collections and mapped antibiotic MAR actions per index hospitalization. Includes events linked directly by patient when a source patient ID is available. |

The history window starts 12 calendar months before the index **hospital** admission, inclusive, and
ends at admission, exclusive. Prior utilization includes completed hospitalizations that started
in the window. Prior ICU duration sums the union of recorded ICU intervals and remains missing
when the prior ADT is absent or an ICU interval lacks valid start and end times. History files show
observed records. An empty history can reflect incomplete capture.

Admission type and ADT location retain their CLIF meanings. Site-specific admission source,
department ID, and nursing-facility residence need verified local mappings. Therapy rows and
candidate labs are ready for a later prediction window. NIH definitions are still needed for
sepsis onset and shock, Elixhauser, eSOFA, and the exact resistance-history flags. Hospital
discharge fields and encounter-level billing diagnoses are retrospective context. Before modeling,
apply the selected score time and validate when predictors and results were available.

### Template examples

This is where your project's scripts live. The repository ships starter scripts under
[`templates/`](templates) for both **R** and **Python** — as the project creator you **copy the
language(s) you use into `code/`** (see the [Creator Guide](../guides/creator-guide.md)), then adapt
them.

> [!NOTE]
> **These templates are suggestions, not requirements.** They exist to make it easy to follow a
> shared convention across the consortium — the numbered steps, file layout, and naming are just a
> starting point. Rename, restructure, combine, or replace anything to fit your project.

Only **step 01 (cohort identification)** is a fully worked example
([Python](templates/Python/01_cohort_identification_template.py) ·
[R](templates/R/01_cohort_identification_template.R)) — it shows the CLIF idiom end to end:
load `config/config.json`, read the tables you need, build a cohort, and split outputs into
patient-level working data ([`output/intermediate_phi/`](../output/intermediate_phi)) vs. shareable
aggregates ([`output/final_no_phi/`](../output/final_no_phi)).

**Steps 02–04 are skeletons** (purpose + expected inputs/outputs, no code) for you to fill in.

**Try it on demo data:** the config defaults to the bundled [`clif_demo/`](../clif_demo) dataset, so
once you create your config you can run `01` immediately — no real data needed:
```
cp config/config_template.json config/config.json   # default data_directory = clif_demo
uv run python code/templates/Python/01_cohort_identification_template.py
# or: Rscript code/templates/R/01_cohort_identification_template.R
```
Point `data_directory` at your CLIF tables when you're ready to run on real data.

### General workflow

1. **Cohort identification** (`01`, worked example)
   - Apply inclusion/exclusion criteria, select required fields, filter the tables.
   - Output: the cohort + a `cohort_summary` aggregate.

2. **Quality checks** (`02`, skeleton)
   - Project-specific QC on the cohort: required fields present, categories valid (mCIDE),
     plausible ranges.
   - Input: cohort from `01` → Output: cleaned cohort.

3. **Outlier handling** (`03`, skeleton)
   - Set physiologically implausible values to NaN/NA. **Python:** use clifpy's
     `apply_outlier_handling` (CLIF-wide thresholds, no CSVs to manage). **R:** apply your
     project's agreed plausible ranges.
   - Input: cleaned cohort → Output: outlier-handled data.

4. **Analysis** (`04`, skeleton)
   - The main analysis. Write **aggregate** results to
     [`output/final_no_phi/`](../output/README.md) — no row-level data, every reported statistic
     n ≥ 10 (see the data-security rules in [`output/README.md`](../output/README.md) and
     [`../guides/primer.md`](../guides/primer.md)).
