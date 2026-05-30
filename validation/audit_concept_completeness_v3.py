"""
SUPER-ICU :: Concept Completeness Audit (v3)
=============================================
Reusable diagnostic over /output/parquet/. Produces 4 artifacts:

  /Volumes/Database/Supericu/audits/audit_YYYY_MM_DD/
    - concept_completeness_file_level.csv    (one row per file or expected-but-missing)
    - concept_completeness_canonical.csv     (one row per db x canonical_concept)
    - backfill_priority.csv                  (ranked backfill candidates)
    - audit_summary.txt                      (human-readable summary)

Read-only. No file modifications. Re-runnable.

Status hierarchy (evaluated in order):
  complete > expected_sparse > sparse > degenerate > all_nan > empty
  > missing_value_col > not_extracted > not_applicable

Fixes vs v2:
  - degeneracy: <=3 unique values (absolute), not fractional
  - value-col detection: excludes timestamp-like cols (median>1M or *_at/*_ms/*time)
  - present_in_dbs: computed purely from canonical_rows (no YAML name mismatch)
  - backfill CSV: includes bucket column for filtering raw vs derived

USAGE (from notebook or terminal):
    python audit_concept_completeness_v3.py
"""

from pathlib import Path
import sys
import re
import yaml
import json
import csv
from collections import defaultdict
from datetime import datetime
import pandas as pd
import numpy as np

# =========================================================== CONFIG

PARQUET_DIR = Path("/Volumes/Database/Supericu/output/parquet")
CDE_DIR     = Path("/Volumes/Database/Supericu/cde")
AUDITS_DIR  = Path("/Volumes/Database/Supericu/audits")

YAML_FILE          = CDE_DIR / "concept_mappings_curated.yaml"
EXPECTED_SPARSE_YAML = CDE_DIR / "expected_sparse_concepts.yaml"
CDE_DICT_JSON      = CDE_DIR / "ricu_concept_dict.json"
FILE_INVENTORY_CSV = CDE_DIR / "file_inventory.csv"

DATABASES = ["mimic", "nwicu", "hirid", "eicu", "amsterdam"]

COHORT_SIZES = {
    "mimic":     85_242,
    "nwicu":     22_446,
    "hirid":     33_905,
    "eicu":     157_444,
    "amsterdam": 20_104,
}

COVERAGE_COMPLETE = 70.0
COVERAGE_SPARSE   = 5.0
NON_NAN_MIN       = 5.0
PLAUSIBILITY_MIN  = 90.0
DEGENERATE_MAX_UNIQUE = 3
DEGENERATE_MIN_ROWS   = 50
UNIT_MISMATCH_RATIO = 10.0
TIMESTAMP_VALUE_THRESHOLD = 1_000_000

DEFAULT_EXPECTED_SPARSE = [
    "procalcitonin", "troponin", "bnp", "nt_probnp", "d_dimer",
    "cortisol", "esr", "hba1c", "ferritin", "ldh",
    "lactate_dehydrogenase", "il6", "interleukin_6",
    "ck", "ckmb", "creatine_kinase", "fibrinogen", "ammonia",
]


def load_or_seed_expected_sparse():
    if not EXPECTED_SPARSE_YAML.exists():
        print(f"Creating {EXPECTED_SPARSE_YAML.name} with default expected-sparse list...")
        EXPECTED_SPARSE_YAML.parent.mkdir(parents=True, exist_ok=True)
        with open(EXPECTED_SPARSE_YAML, "w") as f:
            yaml.safe_dump(
                {"expected_sparse": DEFAULT_EXPECTED_SPARSE},
                f, sort_keys=False, default_flow_style=False
            )
    with open(EXPECTED_SPARSE_YAML) as f:
        data = yaml.safe_load(f)
    return set(data.get("expected_sparse", []))


def load_concept_yaml():
    if not YAML_FILE.exists():
        return {}
    with open(YAML_FILE) as f:
        data = yaml.safe_load(f)
    concepts = data.get("concepts", {})
    out = {}
    for cname, cdata in concepts.items():
        if not isinstance(cdata, dict):
            continue
        valid_range = cdata.get("valid_range", None)
        mapped_dbs = set()
        for k, v in cdata.items():
            k_low = k.lower()
            if k_low in DATABASES and v not in (None, {}, []):
                mapped_dbs.add(k_low)
            if k_low == "aumcdb" and v not in (None, {}, []):
                mapped_dbs.add("amsterdam")
        out[cname] = {"valid_range": valid_range, "mapped_dbs": mapped_dbs}
    return out


