# CLIF Antibiotic Resistance

This project uses the Common Longitudinal ICU data Format (CLIF) to evaluate an antibiotic resistance model under development by NIH collaborators. The first study will identify an NIH model version that participating sites can run with their available CLIF data and evaluate it in a cohort with measurable susceptibility outcomes. The NIH hospital-onset sepsis study informs the starting point. The pilot will determine which cohort, prediction time, and outcomes are feasible.

Prediction at ICU admission is the broader goal. It is a candidate for the first study if the selected model, available inputs, and outcome support that use.

## Study documents

- [Draft NIH model evaluation protocol](docs/protocol.md) covers model selection, site feasibility, and analysis.
- [NIH-to-CLIF variable crosswalk](docs/nih-clif-crosswalk.md) maps all 41 fields in the NIH workbook to candidate CLIF 2.1 inputs, derivations, or site sources.

## Site feasibility

Start with CLIF 2.1 as the reference schema and record the version and vocabulary snapshot implemented at each site. The core feasibility tables are `hospitalization`, `patient`, `adt`, `microbiology_culture`, and `microbiology_susceptibility`. The [crosswalk](docs/nih-clif-crosswalk.md) lists candidate mappings. The selected model version determines which fields are required. [CLIF 2.1 data dictionary](https://clif-icu.com/data-dictionary/data-dictionary-2.1.0)

The initial site deliverable is reviewed aggregate cohort and data quality counts. It covers microbiology linkage, availability of interpretable susceptibility results, and coverage of required predictors and historical feeds. The included [template demo](clif_demo/README.md) can support setup checks. A site extract or synthetic fixtures with culture and susceptibility data are needed for microbiology checks.

The [configuration guide](config/README.md) describes local settings. The study is at the draft protocol stage and project-specific cohort and scoring scripts are pending. Keep patient-level records and predictions in the site's approved environment. See the [output guide](output/README.md) for reviewed aggregate submissions.
