"""Modified KDIGO acute kidney injury (hourly), reported for MIMIC-IV only.

Creatinine criterion (hour h, current value = last creatinine at or before h, including
pre-ICU values from the same hospital admission):
  reference  minimum creatinine across the hospital admission (may be observed after h,
             so the phenotype is retrospective)
  stage 1    current >= 1.5 x reference, or current >= 0.3 mg/dL above the 48-h minimum
  stage 2    current >= 2 x reference
  stage 3    current >= 3 x reference, or current >= 4.0 mg/dL
The KDIGO 7-day relative-change window and the RRT stage-3 criterion are not implemented.

Urine-output criterion (weight-normalised, trailing windows; contributes to stages 2-3 only):
  stage 2    < 0.5 mL/kg/h over 12 h
  stage 3    < 0.3 mL/kg/h over 24 h, or anuria (0 mL) over 12 h
  (stage 1   < 0.5 mL/kg/h over 6 h is computed but not counted)
A window is assessable (complete) only when urine output is charted in every hour of the
window and a valid admission weight (25-300 kg) exists.

Frame: stays with at least one creatinine value at or before the last grid hour.
"""
from ..db import write, write_chunked
from .common import concept


def _sql(cfg, db, k, n):
    grid, cr, uo, wt = (concept(cfg, db, c) for c in ("hourly_grid", "creatinine", "urine_output", "admission_weight_kg"))
    part = f"stay_id % {n} = {k}"
    uo_part = f"""
        u AS (SELECT stay_id, CAST(floor(t_hours) AS BIGINT) AS hour_offset, round(sum(value ORDER BY value), 6) AS uo, count(*) AS nrec
              FROM {uo} WHERE {part} AND t_hours >= 0 AND value BETWEEN 0 AND 5000 GROUP BY ALL),""" if uo else """
        u AS (SELECT CAST(NULL AS BIGINT) stay_id, CAST(NULL AS BIGINT) hour_offset, CAST(NULL AS DOUBLE) uo,
                     CAST(NULL AS BIGINT) nrec WHERE FALSE),"""
    wt_part = (f"w AS (SELECT stay_id, median(value) AS wt FROM {wt} WHERE {part} AND value BETWEEN 25 AND 300 GROUP BY 1),"
               if wt else "w AS (SELECT CAST(NULL AS BIGINT) stay_id, CAST(NULL AS DOUBLE) wt WHERE FALSE),")
    return f"""
    WITH g AS (SELECT stay_id, hour_offset FROM {grid} WHERE {part}),
    c AS (SELECT stay_id, t_hours, value FROM {cr} WHERE {part} AND value BETWEEN 0.1 AND 30),
    ref AS (SELECT stay_id, min(value) AS ref, arg_min(t_hours, [value, t_hours]) AS ref_t FROM c GROUP BY 1),
    ch AS (SELECT stay_id, CAST(greatest(floor(t_hours), -100000) AS BIGINT) AS hour_offset, max(value) AS cmax
           FROM c GROUP BY ALL),
    gc AS (
        SELECT g.stay_id, g.hour_offset, ch.cmax FROM g LEFT JOIN ch USING (stay_id, hour_offset)
        UNION ALL
        SELECT ch.stay_id, -1 AS hour_offset, arg_max(ch.cmax, ch.hour_offset) AS cmax FROM ch WHERE ch.hour_offset < 0 GROUP BY 1
    ),
    cr AS (
        SELECT stay_id, hour_offset,
               last_value(cmax IGNORE NULLS) OVER (PARTITION BY stay_id ORDER BY hour_offset
                   ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS cr_now,
               min(cmax) OVER (PARTITION BY stay_id ORDER BY hour_offset RANGE BETWEEN 47 PRECEDING AND CURRENT ROW) AS cr_min48
        FROM gc
    ),
    {uo_part}
    {wt_part}
    gu AS (
        SELECT g.stay_id, g.hour_offset, coalesce(u.uo, 0) AS uo, coalesce(u.nrec, 0) AS nrec FROM g LEFT JOIN u USING (stay_id, hour_offset)
    ),
    uw AS (
        SELECT stay_id, hour_offset,
          round(sum(uo) OVER w6, 6) AS uo6, count(CASE WHEN nrec > 0 THEN 1 END) OVER w6 AS f6,
          round(sum(uo) OVER w12, 6) AS uo12, count(CASE WHEN nrec > 0 THEN 1 END) OVER w12 AS f12,
          round(sum(uo) OVER w24, 6) AS uo24, count(CASE WHEN nrec > 0 THEN 1 END) OVER w24 AS f24
        FROM gu
        WINDOW w6 AS (PARTITION BY stay_id ORDER BY hour_offset RANGE BETWEEN 5 PRECEDING AND CURRENT ROW),
               w12 AS (PARTITION BY stay_id ORDER BY hour_offset RANGE BETWEEN 11 PRECEDING AND CURRENT ROW),
               w24 AS (PARTITION BY stay_id ORDER BY hour_offset RANGE BETWEEN 23 PRECEDING AND CURRENT ROW)
    ),
    x AS (
        SELECT g.stay_id, g.hour_offset, cr.cr_now, cr.cr_min48, ref.ref, ref.ref_t, w.wt,
               uw.uo6, uw.uo12, uw.uo24,
               CASE WHEN w.wt IS NOT NULL AND uw.f6 = 6 THEN uw.uo6 / w.wt / 6 END AS rate6,
               CASE WHEN w.wt IS NOT NULL AND uw.f12 = 12 THEN uw.uo12 / w.wt / 12 END AS rate12,
               CASE WHEN w.wt IS NOT NULL AND uw.f24 = 24 THEN uw.uo24 / w.wt / 24 END AS rate24
        FROM g
        JOIN cr USING (stay_id, hour_offset)
        LEFT JOIN ref USING (stay_id)
        LEFT JOIN w USING (stay_id)
        LEFT JOIN uw USING (stay_id, hour_offset)
    )
    SELECT stay_id, hour_offset, cr_now AS creat_current, ref AS creat_reference, ref_t AS creat_reference_t_hours,
           cr_min48 AS creat_min_48h, rate6, rate12, rate24,
           CASE WHEN cr_now IS NULL THEN NULL
                WHEN cr_now >= 3 * ref OR cr_now >= 4.0 THEN 3
                WHEN cr_now >= 2 * ref THEN 2
                WHEN cr_now >= 1.5 * ref OR cr_now - cr_min48 >= 0.3 THEN 1 ELSE 0 END AS aki_creat_stage,
           CASE WHEN rate24 < 0.3 OR (rate12 IS NOT NULL AND uo12 = 0) THEN 3
                WHEN rate12 < 0.5 THEN 2
                WHEN rate6 < 0.5 THEN 1
                WHEN rate6 IS NOT NULL OR rate12 IS NOT NULL OR rate24 IS NOT NULL THEN 0 END AS aki_uo_stage
    FROM x
    WHERE cr_now IS NOT NULL"""