def load_file_inventory():
    if not FILE_INVENTORY_CSV.exists():
        return pd.DataFrame()
    return pd.read_csv(FILE_INVENTORY_CSV)


NON_VALUE_COLS = {
    "subject_id", "hadm_id", "stay_id", "patient_id", "admission_id",
    "patientunitstayid", "patienthealthsystemstayid", "uniquepid",
    "admissionid", "patientid",
    "charttime", "starttime", "endtime", "datetime", "intime", "outtime",
    "storetime", "entertime", "measuredat", "registeredat", "updatedat",
    "admittedat", "dischargedat", "hour_offset", "hour_start", "hour_end",
    "itemid", "variableid", "item", "item_id", "ndc", "gsn",
    "formulary_drug_cd", "poe_id", "poe_seq", "pharmacy_id",
    "order_provider_id",
    "type", "status", "warning", "caregiver_id",
    "valueuom", "rateuom", "amountuom", "unit", "units",
    "valueuom_source", "statusdescription",
    "drug", "drug_type", "drug_canonical",
    "is_imputed", "weight_source", "height_source", "weight_bin", "height_bin",
}

TIMESTAMP_NAME_PATTERNS = [
    re.compile(r".*_at$"),
    re.compile(r".*_ms$"),
    re.compile(r".*_offset$"),
    re.compile(r".*time$"),
    re.compile(r".*date$"),
    re.compile(r"^t\d+$"),
]


def _looks_like_timestamp_column(col_name, sample_series):
    name_low = col_name.lower()
    if any(pat.match(name_low) for pat in TIMESTAMP_NAME_PATTERNS):
        return True
    try:
        s_num = pd.to_numeric(sample_series.dropna().head(1000), errors="coerce").dropna()
        if len(s_num) > 0 and abs(s_num.median()) > TIMESTAMP_VALUE_THRESHOLD:
            return True
    except Exception:
        pass
    return False


def detect_value_column(df, concept_stem):
    cols = list(df.columns)
    if concept_stem in cols and concept_stem not in NON_VALUE_COLS:
        return concept_stem, _dtype_label(df[concept_stem])
    for c in ["value", "valuenum", "result_value", "rate"]:
        if c in cols and c not in NON_VALUE_COLS:
            return c, _dtype_label(df[c])
    fragments = [s for s in concept_stem.split("_") if s not in
                 ("kg", "cm", "mg", "ml", "rate", "dur", "set", "observed",
                  "spontaneous", "vent", "noninvasive", "invasive")]
    for c in cols:
        if c in NON_VALUE_COLS:
            continue
        if _looks_like_timestamp_column(c, df[c]):
            continue
        for frag in fragments:
            if frag in c.lower() and _is_truly_numeric(df[c]):
                return c, _dtype_label(df[c])
    numeric_candidates = [c for c in cols
                          if c not in NON_VALUE_COLS
                          and _is_truly_numeric(df[c])
                          and not _looks_like_timestamp_column(c, df[c])]
    if len(numeric_candidates) == 1:
        return numeric_candidates[0], _dtype_label(df[numeric_candidates[0]])
    if len(numeric_candidates) > 1:
        non_null_counts = {c: df[c].notna().sum() for c in numeric_candidates}
        best = max(non_null_counts, key=non_null_counts.get)
        return best, _dtype_label(df[best])
    bool_candidates = [c for c in cols if c not in NON_VALUE_COLS and df[c].dtype == "bool"]
    if bool_candidates:
        return bool_candidates[0], "bool"
    string_candidates = [c for c in cols
                         if c not in NON_VALUE_COLS
                         and df[c].dtype == "object"]
    if string_candidates:
        return string_candidates[0], "string"
    return None, None


def _is_truly_numeric(s):
    if s.dtype == "bool":
        return False
    return pd.api.types.is_numeric_dtype(s)


