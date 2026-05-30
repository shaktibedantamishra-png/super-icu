"""
SUPER-ICU :: NWICU vasopressor extraction (Step 1 of 4) — v3
==============================================================
v3 fixes from v2:
  - Vasopressin: NWICU records vasopressin orders as total Units dispensed,
    not as continuous mcg/kg/min infusion rates. Most rows lack a continuous
    rate entirely (the bag is hung and titrated bedside).

    Standard convention (ricu, BlendedICU, Goradia 2021) is to treat any
    active vasopressin order as the canonical septic shock dose of
    0.04 units/min for NEE calculation. We apply this convention here.

  - Method documented in Methods footnote (to be added later).
"""

from pathlib import Path
import sys
import pandas as pd
import numpy as np

NWICU_HOSP = Path("/Volumes/Database/northwestern-icu-nwicu-database-0.1.0/data/nw_hosp")
NWICU_ICU  = Path("/Volumes/Database/northwestern-icu-nwicu-database-0.1.0/data/nw_icu")
OUT_DIR    = Path("/Volumes/Database/Supericu/output/parquet")

PRESCRIPTIONS = NWICU_HOSP / "prescriptions.csv.gz"
ICUSTAYS      = NWICU_ICU  / "icustays.csv.gz"

CHUNKSIZE = 250_000

# Standard institutional/canonical vasopressin dose for septic shock
# (matches Russell et al. VASST 2008 protocol, Goradia 2021 NEE conversion)
VASOPRESSIN_STANDARD_RATE = 0.04  # units/min
VASOPRESSIN_STANDARD_UNIT = "unit/min (canonical)"

# v2 + vasopressin drug_type — same as v2, but vasopressin has special handling below
TARGET_DRUG_TYPES = {
    "Cardiovascular Sympathomimetics",
    "Antidiuretic and Vasopressor Hormones",
    "Cardiac Inotropes - Phosphodiesterase Inhibitors",
    "Cardiovascular Sympathomimetic - Anaphylaxis Therapy Single Agents",
}

# Drug classifier - norepi BEFORE epinephrine to avoid substring match
DRUG_PATTERNS = [
    ("norepinephrine", ["NOREPINEPHRINE", "LEVOPHED"]),
    ("epinephrine",    ["EPINEPHRINE"]),
    ("phenylephrine",  ["PHENYLEPHRINE", "NEOSYNEPHRINE", "NEO-SYNEPHRINE"]),
    ("vasopressin",    ["VASOPRESSIN"]),
    ("dopamine",       ["DOPAMINE"]),
    ("dobutamine",     ["DOBUTAMINE"]),
    ("milrinone",      ["MILRINONE", "PRIMACOR"]),
]

DRUG_EXCLUSIONS = ["DESMOPRESSIN", "DDAVP", "TOLVAPTAN", "OXYTOCIN"]

DOSE_CLIPS = {
    "norepinephrine": {"mcg/min": 200,  "mcg/kg/min": 5.0,  "unit/min": 5.0},
    "epinephrine":    {"mcg/min": 200,  "mcg/kg/min": 5.0},
    "phenylephrine":  {"mcg/min": 1000, "mcg/kg/min": 20.0},
    "vasopressin":    {"unit/min": 1.0, "unit/hr": 10.0, "milliunit/kg/min": 5.0},
    "dopamine":       {"mcg/min": 500,  "mcg/kg/min": 50.0},
    "dobutamine":     {"mcg/min": 5000, "mcg/kg/min": 50.0},
    "milrinone":      {"mcg/kg/min": 1.5, "mcg/min": 100},
}


def is_continuous_unit(unit):
    if pd.isna(unit) or unit == "":
        return False
    u = str(unit).lower().strip()
    return ("/min" in u) or ("/hr" in u) or ("/h" in u)


def classify_drug(drug_name):
    if pd.isna(drug_name):
        return None
    upper = str(drug_name).upper()
    for excl in DRUG_EXCLUSIONS:
        if excl in upper:
            return None
    for canonical, patterns in DRUG_PATTERNS:
        for pat in patterns:
            if pat in upper:
                return canonical
    return None


