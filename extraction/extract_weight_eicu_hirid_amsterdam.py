"""
SUPER-ICU :: Weight extraction for eICU, HiRID, AmsterdamUMCdb
================================================================
Three databases, three extraction paths:

  - eICU:      patient.csv columns 'admissionweight' / 'dischargeweight' /
               'admissionheight' (kg/cm, native).
  - HiRID:     Observation variable_id 10000400 (Body weight, kg).
               Read from observation_tables parquet store.
  - Amsterdam: admissions.tab 'weightgroup' column.
               Binned in 10-kg ranges; midpoint conversion + is_imputed flag.

USAGE:
    python extract_weight_eicu_hirid_amsterdam.py
"""

from pathlib import Path
import sys
import re
import pandas as pd

PARQUET_DIR = Path("/Volumes/Database/Supericu/output/parquet")
HIRID_RAW   = Path("/Volumes/Database/hirid-a-high-time-resolution-icu-dataset-1.1.1")
EICU_DIR    = Path("/Volumes/Database/eicu-collaborative-research-database-2.0")
AMSTERDAM   = Path("/Volumes/Database/Amsterdam")


def amsterdam_midpoint(bin_str):
    """Convert weightgroup string like '70-79', '80+', '59-' to numeric midpoint."""
    if pd.isna(bin_str):
        return None
    s = str(bin_str).strip()
    m_open_high = re.match(r"^(\d+)\+$", s)
    if m_open_high:
        return float(int(m_open_high.group(1)) + 5)
    m_range = re.match(r"^(\d+)\s*-\s*(\d+)$", s)
    if m_range:
        lo, hi = int(m_range.group(1)), int(m_range.group(2))
        return float((lo + hi) / 2)
    m_open_low = re.match(r"^(\d+)\s*-\s*$", s)
    if m_open_low:
        return float(int(m_open_low.group(1)) - 5)
    m_below = re.match(r"^-\s*(\d+)$", s)
    if m_below:
        return float(int(m_below.group(1)) - 5)
    return None


def extract_amsterdam():
    print("\n" + "=" * 70)
    print("AMSTERDAM")
    print("=" * 70)
    adm_path = AMSTERDAM / "admissions.tab"
    if not adm_path.exists():
        adm_path = AMSTERDAM / "admissions.csv"
    if not adm_path.exists():
        print(f"  ERROR: no admissions table found at {AMSTERDAM}")
        return
    for sep in ["\t", ","]:
        try:
            df = pd.read_csv(adm_path, sep=sep, encoding="latin-1", low_memory=False)
            if "admissionid" in df.columns and "weightgroup" in df.columns:
                break
        except Exception:
            continue
    else:
        print(f"  ERROR: could not parse {adm_path}")
        return
    print(f"  Read {len(df):,} admissions")
    df["weight_midpoint"] = df["weightgroup"].apply(amsterdam_midpoint)
    out_w = pd.DataFrame({
        "patient_id": df["patientid"],
        "admission_id": df["admissionid"],
        "stay_id": df["admissionid"],
        "weight_bin": df["weightgroup"],
        "weight_source": df.get("weightsource", None),
        "admission_weight_kg": df["weight_midpoint"],
        "is_imputed": True,
    }).dropna(subset=["admission_weight_kg"])
    out_w.to_parquet(PARQUET_DIR / "amsterdam_admission_weight_kg.parquet",
                     compression="zstd", index=False)
    print(f"  saved {len(out_w):,} stays, median {out_w['admission_weight_kg'].median():.1f} kg")
    if "heightgroup" in df.columns:
        df["height_midpoint"] = df["heightgroup"].apply(amsterdam_midpoint)
        out_h = pd.DataFrame({
            "patient_id": df["patientid"],
            "admission_id": df["admissionid"],
            "stay_id": df["admissionid"],
            "height_bin": df["heightgroup"],
            "height_source": df.get("heightsource", None),
            "admission_height_cm": df["height_midpoint"],
            "is_imputed": True,
        }).dropna(subset=["admission_height_cm"])
        out_h.to_parquet(PARQUET_DIR / "amsterdam_admission_height_cm.parquet",
                         compression="zstd", index=False)
        print(f"  height: {len(out_h):,} stays, median {out_h['admission_height_cm'].median():.1f} cm")


