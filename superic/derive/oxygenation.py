"""PaO2/FiO2 and SpO2/FiO2 ratios, and per-stay hypoxaemia grade.

Each PaO2 (or SpO2) is paired with the most recent FiO2 charted in the preceding
5 hours. FiO2 recorded as a percentage (> 1) is rescaled to a fraction here, so the
ratios are unaffected by the FiO2 unit defect in the concept store. Pairs with FiO2
outside 0.21-1.0 are discarded.

The per-stay grade uses the worst PaO2/FiO2 with Berlin thresholds (<100 severe,
<200 moderate, <300 mild). PEEP, imaging and timing criteria are not applied, so the
grade indexes hypoxaemia severity, not ARDS.
"""
from ..db import write
from .common import concept

FIO2_WINDOW_H = 5


def _fio2(cfg, db):
    rels = [r for r in (concept(cfg, db, "fio2_set"),) if r]
    if not rels:
        return None
    return f"""(SELECT stay_id, t_hours AS ft, CASE WHEN value > 1 THEN value / 100.0 ELSE value END AS fio2
               FROM {rels[0]} WHERE value IS NOT NULL)"""


def _ratio(cfg, con, db, num: str, out: str, lo: float, hi: float):
    rel, f = concept(cfg, db, num), _fio2(cfg, db)
    if not rel or not f:
        return 0
    sql = f"""
    WITH f AS (SELECT stay_id, ft, max(fio2) AS fio2 FROM {f} WHERE fio2 BETWEEN 0.21 AND 1.0 GROUP BY 1, 2),  -- simultaneous FiO2 entries: highest
    n AS (SELECT stay_id, t_hours, value AS {num} FROM {rel} WHERE value BETWEEN {lo} AND {hi})
    SELECT n.stay_id, n.t_hours, n.{num}, f.fio2, n.{num} / f.fio2 AS {out}
    FROM n ASOF JOIN f ON n.stay_id = f.stay_id AND n.t_hours >= f.ft
    WHERE n.t_hours - f.ft < {FIO2_WINDOW_H}"""
    return write(con, sql, cfg.parquet(db, out), f"{db}/{out}")


def build(cfg, con, db):
    _ratio(cfg, con, db, "pao2", "pf_ratio", 20, 700)
    _ratio(cfg, con, db, "spo2", "sf_ratio", 50, 100)
    pf = concept(cfg, db, "pf_ratio")
    if pf:
        sql = f"""
        SELECT stay_id, min(pf_ratio) AS worst_pf, count(*) AS n_measurements,
               CASE WHEN min(pf_ratio) < 100 THEN 'severe' WHEN min(pf_ratio) < 200 THEN 'moderate'
                    WHEN min(pf_ratio) < 300 THEN 'mild' ELSE 'none' END AS oxygenation_grade
        FROM {pf} WHERE t_hours >= 0 GROUP BY 1"""
        write(con, sql, cfg.parquet(db, "oxygenation_grade"), f"{db}/oxygenation_grade")
