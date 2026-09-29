"""Write cde/dictionary_coverage.csv: the 161 curated CDE concepts and, per database, whether a
source mapping (M), a derivation (D) or nothing (-) provides them in this release."""
import csv
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from superic.extract.engine import load_mapping  # noqa: E402

DBS = ["mimic", "eicu", "hirid", "nwicu", "amsterdam"]
# curated name -> file(s) in the harmonised store
ALIAS = {
    "patient_id": "cohort", "hospital_admit_id": "cohort", "icu_stay_id": "cohort", "hospital_admit_time": "cohort",
    "hospital_discharge_time": "cohort", "icu_admit_time": "cohort", "icu_discharge_time": "cohort",
    "death_time": "cohort", "hospital_los_days": "cohort", "icu_los_days": "cohort", "sex": "cohort",
    "age_years": "cohort", "race_ethnicity": "cohort", "icu_unit_type": "cohort", "hospital_mortality": "cohort",
    "icu_mortality": "cohort", "admit_source": "cohort", "admit_type": "cohort", "discharge_disposition": "cohort",
    "hospital_id": "cohort", "race_ethnicity_raw_mimic": "cohort",
    "hco3_arterial": "hco3", "bicarbonate_serum": "bicarbonate_lab", "glucose": "glucose_lab",
    "map_best": "hourly_values", "sbp": "hourly_values", "dbp": "hourly_values",
    "pf_ratio": "pf_ratio", "sf_ratio": "sf_ratio", "ards_berlin_pf": "oxygenation_grade",
    "mech_vent_active": "hourly_values", "mechanical_ventilation_episodes": "invasive_vent_episode",
    "vent_free_days_28": "vfd28", "norepinephrine_equivalent_dose": "hourly_nee", "on_vasopressors": "hourly_nee",
    "gcs_total": "hourly_values", "blood_culture_drawn": "cultures", "any_culture_drawn": "cultures",
    "antibiotic_administered": "abx", "icd_diagnoses_raw": "icd_diagnoses", "charlson_score": "comorbidities",
    "sofa_respiratory": "hourly_sofa", "sofa_coagulation": "hourly_sofa", "sofa_hepatic": "hourly_sofa",
    "sofa_cardiovascular": "hourly_sofa", "sofa_neuro": "hourly_sofa", "sofa_renal": "hourly_sofa",
    "sofa_total": "hourly_sofa", "qsofa": "hourly_qsofa", "apache_ii_acute_physiology_score": "apache_ii",
    "apache_ii_age_points": "apache_ii", "apache_ii_total": "apache_ii", "apache_ii_chronic_health_points": "apache_ii",
    "aki_kdigo_creatinine_stage": "aki_kdigo_hourly", "aki_kdigo_uo_stage": "aki_kdigo_hourly",
    "aki_kdigo_combined": "aki_kdigo", "sepsis3_suspected_infection": "suspected_infection",
    "sepsis3_onset": "sepsis3_tier_a", "septic_shock_flag": "septic_shock",
}
DERIVED = {"cohort", "hourly_values", "pf_ratio", "sf_ratio", "oxygenation_grade", "vfd28", "hourly_nee",
           "hourly_sofa", "hourly_qsofa", "apache_ii", "aki_kdigo_hourly", "aki_kdigo", "suspected_infection",
           "sepsis3_tier_a", "septic_shock", "comorbidities"}
TIER_A_ONLY = {"suspected_infection", "sepsis3_tier_a", "septic_shock"}

cur = yaml.safe_load((ROOT / "cde" / "concept_mappings_curated.yaml").read_text())["concepts"]
maps = {d: load_mapping(d) for d in DBS}
rows = []
for name, spec in cur.items():
    target = ALIAS.get(name, name)
    row = {"concept": name, "category": spec.get("category"), "unit": spec.get("unit"),
           "valid_range": spec.get("valid_range"), "store_file": target}
    for d in DBS:
        if target in maps[d]:
            row[d] = "M"
        elif target in DERIVED and not (target in TIER_A_ONLY and d != "mimic"):
            row[d] = "D"
        else:
            row[d] = "-"
    rows.append(row)
out = ROOT / "cde" / "dictionary_coverage.csv"
with open(out, "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
n = {d: sum(r[d] != "-" for r in rows) for d in DBS}
print(out, len(rows), n)