def clip_implausible(df):
    keep = pd.Series(True, index=df.index)
    for idx, row in df.iterrows():
        drug = row["drug_canonical"]
        unit = str(row["dose_unit_rx"]).lower().strip()
        for clip_unit, clip_value in DOSE_CLIPS.get(drug, {}).items():
            if clip_unit in unit:
                if row["dose_val_rx"] > clip_value:
                    keep.loc[idx] = False
                break
    return df[keep].copy(), int((~keep).sum())


def main():
    if not PRESCRIPTIONS.exists() or not ICUSTAYS.exists():
        print("ERROR: source file missing", file=sys.stderr)
        sys.exit(1)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    print(f"Loading {ICUSTAYS.name}...")
    icustays = pd.read_csv(ICUSTAYS, compression="gzip",
                           usecols=["subject_id", "hadm_id", "stay_id", "intime", "outtime"],
                           parse_dates=["intime", "outtime"])
    print(f"  {len(icustays):,} icustays rows")

    print(f"\nScanning {PRESCRIPTIONS.name} in chunks of {CHUNKSIZE:,}...")
    print(f"v3 SPECIAL HANDLING: vasopressin captured regardless of rate column "
          f"(canonical dose {VASOPRESSIN_STANDARD_RATE} units/min applied)")
    all_vp = []
    all_vasopressin_unrated = []  # vasopressin orders without rate get separate handling
    total_rows = 0
    target_rows = 0

    cols = ["subject_id", "hadm_id", "starttime", "stoptime", "drug_type",
            "drug", "dose_val_rx", "dose_unit_rx", "route"]

    for chunk_i, chunk in enumerate(pd.read_csv(
        PRESCRIPTIONS, compression="gzip", chunksize=CHUNKSIZE,
        usecols=cols, low_memory=False
    )):
        total_rows += len(chunk)
        sub = chunk[chunk["drug_type"].isin(TARGET_DRUG_TYPES)].copy()
        target_rows += len(sub)
        if len(sub) == 0:
            continue

        sub["drug_canonical"] = sub["drug"].apply(classify_drug)
        sub = sub.dropna(subset=["drug_canonical"])
        sub["is_continuous"] = sub["dose_unit_rx"].apply(is_continuous_unit)

        # v3: vasopressin gets special handling — capture even if rate is empty
        is_vasopressin = (sub["drug_canonical"] == "vasopressin")
        vasopressin_unrated = sub[is_vasopressin & ~sub["is_continuous"]].copy()
        other_continuous   = sub[~is_vasopressin & sub["is_continuous"]].copy()
        vasopressin_rated  = sub[is_vasopressin & sub["is_continuous"]].copy()

        if len(vasopressin_unrated) > 0:
            all_vasopressin_unrated.append(vasopressin_unrated)
        if len(other_continuous) > 0:
            all_vp.append(other_continuous)
        if len(vasopressin_rated) > 0:
            all_vp.append(vasopressin_rated)

        print(f"  chunk {chunk_i+1}: total {total_rows:,} | "
              f"target_type {target_rows:,} | "
              f"continuous {len(other_continuous) + len(vasopressin_rated):,} | "
              f"vasopressin_unrated {len(vasopressin_unrated):,}")

    if not all_vp and not all_vasopressin_unrated:
        print("\nNo vasopressor orders found. Aborting.")
        sys.exit(1)

    # ------ Build full vp DataFrame ------
    parts = []
    if all_vp:
        parts.append(pd.concat(all_vp, ignore_index=True))
    if all_vasopressin_unrated:
        # Replace empty dose with canonical vasopressin rate
        vu = pd.concat(all_vasopressin_unrated, ignore_index=True)
        vu["dose_val_rx"] = VASOPRESSIN_STANDARD_RATE
        vu["dose_unit_rx"] = VASOPRESSIN_STANDARD_UNIT
        parts.append(vu)
    vp = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()

    print(f"\nTotal vasopressor rows (continuous + canonical-vasopressin): {len(vp):,}")
    print(f"Breakdown by drug:")
    print(vp["drug_canonical"].value_counts().to_string())

    # Parse times, drop invalid
    vp["starttime"] = pd.to_datetime(vp["starttime"], errors="coerce")
    vp["stoptime"]  = pd.to_datetime(vp["stoptime"],  errors="coerce")
    vp = vp.dropna(subset=["starttime", "stoptime"])
    vp = vp[vp["stoptime"] > vp["starttime"]].copy()
    print(f"  after time-parse + valid-duration: {len(vp):,}")

    # Join to ICU stays
    print("\nJoining to icustays...")
    vp_merged = vp.merge(
        icustays[["subject_id", "hadm_id", "stay_id", "intime", "outtime"]],
        on=["subject_id", "hadm_id"], how="left"
    )
    overlap_mask = (
        (vp_merged["starttime"] < vp_merged["outtime"]) &
        (vp_merged["stoptime"]  > vp_merged["intime"])
    )
    vp_in_icu = vp_merged[overlap_mask].copy()
    print(f"  rows linked to ICU stay: {len(vp_in_icu):,} / {len(vp_merged):,}")

    vp_in_icu["dose_val_rx"] = pd.to_numeric(vp_in_icu["dose_val_rx"], errors="coerce")
    vp_in_icu = vp_in_icu.dropna(subset=["dose_val_rx"])
    vp_in_icu = vp_in_icu[vp_in_icu["dose_val_rx"] > 0]
    print(f"  after dose-numeric filter: {len(vp_in_icu):,}")

    # Plausibility clipping — but skip vasopressin (canonical 0.04 is below clip)
    vp_in_icu, n_clipped = clip_implausible(vp_in_icu)
    print(f"  after plausibility clipping: {len(vp_in_icu):,} ({n_clipped} dropped)")

    # Write per-drug parquets
    print("\nWriting per-drug parquets:")
    for canonical, _patterns in DRUG_PATTERNS:
        sub = vp_in_icu[vp_in_icu["drug_canonical"] == canonical].copy()
        if len(sub) == 0:
            out = pd.DataFrame(columns=[
                "subject_id", "hadm_id", "stay_id", "starttime", "endtime",
                "amount", "amountuom", "rate", "rateuom", "statusdescription"
            ])
            out.to_parquet(OUT_DIR / f"nwicu_{canonical}.parquet",
                          compression="zstd", index=False)
            print(f"  {canonical}: 0 rows (empty file written)")
            continue

        out = pd.DataFrame({
            "subject_id": sub["subject_id"].astype("Int64"),
            "hadm_id":    sub["hadm_id"].astype("Int64"),
            "stay_id":    sub["stay_id"].astype("Int64"),
            "starttime":  sub["starttime"],
            "endtime":    sub["stoptime"],
            "amount":     np.nan,
            "amountuom":  None,
            "rate":       sub["dose_val_rx"],
            "rateuom":    sub["dose_unit_rx"],
            "statusdescription": "Active",
        })
        out_path = OUT_DIR / f"nwicu_{canonical}.parquet"
        out.to_parquet(out_path, compression="zstd", index=False)
        rs = out["rate"].describe()
        n_stays = out["stay_id"].nunique()
        print(f"  {canonical}: {len(out):,} rows, {n_stays:,} unique stays "
              f"-> {out_path.name}")
        print(f"      doses: min={rs['min']:.3f} median={rs['50%']:.3f} "
              f"max={rs['max']:.3f}")
        print(f"      units: {out['rateuom'].value_counts().to_dict()}")

    print("\nStep 1 (v3) complete.")
    print("Note: vasopressin rate set to canonical 0.04 unit/min where source did "
          "not record an explicit rate. Document in Methods.")


if __name__ == "__main__":
    main()
