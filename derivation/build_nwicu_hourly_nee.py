"""
SUPER-ICU :: NWICU hourly NEE timeline (Step 2 of 4)
=====================================================
Builds per-stay-per-hour NEE values for NWICU using the Samal composite formula:

    NEE (ug/kg/min) = NE + EPI + (1/10)*PHN + (1/100)*DOPA + (1/8)*METARAMINOL
                      + 2.5*VASO + 10*ANG_II

All drug doses in ug/kg/min except VASO (U/min).
NWICU does not have metaraminol or angiotensin_II orders, so those are zero.

Inputs:
  - nwicu_norepinephrine.parquet, nwicu_epinephrine.parquet,
    nwicu_phenylephrine.parquet, nwicu_dopamine.parquet,
    nwicu_vasopressin.parquet
  - nwicu_admission_weight_kg.parquet  (for mcg/min -> mcg/kg/min conversion)
  - icustays.csv.gz                    (intime/outtime to build the stay grid)

Outputs:
  - nwicu_hourly_nee.parquet  : stay_id, hour_offset, nee
  - nwicu_nee.parquet         : stay_id, peak_nee, mean_nee, hours_with_nee, first_hour_with_nee

USAGE:
    cd /Volumes/Database/Supericu
    python build_nwicu_hourly_nee.py
"""

from pathlib import Path
import sys
import pandas as pd
import numpy as np

PARQUET   = Path("/Volumes/Database/Supericu/output/parquet")
ICUSTAYS  = Path("/Volumes/Database/northwestern-icu-nwicu-database-0.1.0/data/nw_icu/icustays.csv.gz")

# Samal composite coefficients
COEF = {
    "norepinephrine": 1.0,
    "epinephrine":    1.0,
    "phenylephrine":  1.0 / 10,
    "dopamine":       1.0 / 100,
    "vasopressin":    2.5,   # vasopressin dose is in U/min (NOT ug/kg/min)
}

# Drugs to include in NEE (from Samal formula).
# Vasopressin is special — its dose is in U/min, not ug/kg/min, so no weight conversion.
NEE_DRUGS = ["norepinephrine", "epinephrine", "phenylephrine", "dopamine", "vasopressin"]

# Max ICU stay we'll model (caps hourly grid size). 60 days covers >99% of stays.
MAX_HOURS = 60 * 24


def load_drug(drug_name):
    """Returns DataFrame with stay_id, starttime, endtime, rate_ug_per_kg_min (after weight conversion)
    OR raw rate for vasopressin (U/min)."""
    f = PARQUET / f"nwicu_{drug_name}.parquet"
    if not f.exists():
        return None
    df = pd.read_parquet(f)
    if df.empty:
        return None
    df = df[["stay_id", "starttime", "endtime", "rate", "rateuom"]].copy()
    df["starttime"] = pd.to_datetime(df["starttime"])
    df["endtime"]   = pd.to_datetime(df["endtime"])
    return df


def load_weights():
    """Per-stay admission weight kg. Falls back to median NWICU weight if missing."""
    wt_path = PARQUET / "nwicu_admission_weight_kg.parquet"
    if not wt_path.exists():
        print("  WARN: admission weight file not found.", file=sys.stderr)
        return pd.Series(dtype="float64"), 75.0

    wt = pd.read_parquet(wt_path)
    # Take median per stay if multiple weight records
    value_col = next((c for c in ("value", "valuenum", "weight_kg", "weight")
                      if c in wt.columns), None)
    if value_col is None:
        print(f"  WARN: cannot find weight value column. Columns: {list(wt.columns)}",
              file=sys.stderr)
        return pd.Series(dtype="float64"), 75.0

    wt[value_col] = pd.to_numeric(wt[value_col], errors="coerce")
    # Plausibility clip
    wt = wt[(wt[value_col] >= 30) & (wt[value_col] <= 250)]
    per_stay = wt.groupby("stay_id")[value_col].median()
    median_overall = per_stay.median()
    print(f"  Loaded {len(per_stay):,} stays with weight; "
          f"median NWICU weight = {median_overall:.1f} kg")
    return per_stay, median_overall


