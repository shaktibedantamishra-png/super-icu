"""
SUPER-ICU :: Weight extraction fixes for Amsterdam and NWICU
===============================================================
Two databases needing special handling:

  - Amsterdam: weightgroup column is binned (e.g. "70-79", "80+", "59-",
               "-59", "110+"). Midpoint-impute and flag with is_imputed=True.
  - NWICU:     itemid 326531 in what.csv stores body weight in OUNCES, not kg.
               Convert via x * 0.0283495.

USAGE:
    python extract_weight_fix_amsterdam_nwicu.py
"""

from pathlib import Path
import sys
import re
import pandas as pd

PARQUET_DIR = Path("/Volumes/Database/Supericu/output/parquet")
AMSTERDAM   = Path("/Volumes/Database/Amsterdam")
NWICU       = Path("/Volumes/Database/northwestern-icu-nwicu-database-0.1.0")

OUNCE_TO_KG = 0.0283495


def parse_amsterdam_bin(bin_str):
    """Convert weightgroup string to numeric midpoint.

    Handles: '70-79' -> 75, '80+' -> 85, '59-' -> 54,
             '-59' -> 54, '110+' -> 115.
    Returns None for unparseable.
    """
    if pd.isna(bin_str):
        return None
    s = str(bin_str).strip()
    m = re.match(r"^(\d+)\+$", s)
    if m:
        return float(int(m.group(1)) + 5)
    m = re.match(r"^(\d+)\s*-\s*(\d+)$", s)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        return float((lo + hi) / 2)
    m = re.match(r"^(\d+)\s*-\s*$", s)
    if m:
        return float(int(m.group(1)) - 5)
    m = re.match(r"^-\s*(\d+)$", s)
    if m:
        return float(int(m.group(1)) - 5)
    return None


def fix_amsterdam_weight():
    print("\n" + "=" * 70)
    print("AMSTERDAM weight bin midpoint imputation")
    print("=" * 70)
    adm_path = AMSTERDAM / "admissions.tab"
    if not adm_path.exists():
        adm_path = AMSTERDAM / "admissions.csv"
    if not adm_path.exists():
        print(f"  ERROR: admissions table not found in {AMSTERDAM}")
        return
    for sep in ["\t", ","]:
        try:
            df = pd.read_csv(adm_path, sep=sep, encoding="latin-1", low_memory=False)
            if "admissionid" in df.columns and "weightgroup" in df.columns:
                break
        except Exception:
            continue
    else:
        print("  ERROR: could not parse admissions table")
        return
    print(f"  Read {len(df):,} admissions")
    unique_bins = df["weightgroup"].dropna().unique()
    print(f"  unique weightgroup values: {sorted(map(str, unique_bins))[:15]}")
    df["weight_midpoint"] = df["weightgroup"].apply(parse_amsterdam_bin)
    unparseable = df["weightgroup"].notna() & df["weight_midpoint"].isna()
    if unparseable.any():
        print(f"  WARNING: {unparseable.sum()} unparseable bins: "
              f"{df.loc[unparseable, 'weightgroup'].unique()[:5]}")
    out = pd.DataFrame({
        "patient_id": df["patientid"],
        "admission_id": df["admissionid"],
        "stay_id": df["admissionid"],
        "weight_bin": df["weightgroup"],
        "weight_source": df.get("weightsource", None),
        "admission_weight_kg": df["weight_midpoint"],
        "is_imputed": True,
    }).dropna(subset=["admission_weight_kg"])
    out_path = PARQUET_DIR / "amsterdam_admission_weight_kg.parquet"
    out.to_parquet(out_path, compression="zstd", index=False)
    print(f"  saved {len(out):,} of {len(df):,} stays "
          f"({100*len(out)/len(df):.1f}%), median {out['admission_weight_kg'].median():.1f} kg")


def fix_nwicu_weight():
    print("\n" + "=" * 70)
    print("NWICU weight extraction (itemid 326531, ounces -> kg)")
    print("=" * 70)
    what_path = NWICU / "data" / "nw_icu" / "what.csv"
    if not what_path.exists():
        what_path = NWICU / "data" / "nw_icu" / "what.csv.gz"
    if not what_path.exists():
        print(f"  ERROR: what.csv not found at {what_path}")
        return
    print(f"  Streaming {what_path.name}...")
    chunks = []
    for chunk in pd.read_csv(
        what_path,
        compression="gzip" if str(what_path).endswith(".gz") else None,
        usecols=["subject_id", "hadm_id", "stay_id", "itemid", "value", "charttime"],
        chunksize=2_000_000,
        low_memory=False,
    ):
        sub = chunk[chunk["itemid"] == 326531]
        if len(sub) > 0:
            chunks.append(sub)
    if not chunks:
        print("  no rows found for itemid 326531")
        return
    w = pd.concat(chunks, ignore_index=True)
    print(f"  {len(w):,} raw weight rows")
    w["value"] = pd.to_numeric(w["value"], errors="coerce")
    w = w.dropna(subset=["value"])
    w["weight_kg"] = w["value"] * OUNCE_TO_KG
    w = w[(w["weight_kg"] >= 20) & (w["weight_kg"] <= 300)]
    w["charttime"] = pd.to_datetime(w["charttime"], errors="coerce")
    out_first = (w.sort_values("charttime")
                 .groupby("stay_id", as_index=False)
                 .first())
    out = pd.DataFrame({
        "subject_id": out_first["subject_id"].astype("Int64"),
        "hadm_id":    out_first["hadm_id"].astype("Int64"),
        "stay_id":    out_first["stay_id"].astype("Int64"),
        "charttime":  out_first["charttime"],
        "admission_weight_kg": out_first["weight_kg"].astype(float),
    })
    out_path = PARQUET_DIR / "nwicu_admission_weight_kg.parquet"
    out.to_parquet(out_path, compression="zstd", index=False)
    print(f"  saved {len(out):,} stays, median {out['admission_weight_kg'].median():.1f} kg")


def main():
    PARQUET_DIR.mkdir(parents=True, exist_ok=True)
    fix_amsterdam_weight()
    fix_nwicu_weight()
    print("\nDone.")


if __name__ == "__main__":
    main()
