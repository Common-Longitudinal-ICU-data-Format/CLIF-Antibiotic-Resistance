# CLIF Antibiotic Resistance

This project uses the Common Longitudinal ICU data Format (CLIF) to evaluate an antibiotic resistance model under development by NIH collaborators. All inpatient hospitalizations in the available CLIF data are eligible, including repeat hospitalizations and admissions with no ICU stay. The pilot will identify an NIH model version that participating sites can run and determine which observations have measurable susceptibility outcomes.

Hospital admission anchors the inpatient timeline. The workflow also tracks ICU entries and exits for subgroup analyses. The prediction time will depend on the NIH model version and when its required inputs are available.

## Study documents

- [Draft NIH model evaluation protocol](docs/protocol.md) covers model selection, site feasibility, and analysis.
- [NIH-to-CLIF variable crosswalk](docs/nih-clif-crosswalk.md) maps all 41 fields in the NIH workbook to candidate CLIF 2.1 inputs, derivations, or site sources.

## Site feasibility

Start with CLIF 2.1 as the reference schema and record the version and vocabulary snapshot implemented at each site. The core feasibility tables are `hospitalization`, `patient`, `adt`, `microbiology_culture`, and `microbiology_susceptibility`. The [crosswalk](docs/nih-clif-crosswalk.md) lists candidate mappings. The selected model version determines which fields are required. [CLIF 2.1 data dictionary](https://clif-icu.com/data-dictionary/data-dictionary-2.1.0)

The [cohort builder](code/README.md#build-the-inpatient-cohort) runs on `hospitalization` and `adt` and produces the inpatient roster, ICU stays, and ADT timelines. It can run on the included [synthetic demo](clif_demo/README.md). The [event linker](code/README.md#link-inpatient-and-icu-events) joins cultures and antibiotic administration records to hospitalizations and provides a stay-level view for the ICU subgroup.

The [NIH variable linker](code/README.md#link-the-mapped-nih-variables) adds inpatient demographics, encounter and ADT context, source rows for therapies and diagnoses, susceptibility results, and observed 12-month history.

The [ASE step](code/README.md#flag-presumed-infection-and-ase) applies the Culture Practices surveillance phenotype to the full inpatient roster. The flags can be joined by `hospitalization_id` for retrospective subgroup analyses.

The [configuration guide](config/README.md) describes local settings. The scoring workflow depends on the NIH model handoff. Keep patient-level records and predictions in the site's approved environment. See the [output guide](output/README.md) for reviewed aggregate submissions.
