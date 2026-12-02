# NIH antibiotic resistance model evaluation in CLIF

**Draft 0.4 for NIH and CLIF review.** CLIF 2.1 is the reference schema. The base cohort is all inpatient hospitalizations. The pilot will establish the model version, prediction time, and resistance outcome for the primary evaluation.

## Objective and design

Run the NIH antibiotic resistance model version that participating sites can support with their available CLIF data. Use the pilot to identify feasible inputs and outcomes, then estimate score coverage and performance in independent CLIF data where feasible. Review how the inpatient population and scoring setting compare with those in the NIH development study. [External validation methods](https://www.bmj.com/content/384/bmj-2023-074820)

## Model selection

- Ask NIH for the available model versions, their required inputs, preprocessing and supported missing-value handling, intended populations and scoring times, and output definitions. The [41-variable crosswalk](nih-clif-crosswalk.md) is a feasibility inventory. The chosen version determines which fields are required.
- At the pilot site, assess each candidate version against CLIF field availability, predictor timing, outcome ascertainment, usable sample size, and score coverage. Where a required input is unavailable, consider an NIH-supported reduced-input version or an equivalent, reviewed CLIF mapping. Use the scorer's documented handling for missing values. Record structurally unavailable inputs separately from patient-level missing values.
- Select and lock the model version, mappings, scoring eligibility, and outcome using feasibility findings before inspecting performance for the primary evaluation. Record consequential differences from the NIH study and how they affect interpretation. If no available version can run, report the gaps and work with NIH on a usable configuration or reduced-input artifact.

## Population, index, and prediction time

- Include each inpatient encounter represented in CLIF `hospitalization`. Eligibility is independent of level of care, age, sepsis status, culture collection, and antibiotic receipt. Keep repeat hospitalizations as separate encounters. Retain the full available ADT timeline, location movement, and repeat ICU stays for subgroup analyses. Report when an inpatient encounter has no ADT records. See the [cohort implementation](../code/README.md#build-the-inpatient-cohort).
- Use hospital admission to orient each encounter's timeline. Link culture records by collection time and antibiotic MAR records by administration time to the hospitalization. Compute timing relative to ICU entry for the ICU subgroup. Confirm the model's prediction time, scoring unit, follow-up, and scoring eligibility with NIH before defining predictor and outcome windows. See the [event linkage workflow](../code/README.md#link-inpatient-and-icu-events).
- Apply the [Culture Practices ASE phenotype](../code/README.md#flag-presumed-infection-and-ase) for retrospective inpatient subgroup analyses. Keep presumed infection, primary ASE without lactate, and the lactate-inclusive sensitivity flag on a separate hospitalization-level table. All inpatients remain eligible for the base cohort, including those whose ASE status is unavailable.
- Choose study periods based on source coverage. Ask NIH which sites and dates contributed development data and assess overlap before describing the evaluation as external. Document any differences in the CLIF population from the development population.
- Report counts for eligible observations, observations with an evaluable outcome, those the model can score, and the intersection used for performance analysis. Include reasons for exclusions, missing outcomes, and unsuccessful scoring. Verify that the final row key matches the model's prediction unit.

## Outcome ascertainment

- Start feasibility with meropenem susceptibility among eligible gram-negative isolates, as suggested by NIH. Confirm the selected model output, eligible organisms and specimens, collection window, handling of intermediate and untested results, and whether reported interpretations or MIC values define the label. Keep the base inpatient cohort denominator and report the subset with evaluable outcomes.
- Join culture and antimicrobial susceptibility testing (AST) on `organism_id` within each site's namespace and verify join cardinality against local microbiology source data. Maintain specimen, isolate, and test identity where available. Confirm rules for contaminants, polymicrobial specimens, repeat specimens, multiple isolates, preliminary versus final AST, revisions, and discrepant tests.
- Preserve original AST interpretations where available and map them through a versioned site mapping. CLIF's standardized susceptibility categories can be too coarse to reconstruct resistant and intermediate separately. Keep uncultured, culture negative, no isolate, antibiotic untested, indeterminate, and interpretable AST states distinguishable in QC. Apply the agreed eligibility and label rules to those states. [CLIF 2.1 microbiology schema](https://clif-icu.com/data-dictionary/data-dictionary-2.1.0)

## Predictors and scoring

- For the selected version, obtain the scoring artifact and fitted preprocessing, input schema, units, category levels, missing-value rules, runtime requirements, and output interpretation. Request a small synthetic example with expected predictions to verify scoring.
- Use the locked scorer and document site mappings, unit conversions, and enabled missing-input settings. If changing the model's predictors or fitted preprocessing requires redevelopment or recalibration, define that work separately and evaluate the updated version on held-out data.
- Verify that each predictor was available by the agreed scoring time. Audit AST finalization, encounter-wide diagnoses, same-day measures, post-index therapy, and discharge data. Use historical features only when the chosen version requires them and the site's coverage and timing support their definitions. Distinguish incomplete history from an observed absence of prior exposures or results.
- Use the [NIH variable linkage outputs](../code/README.md#link-the-mapped-nih-variables) to inspect the source fields, raw therapy and microbiology records, and 12-month observed history. Apply the selected scoring window and model-specific derivations after those definitions are confirmed.

## Analysis plan

- Prespecify target-specific outcome prevalence, expected numbers of events and nonevents, and precision goals for each reporting site. Use pilot counts to assess feasibility and sample size requirements before freezing the plan. Report the eligible, outcome-evaluable, and scored counts alongside each performance estimate. [External validation sample size methods](https://www.bmj.com/content/384/bmj-2023-074821)
- For binary probability outputs, report AUROC, area under the precision-recall curve with the observed prevalence, Brier score, calibration intercept and slope, and a calibration plot. Prespecify class-specific and overall metrics if the frozen output is multiclass or multilabel. Report threshold performance only at previously specified operating points. Estimate uncertainty with patient-level resampling within sites where feasible to account for repeated observations.
- Report performance and score coverage by site and for prespecified subgroups where sample size and release rules allow. Summarize differences in case mix, testing patterns, missingness, and follow-up. Site estimates are primary for assessing transportability. Decide whether a combined estimate is appropriate after the common endpoint and the available site-level summaries are established.
- Prespecify sensitivity analyses for consequential mapping choices, such as intermediate AST, mixed or duplicate cultures, incomplete historical coverage, and availability of predictors at scoring time. Keep alternative definitions, recalibration, and retraining outside the primary frozen-model evaluation and report their results separately.

## Pilot and release

| Milestone | Evidence required |
| --- | --- |
| NIH handoff | Available model versions, supported input sets and missing-value behavior, intended scoring settings, outcome definitions, development sites and dates, and scorer artifacts when available. |
| First-site feasibility | Build the inpatient cohort and audit ADT coverage, repeat stays, and location movement. Inventory candidate features and timing, microbiology linkage and label coverage, and history coverage where relevant. Report anticipated score coverage by candidate version and care setting. |
| Scoring readiness | Agree with NIH on the runnable model version and CLIF study definition. Review mappings, verify the scoring implementation against reference cases when available, and lock the protocol and configuration before the primary evaluation. |
| Second-site run | Run the selected workflow at another site and review differences in input availability, outcome coverage, and score coverage before wider distribution. |

Each site executes within its approved research environment. Keep patient-level extracts, scores, bootstrap samples, local configuration, and credentials on site. Share only reviewed aggregate outputs through the approved path, with suppression and disclosure review per the [CLIF template output guide](../output/README.md). Record the protocol version, code revision, model version, schema and vocabulary versions, data coverage, and approved deviations in the site run manifest.
