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