def _dtype_label(s):
    if s.dtype == "bool":
        return "bool"
    if pd.api.types.is_numeric_dtype(s):
        return "numeric"
    if pd.api.types.is_datetime64_any_dtype(s):
        return "datetime"
    if s.dtype == "object":
        return "string"
    return "mixed"


def compute_file_metrics(p, db, concept_stem, valid_range, expected_sparse_set):
    row = {
        "db": db, "file_name": p.name, "source_stem": concept_stem,
        "canonical_concept": None, "bucket": None, "file_exists": "yes",
        "n_rows": 0, "value_col_name": None, "value_col_dtype": None,
        "n_non_nan_values": 0, "pct_non_nan": 0.0,
        "n_unique_stays": 0, "pct_cohort_coverage": 0.0,
        "plausibility_lo": valid_range[0] if valid_range else None,
        "plausibility_hi": valid_range[1] if valid_range else None,
        "pct_within_plausibility": None,
        "median": None, "p25": None, "p75": None, "p99": None,
        "n_unique_values": None,
        "unit_mismatch_suspected": "no",
        "status": "complete", "action_recommended": "none", "notes": "",
    }
    try:
        df = pd.read_parquet(p)
    except Exception as e:
        row["status"] = "missing_value_col"
        row["action_recommended"] = "re-extract"
        row["notes"] = f"read error: {e}"
        return row
    row["n_rows"] = len(df)
    if len(df) == 0:
        row["status"] = "empty"
        row["action_recommended"] = "re-extract"
        return row
    stay_col = None
    for c in ["stay_id", "patientunitstayid", "patientid"]:
        if c in df.columns:
            stay_col = c
            break
    if stay_col:
        try:
            row["n_unique_stays"] = int(df[stay_col].nunique())
            cohort_size = COHORT_SIZES.get(db, 1)
            row["pct_cohort_coverage"] = round(100.0 * row["n_unique_stays"] / cohort_size, 2)
        except Exception:
            pass
    val_col, dtype_label = detect_value_column(df, concept_stem)
    if val_col is None:
        row["status"] = "missing_value_col"
        row["action_recommended"] = "investigate_source"
        row["notes"] = f"no value column in {list(df.columns)[:8]}"
        return row
    row["value_col_name"] = val_col
    row["value_col_dtype"] = dtype_label
    try:
        n_non_nan = int(df[val_col].notna().sum())
    except Exception:
        n_non_nan = 0
    row["n_non_nan_values"] = n_non_nan
    row["pct_non_nan"] = round(100.0 * n_non_nan / len(df), 2) if len(df) > 0 else 0.0
    if row["pct_non_nan"] < NON_NAN_MIN:
        row["status"] = "all_nan"
        row["action_recommended"] = "re-extract"
        return row
    if dtype_label in ("numeric", "bool"):
        try:
            if dtype_label == "bool":
                s_clean = df[val_col].dropna().astype("int8")
            else:
                s_clean = pd.to_numeric(df[val_col], errors="coerce").dropna()
            if len(s_clean) > 0:
                row["median"] = round(float(s_clean.median()), 4)
                row["p25"] = round(float(s_clean.quantile(0.25)), 4)
                row["p75"] = round(float(s_clean.quantile(0.75)), 4)
                row["p99"] = round(float(s_clean.quantile(0.99)), 4)
                row["n_unique_values"] = int(s_clean.nunique())
                if len(s_clean) > DEGENERATE_MIN_ROWS and row["n_unique_values"] <= DEGENERATE_MAX_UNIQUE:
                    row["status"] = "degenerate"
                    row["action_recommended"] = "investigate_source"
                    row["notes"] = f"only {row['n_unique_values']} unique values in {len(s_clean):,} non-NaN rows"
                    return row
                if dtype_label == "numeric" and valid_range:
                    try:
                        lo, hi = float(valid_range[0]), float(valid_range[1])
                        in_range = s_clean[(s_clean >= lo) & (s_clean <= hi)]
                        row["pct_within_plausibility"] = round(100.0 * len(in_range) / len(s_clean), 2)
                    except Exception:
                        pass
        except Exception as e:
            row["notes"] = f"stats error: {e}"
    coverage = row["pct_cohort_coverage"]
    plaus = row["pct_within_plausibility"]
    is_expected_sparse = (concept_stem in expected_sparse_set or
                          _strip_kg_cm(concept_stem) in expected_sparse_set)
    if is_expected_sparse and coverage < COVERAGE_COMPLETE:
        row["status"] = "expected_sparse"
        row["action_recommended"] = "expected_sparse_clinical"
    elif coverage >= COVERAGE_COMPLETE:
        if plaus is None or plaus >= PLAUSIBILITY_MIN:
            row["status"] = "complete"
            row["action_recommended"] = "none"
        else:
            row["status"] = "sparse"
            row["action_recommended"] = "check_unit_conversion"
            row["notes"] = (row["notes"] + f" only {plaus}% within plausibility").strip()
    elif coverage >= COVERAGE_SPARSE:
        row["status"] = "sparse"
        row["action_recommended"] = "investigate_source" if plaus is not None and plaus < 50 \
                                    else "expected_sparse_clinical"
    else:
        row["status"] = "sparse"
        row["action_recommended"] = "investigate_source"
        if not row["notes"]:
            row["notes"] = f"very low coverage ({coverage}%)"
    return row


