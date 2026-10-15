"""Hourly aggregates on the stay grid (inputs to SOFA, qSOFA and APACHE II).

Values outside the curated plausibility range are excluded here (they are retained in
the concept store). MAP and SBP use the invasive value when one exists in the hour,
otherwise the non-invasive value.
"""
from ..db import write_chunked
from .common import RANGES, concept, in_range

# column -> (concept, aggregate, range key)
SIMPLE = {
    "hr_max": ("heart_rate", "max", None), "hr_min": ("heart_rate", "min", None),
    "rr_max": ("respiratory_rate", "max", None), "spo2_min": ("spo2", "min", None),
    "temp_max": ("temperature_c", "max", None), "temp_min": ("temperature_c", "min", None),
    "gcs_eye_min": ("gcs_eye", "min", None), "gcs_verbal_min": ("gcs_verbal", "min", None),
    "gcs_motor_min": ("gcs_motor", "min", None),
    "lactate_max": ("lactate", "max", None), "creat_max": ("creatinine", "max", None),
    "bili_max": ("bilirubin_total", "max", None), "plt_min": ("platelet_count", "min", None),
    "wbc_max": ("wbc", "max", None), "wbc_min": ("wbc", "min", None),
    "na_max": ("sodium", "max", None), "na_min": ("sodium", "min", None),
    "k_max": ("potassium", "max", None), "k_min": ("potassium", "min", None),
    "hgb_min": ("hemoglobin", "min", None), "hct_min": ("hematocrit", "min", None),
    "ph_min": ("ph_arterial", "min", None), "ph_max": ("ph_arterial", "max", None),
    "uo_ml": ("urine_output", "sum", None),
    # two-sided APACHE II scoring
    "rr_min": ("respiratory_rate", "min", None), "hct_max": ("hematocrit", "max", None),
    "creat_min": ("creatinine", "min", None),
}

# Additional concept files pooled into a column where a source charts the same measurement
# in two places (eICU: temperature in vitalPeriodic and nurseCharting).
SUPPLEMENTARY = {"temperature_c": ["temperature_c_nurse"]}

# Ventilation signal: an hour with a charted set FiO2 or set PEEP (ventilator settings).
VENT_SIGNALS = ["fio2_set", "peep_set"]


def vent_hours(cfg, db) -> str:
    parts = []
    for c in VENT_SIGNALS:
        rel = concept(cfg, db, c)
        if rel:
            parts.append(f"SELECT stay_id, CAST(floor(t_hours) AS BIGINT) AS hour_offset FROM {rel} "
                         f"WHERE t_hours >= 0 AND value IS NOT NULL")
    if not parts:
        return "(SELECT CAST(NULL AS BIGINT) stay_id, CAST(NULL AS BIGINT) hour_offset WHERE FALSE)"
    return "(SELECT DISTINCT stay_id, hour_offset FROM (" + " UNION ALL ".join(parts) + "))"


def build(cfg, con, db):
    """One long-format union, one grouped pivot, one join to the grid, processed in stay chunks."""
    return write_chunked(con, lambda k, n: _sql(cfg, con, db, k, n), cfg.parquet(db, "hourly_values"),
                         cfg.chunks(db), f"{db}/hourly_values")


def _sql(cfg, con, db, k, n):
    part = f"stay_id % {n} = {k}"
    grid = concept(cfg, db, "hourly_grid")
    needed = {c for c, _, _ in SIMPLE.values()} | {"map_invasive", "map_noninvasive", "sbp_invasive", "sbp_noninvasive"}
    parts = []
    for c, src in sorted((c, s) for c in needed for s in [c, *SUPPLEMENTARY.get(c, [])]):
        rel = concept(cfg, db, src)
        if not rel:
            continue
        rk = "map" if c.startswith("map_") else "sbp" if c.startswith("sbp_") else c
        rng = f"AND {in_range('value', rk)}" if rk in RANGES else ""
        parts.append(f"SELECT stay_id, CAST(floor(t_hours) AS BIGINT) AS hour_offset, '{c}' AS c, value AS v "
                     f"FROM {rel} WHERE {part} AND t_hours >= 0 AND value IS NOT NULL {rng}")
    verbal = concept(cfg, db, "gcs_verbal")
    has_intub = bool(verbal) and "gcs_intubated" in [
        r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {verbal}").fetchall()]
    if has_intub:  # hours with an intubated ("not assessable") verbal response
        parts.append(f"SELECT stay_id, CAST(floor(t_hours) AS BIGINT), 'gcs_intubated', 1.0 FROM {verbal} "
                     f"WHERE {part} AND t_hours >= 0 AND gcs_intubated")
    pf = concept(cfg, db, "pf_ratio")
    if pf:
        parts.append(f"SELECT stay_id, CAST(floor(t_hours) AS BIGINT), 'pf_ratio', pf_ratio FROM {pf} WHERE {part} AND t_hours >= 0")
    aggs = [(f"round(sum(v ORDER BY v) FILTER (WHERE c = '{c}'), 6) AS {col}" if fn == "sum" else f"{fn}(v) FILTER (WHERE c = '{c}') AS {col}")
            for col, (c, fn, _) in SIMPLE.items()]  # float sums rounded to 6 dp: summation order is not fixed
    aggs += [f"{fn}(v) FILTER (WHERE c = '{c}') AS {c}_{fn}" for c, fn in
             [("map_invasive", "min"), ("map_noninvasive", "min"), ("sbp_invasive", "min"), ("sbp_noninvasive", "min"),
              ("map_invasive", "max"), ("map_noninvasive", "max")]]
    aggs.append("min(v) FILTER (WHERE c = 'pf_ratio') AS pf_min")
    aggs.append("CAST(max(v) FILTER (WHERE c = 'gcs_intubated') AS INT) AS gcs_intubated")
    long = " UNION ALL ".join(parts)
    hv = f"(SELECT stay_id, hour_offset, {', '.join(aggs)} FROM ({long}) GROUP BY ALL)"
    nee = concept(cfg, db, "hourly_nee")
    nee_join = f"LEFT JOIN {nee} ne USING (stay_id, hour_offset)" if nee else ""
    nee_cols = ("ne.nee_max, coalesce(ne.any_vasopressor, FALSE) AS any_vasopressor, "
                "CAST(coalesce(ne.any_dobutamine, FALSE) AS INT) AS dobutamine" if nee
                else "CAST(NULL AS DOUBLE) AS nee_max, FALSE AS any_vasopressor, 0 AS dobutamine")
    cols = ", ".join(f"h.{col}" for col in SIMPLE)
    return f"""
    SELECT g.stay_id, g.hour_offset, {cols},
           coalesce(h.map_invasive_min, h.map_noninvasive_min) AS map_min,
           coalesce(h.map_invasive_max, h.map_noninvasive_max) AS map_max,
           coalesce(h.sbp_invasive_min, h.sbp_noninvasive_min) AS sbp_min,
           h.pf_min, coalesce(h.gcs_intubated, 0) AS gcs_intubated, {nee_cols},
           CASE WHEN mv.stay_id IS NOT NULL THEN 1 ELSE 0 END AS mech_vent_signal
    FROM (SELECT * FROM {grid} WHERE {part}) g
    LEFT JOIN {hv} h USING (stay_id, hour_offset)
    {nee_join}
    LEFT JOIN {vent_hours(cfg, db)} mv USING (stay_id, hour_offset)"""
