"""
SUPER-ICU :: Concept categorisation
====================================
Categorises every parquet in /output/parquet/ as raw / derived / intermediate,
and rolls source-stream variants up to canonical concept stems.

OUTPUTS:
  cde/file_inventory.csv          one row per parquet file with bucket + canonical_stem
  cde/concept_rollup.csv          one row per (db, bucket, stem) with source files

USAGE:
    python categorise_concepts.py
"""

from pathlib import Path
import csv
import sys
from collections import defaultdict

PARQUET_DIR = Path("/Volumes/Database/Supericu/output/parquet")
CDE_DIR     = Path("/Volumes/Database/Supericu/cde")
OUT_INV     = CDE_DIR / "file_inventory.csv"
OUT_ROLLUP  = CDE_DIR / "concept_rollup.csv"

DATABASES = ["mimic", "nwicu", "hirid", "eicu", "amsterdam"]

INTERMEDIATE_EXACT = {
    "hourly_grid", "hourly_values",
    "hourly_sofa", "hourly_qsofa", "hourly_nee",
    "stay_sofa",
}

DERIVED_ROLLUP = {
    "sepsis3_singer":      "sepsis3",
    "sepsis3_abxonly":     "sepsis3",
    "sepsis3_onset":       "sepsis3",
    "sepsis3_suspected":   "sepsis3",
    "suspected_infection": "sepsis3",
    "septic_shock":        "sepsis3",
    "aki_kdigo":           "aki_kdigo",
    "aki_creat":           "aki_kdigo",
    "aki_uo":              "aki_kdigo",
    "invasive_vent_episode":    "mech_vent",
    "noninvasive_vent_episode": "mech_vent",
    "mech_vent_marker":         "mech_vent",
    "ardsnet_protocol":         "mech_vent",
    "apache_ii":           "apache_ii",
    "apache_iv":           "apache_iv",
    "nee":                 "nee",
    "pf_ratio":            "pf_ratio",
    "sf_ratio":            "sf_ratio",
    "vfd28":               "vfd28",
    "ards_berlin":         "ards_berlin",
    "comorbidities":       "comorbidities",
}

RAW_ROLLUP = {
    "abx_emar":          "abx",
    "abx_prescriptions": "abx",
    "abx_medication":    "abx",
    "norepi_rate":       "norepinephrine",
    "norepi_dur":        "norepinephrine",
    "epi_rate":          "epinephrine",
    "epi_dur":           "epinephrine",
    "dopa_rate":         "dopamine",
    "dopa_dur":          "dopamine",
    "dobu_rate":         "dobutamine",
    "dobu_dur":          "dobutamine",
    "phn_rate":          "phenylephrine",
    "phn_dur":           "phenylephrine",
    "adh_rate":          "vasopressin",
    "adh_dur":           "vasopressin",
    "admission_weight_kg": "weight",
    "daily_weight_kg":     "weight",
    "temp_c_nurse":      "temperature_c",
    "respiratory_rate_set_vent":         "respiratory_rate",
    "respiratory_rate_spontaneous_vent": "respiratory_rate",
    "tidal_volume_set":          "tidal_volume",
    "tidal_volume_observed":     "tidal_volume",
    "tidal_volume_spontaneous":  "tidal_volume",
    "ventilator_mode_raw":    "ventilator_mode",
    "ventilator_mode_coarse": "ventilator_mode",
    "any_culture":   "cultures",
    "blood_culture": "cultures",
    "lymphocytes_abs": "lymphocytes",
    "alkaline_phosphatase_alt": "alkaline_phosphatase",
    "neutrophils_alt":          "neutrophils",
    "hba1c_alt":                "hba1c",
}


def parse_file(p):
    name = p.stem
    db = None
    rest = name
    for d in DATABASES:
        if name.startswith(d + "_"):
            db = d
            rest = name[len(d) + 1:]
            break
    if db is None:
        return None
    raw_stem = rest
    if raw_stem in INTERMEDIATE_EXACT:
        return dict(db=db, bucket="intermediate", source_stem=raw_stem,
                    canonical_stem=raw_stem, is_canonical=True)
    if raw_stem in DERIVED_ROLLUP:
        canonical = DERIVED_ROLLUP[raw_stem]
        return dict(db=db, bucket="derived", source_stem=raw_stem,
                    canonical_stem=canonical,
                    is_canonical=(raw_stem == canonical))
    if raw_stem in RAW_ROLLUP:
        canonical = RAW_ROLLUP[raw_stem]
    else:
        canonical = raw_stem
    return dict(db=db, bucket="raw", source_stem=raw_stem,
                canonical_stem=canonical,
                is_canonical=(raw_stem == canonical))


def main():
    if not PARQUET_DIR.exists():
        print(f"ERROR: parquet dir not found: {PARQUET_DIR}", file=sys.stderr)
        sys.exit(1)
    CDE_DIR.mkdir(parents=True, exist_ok=True)

    rows = []
    for p in sorted(PARQUET_DIR.glob("*.parquet")):
        rec = parse_file(p)
        if rec is None:
            continue
        rec["file"] = p.name
        rec["path"] = str(p)
        rows.append(rec)

    with open(OUT_INV, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=[
            "db", "bucket", "canonical_stem", "source_stem", "is_canonical", "file", "path",
        ])
        w.writeheader()
        for r in rows:
            w.writerow(r)

    files_per_dbbucket = defaultdict(int)
    stems_per_dbbucket = defaultdict(set)
    for r in rows:
        key = (r["db"], r["bucket"])
        files_per_dbbucket[key] += 1
        stems_per_dbbucket[key].add(r["canonical_stem"])

    print("=" * 78)
    print("SUPER-ICU concept categorisation")
    print("=" * 78)
    print(f"\n{'Database':<14} | {'Raw stems / files':>20} | {'Derived stems / files':>22} | {'Intermediate':>14}")
    print("-" * 90)
    grand_raw_stems = grand_raw_files = 0
    grand_drv_stems = grand_drv_files = grand_int_files = 0
    for db in DATABASES:
        rf = files_per_dbbucket[(db, "raw")]
        rs = len(stems_per_dbbucket[(db, "raw")])
        df_ = files_per_dbbucket[(db, "derived")]
        ds = len(stems_per_dbbucket[(db, "derived")])
        i_ = files_per_dbbucket[(db, "intermediate")]
        print(f"{db:<14} | {rs:>8} / {rf:<8} | {ds:>10} / {df_:<8} | {i_:>14}")
        grand_raw_stems += rs; grand_raw_files += rf
        grand_drv_stems += ds; grand_drv_files += df_
        grand_int_files += i_
    print("-" * 90)
    print(f"{'TOTAL':<14} | {grand_raw_stems:>8} / {grand_raw_files:<8} | {grand_drv_stems:>10} / {grand_drv_files:<8} | {grand_int_files:>14}")

    rollup = defaultdict(list)
    for r in rows:
        rollup[(r["db"], r["bucket"], r["canonical_stem"])].append(r["source_stem"])
    with open(OUT_ROLLUP, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["db", "bucket", "canonical_stem", "n_source_files", "source_files"])
        for (db, bucket, stem), sources in sorted(rollup.items()):
            w.writerow([db, bucket, stem, len(sources), ";".join(sorted(sources))])

    print(f"\nSaved: {OUT_INV}")
    print(f"Saved: {OUT_ROLLUP}")


if __name__ == "__main__":
    main()