def extract_eicu():
    print("\n" + "=" * 70)
    print("EICU-CRD")
    print("=" * 70)
    pt_path = EICU_DIR / "patient.csv.gz"
    if not pt_path.exists():
        pt_path = EICU_DIR / "patient.csv"
    print(f"  Reading {pt_path.name}...")
    pt = pd.read_csv(
        pt_path,
        compression="gzip" if str(pt_path).endswith(".gz") else None,
        usecols=["patientunitstayid", "patienthealthsystemstayid",
                 "admissionweight", "dischargeweight", "admissionheight"],
        low_memory=False,
    )
    print(f"  {len(pt):,} patient rows")
    for src_col, stem, lo, hi in [
        ("admissionweight", "admission_weight_kg", 20, 300),
        ("dischargeweight", "discharge_weight_kg", 20, 300),
        ("admissionheight", "admission_height_cm", 100, 250),
    ]:
        if src_col not in pt.columns:
            continue
        sub = pt[["patientunitstayid", "patienthealthsystemstayid", src_col]].copy()
        sub[src_col] = pd.to_numeric(sub[src_col], errors="coerce")
        sub = sub.dropna(subset=[src_col])
        sub = sub[(sub[src_col] >= lo) & (sub[src_col] <= hi)]
        out = pd.DataFrame({
            "patientunitstayid": sub["patientunitstayid"].astype("Int64"),
            "patienthealthsystemstayid": sub["patienthealthsystemstayid"].astype("Int64"),
            "stay_id": sub["patientunitstayid"].astype("Int64"),
            stem: sub[src_col].astype(float),
        })
        out.to_parquet(PARQUET_DIR / f"eicu_{stem}.parquet",
                       compression="zstd", index=False)
        print(f"  {stem}: {len(out):,} rows, median {out[stem].median():.1f}")


def extract_hirid():
    print("\n" + "=" * 70)
    print("HIRID")
    print("=" * 70)
    obs_parquet_dir = HIRID_RAW / "raw_stage" / "observation_tables" / "parquet"
    if not obs_parquet_dir.exists():
        obs_parquet_dir = HIRID_RAW / "raw_stage" / "observation_tables_parquet"
    if not obs_parquet_dir.exists():
        print(f"  ERROR: HiRID observation tables not found at {obs_parquet_dir}")
        return
    files = sorted(p for p in obs_parquet_dir.glob("part-*.parquet")
                   if not p.name.startswith("._"))
    print(f"  Scanning {len(files)} parquet files for variableid=10000400...")
    weight_rows = []
    for i, p in enumerate(files):
        try:
            df = pd.read_parquet(p, columns=["patientid", "variableid", "value", "datetime"])
            w = df[df["variableid"] == 10000400]
            if len(w) > 0:
                weight_rows.append(w)
        except Exception as e:
            continue
        if (i + 1) % 50 == 0:
            print(f"    scanned {i+1}/{len(files)} files, "
                  f"weight rows: {sum(len(x) for x in weight_rows):,}")
    if not weight_rows:
        return
    w = pd.concat(weight_rows, ignore_index=True)
    w["value"] = pd.to_numeric(w["value"], errors="coerce")
    w = w.dropna(subset=["value"])
    w = w[(w["value"] >= 20) & (w["value"] <= 300)]
    w["datetime"] = pd.to_datetime(w["datetime"], errors="coerce")
    out_first = w.sort_values("datetime").groupby("patientid").first().reset_index()
    out = pd.DataFrame({
        "patient_id": out_first["patientid"].astype("Int64"),
        "stay_id":    out_first["patientid"].astype("Int64"),
        "charttime":  out_first["datetime"],
        "admission_weight_kg": out_first["value"].astype(float),
    })
    out.to_parquet(PARQUET_DIR / "hirid_admission_weight_kg.parquet",
                   compression="zstd", index=False)
    print(f"  saved {len(out):,} stays, median {out['admission_weight_kg'].median():.1f} kg")


def main():
    PARQUET_DIR.mkdir(parents=True, exist_ok=True)
    extract_eicu()
    extract_amsterdam()
    extract_hirid()
    print("\nDone.")


if __name__ == "__main__":
    main()