def build(cfg, con, db):
    if not all(concept(cfg, db, c) for c in ("hourly_grid", "creatinine")):
        return 0
    n = write_chunked(con, lambda k, m: _sql(cfg, db, k, m), cfg.parquet(db, "aki_kdigo_hourly"), cfg.chunks(db),
                      f"{db}/aki_kdigo_hourly")
    h = concept(cfg, db, "aki_kdigo_hourly")
    sql = f"""
    WITH s AS (
        SELECT stay_id, max(aki_creat_stage) AS creat_stage, max(aki_uo_stage) AS uo_stage,
               max(CASE WHEN aki_uo_stage >= 2 THEN aki_uo_stage END) AS uo_stage_counted,
               min(hour_offset) FILTER (WHERE aki_creat_stage >= 1) AS first_creat_aki_h,
               any_value(creat_reference_t_hours) AS reference_t_hours
        FROM {h} GROUP BY 1
    )
    SELECT stay_id, creat_stage, uo_stage,
           greatest(creat_stage, coalesce(uo_stage_counted, 0)) AS aki_stage_max,
           CASE WHEN greatest(creat_stage, coalesce(uo_stage_counted, 0)) >= 1 THEN 'aki'
                WHEN uo_stage = 1 THEN 'uo_stage1_only'
                WHEN uo_stage = 0 THEN 'no_aki_assessable'
                ELSE 'no_creat_aki_uo_unknown' END AS category,
           first_creat_aki_h, reference_t_hours,
           reference_t_hours > first_creat_aki_h AS reference_after_first_aki
    FROM s"""
    write(con, sql, cfg.parquet(db, "aki_kdigo"), f"{db}/aki_kdigo")
    return n
