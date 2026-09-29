# Super-ICU

Reproducible harmonisation pipeline for five public adult ICU databases — **MIMIC-IV 3.1, eICU-CRD 2.0, HiRID 1.1.1, NWICU 0.1.0 and AmsterdamUMCdb 1.0.2** — built around a hand-curated 161-concept common data element (CDE) dictionary.

The repository contains code, mappings and a synthetic example dataset only. **No patient-level data are distributed.** Authorised users regenerate the harmonised store locally after completing each database's data-use agreement (PhysioNet for MIMIC-IV, eICU-CRD, HiRID and NWICU; Amsterdam UMC / ESICM for AmsterdamUMCdb).

> Mishra SB, Samal S, Panda S. *Super-ICU: a reproducible harmonization framework integrating five public intensive care databases.* (under review)

## Pipeline

```
raw source files ──► cohort ──► extract ──► derive ──► validate
                     (Table 1)  (concepts)  (phenotypes) (Tables 1-4, S1-S3, plausibility, coverage)
```

| Stage | Module | Output (`<output_dir>/<db>/…parquet`) |
|---|---|---|
| Cohort | `superic/cohort.py` | `cohort` — one row per ICU stay, mortality endpoints |
| Extraction | `superic/extract/` + `cde/mappings/<db>.yaml` | one file per concept, standard long format, hours from ICU admission |
| Derivation | `superic/derive/` | hourly grid, hourly aggregates, PaO2/FiO2 & SpO2/FiO2, NEE, SOFA & qSOFA, Sepsis-3 Tier A/B, septic shock, modified KDIGO AKI, VFD28, APACHE II, Charlson |
| Validation | `superic/validate/` | `<output_dir>/validation/*.csv`, figures, `manifest.json` |

Extraction is mapping-driven: every source table is scanned **once** for all concepts mapped to it, and the rows are split per concept with unit conversion. All files are ZSTD Parquet.

## Quick start

```bash
python -m pip install -e .                 # Python >= 3.10; duckdb, pandas, pyarrow, pyyaml
cp config/paths.example.yaml config/paths.yaml   # set source folders and output_dir

superic all --db mimic                     # cohort + extract + derive + validate for one database
superic all                                # all five databases
```

Individual stages: `superic cohort|extract|derive|validate [--db …] [--concept …] [--table …] [--step …] [--force]`. Extraction skips concept files that exist *and* were built from the current mapping; files from an older mapping or config are rebuilt automatically, and `--force` (e.g. `superic all --force`) rebuilds every concept. Derivations always recompute; chunked ones resume if interrupted.

Try it without credentialed data:

```bash
python synthetic/make_synthetic.py synthetic/mimic_demo   # MIMIC-IV-format synthetic data
pytest -q                                                 # runs the full pipeline on it
```

### Expected source layout

| Database | `sources.<db>` points to | Files used |
|---|---|---|
| MIMIC-IV 3.1 | folder with `hosp/`, `icu/` | `*.csv.gz` as released |
| eICU-CRD 2.0 | flat release folder | `patient, lab, vitalPeriodic, vitalAperiodic, nurseCharting, respiratoryCharting, infusionDrug, intakeOutput, medication, microLab, diagnosis` |
| HiRID 1.1.1 | release folder | `reference_data/general_table.csv`, unpacked `raw_stage/observation_tables` and `raw_stage/pharma_records` parquet |
| NWICU 0.1.0 | the `data/` folder with `nw_hosp/`, `nw_icu/` | `*.csv.gz` as released |
| AmsterdamUMCdb 1.0.2 | folder with `admissions`, `numericitems`, `listitems`, `drugitems`, `processitems` | CSV as released; `numericitems.zip` uses Deflate64 — extract with `7z x` |

Resources: DuckDB streams all large tables. MIMIC-IV runs in minutes on a laptop; AmsterdamUMCdb `numericitems.csv` (~80 GB) is the slowest step. On small machines set `duckdb.memory_limit`, `chunks` and `scan_batch` in the config.

## Cohorts (Table 1)

| Database | Selection | ICU stays | Primary endpoint |
|---|---|---:|---|
| MIMIC-IV | first ICU stay of each hospital admission | 85,242 | in-hospital |
| eICU-CRD | `unitvisitnumber = 1`, age ≥ 18, `unitdischargeoffset > 0` | 157,444 | in-hospital |
| HiRID | every admission in `general_table` | 33,905 | ICU |
| NWICU | first ICU stay of each patient, anchor age 18–90 | 22,446 | in-hospital |
| AmsterdamUMCdb | first admission of each patient, length of stay ≥ 1 h | 20,104 | ICU |

These rules reproduce the published cohort sizes and mortality counts exactly. Mortality is never pooled across databases.

## Documentation

* [`docs/METHODS.md`](docs/METHODS.md) — every manuscript definition and the code that implements it
* [`docs/REPRODUCIBILITY.md`](docs/REPRODUCIBILITY.md) — rebuilt results against the published tables, and the defects in the earlier store that account for the differences
* [`cde/concept_mappings_curated.yaml`](cde/concept_mappings_curated.yaml) — the 161-concept dictionary (units, plausibility ranges, MIMIC-IV/eICU-CRD mappings)
* [`cde/mappings/`](cde/mappings) — database-specific extraction configurations (all five databases)
* [`cde/dictionary_coverage.csv`](cde/dictionary_coverage.csv) — which dictionary concepts each database provides (mapped or derived)

## Licence

MIT — see `LICENSE`. Source databases remain under their own licences and data-use agreements.