def convert_to_ug_kg_min(df, weight_lookup, fallback_weight, drug_name):
    """Convert a drug DataFrame's rate to ug/kg/min using stay weight.
    For vasopressin, dose stays in U/min (the Samal coefficient handles the conversion).
    Returns DataFrame with new column 'rate_normalised'."""
    out = df.copy()

    if drug_name == "vasopressin":
        # Vasopressin dose stays in U/min — Samal coefficient (2.5) handles unit
        out["rate_normalised"] = out["rate"].astype(float)
        return out

    # All others: convert to ug/kg/min as needed
    # rateuom variants:
    #   - "mcg/min" or "ug/min"           -> divide by weight
    #   - "mcg/kg/min" or "ug/kg/min"     -> already correct
    weights = out["stay_id"].map(weight_lookup).fillna(fallback_weight)

    def normalise(row, weight):
        uom = str(row["rateuom"]).lower()
        rate = float(row["rate"])
        if "kg/min" in uom:
            return rate
        elif "/min" in uom:
            return rate / weight
        else:
            return np.nan

    out["weight"] = weights
    out["rate_normalised"] = out.apply(
        lambda r: normalise(r, r["weight"]), axis=1
    )
    return out


def build_hourly_grid_for_stays(icustays_df):
    """Build per-stay hour-offset grid. Returns DataFrame: stay_id, hour_offset, hour_start, hour_end."""
    rows = []
    for _, st in icustays_df.iterrows():
        sid = st["stay_id"]
        intime = st["intime"]
        outtime = st["outtime"]
        dur_h = int(np.ceil((outtime - intime).total_seconds() / 3600))
        dur_h = min(dur_h, MAX_HOURS)
        if dur_h <= 0:
            continue
        for h in range(dur_h):
            hour_start = intime + pd.Timedelta(hours=h)
            hour_end   = intime + pd.Timedelta(hours=h + 1)
            rows.append((sid, h, hour_start, hour_end))
    return pd.DataFrame(rows, columns=["stay_id", "hour_offset", "hour_start", "hour_end"])


def expand_drug_to_hours(drug_df, hourly_grid):
    """For each prescription record (stay_id, starttime, endtime, rate),
    return per-hour rate where the prescription was active.
    Output: stay_id, hour_offset, rate (one row per stay-hour the drug was running)."""
    if drug_df is None or drug_df.empty:
        return pd.DataFrame(columns=["stay_id", "hour_offset", "rate_normalised"])

    # Pre-index grid by stay_id for faster lookup
    grid_by_stay = hourly_grid.groupby("stay_id")

    rows = []
    for _, p in drug_df.iterrows():
        sid = p["stay_id"]
        if sid not in grid_by_stay.groups:
            continue
        s_grid = grid_by_stay.get_group(sid)
        # Find hours that overlap with [starttime, endtime]
        mask = (s_grid["hour_end"] > p["starttime"]) & (s_grid["hour_start"] < p["endtime"])
        for _, h in s_grid[mask].iterrows():
            rows.append((sid, h["hour_offset"], p["rate_normalised"]))
    return pd.DataFrame(rows, columns=["stay_id", "hour_offset", "rate_normalised"])


