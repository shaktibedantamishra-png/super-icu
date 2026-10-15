"""Compact per-stay summaries of all three frameworks' outputs for one database.

usage: python bench_summary.py <work_dir> <summary_dir> <superic_db> <blended_dataset> <crosswalk.csv>

Writes (all small):
  stats_<fw>.parquet       concept, stay_id, n, med, mn, mx, n_inr   (numeric values, hours 0-335 after ICU admission)
  exposure_<fw>.parquet    concept, stay_id, first_t                 (drug/interval concepts, start in hours 0-335)
  sofa_day1_<fw>.parquet   stay_id + max of each SOFA component over hours 0-23
  inventory_<fw>.csv       every released concept/variable with rows and stays
  static/                  cohort/label tables and ricu static concepts (copied)
n_inr uses the Super-ICU plausibility range of the matched concept (crosswalk); NaN when unmatched.
"""
import csv, glob, json, os, shutil, sys
import duckdb, pandas as pd

W, S, SDB, BDS, XW = sys.argv[1:6]
os.makedirs(f"{S}/static", exist_ok=True)
con = duckdb.connect(); con.execute("SET threads=8; SET memory_limit='10GB'"); con.execute(f"SET temp_directory='{W}/_duckdb_tmp'")
T1 = 336
q = lambda s: con.execute(s).df()
cols = lambda p: q(f"DESCRIBE SELECT * FROM read_parquet('{p}')")[["column_name", "column_type"]].values.tolist()
NUM = ("DOUBLE", "FLOAT", "INTEGER", "BIGINT", "SMALLINT", "TINYINT", "DECIMAL", "HUGEINT", "UBIGINT", "UINTEGER", "REAL")
isnum = lambda t: t.startswith(NUM) or t == "BOOLEAN"

# ---- ranges: Super-ICU plausibility ranges, mapped to ricu / BlendedICU names via the crosswalk ----
ps_f = f"{W}/superic_out/validation/plausibility_screen.csv"
RNG = {}
if os.path.exists(ps_f):
    ps = pd.read_csv(ps_f); RNG = {r.concept: (r.range_low, r.range_high) for r in ps.itertuples()}
xw = list(csv.DictReader(open(XW)))
R2S = {r["ricu"].split(",")[0]: r["superic"] for r in xw if r["ricu"] and r["superic"]}
B2S = {r["blended"].split(" (")[0]: r["superic"] for r in xw if r["blended"] and r["superic"]}
def rng_table(m):
    rows = [(k, *RNG[v]) for k, v in m.items() if v in RNG]
    con.execute("CREATE OR REPLACE TEMP TABLE rng (concept VARCHAR, lo DOUBLE, hi DOUBLE)")
    if rows: con.executemany("INSERT INTO rng VALUES (?, ?, ?)", rows)

def write(df, name):
    df.to_parquet(f"{S}/{name}.parquet", index=False); print(name, len(df), flush=True)

# ---------------- Super-ICU ----------------
SO = f"{W}/superic_out/{SDB}"
if os.path.isdir(SO):
    rng_table({k: k for k in RNG})
    st, ex, inv = [], [], []
    for p in sorted(glob.glob(f"{SO}/*.parquet")):
        c = os.path.basename(p)[:-8]; cc = dict(cols(p))
        n, s = con.execute(f"SELECT count(*), count(DISTINCT stay_id) FROM read_parquet('{p}')").fetchone() if "stay_id" in cc else (con.execute(f"SELECT count(*) FROM read_parquet('{p}')").fetchone()[0], None)
        inv.append(dict(concept=c, rows=n, stays=s, columns="|".join(cc)))
        if "t_hours" in cc and "value" in cc and isnum(cc["value"]):
            st.append(q(f"""SELECT '{c}' concept, stay_id, count(value) n, median(value) med, min(value) mn, max(value) mx,
                sum(CASE WHEN value BETWEEN r.lo AND r.hi THEN 1 END) n_inr
                FROM read_parquet('{p}') LEFT JOIN rng r ON r.concept = '{c}'
                WHERE t_hours >= 0 AND t_hours < {T1} AND value IS NOT NULL GROUP BY stay_id"""))
        elif "t_start" in cc:
            ex.append(q(f"SELECT '{c}' concept, stay_id, min(t_start) first_t FROM read_parquet('{p}') WHERE t_start >= 0 AND t_start < {T1} GROUP BY stay_id"))
        elif "t_hours" in cc and c not in ("hourly_sofa", "hourly_values", "hourly_grid", "hourly_qsofa", "hourly_nee", "aki_kdigo_hourly"):
            ex.append(q(f"SELECT '{c}' concept, stay_id, min(t_hours) first_t FROM read_parquet('{p}') WHERE t_hours >= 0 AND t_hours < {T1} GROUP BY stay_id"))
    write(pd.concat(st), "stats_superic"); write(pd.concat(ex) if ex else pd.DataFrame(), "exposure_superic")
    pd.DataFrame(inv).to_csv(f"{S}/inventory_superic.csv", index=False)
    write(q(f"""SELECT stay_id, max(sofa_total) total, max(sofa_resp) resp, max(sofa_coag) coag, max(sofa_hep) liver,
                max(sofa_cv) cardio, max(sofa_neuro) cns, max(sofa_renal) renal FROM read_parquet('{SO}/hourly_sofa.parquet')
                WHERE hour_offset < 24 GROUP BY 1"""), "sofa_day1_superic")
    for f in ["cohort", "apache_ii", "sepsis3_tier_b", "aki_kdigo", "vfd28"]:
        if os.path.exists(f"{SO}/{f}.parquet"): shutil.copy(f"{SO}/{f}.parquet", f"{S}/static/superic_{f}.parquet")
    for f in glob.glob(f"{W}/superic_out/validation/*.csv"): shutil.copy(f, f"{S}/static/superic_validation_{os.path.basename(f)}")

