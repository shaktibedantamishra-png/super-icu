"""Hourly stay grid.

hour_offset h indexes the hour-start bin [h, h+1) from ICU admission, h = 0 .. n-1,
n = min(ceil(ICU LOS in hours), cap). AmsterdamUMCdb, whose times are released on a
relative axis, uses n = min(floor(LOS) + 1, cap). Stays without a discharge time get no grid.
"""
from ..cohort import load as cohort
from ..db import write


def build(cfg, con, db):
    cap = int(cfg.grid_max_hours[db])
    n = "floor(icu_los_h) + 1" if db == "amsterdam" else "ceil(icu_los_h)"
    sql = f"""
    SELECT stay_id, hadm_id, subject_id, CAST(unnest(range(0, CAST(least({n}, {cap}) AS BIGINT))) AS BIGINT) AS hour_offset
    FROM {cohort(cfg, con, db)}
    WHERE icu_los_h IS NOT NULL AND icu_los_h > 0"""
    return write(con, sql, cfg.parquet(db, "hourly_grid"), f"{db}/hourly_grid")
