"""Ventilator-free days at day 28 (VFD28).

VFD28 = 28 - days of invasive mechanical ventilation within the first 28 days after ICU
admission; patients who die within 28 days are assigned 0 (Schoenfeld & Bernard 2002;
Yehya 2019). Ventilated hours are the union of charted invasive-ventilation episodes and
hours with ventilator settings charted (set FiO2 or set PEEP), counted once per hour.
Death uses the most complete death time the source provides (see cohort.death_h).
"""
from ..cohort import load as cohort
from ..db import write
from .common import concept

HORIZON_H = 28 * 24


def build(cfg, con, db):
    parts = []
    ep = concept(cfg, db, "invasive_vent_episode")
    if ep:
        parts.append(f"""SELECT stay_id, unnest(range(CAST(greatest(floor(t_start), 0) AS BIGINT),
                                                     CAST(least(ceil(t_end), {HORIZON_H}) AS BIGINT))) AS h
                         FROM {ep} WHERE t_start IS NOT NULL AND t_end > t_start""")
    for c in ("fio2_set", "peep_set"):
        rel = concept(cfg, db, c)
        if rel:
            parts.append(f"SELECT stay_id, CAST(floor(t_hours) AS BIGINT) AS h FROM {rel} "
                         f"WHERE t_hours >= 0 AND t_hours < {HORIZON_H} AND value IS NOT NULL")
    vent = ("(SELECT stay_id, count(DISTINCT h) AS vent_hours FROM (" + " UNION ALL ".join(parts) + ") GROUP BY 1)"
            if parts else "(SELECT CAST(NULL AS BIGINT) stay_id, 0 AS vent_hours WHERE FALSE)")
    sql = f"""
    SELECT c.stay_id, coalesce(v.vent_hours, 0) AS vent_hours, coalesce(v.vent_hours, 0) / 24.0 AS vent_days,
           (c.death_h IS NOT NULL AND c.death_h <= {HORIZON_H})::INT AS died_within_28d,
           CASE WHEN c.death_h IS NOT NULL AND c.death_h <= {HORIZON_H} THEN 0
                ELSE greatest(0, 28 - coalesce(v.vent_hours, 0) / 24.0) END AS vfd28
    FROM {cohort(cfg, con, db)} c LEFT JOIN {vent} v USING (stay_id)"""
    return write(con, sql, cfg.parquet(db, "vfd28"), f"{db}/vfd28")