# ---------------- ricu ----------------
RO = f"{W}/ricu_out"
logs = [pd.read_csv(f) for f in glob.glob(f"{RO}/_load_log_*.csv")]
if logs:
    lg = pd.concat(logs).fillna(""); lg.to_csv(f"{S}/inventory_ricu.csv", index=False)
    rng_table(R2S); st, ex = [], []
    for r in lg[lg.rows.astype(str).str.len() > 0].itertuples():
        p = f"{RO}/{r.concept}.parquet"
        if not os.path.exists(p) or not r.id_col: continue
        cc = dict(cols(p)); v = r.concept if r.concept in cc else None
        if not r.time_col:
            if os.path.getsize(p) < 200e6: shutil.copy(p, f"{S}/static/ricu_{r.concept}.parquet")
            continue
        tc, idc = r.time_col, r.id_col
        if v and cc[v] != "BOOLEAN" and isnum(cc[v]):
            st.append(q(f"""SELECT '{r.concept}' concept, "{idc}" stay_id, count("{v}") n, median("{v}") med, min("{v}") mn, max("{v}") mx,
                sum(CASE WHEN "{v}" BETWEEN g.lo AND g.hi THEN 1 END) n_inr
                FROM read_parquet('{p}') LEFT JOIN rng g ON g.concept = '{r.concept}'
                WHERE "{tc}" >= 0 AND "{tc}" < {T1} AND "{v}" IS NOT NULL GROUP BY 1, 2"""))
        if v:
            nz = f'AND "{v}"' if cc[v] == "BOOLEAN" else (f'AND "{v}" <> 0' if isnum(cc[v]) else "")
            ex.append(q(f"""SELECT '{r.concept}' concept, "{idc}" stay_id, min("{tc}") first_t FROM read_parquet('{p}')
                WHERE "{tc}" >= 0 AND "{tc}" < {T1} AND "{v}" IS NOT NULL {nz} GROUP BY 1, 2"""))
    write(pd.concat(st), "stats_ricu"); write(pd.concat(ex), "exposure_ricu")
    comp = {"sofa": "total", "sofa_resp": "resp", "sofa_coag": "coag", "sofa_liver": "liver", "sofa_cardio": "cardio", "sofa_cns": "cns", "sofa_renal": "renal"}
    parts = []
    for c, nm in comp.items():
        rr = lg[(lg.concept == c) & (lg.time_col != "")]
        if len(rr) and os.path.exists(f"{RO}/{c}.parquet"):
            idc, tc = rr.id_col.iloc[0], rr.time_col.iloc[0]
            parts.append(q(f'SELECT "{idc}" stay_id, max("{c}") {nm} FROM read_parquet(\'{RO}/{c}.parquet\') WHERE "{tc}" >= 0 AND "{tc}" < 24 GROUP BY 1').set_index("stay_id"))
    if parts: write(pd.concat(parts, axis=1).reset_index(), "sofa_day1_ricu")

# ---------------- BlendedICU ----------------
BO = f"{W}/blended_out"
fixed = sorted(glob.glob(f"{BO}/blended_data/long_timeseries_fixed/{BDS}/*.parquet"))
rel = f"{BO}/blended_data/long_timeseries/{BDS}.parquet"
def hours(p, col):
    t = dict(cols(p))[col]
    return f"(epoch({col}) / 3600.0)" if t.startswith("INTERVAL") else f"({col} / 3.6e9)"
pid = "CAST(regexp_extract(patient, '(\\d+)$', 1) AS BIGINT)"
src = "[" + ", ".join(repr(f) for f in fixed) + "]" if fixed else repr(rel)
if fixed or os.path.exists(rel):
    one = fixed[0] if fixed else rel; th = hours(one, "time")
    rng_table(B2S)
    write(q(f"""SELECT variable concept, {pid} stay_id, count(value) n, median(value) med, min(value) mn, max(value) mx,
        sum(CASE WHEN value BETWEEN g.lo AND g.hi THEN 1 END) n_inr
        FROM read_parquet({src}) LEFT JOIN rng g ON g.concept = variable
        WHERE {th} >= 0 AND {th} < {T1} AND value IS NOT NULL GROUP BY 1, 2"""), "stats_blended")
    inv = q(f"SELECT 'timeseries' kind, variable concept, count(*) AS n_rows, count(DISTINCT patient) AS stays FROM read_parquet({src}) GROUP BY 1, 2")
    if os.path.exists(rel):
        inv_rel = q(f"SELECT variable concept, count(DISTINCT patient) stays_as_released FROM read_parquet('{rel}') GROUP BY 1")
        inv = inv.merge(inv_rel, on="concept", how="outer")
    med = f"{BO}/blended_data/long_medication/{BDS}.parquet"
    if os.path.exists(med):
        sh = hours(med, "start")
        write(q(f"SELECT variable concept, {pid} stay_id, min({sh}) first_t FROM read_parquet('{med}') WHERE {sh} >= 0 AND {sh} < {T1} GROUP BY 1, 2"), "exposure_blended")
        inv = pd.concat([inv, q(f"SELECT 'medication' kind, variable concept, count(*) AS n_rows, count(DISTINCT patient) AS stays FROM read_parquet('{med}') GROUP BY 1, 2")])
    inv.to_csv(f"{S}/inventory_blended.csv", index=False)
    for f in glob.glob(f"{BO}/{BDS}_data/*labels*.parquet"): shutil.copy(f, f"{S}/static/blended_{os.path.basename(f)}")
print("summary done", flush=True)