def _strip_kg_cm(stem):
    for suf in ["_kg", "_cm", "_mg", "_set", "_observed", "_total"]:
        if stem.endswith(suf):
            return stem[:-len(suf)]
    return stem


def detect_unit_mismatches(file_rows):
    by_concept = defaultdict(list)
    for r in file_rows:
        if (r["median"] is not None and r["canonical_concept"]
            and r["value_col_dtype"] == "numeric" and r["status"] != "degenerate"):
            by_concept[r["canonical_concept"]].append((r["db"], r["median"], r))
    for concept, rows in by_concept.items():
        if len(rows) < 2:
            continue
        medians = [m for _, m, _ in rows if m is not None and m > 0]
        if len(medians) < 2:
            continue
        try:
            ratio = max(medians) / min(medians)
        except ZeroDivisionError:
            continue
        if ratio >= UNIT_MISMATCH_RATIO:
            for db, _, r in rows:
                r["unit_mismatch_suspected"] = "yes"
                if not r["notes"]:
                    r["notes"] = f"unit mismatch suspected: cross-DB ratio {ratio:.1f}x"


def build_expected_concept_universe(yaml_concepts, inventory_df):
    expected = set()
    for concept, info in yaml_concepts.items():
        for db in info["mapped_dbs"]:
            expected.add((db, concept))
    if not inventory_df.empty:
        for _, r in inventory_df.iterrows():
            expected.add((r["db"], r["canonical_stem"]))
    return expected


