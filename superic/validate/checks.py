"""Individual validation checks. Each returns a pandas DataFrame of summary statistics."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import yaml

from ..config import REPO_ROOT
from ..db import pq

LABEL = {"mimic": "MIMIC-IV", "eicu": "eICU-CRD", "hirid": "HiRID", "nwicu": "NWICU", "amsterdam": "AmsterdamUMCdb"}
BANDS = [("0-1", 0, 1), ("2-4", 2, 4), ("5-7", 5, 7), ("8-10", 8, 10), ("11-13", 11, 13), ("14+", 14, 99)]
FIG3_VARS = ["heart_rate", "map_invasive", "respiratory_rate", "spo2", "temperature_c", "lactate",
             "creatinine", "sodium", "potassium", "ph_arterial", "pao2", "platelet_count"]
# concept-file name -> curated dictionary name, where they differ
DICT_ALIAS = {"hco3": "hco3_arterial", "bicarbonate_lab": "bicarbonate_serum", "glucose_lab": "glucose",
              "temperature_c": "temperature_c"}
EXTRA_RANGES = {  # concepts outside the curated 161 that still carry a canonical unit
    "sao2": (50, 100), "tco2": (5, 50), "methemoglobin": (0, 30), "carboxyhemoglobin": (0, 30),
    "rbc": (1, 8), "mch": (15, 45), "mchc": (25, 40), "mcv": (50, 130), "rdw": (8, 35),
    "alkaline_phosphatase": (10, 3000), "bilirubin_direct": (0, 40), "creatine_kinase": (5, 100000),
    "ckmb": (0, 1000), "cortisol": (0, 200), "triglycerides": (10, 5000), "hba1c": (3, 20), "esr": (0, 150),
    "pt": (5, 150), "ldh": (50, 20000), "nt_probnp": (0, 70000), "fio2_observed": (0.21, 1.0),
    "map_invasive": (20, 200), "map_noninvasive": (20, 200), "sbp_invasive": (40, 250),
    "sbp_noninvasive": (40, 250), "dbp_invasive": (20, 200), "dbp_noninvasive": (20, 200),
}


def _cohort(cfg, db):
    return pq(cfg.parquet(db, "cohort"))


def _has(cfg, db, name):
    return cfg.parquet(db, name).exists()


def ranges() -> dict:
    d = yaml.safe_load((REPO_ROOT / "cde" / "concept_mappings_curated.yaml").read_text())["concepts"]
    r = {k: tuple(v["valid_range"]) for k, v in d.items() if v.get("valid_range")}
    r.update(EXTRA_RANGES)
    for alias, name in DICT_ALIAS.items():
        if name in r:
            r[alias] = r[name]
    return r


# ---------------------------------------------------------------------------------------------
def table1_cohorts(cfg, con, dbs):
    rows = []
    for db in dbs:
        r = con.execute(f"""
            SELECT count(*), count(DISTINCT subject_id), sum(hosp_mortality), sum(icu_mortality),
                   any_value(primary_endpoint)
            FROM {_cohort(cfg, db)}""").fetchone()
        n = r[0]
        rows.append({
            "database": LABEL[db], "icu_stays": n,
            "unique_patients": r[1] if db == "mimic" else None,
            "hosp_deaths": r[2], "hosp_mortality_pct": round(100 * r[2] / n, 1) if r[2] is not None else None,
            "icu_deaths": r[3], "icu_mortality_pct": round(100 * r[3] / n, 1),
            "primary_endpoint": r[4]})
    df = pd.DataFrame(rows)
    total = {"database": "Total", "icu_stays": int(df.icu_stays.sum())}
    return pd.concat([df, pd.DataFrame([total])], ignore_index=True)


def table2_store(cfg, con, dbs):
    rows = []
    for db in dbs:
        files = sorted(p.stem for p in cfg.out(db).glob("*.parquet"))
        derived = {"cohort", "hourly_grid", "hourly_values", "hourly_nee", "hourly_sofa", "hourly_qsofa",
                   "hourly_sofa_gcs15", "pf_ratio", "sf_ratio", "oxygenation_grade", "suspected_infection",
                   "sepsis3_tier_a", "sepsis3_tier_b", "septic_shock", "aki_kdigo", "aki_kdigo_hourly", "vfd28",
                   "apache_ii", "comorbidities"}
        rows.append({"database": LABEL[db],
                     "concept_files": sum(f not in derived for f in files),
                     "derived_files": sum(f in derived and f != "cohort" for f in files),
                     "cohort_files": int("cohort" in files)})
    return pd.DataFrame(rows)


def table3_sofa_bands(cfg, con, dbs, sofa_file="hourly_sofa"):
    rows = []
    case = " ".join(f"WHEN m BETWEEN {lo} AND {hi} THEN '{b}'" for b, lo, hi in BANDS)
    for db in dbs:
        if not _has(cfg, db, sofa_file):
            continue
        df = con.execute(f"""
            WITH s AS (SELECT stay_id, max(sofa_total) AS m FROM {pq(cfg.parquet(db, sofa_file))}
                       WHERE hour_offset >= 0 AND hour_offset < 24 GROUP BY 1)
            SELECT CASE {case} END AS band, count(*) AS n,
                   100.0 * avg(c.icu_mortality) AS icu_mortality_pct,
                   100.0 * avg(c.hosp_mortality) AS hosp_mortality_pct
            FROM s JOIN {_cohort(cfg, db)} c USING (stay_id) GROUP BY 1""").df()
        df.insert(0, "database", LABEL[db])
        df["order"] = df.band.map({b: i for i, (b, _, _) in enumerate(BANDS)})
        df = df.sort_values("order")
        occ = df[df.n > 0]
        lo_m = occ.icu_mortality_pct.iloc[0] if len(occ) else 0
        ratio = occ.icu_mortality_pct.iloc[-1] / lo_m if len(occ) > 1 and lo_m > 0 else None
        df["ratio_highest_lowest"] = ratio
        df["monotonic"] = bool(occ.icu_mortality_pct.is_monotonic_increasing)
        cols = [c[0] for c in con.execute(f"DESCRIBE SELECT * FROM {pq(cfg.parquet(db, sofa_file))}").fetchall()]
        if "sofa_neuro_imputed" in cols:  # stays whose first-day neuro score includes imputed GCS 15
            df["pct_stays_neuro_gcs15_imputed_day1"] = con.execute(f"""
                SELECT 100.0 * avg(x::INT) FROM (SELECT stay_id, bool_or(sofa_neuro_imputed) x
                FROM {pq(cfg.parquet(db, sofa_file))} WHERE hour_offset BETWEEN 0 AND 23 GROUP BY 1)""").fetchone()[0]
        rows.append(df.drop(columns="order"))
    return pd.concat(rows, ignore_index=True) if rows else None


def figS1_gcs_sensitivity(cfg, con, dbs):
    if "mimic" not in dbs or not _has(cfg, "mimic", "hourly_sofa_gcs15"):
        return None
    a = table3_sofa_bands(cfg, con, ["mimic"], "hourly_sofa").assign(analysis="observed GCS")
    b = table3_sofa_bands(cfg, con, ["mimic"], "hourly_sofa_gcs15").assign(analysis="GCS 15 during sedation/ventilation")
    df = pd.concat([a, b], ignore_index=True)
    for f, lab in [("hourly_sofa", "observed GCS"), ("hourly_sofa_gcs15", "GCS 15 during sedation/ventilation")]:
        m = con.execute(f"""SELECT avg(m) FROM (SELECT stay_id, max(sofa_total) m FROM {pq(cfg.parquet('mimic', f))}
                            WHERE hour_offset < 24 GROUP BY 1)""").fetchone()[0]
        df.loc[df.analysis == lab, "mean_peak_sofa"] = m
    from ..derive.sofa import sedation_hours
    hv = pq(cfg.parquet("mimic", "hourly_values"))
    n = con.execute(f"""
        WITH g AS (SELECT stay_id, CAST(floor(t_hours) AS BIGINT) AS hour_offset FROM {pq(cfg.parquet('mimic', 'gcs_motor'))}
                   WHERE t_hours >= 0 AND t_hours < 24),
             sed AS (SELECT DISTINCT stay_id, hour_offset FROM (
                        SELECT stay_id, hour_offset FROM {sedation_hours(cfg, 'mimic')}
                        UNION ALL SELECT stay_id, hour_offset FROM {hv} WHERE mech_vent_signal = 1))
        SELECT count(*), count(sed.stay_id) FROM g LEFT JOIN sed USING (stay_id, hour_offset)""").fetchone()
    df["first_day_gcs_obs"] = n[0]
    df["first_day_gcs_obs_sedated_or_ventilated"] = n[1]
    return df


def table4_sepsis(cfg, con, dbs):
    rows = []
    for db in dbs:
        n = con.execute(f"SELECT count(*) FROM {_cohort(cfg, db)}").fetchone()[0]
        for tier, f in [("A (antibiotic + culture)", "sepsis3_tier_a"), ("B (antibiotic only)", "sepsis3_tier_b")]:
            if not _has(cfg, db, f):
                continue
            r = con.execute(f"SELECT count(*), sum(assessed::INT), sum(sepsis3::INT) FROM {pq(cfg.parquet(db, f))}").fetchone()
            rows.append({"database": LABEL[db], "tier": tier, "cohort": n, "suspected_infection": r[0],
                         "assessed": r[1], "sepsis3": r[2], "pct_cohort": round(100 * r[2] / n, 1),
                         "pct_assessed": round(100 * r[2] / r[1], 1) if r[1] else None})
    return pd.DataFrame(rows)


def tableS2_tier_agreement(cfg, con, dbs):
    if "mimic" not in dbs or not (_has(cfg, "mimic", "sepsis3_tier_a") and _has(cfg, "mimic", "sepsis3_tier_b")):
        return None
    df = con.execute(f"""
        SELECT c.stay_id, coalesce(a.sepsis3, FALSE) AS a, coalesce(b.sepsis3, FALSE) AS b,
               (a.stay_id IS NOT NULL AND NOT a.assessed) AS a_unassessed
        FROM {_cohort(cfg, 'mimic')} c
        LEFT JOIN {pq(cfg.parquet('mimic', 'sepsis3_tier_a'))} a USING (stay_id)
        LEFT JOIN {pq(cfg.parquet('mimic', 'sepsis3_tier_b'))} b USING (stay_id)""").df()
    out = []
    for label, d in [("all stays", df), ("assessable under both", df[~df.a_unassessed])]:
        tp, fn_ = int((d.a & d.b).sum()), int((d.a & ~d.b).sum())
        fp, tn = int((~d.a & d.b).sum()), int((~d.a & ~d.b).sum())
        n = tp + fn_ + fp + tn
        po = (tp + tn) / n
        pe = ((tp + fn_) * (tp + fp) + (fp + tn) * (fn_ + tn)) / n ** 2
        out.append({"population": label, "n": n, "A+B+": tp, "A+B-": fn_, "A-B+": fp, "A-B-": tn,
                    "agreement_pct": round(100 * po, 1), "cohens_kappa": round((po - pe) / (1 - pe), 3),
                    "tierB_includes_tierA_pct": round(100 * tp / (tp + fn_), 1) if tp + fn_ else None,
                    "unassessed_tierA_but_tierB_pos": int((df.a_unassessed & df.b).sum())})
    return pd.DataFrame(out)


def tableS3_aki(cfg, con, dbs):
    if "mimic" not in dbs or not _has(cfg, "mimic", "aki_kdigo"):
        return None
    f = pq(cfg.parquet("mimic", "aki_kdigo"))
    n = con.execute(f"SELECT count(*) FROM {f}").fetchone()[0]
    cohort_n = con.execute(f"SELECT count(*) FROM {_cohort(cfg, 'mimic')}").fetchone()[0]
    df = con.execute(f"""
        SELECT CASE WHEN category = 'aki' THEN 'Stage ' || aki_stage_max ELSE category END AS row, count(*) AS n
        FROM {f} GROUP BY 1 ORDER BY 1""").df()
    any_aki = int(df[df.row.str.startswith("Stage")].n.sum())
    df = pd.concat([df, pd.DataFrame([{"row": "Any AKI (stages 1-3)", "n": any_aki},
                                      {"row": "Total in AKI derivation frame", "n": n},
                                      {"row": "Not in AKI derivation frame", "n": cohort_n - n}])])
    df["pct_of_frame"] = (100 * df.n / n).round(1)
    after = con.execute(f"SELECT 100 * avg(reference_after_first_aki::INT) FROM {f} WHERE creat_stage >= 1").fetchone()[0]
    df["reference_after_first_creatinine_aki_pct"] = round(after, 1)
    return df


def plausibility_screen(cfg, con, dbs):
    r = ranges()
    rows = []
    for db in dbs:
        for p in sorted(cfg.out(db).glob("*.parquet")):
            c = p.stem
            if c not in r:
                continue
            cols = [x[0] for x in con.execute(f"DESCRIBE SELECT * FROM {pq(p)}").fetchall()]
            if "value" not in cols:
                continue
            lo, hi = r[c]
            n, k = con.execute(f"SELECT count(value), count(value) FILTER (WHERE value BETWEEN {lo} AND {hi}) "
                               f"FROM {pq(p)}").fetchone()
            if n == 0:
                continue
            med = con.execute(f"SELECT median(value) FROM {pq(p)}").fetchone()[0]
            rows.append({"database": LABEL[db], "concept": c, "range_low": lo, "range_high": hi, "n_values": n,
                         "pct_in_range": round(100 * k / n, 1), "median": med, "flag": k / n < 0.90})
    return pd.DataFrame(rows)


def coverage_matrix(cfg, con, dbs):
    rows = []
    for db in dbs:
        n = con.execute(f"SELECT count(*) FROM {_cohort(cfg, db)}").fetchone()[0]
        for p in sorted(cfg.out(db).glob("*.parquet")):
            cols = [x[0] for x in con.execute(f"DESCRIBE SELECT * FROM {pq(p)}").fetchall()]
            if "stay_id" not in cols or p.stem == "cohort":
                continue
            k = con.execute(f"SELECT count(DISTINCT stay_id) FROM {pq(p)}").fetchone()[0]
            rows.append({"database": LABEL[db], "file": p.stem, "stays": k, "pct_of_cohort": round(100 * k / n, 1)})
    df = pd.DataFrame(rows)
    return df.pivot(index="file", columns="database", values="pct_of_cohort").reset_index() if len(df) else df


def physiology_quantiles(cfg, con, dbs):
    rows = []
    r = ranges()
    for db in dbs:
        for c in FIG3_VARS:
            if not _has(cfg, db, c):
                continue
            lo, hi = r.get(c, (-1e9, 1e9))
            q = con.execute(f"""SELECT count(*), quantile_cont(value, [0.05, 0.25, 0.5, 0.75, 0.95])
                                FROM {pq(cfg.parquet(db, c))} WHERE value BETWEEN {lo} AND {hi}""").fetchone()
            if q[0]:
                rows.append({"database": LABEL[db], "variable": c, "n": q[0],
                             **{f"p{int(k * 100)}": v for k, v in zip([0.05, 0.25, 0.5, 0.75, 0.95], q[1])}})
    return pd.DataFrame(rows)


CHECKS = {
    "table1_cohorts": table1_cohorts,
    "table2_store": table2_store,
    "table3_sofa_bands": table3_sofa_bands,
    "table4_sepsis": table4_sepsis,
    "tableS2_tier_agreement": tableS2_tier_agreement,
    "tableS3_aki": tableS3_aki,
    "figS1_gcs_sensitivity": figS1_gcs_sensitivity,
    "plausibility_screen": plausibility_screen,
    "coverage_matrix": coverage_matrix,
    "physiology_quantiles": physiology_quantiles,
}


def manifest(cfg, dbs):
    import duckdb
    out = {}
    for db in dbs:
        files = {}
        for p in sorted(Path(cfg.out(db)).glob("*.parquet")):
            try:
                n = duckdb.sql(f"SELECT count(*) FROM {pq(p)}").fetchone()[0]
            except Exception:
                n = None
            files[p.name] = {"rows": n, "bytes": p.stat().st_size}
        out[db] = files
    return out
