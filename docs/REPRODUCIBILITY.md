# Reproducibility report

The pipeline was rebuilt from the manuscript and the original harmonised store, then run on the
source releases (September 2026). Each derivation was first reverse-engineered against the
original store hour by hour; where the original output departed from the method stated in the
manuscript, the manuscript method was implemented and the difference is listed below.

AmsterdamUMCdb was run end to end on a subset (`numericitems.csv` truncated to its first 25 M
rows, admissions 0–615) to validate the code; its full-cohort figures still need a local run.

## What reproduces

| Output | Published | Rebuilt |
|---|---|---|
| Table 1, all cohort sizes and death counts | 85,242 / 157,444 / 33,905 / 22,446 / 20,104; deaths as published | identical |
| MIMIC-IV unique patients | 65,366 | 65,366 |
| Hourly SOFA inputs (MIMIC-IV, 29 columns) | original store | 25 identical; RR, PaO2/FiO2 and ventilation ≥ 99%; NEE differs (item 2) |
| NWICU peak first-day SOFA bands | 13,683 / 7,035 / 1,491 / 217 / 20 / 0 | 13,682 / 7,037 / 1,490 / 217 / 20 / 0 |
| MIMIC-IV AKI frame | 83,297 | 83,297 |
| MIMIC-IV AKI stage 1 / 2 / 3 | 14,454 / 14,848 / 10,552 | 14,311 / 14,857 / 10,404 |
| AKI: UO stage 1 only / no AKI / UO unknown | 4,676 / 11,967 / 26,800 | 4,699 / 12,010 / 27,016 |
| Creatinine reference after first AKI | 70.9% | 72.4% |
| Plausibility flags (corrections off) | 9: FiO2 ×5, ionized Ca (HiRID, eICU-CRD), fibrinogen (AmsterdamUMCdb), HiRID RR | the same 9, plus NWICU troponin and eICU-CRD CVP |

## What changes, and why

**1. Renal SOFA scored urine output over incomplete 24-h windows (all databases).** In the
original store, 24-h urine < 500 mL was scored from whatever urine had been charted since ICU
admission, so almost every patient received renal 3–4 in the first hours. The rebuilt pipeline
applies the urine criterion only once a full 24-h window exists (as in MIT-LCP mimic-code).

| MIMIC-IV peak first-day SOFA | 0–1 | 2–4 | 5–7 | 8–10 | 11–13 | 14+ | mean |
|---|---:|---:|---:|---:|---:|---:|---:|
| Published n | 5,625 | 22,940 | 23,187 | 13,557 | 11,369 | 8,550 | 7.12 |
| Rebuilt n | 17,690 | 24,822 | 16,013 | 13,068 | 9,179 | 4,456 | 5.57 |
| Rebuilt ICU mortality % | 0.8 | 2.6 | 6.9 | 9.7 | 14.3 | 39.2 | |

The gradient stays monotonic in every database; highest ÷ lowest ICU-mortality ratios become
47.2 (MIMIC-IV), 30.5 (eICU-CRD), 31.2 (HiRID) and 14.7 (NWICU).

**2. NEE under-counted concurrent infusions.** The original NEE was evaluated only at infusion
change points and summed only the records starting at that instant (e.g. a vasopressin rate change
while norepinephrine continued gave NEE = vasopressin alone), and hours without a new record had no
NEE. The rebuilt NEE sums all infusions running in each hour.

**3. eICU-CRD urine output was missing from the hourly aggregates** for many stays that have
urine records, under-scoring renal SOFA.

**4. HiRID cardiovascular SOFA.** The original store scored cardiovascular 4 in 27% of stay-hours
and 3 in < 1%, inconsistent with its own NEE values (median 0.04 mcg/kg/min). Rebuilt HiRID bands:
3,183 / 8,621 / 10,152 / 7,130 / 3,408 / 1,402 (published 1,222 / 3,170 / 8,388 / 8,012 / 7,979 / 5,132).