def main():
    print("=" * 70)
    print("SUPER-ICU concept completeness audit (v3)")
    print("=" * 70)

    today = datetime.now().strftime("%Y_%m_%d")
    out_dir = AUDITS_DIR / f"audit_{today}"
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"\nOutput directory: {out_dir}")

    print("\nLoading config...")
    expected_sparse_set = load_or_seed_expected_sparse()
    yaml_concepts = load_concept_yaml()
    inventory_df = load_file_inventory()
    print(f"  expected_sparse: {len(expected_sparse_set)} concepts")
    print(f"  YAML concepts: {len(yaml_concepts)}")
    print(f"  file inventory rows: {len(inventory_df)}")

    file_to_canonical = {}
    if not inventory_df.empty:
        for _, r in inventory_df.iterrows():
            file_to_canonical[r["file"]] = (r["canonical_stem"], r["bucket"])

    print("\nScanning parquet files...")
    parquet_files = sorted(PARQUET_DIR.glob("*.parquet"))
    parquet_files = [p for p in parquet_files
                     if not p.name.startswith("._")
                     and not p.name.startswith("_")
                     and not p.name.startswith("cohort_")
                     and not p.name.startswith("tmp_")]
    print(f"  total parquets: {len(parquet_files)}")

    file_rows = []
    seen_db_canonical = set()
    failed_files = []

    for i, p in enumerate(parquet_files):
        db = None
        source_stem = None
        for d in DATABASES:
            if p.name.startswith(d + "_"):
                db = d
                source_stem = p.name[len(d) + 1:].rsplit(".parquet", 1)[0]
                break
        if db is None:
            continue

        canonical, bucket = file_to_canonical.get(p.name, (source_stem, "raw"))
        yaml_match = yaml_concepts.get(canonical) or yaml_concepts.get(source_stem)
        valid_range = yaml_match["valid_range"] if yaml_match else None

        try:
            row = compute_file_metrics(p, db, source_stem, valid_range, expected_sparse_set)
            row["canonical_concept"] = canonical
            row["bucket"] = bucket
            file_rows.append(row)
            seen_db_canonical.add((db, canonical))
        except Exception as e:
            failed_files.append((p.name, str(e)))

        if (i + 1) % 50 == 0:
            print(f"  scanned {i+1}/{len(parquet_files)}")

    print(f"  done. {len(file_rows)} file rows, {len(failed_files)} failures.")

    expected_universe = build_expected_concept_universe(yaml_concepts, inventory_df)
    not_extracted_added = 0
    for db, concept in expected_universe:
        if (db, concept) not in seen_db_canonical:
            file_rows.append({
                "db": db, "file_name": "", "source_stem": concept,
                "canonical_concept": concept, "bucket": "not_extracted",
                "file_exists": "no", "n_rows": 0, "value_col_name": None,
                "value_col_dtype": None, "n_non_nan_values": 0, "pct_non_nan": 0.0,
                "n_unique_stays": 0, "pct_cohort_coverage": 0.0,
                "plausibility_lo": None, "plausibility_hi": None,
                "pct_within_plausibility": None, "median": None, "p25": None,
                "p75": None, "p99": None, "n_unique_values": None,
                "unit_mismatch_suspected": "no",
                "status": "not_extracted", "action_recommended": "backfill",
                "notes": "expected by YAML/inventory but no parquet on disk",
            })
            not_extracted_added += 1

    detect_unit_mismatches(file_rows)
    n_mismatch = sum(1 for r in file_rows if r["unit_mismatch_suspected"] == "yes")

    file_level_path = out_dir / "concept_completeness_file_level.csv"
    file_level_fields = list(file_rows[0].keys())
    with open(file_level_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=file_level_fields)
        w.writeheader()
        for r in file_rows:
            w.writerow(r)

    STATUS_PRIORITY = {
        "complete": 8, "expected_sparse": 7, "sparse": 6, "degenerate": 5,
        "all_nan": 4, "empty": 3, "missing_value_col": 2,
        "not_extracted": 1, "not_applicable": 0,
    }

    canonical_groups = defaultdict(list)
    for r in file_rows:
        canonical_groups[(r["db"], r["canonical_concept"])].append(r)

    canonical_rows = []
    for (db, canonical), rs in canonical_groups.items():
        source_files = [r["file_name"] for r in rs if r["file_name"]]
        best = max(rs, key=lambda x: STATUS_PRIORITY.get(x["status"], 0))
        best_coverage = max((r["pct_cohort_coverage"] for r in rs), default=0.0)
        canonical_rows.append({
            "db": db, "canonical_concept": canonical,
            "bucket": best.get("bucket", "raw"),
            "n_source_files": len([f for f in source_files if f]),
            "source_files": ";".join(sorted(source_files)),
            "best_coverage_pct": round(best_coverage, 2),
            "status": best["status"],
            "in_yaml": "yes" if canonical in yaml_concepts else "no",
            "action_recommended": best["action_recommended"],
        })

    USABLE_STATUSES = {"complete", "sparse", "expected_sparse"}
    presence = defaultdict(set)
    for r in canonical_rows:
        if r["status"] in USABLE_STATUSES:
            presence[r["canonical_concept"]].add(r["db"])
    for r in canonical_rows:
        r["present_in_dbs"] = f"{len(presence[r['canonical_concept']])}/5"

    canon_fields = ["db", "canonical_concept", "bucket", "n_source_files", "source_files",
                    "best_coverage_pct", "status", "present_in_dbs", "in_yaml",
                    "action_recommended"]
    canonical_path = out_dir / "concept_completeness_canonical.csv"
    with open(canonical_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=canon_fields)
        w.writeheader()
        for r in canonical_rows:
            w.writerow({k: r[k] for k in canon_fields})

    canonical_to_bucket = {r["canonical_concept"]: r["bucket"] for r in canonical_rows}
    backfill_rows = []
    for concept, present_dbs in presence.items():
        missing = set(DATABASES) - present_dbs
        n_present = len(present_dbs)
        if n_present == 0 or not missing:
            continue
        bucket = canonical_to_bucket.get(concept, "raw")
        for missing_db in missing:
            if n_present >= 4:
                reason = f"present in {n_present}/5 DBs - high cross-DB utility"
                suggested = "extract_from_known_source" if bucket == "raw" else "re-derive"
            elif n_present >= 2:
                reason = f"present in {n_present}/5 DBs - moderate utility"
                suggested = "investigate_source_table" if bucket == "raw" else "re-derive"
            else:
                reason = f"present in only {n_present}/5 DB - low priority"
                suggested = "consider_as_db_specific"
            backfill_rows.append({
                "canonical_concept": concept, "bucket": bucket,
                "missing_db": missing_db, "present_in_dbs": f"{n_present}/5",
                "reason_for_priority": reason, "suggested_action": suggested,
            })

    backfill_rows.sort(key=lambda r: (
        -int(r["present_in_dbs"][0]),
        0 if r["bucket"] == "raw" else 1,
        r["canonical_concept"]
    ))

    backfill_path = out_dir / "backfill_priority.csv"
    fields = ["canonical_concept", "bucket", "missing_db", "present_in_dbs",
              "reason_for_priority", "suggested_action"]
    with open(backfill_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in backfill_rows:
            w.writerow(r)

    status_counts = defaultdict(int)
    bucket_counts = defaultdict(int)
    for r in file_rows:
        status_counts[r["status"]] += 1
        bucket_counts[r["bucket"]] += 1
    fully_complete = sum(1 for c in presence if len(presence[c]) == 5)
    warnings_list = []
    for r in file_rows:
        if r["status"] == "degenerate":
            warnings_list.append(f"{r['db']}.{r['source_stem']}: degenerate ({r['notes']})")
        elif r["status"] == "all_nan":
            warnings_list.append(f"{r['db']}.{r['source_stem']}: all_nan (n_rows={r['n_rows']})")
        elif r["status"] == "empty":
            warnings_list.append(f"{r['db']}.{r['source_stem']}: empty")
        elif r["unit_mismatch_suspected"] == "yes":
            warnings_list.append(f"{r['db']}.{r['canonical_concept']}: unit mismatch (median={r['median']})")
    raw_backfill = [r for r in backfill_rows if r["bucket"] == "raw"]

    summary_path = out_dir / "audit_summary.txt"
    with open(summary_path, "w") as f:
        f.write(f"SUPER-ICU Concept Completeness Audit - {today} (v3)\n")
        f.write("=" * 60 + "\n\n")
        f.write(f"Parquet files scanned: {len(parquet_files)}\n")
        for bucket, n in sorted(bucket_counts.items()):
            f.write(f"  - {bucket}: {n}\n")
        f.write(f"\nNot-extracted rows added: {not_extracted_added}\n")
        f.write(f"Files failed: {len(failed_files)}\n\n")
        f.write("Status breakdown (file level):\n")
        for status in ["complete", "expected_sparse", "sparse", "degenerate",
                       "all_nan", "empty", "missing_value_col", "not_extracted"]:
            f.write(f"  {status:<25} {status_counts.get(status, 0):>6}\n")
        f.write(f"\nCanonical-level:\n")
        f.write(f"  fully complete (5/5 DBs): {fully_complete}\n")
        f.write(f"  total canonical concepts: {len(set(r['canonical_concept'] for r in canonical_rows))}\n")
        f.write(f"\nUnit mismatch flags: {n_mismatch}\n")
        f.write("\nTop 20 RAW-CONCEPT backfill priorities:\n")
        for i, r in enumerate(raw_backfill[:20]):
            f.write(f"  {i+1:>2}. {r['canonical_concept']:<30} missing in {r['missing_db']:<10} ({r['reason_for_priority']})\n")
        f.write("\nMajor warnings (first 50):\n")
        if warnings_list:
            for w in warnings_list[:50]:
                f.write(f"  - {w}\n")
            if len(warnings_list) > 50:
                f.write(f"  ... and {len(warnings_list) - 50} more (see file_level CSV)\n")
        else:
            f.write("  (none)\n")
    print(f"\nAudit v3 complete. {len(file_rows)} rows, {len(failed_files)} failures.")
    print(f"Outputs in: {out_dir}")


if __name__ == "__main__":
    main()
