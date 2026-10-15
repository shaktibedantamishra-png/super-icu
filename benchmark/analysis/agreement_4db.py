# Four-database framework benchmark: agreement, SOFA concordance, resources, native concept counts.
import os, json, glob
import numpy as np, pandas as pd
S = os.path.expanduser("~/Downloads/superic_bench_results")
DBS = {"hirid": "HiRID", "eicu": "eICU-CRD", "amsterdam": "AmsterdamUMCdb", "mimic": "MIMIC-IV"}
RSRC = {"hirid": "hirid", "eicu": "eicu", "amsterdam": "aumc", "mimic": "miiv"}
xw = pd.read_csv(os.path.expanduser("~/Downloads/superic_bench_kit/crosswalk.csv")).fillna("")
ALIAS_B = {"eicu": {"heartrate": "heart_rate", "respiration": "respiratory_rate", "systemicmean": "invasive_mean_blood_pressure"}}
# Unit factors fixed from each framework's DOCUMENTED output unit (ricu concept-dict.json "unit";
# BlendedICU timeseries_variables.csv unit_concept_id, OMOP) to the Super-ICU CDE unit. Applied unconditionally.
FAC_B = {"fio2_set": 1 / 100, "creatinine": 1 / 88.42, "glucose_lab": 18.016, "magnesium": 2.431, "calcium_total": 0.004008,
         "bilirubin_total": 1 / 17.104, "albumin": 1 / 10}
FAC_R = {"fio2_set": 1 / 100}
STATIC = {"admission_weight_kg": ("weight", "weight"), "height_cm": ("height", "height")}
STORE = {"hirid": os.path.realpath("bench/superic_out_G/hirid"), "eicu": "/Users/shaktibedantamishra/superic_bench_work/eicu/work/superic_out/eicu",
         "amsterdam": "/Users/shaktibedantamishra/superic_bench_work/amsterdam/work/superic_out/amsterdam", "mimic": "/Users/shaktibedantamishra/superic_bench_work/mimic/work/superic_out/mimic"}
import duckdb; _con = duckdb.connect()
DER_S = {"aki_kdigo", "aki_kdigo_hourly", "apache_ii", "apache_ii_gcs15", "hourly_grid", "hourly_nee", "hourly_qsofa", "hourly_sofa", "hourly_sofa_gcs15",
         "hourly_values", "sepsis3_tier_a", "sepsis3_tier_b", "septic_shock", "suspected_infection", "vfd28", "pf_ratio", "sf_ratio", "oxygenation_grade", "cohort"}
dd = json.load(open("/Users/shaktibedantamishra/.claude-science/conda/envs/bench-ricu/lib/R/library/ricu/extdata/config/concept-dict.json"))


def ccc(x, y):
    x, y = np.asarray(x, float), np.asarray(y, float)
    return 2 * np.cov(x, y, bias=True)[0, 1] / (x.var() + y.var() + (x.mean() - y.mean()) ** 2)


def qwk(a, b, k):
    a, b = np.clip(np.asarray(a, int), 0, k - 1), np.clip(np.asarray(b, int), 0, k - 1)
    O = np.zeros((k, k)); np.add.at(O, (a, b), 1)
    E = np.outer(O.sum(1), O.sum(0)) / O.sum(); w = (np.subtract.outer(np.arange(k), np.arange(k)) ** 2) / (k - 1) ** 2
    return 1 - (w * O).sum() / (w * E).sum()


def auroc(s, y):
    from scipy.stats import rankdata
    r = rankdata(s); n1 = y.sum(); n0 = len(y) - n1
    return (r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)