**5. HiRID antibiotics.** Only 8 of the 71 antibiotic pharmaids in the HiRID reference were
mapped, so Tier-B sepsis was 6.2%. With all 71: 22,872 stays with antibiotic exposure, 18,162
Tier-B sepsis (53.6% of the cohort).

**6. AmsterdamUMCdb.** GCS list-item value IDs were used as scores (value ID 1 is the *best*
response in items 6732/6734/6735, so alert patients scored low GCS; CNS SOFA 4 in 45.3% of assessed
stays), and cardiovascular SOFA 4 was never scored. Coagulation, hepatic and renal components were
scored only in hours with a measurement (< 10% of stay-hours, as the manuscript notes); the rebuild
uses the 24-h window. Creatinine and bilirubin *were* in the original store (108,142 and 35,842 rows);
an earlier version of this report said otherwise, which was wrong. Files are read as Windows-1252.

**7. Sepsis Tier A.** Culture–antibiotic pairing was reconstructed from the stated rule; the
original pairing logic was not recoverable exactly. Rebuilt: 41,696 suspected infection, 37,006
assessed, 30,639 Tier-A sepsis; Tier A vs B κ = 0.592 (published 44,401 / 40,300 / 37,320; κ 0.612).
Part of the Tier-A/B change follows from the SOFA fix (item 1).

## Fixes after review (v10)

* Intubated verbal responses (MIMIC-IV “No Response-ETT”, AmsterdamUMCdb “Geïntubeerd”, 84,676
  Amsterdam rows) were coded V1 in the first rebuild. They are now stored with verbal = NaN, the text
  kept and `gcs_intubated = TRUE`; hours with such a response and no assessable verbal score are
  imputed GCS 15 (neurological SOFA 0) and flagged (`sofa_neuro_imputed`; per-database share of
  stays in `table3_sofa_bands.csv`). Otherwise neurological SOFA is NULL unless eye, verbal and motor
  are all available (previously a missing component fell through to a score of 4).
* Dobutamine now scores cardiovascular SOFA 2 at any dose in every database except NWICU, where the
  cardiovascular component is MAP-only; it adds nothing to NEE and is not a vasopressor for septic shock.

## Limitations of the rebuilt store

* **Intubation is identifiable only in MIMIC-IV and AmsterdamUMCdb.** eICU-CRD (nurseCharting GCS)
  and HiRID (variable 10000100) release no endotracheal-tube label for the verbal response, so
  intubated patients' charted verbal scores (typically 1) are used as recorded and GCS 15 is not
  imputed. Neurological SOFA in ventilated patients is therefore not directly comparable between
  MIMIC-IV/AmsterdamUMCdb and eICU-CRD/HiRID; NWICU has no GCS.

## Manuscript statements to update

* **Cohort selection.** The applied rules are not "ICU stays ≥ 1 h with valid timestamps":
  MIMIC-IV keeps the first ICU stay of each hospital admission (including 84 stays < 1 h and 14
  without a discharge time); eICU-CRD keeps the first unit visit of adults with positive length of
  stay (1,413 stays without a discharge status count as survivors); NWICU keeps the first ICU stay
  per patient and excludes 758 with top-coded age; AmsterdamUMCdb keeps the first admission per
  patient with length of stay ≥ 1 h.
* **eICU-CRD ICU mortality** (5,851) is hospital death recorded at or before unit discharge, not
  `unitdischargestatus` (8,580 "Expired").
* **NWICU in-hospital mortality** is death between admission and 24 h after discharge
  (`hospital_expire_flag` is set for only 80 stays).
* **HiRID ICU discharge** is not released and is taken as the last observation.
* **Hourly grid** was capped at 14 days (336 h) for four databases, not 28 days.
* **SOFA** uses the worst value in a trailing 24-h window; state the urine-output rule (item 1).
* **Table 2** counts: the rebuilt store holds 470 concept files (MIMIC-IV 114, eICU-CRD 110,
  HiRID 89, NWICU 75, AmsterdamUMCdb 82) plus derived and cohort files; the 668 figure describes
  the earlier store.
* Tables 3–4, S1–S2 and the Results text that quote them should be regenerated with
  `superic validate`.
