"""Norepinephrine-equivalent (NEE) exposure.

NEE (mcg/kg/min) = norepinephrine + epinephrine + dopamine/100 + phenylephrine/10
                   + 2.5 x vasopressin (U/min) + 10 x angiotensin II (mcg/kg/min)
(Goradia et al., J Crit Care 2021). Dobutamine and milrinone are excluded.

Each infusion record is normalised to its canonical dose unit. Two hourly samplings
are available (config `nee_sampling`):

  interval  (default) each record is expanded to every hourly bin it overlaps and the
            maximum rate per drug and hour is summed across drugs.
  event     total NEE (all concurrently running infusions) is evaluated at every
            infusion start/stop; `nee_max` for an hour is the maximum over change points
            in that hour, so hours of an unchanged infusion carry no NEE value.

Note: the store evaluated in the manuscript sampled NEE at change points and summed
only the records starting at that instant, which under-counts overlapping infusions
(e.g. a vasopressin change while norepinephrine continues). Both modes here sum all
concurrent infusions. Where a source provides exposure without a
reconstructable dose (e.g. HiRID dopamine/phenylephrine), only the binary
`any_vasopressor` flag is set. Dobutamine adds nothing to NEE; any running dobutamine sets
`any_dobutamine` (cardiovascular SOFA 2) and does not count as a vasopressor.
"""
from ..db import write
from .common import concept

FACTORS = {"norepinephrine": 1.0, "epinephrine": 1.0, "dopamine": 0.01, "phenylephrine": 0.1,
           "vasopressin": 2.5, "angiotensin_ii": 10.0}
DOSE_UNIT = {"vasopressin": "U/min"}  # everything else mcg/kg/min


def weight_sql(cfg, db):
    w = concept(cfg, db, "admission_weight_kg")
    if not w:
        return "(SELECT CAST(NULL AS BIGINT) stay_id, CAST(NULL AS DOUBLE) wt WHERE FALSE)"
    return f"(SELECT stay_id, median(value) AS wt FROM {w} WHERE value BETWEEN 25 AND 300 GROUP BY 1)"


def normalised(drug: str) -> str:
    """SQL expression converting (rate, rate_unit, wt) to the canonical dose unit."""
    u = "lower(replace(coalesce(rate_unit, ''), ' ', ''))"
    if drug == "vasopressin":
        return f"""CASE WHEN {u} LIKE '%/min%' AND {u} NOT LIKE '%/kg%' THEN rate
                        WHEN {u} LIKE '%/h%' THEN rate / 60.0
                        WHEN {u} LIKE 'milliunit%/kg/min' OR {u} LIKE 'mu/kg/min' THEN rate * wt / 1000.0
                        ELSE NULL END"""
    if drug == "angiotensin_ii":
        return f"""CASE WHEN {u} LIKE 'ng/kg/min' THEN rate / 1000.0
                        WHEN {u} LIKE 'mcg/kg/min' THEN rate
                        WHEN {u} LIKE 'ng/min' THEN rate / 1000.0 / wt ELSE NULL END"""
    return f"""CASE WHEN {u} IN ('mcg/kg/min', 'µg/kg/min', 'ug/kg/min') THEN rate
                    WHEN {u} = 'mg/kg/min' THEN rate * 1000
                    WHEN {u} IN ('mcg/kg/hr', 'mcg/kg/hour', 'µg/kg/h', 'ug/kg/hr') THEN rate / 60.0
                    WHEN {u} IN ('mcg/min', 'µg/min', 'ug/min') THEN rate / wt
                    WHEN {u} IN ('mcg/hr', 'mcg/hour', 'µg/h', 'ug/hr') THEN rate / 60.0 / wt
                    WHEN {u} IN ('mg/hr', 'mg/hour', 'mg/h') THEN rate * 1000 / 60.0 / wt
                    WHEN {u} = 'mg/min' THEN rate * 1000 / wt
                    ELSE NULL END"""


def build(cfg, con, db):
    grid = concept(cfg, db, "hourly_grid")
    parts = []
    # dobutamine contributes no NEE but is flagged for cardiovascular SOFA 2
    for drug, k in {**FACTORS, "dobutamine": 0.0}.items():
        rel = concept(cfg, db, drug)
        if not rel:
            continue
        parts.append(f"""
        SELECT i.stay_id, '{drug}' AS drug, i.t_start, i.t_end,
               {k} * ({normalised(drug) if k else 'rate'}) AS nee_part, coalesce(rate > 0, TRUE) AS active
        FROM (SELECT r.*, coalesce(r.weight_kg, w.wt) AS wt FROM {rel} r LEFT JOIN {weight_sql(cfg, db)} w USING (stay_id)) i
        WHERE t_start IS NOT NULL AND t_end IS NOT NULL AND t_end > t_start AND t_end > 0""")
    if not parts or not grid:
        return 0
    union = " UNION ALL ".join(parts)
    if getattr(cfg, "nee_sampling", "interval") == "event":
        sql = f"""
    WITH iv AS ({union}),
    cp AS (SELECT DISTINCT stay_id, t FROM (SELECT stay_id, t_start AS t FROM iv UNION ALL SELECT stay_id, t_end FROM iv)),
    per_drug AS (
        SELECT cp.stay_id, cp.t, iv.drug, max(iv.nee_part) AS d,
               bool_or(iv.active AND iv.drug <> 'dobutamine') AS active,
               bool_or(iv.active AND iv.drug = 'dobutamine') AS dobu
        FROM cp LEFT JOIN iv ON iv.stay_id = cp.stay_id AND cp.t >= iv.t_start AND cp.t < iv.t_end
        GROUP BY ALL
    ),
    ev AS (SELECT stay_id, t, round(coalesce(sum(d ORDER BY drug, d) FILTER (WHERE drug <> 'dobutamine'), 0), 6) AS nee,
                  coalesce(bool_or(active), FALSE) AS active, coalesce(bool_or(dobu), FALSE) AS dobu
           FROM per_drug GROUP BY ALL)
    SELECT g.stay_id, g.hour_offset, max(ev.nee) AS nee_max, bool_or(ev.active) AS any_vasopressor,
           bool_or(ev.dobu) AS any_dobutamine
    FROM ev JOIN {grid} g ON g.stay_id = ev.stay_id AND g.hour_offset = CAST(floor(ev.t) AS BIGINT)
    GROUP BY ALL"""
        return write(con, sql, cfg.parquet(db, "hourly_nee"), f"{db}/hourly_nee")
    sql = f"""
    WITH iv AS ({union}),
    hrs AS (
        SELECT stay_id, drug, nee_part, active,
               unnest(range(CAST(greatest(floor(t_start), 0) AS BIGINT), CAST(ceil(t_end) AS BIGINT))) AS hour_offset
        FROM iv
    ),
    per_drug AS (
        SELECT stay_id, hour_offset, drug, max(nee_part) AS d, bool_or(active) AS active FROM hrs GROUP BY ALL
    )
    SELECT g.stay_id, g.hour_offset, round(coalesce(sum(p.d ORDER BY p.drug, p.d) FILTER (WHERE p.drug <> 'dobutamine'), 0), 6) AS nee_max,
           coalesce(bool_or(p.active) FILTER (WHERE p.drug <> 'dobutamine'), FALSE) AS any_vasopressor,
           coalesce(bool_or(p.active) FILTER (WHERE p.drug = 'dobutamine'), FALSE) AS any_dobutamine
    FROM per_drug p JOIN {grid} g USING (stay_id, hour_offset)
    GROUP BY ALL"""
    return write(con, sql, cfg.parquet(db, "hourly_nee"), f"{db}/hourly_nee")