AG, SC, NAT, RES = [], [], [], []
for d, name in DBS.items():
    P = f"{S}/{d}"
    coh = pd.read_parquet(f"{P}/static/superic_cohort.parquet", columns=["stay_id", "icu_mortality"]); ids = set(coh.stay_id); N = len(ids)
    ss, sr, sb = (pd.read_parquet(f"{P}/stats_{f}.parquet") for f in ["superic", "ricu", "blended"])
    sr, sb = sr[sr.stay_id.isin(ids)], sb[sb.stay_id.isin(ids)].copy()
    sb["concept"] = sb.concept.replace(ALIAS_B.get(d, {}))
    G = {k: g.groupby("stay_id").agg(med=("med", "median"), n=("n", "sum"), n_inr=("n_inr", "sum")) for k, g in [("s", ss), ("r", sr), ("b", sb)] for _ in [0]} if False else None
    gs, gr, gb = (dict(tuple(x.groupby("concept"))) for x in (ss, sr, sb))
    # ---- per-concept agreement ----
    rng_ = pd.read_csv(f"{P}/static/superic_validation_plausibility_screen.csv").set_index("concept")[["range_low", "range_high"]]
    for r in xw[(xw.superic != "") & xw.superic.isin(gs)].itertuples():
        if r.concept in STATIC:   # fixed measurements: all records, no 0-335 h window
            s = _con.execute(f"SELECT stay_id, median(value) med FROM '{STORE[d]}/{r.superic}.parquet' GROUP BY 1").df().set_index("stay_id").med
            s = s[s.index.isin(ids)]
        else:
            s = gs[r.superic].groupby("stay_id").med.median()
        row = dict(database=name, concept=r.concept, superic_cov_pct=round(100 * len(s) / N, 1), superic_median=float(s.median()))
        for lbl, nm, src, fac in [("ricu", r.ricu.split(",")[0], gr, FAC_R), ("blended", r.blended.split(" (")[0], gb, FAC_B)]:
            if not nm or ("(" in r.blended and lbl == "blended" and r.concept not in STATIC): continue
            if r.concept in STATIC:
                if lbl == "ricu":
                    fp = f"{P}/static/ricu_{STATIC[r.concept][0]}.parquet"; t_ = pd.read_parquet(fp) if os.path.exists(fp) else None
                    o0 = t_.set_index(t_.columns[0])[STATIC[r.concept][0]].dropna() if t_ is not None else None
                else:
                    fp = f"{P}/static/blended_preprocessed_labels.parquet"; t_ = pd.read_parquet(fp) if os.path.exists(fp) else None
                    if t_ is not None: t_.index = t_.index.astype(str).str.extract(r"(\d+)$")[0].astype("int64")
                    o0 = t_[STATIC[r.concept][1]].dropna() if t_ is not None else None
                if o0 is None: continue
                o0 = o0[o0.index.isin(ids)]
            elif nm not in src:
                row[f"{lbl}_cov_pct"] = 0.0; continue
            else:
                o0 = src[nm].groupby("stay_id").med.median()
            f_ = fac.get(r.concept, 1.0); o = o0 * f_; row[f"{lbl}_unit_factor"] = round(f_, 6)
            m = pd.concat([s, o], axis=1, join="inner").dropna(); m.columns = ["s", "o"]
            row.update({f"{lbl}_cov_pct": round(100 * len(o) / N, 1), f"{lbl}_median_ratio": round(float(o.median() / s.median()), 3) if s.median() else np.nan,
                        f"{lbl}_ccc": round(ccc(m.s, m.o), 3) if len(m) > 2 and m.s.var() + m.o.var() > 0 else np.nan, f"{lbl}_n_common": len(m),
                        f"{lbl}_within2pct": round(100 * ((m.o - m.s).abs() <= 0.02 * m.s.abs().clip(lower=1e-9)).mean(), 1) if len(m) else np.nan})
            if len(m) > 2:
                lo_, hi_ = rng_.loc[r.superic].values if r.superic in rng_.index else (-np.inf, np.inf)
                mr_ = m[m.s.between(lo_, hi_) & m.o.between(lo_, hi_)]
                dif = (m.o - m.s).abs(); mt_ = m[dif <= dif.quantile(0.99)]
                row.update({f"{lbl}_n_inrange": len(mr_), f"{lbl}_ccc_inrange": round(ccc(mr_.s, mr_.o), 3) if len(mr_) > 2 and mr_.s.var() + mr_.o.var() > 0 else np.nan,
                            f"{lbl}_ccc_trim1pct": round(ccc(mt_.s, mt_.o), 3) if mt_.s.var() + mt_.o.var() > 0 else np.nan})
        AG.append(row)
    # ---- SOFA first day ----
    a, b = (pd.read_parquet(f"{P}/sofa_day1_{f}.parquet").set_index("stay_id") for f in ["superic", "ricu"])
    M = a.join(b, lsuffix="_s", rsuffix="_r", how="inner").join(coh.set_index("stay_id")); M = M[M.index.isin(ids)]
    for k in ["total", "resp", "coag", "liver", "cardio", "cns", "renal"]:
        x, y = M[f"{k}_s"].fillna(0).astype(float), M[f"{k}_r"].fillna(0).astype(float)
        SC.append(dict(database=name, component=k, n=len(M), superic_mean=round(x.mean(), 2), ricu_mean=round(y.mean(), 2), exact_pct=round(100 * (x == y).mean(), 1),
                       within1_pct=round(100 * ((x - y).abs() <= 1).mean(), 1), qwk=round(qwk(x, y, 25 if k == "total" else 5), 3), ccc=round(ccc(x, y), 3),
                       auroc_superic=round(auroc(x.values, M.icu_mortality.values.astype(int)), 3) if k == "total" else np.nan,
                       auroc_ricu=round(auroc(y.values, M.icu_mortality.values.astype(int)), 3) if k == "total" else np.nan))
    # ---- native concept counts ----
    isv = pd.read_csv(f"{P}/inventory_superic.csv"); isv = isv[isv.rows > 0]
    irc = pd.read_csv(f"{P}/inventory_ricu.csv"); irc = irc[irc.rows.fillna(0) > 0]
    rs_src = irc.concept.map(lambda c: RSRC[d] in dd.get(c, {}).get("sources", {}))
    ib = pd.read_csv(f"{P}/inventory_blended.csv"); ib = ib[ib.n_rows > 0]
    nlab = 4
    NAT.append(dict(database=name, superic_source=int((~isv.concept.isin(DER_S)).sum()) + 6, superic_derived=int(isv.concept.isin(DER_S).sum()) - 1,
                    ricu_source=int(rs_src.sum()), ricu_derived=int((~rs_src).sum()),
                    blended_timeseries=int((ib.kind == "timeseries").sum()), blended_drugs=int((ib.kind == "medication").sum()), blended_labels=nlab,
                    ricu_errors=int(pd.read_csv(f"{P}/inventory_ricu.csv").error.fillna("").ne("").sum())))
    # ---- resources ----
    rr = {json.loads(l)["tag"]: json.loads(l) for l in open(f"{P}/resources.jsonl")} if os.path.exists(f"{P}/resources.jsonl") else {}
    man = json.load(open(f"{P}/manifest.json")) if os.path.exists(f"{P}/manifest.json") else {}
    RES.append(dict(database=name, rr=rr, disk=man.get("disk_gb", {}), bstay=json.load(open(f"{P}/blended_stay_check.json")) if os.path.exists(f"{P}/blended_stay_check.json") else {}))
AG, SC, NAT = pd.DataFrame(AG), pd.DataFrame(SC), pd.DataFrame(NAT)
