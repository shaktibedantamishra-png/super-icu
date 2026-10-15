"""APACHE II (descriptive; reported in the supplement only).

Acute physiology points use the worst value over the first 24 h (hour offsets 0-23) of the
hourly aggregates, scored with Knaus et al. (1985) thresholds; age points are added. Chronic
health points are not derived (0). Oxygenation: when FiO2 >= 0.5 the A-a gradient is
approximated as FiO2 x 713 - PaCO2/0.8 - PaO2 with PaCO2 = 40 mmHg; otherwise PaO2 is scored.
GCS points = 15 - lowest GCS; hours with an intubated verbal response and no assessable verbal
score are imputed GCS 15 and flagged (gcs_imputed), as for neurological SOFA. MAP, respiratory
rate, haematocrit and creatinine are scored at both extremes. Creatinine points are doubled when
KDIGO AKI (creatinine stage >= 1 or urine-output stage >= 2) is present in hours 0-23 (arf), using only data
up to hour 23: the creatinine reference is the lowest value observed up to each hour.
Chronic health points are not derived (0).
"""
from ..cohort import load as cohort
from ..db import write
from .common import concept
from .sofa import sedation_hours


def _pts(expr, rules):
    """rules: list of (condition-with-x, points), evaluated in order."""
    return "CASE " + " ".join(f"WHEN {c.replace('x', expr)} THEN {p}" for c, p in rules) + " ELSE 0 END"


TEMP = [("x >= 41", 4), ("x >= 39", 3), ("x >= 38.5", 1), ("x >= 36", 0), ("x >= 34", 1), ("x >= 32", 2),
        ("x >= 30", 3), ("x < 30", 4)]
MAP = [("x >= 160", 4), ("x >= 130", 3), ("x >= 110", 2), ("x >= 70", 0), ("x >= 50", 2), ("x < 50", 4)]
HR = [("x >= 180", 4), ("x >= 140", 3), ("x >= 110", 2), ("x >= 70", 0), ("x >= 55", 2), ("x >= 40", 3), ("x < 40", 4)]
RR = [("x >= 50", 4), ("x >= 35", 3), ("x >= 25", 1), ("x >= 12", 0), ("x >= 10", 1), ("x >= 6", 2), ("x < 6", 4)]
PH = [("x >= 7.7", 4), ("x >= 7.6", 3), ("x >= 7.5", 1), ("x >= 7.33", 0), ("x >= 7.25", 2), ("x >= 7.15", 3), ("x < 7.15", 4)]
NA = [("x >= 180", 4), ("x >= 160", 3), ("x >= 155", 2), ("x >= 150", 1), ("x >= 130", 0), ("x >= 120", 2),
      ("x >= 111", 3), ("x < 111", 4)]
K = [("x >= 7", 4), ("x >= 6", 3), ("x >= 5.5", 1), ("x >= 3.5", 0), ("x >= 3", 1), ("x >= 2.5", 2), ("x < 2.5", 4)]
CR = [("x >= 3.5", 4), ("x >= 2", 3), ("x >= 1.5", 2), ("x >= 0.6", 0), ("x < 0.6", 2)]
HCT = [("x >= 60", 4), ("x >= 50", 2), ("x >= 46", 1), ("x >= 30", 0), ("x >= 20", 2), ("x < 20", 4)]
WBC = [("x >= 40", 4), ("x >= 20", 2), ("x >= 15", 1), ("x >= 3", 0), ("x >= 1", 2), ("x < 1", 4)]
AGE = [("x >= 75", 6), ("x >= 65", 5), ("x >= 55", 3), ("x >= 45", 2), ("x < 45", 0)]


IMP = "(coalesce(gcs_intubated, 0) = 1 AND gcs_verbal_min IS NULL)"  # same rule as sofa._imp