def main():
    # ----- Load ICU stays for hourly grid -----
    if not ICUSTAYS.exists():
        print(f"ERROR: {ICUSTAYS} not found", file=sys.stderr)
        sys.exit(1)
    print(f"Loading icustays from {ICUSTAYS.name}...")
    icustays = pd.read_csv(ICUSTAYS, compression="gzip",
                           usecols=["stay_id", "intime", "outtime"],
                           parse_dates=["intime", "outtime"])
    print(f"  {len(icustays):,} stays")

    # ----- Load weights -----
    print("\nLoading admission weights...")
    weight_lookup, fallback_weight = load_weights()

    # ----- Load all NEE drugs -----
    print("\nLoading vasopressor parquets...")
    drugs_data = {}
    for drug in NEE_DRUGS:
        df = load_drug(drug)
        if df is None or len(df) == 0:
            print(f"  {drug}: empty or missing")
            continue
        print(f"  {drug}: {len(df):,} rows, {df['stay_id'].nunique():,} stays")
        drugs_data[drug] = df

    # ----- Identify stays with any vasopressor exposure -----
    stays_with_vp = set()
    for df in drugs_data.values():
        stays_with_vp.update(df["stay_id"].dropna().astype("Int64").unique().tolist())
    stays_with_vp = sorted(s for s in stays_with_vp if pd.notna(s))
    print(f"\nUnique stays with ANY vasopressor exposure: {len(stays_with_vp):,}")

    # Only build hourly grid for stays that need it (memory-efficient)
    icustays_subset = icustays[icustays["stay_id"].isin(stays_with_vp)].copy()
    print(f"  building hourly grid for {len(icustays_subset):,} stays...")
    grid = build_hourly_grid_for_stays(icustays_subset)
    print(f"  grid size: {len(grid):,} stay-hours")

    # ----- Convert each drug to ug/kg/min and expand to hours -----
    print("\nExpanding prescriptions to hourly NEE contributions...")
    contributions = {}
    for drug, df in drugs_data.items():
        df_norm = convert_to_ug_kg_min(df, weight_lookup, fallback_weight, drug)
        # Drop any rows with NaN normalised rate
        df_norm = df_norm.dropna(subset=["rate_normalised"])
        # Multiply by Samal coefficient
        df_norm["rate_normalised"] = df_norm["rate_normalised"] * COEF[drug]
        # Expand to hours
        hourly = expand_drug_to_hours(df_norm, grid)
        print(f"  {drug}: {len(hourly):,} stay-hour contributions "
              f"(coefficient {COEF[drug]:.4f})")
        contributions[drug] = hourly

    # ----- Sum contributions across drugs per stay-hour -----
    print("\nSumming per-stay-per-hour NEE...")
    all_contribs = pd.concat(contributions.values(), ignore_index=True)
    # Some hours have multiple records of the same drug (overlapping orders) — take the max
    # (a patient on two simultaneous norepi orders should be counted at the max single rate,
    # not summed -- which would double-count)
    # Drug-by-drug max then sum
    hourly_summed = []
    for drug, hourly in contributions.items():
        if hourly.empty:
            continue
        # Per (stay_id, hour_offset), take max rate (handles overlapping orders for same drug)
        h_max = hourly.groupby(["stay_id", "hour_offset"], as_index=False)["rate_normalised"].max()
        h_max.rename(columns={"rate_normalised": f"nee_{drug}"}, inplace=True)
        hourly_summed.append(h_max)

    # Outer-merge all drug contributions
    from functools import reduce
    if hourly_summed:
        merged = reduce(
            lambda L, R: pd.merge(L, R, on=["stay_id", "hour_offset"], how="outer"),
            hourly_summed
        )
        nee_cols = [c for c in merged.columns if c.startswith("nee_")]
        merged[nee_cols] = merged[nee_cols].fillna(0)
        merged["nee"] = merged[nee_cols].sum(axis=1)
    else:
        print("ERROR: no contributions to sum")
        sys.exit(1)

    print(f"  hourly NEE records: {len(merged):,}")
    print(f"  NEE summary:")
    print(merged["nee"].describe().to_string())

    # ----- Write hourly_nee parquet -----
    hourly_out = merged[["stay_id", "hour_offset", "nee"]].copy()
    hourly_out["stay_id"] = hourly_out["stay_id"].astype("Int64")
    hourly_out["hour_offset"] = hourly_out["hour_offset"].astype("Int32")
    out_h = PARQUET / "nwicu_hourly_nee.parquet"
    hourly_out.to_parquet(out_h, compression="zstd", index=False)
    print(f"\nSaved: {out_h.name} ({len(hourly_out):,} rows)")

    # ----- Build stay-level NEE summary -----
    stay_summary = merged.groupby("stay_id").agg(
        peak_nee=("nee", "max"),
        mean_nee=("nee", "mean"),
        hours_with_nee=("nee", lambda s: (s > 0).sum()),
        first_hour_with_nee=("hour_offset",
                             lambda s: s[merged.loc[s.index, "nee"] > 0].min()
                             if (merged.loc[s.index, "nee"] > 0).any() else np.nan),
    ).reset_index()
    out_s = PARQUET / "nwicu_nee.parquet"
    stay_summary.to_parquet(out_s, compression="zstd", index=False)
    print(f"Saved: {out_s.name} ({len(stay_summary):,} stays)")
    print(f"\nStay-level NEE summary:")
    print(stay_summary[["peak_nee", "mean_nee", "hours_with_nee"]].describe().to_string())

    print("\n--- Step 2 complete. NEXT: Step 3 (recompute NWICU SOFA cardio) ---")


if __name__ == "__main__":
    main()
