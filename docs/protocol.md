# NIH antibiotic resistance model external validation

**Draft 0.1 for NIH and CLIF review.** CLIF 2.1 is the reference schema for feasibility. The cohort, outcome, and analysis specifications require confirmation before the primary analysis.

## Objective and design

Conduct a multicenter retrospective external validation of the frozen NIH antibiotic resistance model in the hospital-onset sepsis population for which NIH developed it. First establish whether sites can reproduce the cohort, model features, and outcome. Then quantify performance and coverage on records independent of development. If the handoff lacks an executable frozen model, the pilot deliverable is cohort, phenotype, and feature feasibility. [External validation methods](https://www.bmj.com/content/384/bmj-2023-074820)

The longer-term ICU-admission study will use a separate protocol. The source workbook includes a hospital-onset sepsis index, therapies measured within a symmetric two-day window, and discharge measures. The [variable crosswalk](nih-clif-crosswalk.md) records the source definitions and timing.

## Population, index, and prediction time

- Obtain NIH's eligibility criteria, development sites and dates, hospitalization and transfer stitching rules, and executable hospital-onset sepsis definition. Confirm the hospital-onset threshold, whether ICU care is required, handling of recurrent episodes, and minimum observation and follow-up. Choose site study periods after auditing source coverage. Resolve overlap with NIH development records before designating a cohort as external.
- Define `T0` as the NIH sepsis index event represented by `suspected_sepsis_dt`, pending confirmation of its derivation. Record the model's actual scoring time separately. Establish the local calendar or elapsed-time convention, boundary inclusivity, and policy for missing or date-only timestamps. Store timezone-aware timestamps and apply NIH's local-day rules where required.
- Keep distinct the eligible sepsis cohort, the cohort with an observed outcome, and the cohort that can be scored. Report the counts and reasons for exclusions or unevaluable outcomes at each stage. Confirm the model's prediction unit and unique row key. The workbook suggests an isolate–antibiotic structure, but the episode, specimen, isolate, drug, and patient can each have different cardinality.

## Outcome ascertainment

- Obtain NIH's exact target and output definition, the eligible specimens and organisms, the start and end of the outcome window, and the choice of culture timestamps. Confirm whether the target is drug-specific, organism-specific, a composite, or a multiclass interpretation. Prespecify the analysis denominator for each target.
- Join culture and antimicrobial susceptibility testing (AST) on `organism_id` within each site's namespace and verify join cardinality against local microbiology source data. Maintain specimen, isolate, and test identity where available. Confirm rules for contaminants, polymicrobial specimens, repeat specimens, multiple isolates, preliminary versus final AST, revisions, and discrepant tests.
- Preserve original AST interpretations and map them through a versioned site mapping reviewed against NIH's rules. CLIF's standardized susceptibility categories can be too coarse to reconstruct resistant and intermediate separately. Keep uncultured, culture negative, no isolate, antibiotic untested, indeterminate, and interpretable AST states distinguishable in QC. Apply NIH's confirmed label and eligibility rules to the observed states. [CLIF 2.1 microbiology schema](https://clif-icu.com/data-dictionary/data-dictionary-2.1.0)

## Predictors and scoring

- Obtain the exact inference schema and order, data types, transformations and fitted preprocessing, category levels, units, missing-value handling, output scale, operating thresholds if applicable, and versioned scoring artifact with runtime requirements. Request synthetic reference inputs and expected predictions for parity checks. Confirm NIH's use of identifiers, hospital and department categories, demographics, pathogen, and antibiotic.
- Apply the frozen scorer with its preprocessing and parameters intact. Resolve unsupported site categories, unavailable required fields, and missing history through the frozen contract. Report unscorable observations and explicit reasons. Document any proposed departures from the original input contract for a separate analysis.
- For each predictor, verify when its value would have been available relative to the model's actual scoring time. Pay particular attention to AST finalization, encounter-wide codes, same-day measures, the post-index portion of the two-day therapy window, and discharge variables. If the frozen model needs post-score data, characterize that evaluation under its retrospective data window and document the discrepancy before interpreting performance for a prospective use case.
- Apply the workbook's historical window relative to index hospital admission, subject to confirmation of its exact boundaries. Quantify available prior records, inpatient and outpatient coverage, cross-hospital linkage, and capture of results released by the applicable cutoff. In extraction and QC, distinguish no qualifying observation in the available feed, incomplete history, and missing or untested results. Map these states to inputs using NIH's specification.

## Analysis plan

- Prespecify target-specific outcome prevalence, expected numbers of events and nonevents, and precision goals for each reporting site. Use pilot counts to assess feasibility and sample size requirements before freezing the plan. Report the eligible, outcome-evaluable, and scored counts alongside each performance estimate. [External validation sample size methods](https://www.bmj.com/content/384/bmj-2023-074821)
- For binary probability outputs, report AUROC, area under the precision-recall curve with the observed prevalence, Brier score, calibration intercept and slope, and a calibration plot. Prespecify class-specific and overall metrics if the frozen output is multiclass or multilabel. Report threshold performance only at previously specified operating points. Estimate uncertainty with patient-level resampling within sites where feasible to account for repeated observations.
- Report performance and score coverage by site and for prespecified subgroups where sample size and release rules allow. Summarize differences in case mix, testing patterns, missingness, and follow-up. Site estimates are primary for assessing transportability. Decide whether a combined estimate is appropriate after the common endpoint and the available site-level summaries are established.
- Prespecify sensitivity analyses for consequential mapping choices, such as intermediate AST, mixed or duplicate cultures, incomplete historical coverage, and availability of predictors at scoring time. Keep alternative definitions, recalibration, and retraining outside the primary frozen-model evaluation and report their results separately.

## Pilot and release

| Milestone | Evidence required |
| --- | --- |
| NIH handoff | Confirmed population, dates and overlap rules, index and score times, prediction unit, outcome, model inputs and preprocessing, and scorer artifacts with reference predictions when available. |
| First-site feasibility | Inventory CLIF versions and key fields. Review cohort flow, ID linkage and join expansion, microbiology label counts, timestamp coverage, lookback completeness, and feature missingness. Reconcile sampled records locally with the source EHR where permitted. |
| Scoring readiness | Independently review phenotype and feature mappings, reconcile expected synthetic predictions using the frozen runtime, and lock the protocol, mapping version, and release configuration before the primary evaluation. |
| Second-site run | Reproduce the workflow at another site and review any cross-site discrepancies before wider distribution. |

Each site executes within its approved research environment. Keep patient-level extracts, scores, bootstrap samples, local configuration, and credentials on site. Share only reviewed aggregate outputs through the approved path, with suppression and disclosure review per the [CLIF template output guide](../output/README.md). Record the protocol version, code revision, model version, schema and vocabulary versions, data coverage, and approved deviations in the site run manifest.
