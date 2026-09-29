# Methods → code

Each definition in the manuscript, the exact rule implemented, and where it lives.

## Time axis and store

* Extraction records a fingerprint of each concept's mapping entry (plus the correction setting) in `<output_dir>/<db>/_extract_state.json`. Existing concept files are skipped only if their fingerprint is current; files built from an older mapping are rebuilt automatically, and `--force` rebuilds everything. The log states how many were skipped or rebuilt.

* Every concept row carries `t_hours` = hours from ICU admission (MIMIC-IV, NWICU, HiRID: timestamp differences; eICU-CRD: minute offsets / 60; AmsterdamUMCdb: (ms − `admittedat`) / 3.6e6). Rows are kept from 48 h before admission (whole hospital admission for laboratory tables) to day 28 (`extract/engine.py`).
* Raw source values are retained with `unit_raw` and `source_id`. Out-of-range values stay in the store; plausibility ranges are applied only when building hourly aggregates (`derive/common.py::RANGES`) and in the plausibility screen.
* Unit corrections found by the plausibility screen are expressed per concept as `correction:` in `cde/mappings/<db>.yaml` and applied when `apply_unit_corrections: true` (default).

## Hourly grid and aggregates (`derive/grid.py`, `derive/hourly.py`)

* Hour h is the bin [h, h+1) from ICU admission; n = min(ceil(LOS h), cap) hours (AmsterdamUMCdb: floor(LOS)+1). Cap: 336 h (MIMIC-IV, eICU-CRD, HiRID, NWICU) and 673 h (AmsterdamUMCdb), as in the evaluated store; set `grid_max_hours` to 672 for a uniform 28-day grid.
* Per hour: min/max of vitals and labs within the curated plausibility range; MAP and SBP take the invasive value when present in the hour, else non-invasive; urine output is summed.
* Ventilation signal: an hour with a charted set FiO2 or set PEEP.

## PaO2/FiO2, SpO2/FiO2, hypoxaemia grade (`derive/oxygenation.py`)

Each PaO2 (SpO2) is paired with the most recent FiO2 charted in the preceding 5 h (FiO2 > 1 rescaled from percent; pairs with FiO2 outside 0.21–1.0 dropped). Grade from the worst PaO2/FiO2: < 100 severe, < 200 moderate, < 300 mild — hypoxaemia severity, not Berlin ARDS.

## Norepinephrine equivalents (`derive/nee.py`)

NEE = NE + EPI + DOPA/100 + PHE/10 + 2.5 × vasopressin (U/min) + 10 × angiotensin II (mcg/kg/min); dobutamine and milrinone excluded (Goradia 2021). Rates are normalised from their source unit (mcg/min, mg/h, U/h, ng/kg/min …; weight = admission weight). Every infusion is credited to each hour it overlaps and concurrent drugs are summed (`nee_sampling: interval`). HiRID rates are reconstructed as dose / time since the previous record of the same infusion; HiRID dopamine and phenylephrine are not identifiable. eICU-CRD rate samples are carried forward ≤ 1 h. NWICU uses ordered rates (vasopressin orders without a rate: 0.04 U/min).

## SOFA (`derive/sofa.py`)

SOFA at hour h scores the **worst value of each input over the trailing 24-h window [h−23, h]** (Vincent 1996):

| Component | Rule |
|---|---|
| Respiratory | PaO2/FiO2 < 400: 1, < 300: 2, < 200 with ventilation: 3, < 100 with ventilation: 4 |
| Coagulation | platelets < 150/100/50/20 ×10³/µL: 1/2/3/4 |
| Hepatic | bilirubin ≥ 1.2/2/6/12 mg/dL: 1/2/3/4 |
| Cardiovascular | MAP < 70: 1; dobutamine (any dose): 2; NEE > 0: 3; NEE > 0.1 mcg/kg/min: 4 |
| Neurological | lowest GCS (component minima) 13–14/10–12/6–9/< 6: 1/2/3/4; hours with an intubated verbal response and no assessable verbal score are imputed GCS 15 (neuro 0, flagged `sofa_neuro_imputed`); otherwise not assessable unless eye, verbal and motor are all available in the window |
| Renal | creatinine ≥ 1.2/2/3.5/5 mg/dL: 1/2/3/4; 24-h urine < 500: 3, < 200: 4 — urine criterion only once a full 24-h window exists (h ≥ 23) |

Intubated verbal responses (MIMIC-IV “No Response-ETT”, AmsterdamUMCdb “Geïntubeerd”) are stored with verbal = NaN, the source text kept and `gcs_intubated = TRUE`; eICU-CRD and HiRID release no intubation label, so their verbal scores are used as charted. Dobutamine contributes no NEE and does not count as a vasopressor. A component with no data in the window contributes 0 (renal: 0 when neither input exists). NWICU: no respiratory or neurological input, MAP-only cardiovascular (maximum 13). Peak first-day SOFA = max over h = 0…23. `hourly_sofa_gcs15` (MIMIC-IV) assigns GCS 15 in hours with an active sedative infusion or ventilation signal.

## Sepsis-3 (`derive/sepsis.py`)

* **Tier A** (MIMIC-IV): culture (blood, urine, sputum, BAL, stool, tissue, peritoneal, pleural, abscess, CSF) from 24 h before admission to day 28, and a systemic antibiotic (prescriptions; mimic-code list) from the same admission between 48 h before and 24 h after it; suspected-infection (SI) time = earlier of the pair, earliest pair per stay.
* **Tier B** (all): first systemic antibiotic exposure (MIMIC-IV/NWICU prescriptions, eICU-CRD medication, HiRID pharma — all 71 antibiotic pharmaids, AmsterdamUMCdb drugitems).
* **SOFA criterion**: h = trunc(SI hour); baseline = min hourly SOFA in [h−72, h−1] (0 if none); peak = max in [h−48, h+24]; sepsis if peak − baseline ≥ 2. *Assessed* = at least one hourly SOFA in [h−48, h+24]; unassessed stays count as negative.
* **Septic shock** (MIMIC-IV): first hour at/after onset with a vasopressor running and hourly lactate > 2 mmol/L.

## Modified KDIGO AKI (`derive/aki.py`)

Reference = minimum creatinine across the hospital admission (retrospective). Current creatinine = last value at/before h (pre-ICU values included). Stage 1: ≥ 1.5× reference or ≥ 0.3 mg/dL above the 48-h minimum; stage 2: ≥ 2×; stage 3: ≥ 3× or ≥ 4.0 mg/dL. Urine output (admission weight 25–300 kg; windows complete only when urine is charted in every hour): stage 2 < 0.5 mL/kg/h over 12 h; stage 3 < 0.3 over 24 h or anuria over 12 h; stage 1 (< 0.5 over 6 h) is recorded but not counted. Frame = stays with a creatinine value.

## VFD28 (`derive/vfd.py`)

28 − days of invasive ventilation in the first 28 days (union of ventilation episodes and ventilator-setting hours); 0 if death within 28 days.

## APACHE II and Charlson (`derive/apache.py`, `derive/comorbidity.py`)

Descriptive only: first-24-h worst APS + age points (no chronic-health points); Charlson flags from discharge ICD-9/10 codes (Quan 2005).

## Validation (`validate/`)

Tables 1–4, S2 (Cohen's κ), S3, Figure S1 inputs, the plausibility screen (share of values within the curated range per concept × database, flag < 90%), a coverage matrix, physiology quantiles (Figure 3) and a file manifest. Only summary statistics are written.