def apache_sql(cfg, con, db, gcs_mode: str = "observed") -> str:
    """gcs_mode='sedation15': GCS 15 during hours with an active sedative infusion or invasive
    ventilation (same rule as the SOFA sensitivity analysis, sofa.sedation_hours)."""
    hv, pf = concept(cfg, db, "hourly_values"), concept(cfg, db, "pf_ratio")
    oxy = "0"
    if pf:
        oxy = f"""(SELECT stay_id, max(CASE WHEN fio2 >= 0.5 THEN
                        CASE WHEN fio2 * 713 - 50 - pao2 >= 500 THEN 4 WHEN fio2 * 713 - 50 - pao2 >= 350 THEN 3
                             WHEN fio2 * 713 - 50 - pao2 >= 200 THEN 2 ELSE 0 END
                     ELSE CASE WHEN pao2 > 70 THEN 0 WHEN pao2 >= 61 THEN 1 WHEN pao2 >= 55 THEN 3 ELSE 4 END END) AS oxy_pts
                   FROM {pf} WHERE t_hours >= 0 AND t_hours < 24 GROUP BY 1)"""
    ak, crt = concept(cfg, db, "aki_kdigo_hourly"), concept(cfg, db, "creatinine")
    # ARF uses data up to the end of hour 23 only: the creatinine reference is the lowest value
    # observed up to each hour (not the admission minimum, which may lie after hour 23).
    arf = (f"""(WITH c AS (SELECT stay_id, t_hours, value FROM {crt} WHERE value BETWEEN 0.1 AND 30 AND t_hours < 24),
                 k AS (SELECT k.stay_id, k.hour_offset, k.creat_current, k.creat_min_48h, k.aki_uo_stage,
                              (SELECT min(c.value) FROM c WHERE c.stay_id = k.stay_id AND c.t_hours < k.hour_offset + 1) AS ref0
                       FROM {ak} k WHERE k.hour_offset BETWEEN 0 AND 23)
               SELECT stay_id, max(CASE WHEN creat_current >= 1.5 * ref0 OR creat_current - creat_min_48h >= 0.3
                                         OR creat_current >= 4.0 OR aki_uo_stage >= 2 THEN 1 ELSE 0 END) AS arf
               FROM k GROUP BY 1)""" if ak and crt
           else "(SELECT NULL::BIGINT stay_id, 0 arf WHERE FALSE)")
    if gcs_mode == "sedation15":
        d = f"""SELECT h.*, (s.stay_id IS NOT NULL OR coalesce(h.mech_vent_signal, 0) = 1) AS sed
                FROM {hv} h LEFT JOIN {sedation_hours(cfg, db)} s USING (stay_id, hour_offset)
                WHERE h.hour_offset BETWEEN 0 AND 23"""
    else:
        d = f"SELECT *, FALSE AS sed FROM {hv} WHERE hour_offset BETWEEN 0 AND 23"
    sql = f"""
    WITH d AS ({d}),
    p AS (
        SELECT stay_id,
          max(greatest({_pts('temp_max', TEMP)}, {_pts('temp_min', TEMP)})) AS temp_pts,
          max(greatest({_pts('map_min', MAP)}, {_pts('map_max', MAP)})) AS map_pts,
          max(greatest({_pts('hr_max', HR)}, {_pts('hr_min', HR)})) AS hr_pts,
          max(greatest({_pts('rr_max', RR)}, {_pts('rr_min', RR)})) AS rr_pts,
          max(greatest({_pts('ph_min', PH)}, {_pts('ph_max', PH)})) AS ph_pts,
          max(greatest({_pts('na_max', NA)}, {_pts('na_min', NA)})) AS na_pts,
          max(greatest({_pts('k_max', K)}, {_pts('k_min', K)})) AS k_pts,
          max(greatest({_pts('creat_max', CR)}, {_pts('creat_min', CR)})) AS creat_raw_pts,
          max(greatest({_pts('hct_min', HCT)}, {_pts('hct_max', HCT)})) AS hct_pts,
          max(greatest({_pts('wbc_max', WBC)}, {_pts('wbc_min', WBC)})) AS wbc_pts,
          15 - min(CASE WHEN {IMP} OR sed THEN 15
                        ELSE gcs_eye_min + gcs_verbal_min + gcs_motor_min END) AS gcs_pts,
          max(CASE WHEN {IMP} THEN 1 ELSE 0 END) AS gcs_imputed
        FROM d GROUP BY 1
    ),
    q AS (
        SELECT p.*, coalesce(a.arf, 0) AS arf, creat_raw_pts * (1 + coalesce(a.arf, 0)) AS creat_pts
        FROM p LEFT JOIN {arf} a USING (stay_id)
    )
    SELECT q.*, coalesce(o.oxy_pts, 0) AS oxy_pts,
           {_pts('c.age', AGE)} AS age_pts, 0 AS chronic_health_pts,
           temp_pts + map_pts + hr_pts + rr_pts + ph_pts + na_pts + k_pts + creat_pts + hct_pts + wbc_pts
             + coalesce(gcs_pts, 0) + coalesce(o.oxy_pts, 0) AS aps,
           temp_pts + map_pts + hr_pts + rr_pts + ph_pts + na_pts + k_pts + creat_pts + hct_pts + wbc_pts
             + coalesce(gcs_pts, 0) + coalesce(o.oxy_pts, 0) + {_pts('c.age', AGE)} AS apache_ii
    FROM q JOIN {cohort(cfg, con, db)} c USING (stay_id)
    LEFT JOIN {oxy if pf else '(SELECT NULL::BIGINT stay_id, 0 oxy_pts WHERE FALSE)'} o USING (stay_id)"""
    return sql


def build(cfg, con, db):
    if not concept(cfg, db, "hourly_values"):
        return 0
    n = write(con, apache_sql(cfg, con, db), cfg.parquet(db, "apache_ii"), f"{db}/apache_ii")
    if db == "mimic":  # MIMIC-IV sensitivity analysis, as for hourly_sofa_gcs15
        write(con, apache_sql(cfg, con, db, "sedation15"), cfg.parquet(db, "apache_ii_gcs15"), f"{db}/apache_ii_gcs15")
    return n
