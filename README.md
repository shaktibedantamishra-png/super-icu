# Super-ICU

A harmonised multinational critical-care data framework integrating five public ICU databases — MIMIC-IV, NWICU, HiRID, eICU-CRD, and AmsterdamUMCdb — into a common clinical structure for reproducible ICU research.

## What this repository contains

- **Concept dictionary** (`cde/concept_mappings_curated.yaml`) — hand-curated harmonised concepts with database-specific source mappings, units, and biological plausibility ranges
- **Source-mapping references** — `cde/hirid_variable_reference.csv`, `cde/nwicu_what_itemid_inventory.csv`, `cde/ricu_concept_dict.json`
- **File and concept inventories** — `cde/file_inventory.csv`, `cde/concept_rollup.csv`
- **Extraction scripts** (`extraction/`) — Python code to produce harmonised concept parquets from source databases
- **Derivation scripts** (`derivation/`) — implementations of SOFA, APACHE II, Sepsis-3, KDIGO AKI, norepinephrine-equivalent dose, PaO2/FiO2 and SpO2/FiO2 ratios, ventilator-free days (VFD28)
- **Validation scripts** (`validation/`) — concept-completeness audit and plausibility checks

## What this repository does NOT contain

Patient-level data is not redistributed. Authorised users must complete data-use agreements for each source database — MIMIC-IV, eICU-CRD, HiRID, and NWICU via PhysioNet; AmsterdamUMCdb via the European Society of Intensive Care Medicine / Amsterdam UMC — download the raw data themselves, and regenerate harmonised concept parquets locally using the scripts in this repository.

## Cohort sizes (Super-ICU v1.0)

| Database | Version | n stays |
|---|---|---|
| MIMIC-IV | 3.1 | 85,242 |
| eICU-CRD | 2.0 | 157,444 |
| HiRID | 1.1.1 | 33,905 |
| NWICU | 0.1.0 | 22,446 |
| AmsterdamUMCdb | 1.0.2 | 20,104 |
| **Total** | | **319,141** |

## Concept accounting

506 unique raw concepts (569 source files) and 38 derived phenotypes (64 derived files) across the five databases. Full per-database breakdown in `cde/file_inventory.csv` and `cde/concept_rollup.csv`.

## Quick start

1. Obtain access credentials for each source database from PhysioNet (MIMIC-IV, eICU-CRD, HiRID, NWICU) and from ESICM/AUMC (AmsterdamUMCdb).
2. Download source data following each database's published instructions.
3. Edit the hardcoded paths at the top of each extraction script to point to your local copies of the source data and your desired output location.
4. Run extraction scripts per database to produce harmonised concept parquets.
5. Run derivation scripts to produce phenotype outputs (SOFA, APACHE II, Sepsis-3, etc.).
6. Run `validation/audit_concept_completeness_v3.py` to verify completeness against the locked cohort sizes above.

## Dependencies

- Python 3.10 or later
- pandas, numpy, pyarrow, duckdb, pyyaml, scipy

## Citation

If you use Super-ICU in your research, please cite:

> Mishra SB, Samal S, et al. Super-ICU: a harmonised multinational critical-care data framework integrating five public ICU databases. [Manuscript under review.]

## Licence

MIT — see `LICENSE`.

## Contact

Shakti Bedanta Mishra (corresponding author), Samir Samal
Institute of Medical Sciences and SUM Hospital,
Siksha 'O' Anusandhan University, Bhubaneswar, India.
shaktimishra84@gmail.com
