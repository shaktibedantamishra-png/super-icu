"""Source-table adapters for HiRID 1.1.1 (raw_stage observation and pharma parquet parts).

The raw stage (712 variables) is used instead of the merged stage (18 variables curated for
the circulatory-failure benchmark).
"""
from __future__ import annotations

from ..cohort import hirid_observation_glob, hirid_pharma_glob
from ..db import pq


def _cohort(cfg):
    return pq(cfg.parquet("hirid", "cohort"))


def _in_int(ids):
    return ", ".join(str(int(i)) for i in ids)


def _t(col):
    return f"(epoch({col}) - epoch(c.icu_intime)) / 3600.0"


def observation(cfg, con, ids):
    glob = hirid_observation_glob(cfg.source("hirid"))
    return f"""
    SELECT CAST(o.patientid AS BIGINT) AS stay_id, {_t('o.datetime')} AS t_hours,
           CAST(o.value AS DOUBLE) AS value, o.stringvalue AS value_str, CAST(NULL AS VARCHAR) AS unit_raw,
           CAST(o.variableid AS VARCHAR) AS source_id, o.datetime AS charttime, o.status
    FROM read_parquet({glob}) o JOIN {_cohort(cfg)} c ON c.stay_id = o.patientid
    WHERE o.variableid IN ({_in_int(ids)})"""


def observation_urine(cfg, con, ids):
    """Urine volume (mL) from cumulative urine variable 30005110. Every 'Hourly urine volume' (10020000)
    record coincides with a 30005110 record and equals its increment divided by elapsed time, so 10020000
    is a derived rate. value = increase of the cumulative series since the previous record of the stay;
    when the series resets (value below the previous one) the new value is taken as the increment; the
    first record of a stay contributes its own value. Duplicate timestamps keep the highest value."""
    glob = hirid_observation_glob(cfg.source("hirid"))
    return f"""
    WITH o AS (
        SELECT CAST(o.patientid AS BIGINT) AS stay_id, o.datetime AS charttime, max(CAST(o.value AS DOUBLE)) AS cum,
               CAST(min(o.variableid) AS VARCHAR) AS source_id
        FROM read_parquet({glob}) o JOIN {_cohort(cfg)} c ON c.stay_id = o.patientid
        WHERE o.variableid IN ({_in_int(ids)}) AND o.value IS NOT NULL
        GROUP BY 1, 2
    ), d AS (
        SELECT *, lag(cum) OVER (PARTITION BY stay_id ORDER BY charttime) AS prev FROM o
    )
    SELECT d.stay_id, {_t('d.charttime')} AS t_hours,
           CASE WHEN prev IS NULL OR cum < prev THEN cum ELSE cum - prev END AS value,
           CAST(NULL AS VARCHAR) AS value_str, 'mL' AS unit_raw, source_id, charttime, cum AS cumulative_ml
    FROM d JOIN {_cohort(cfg)} c ON c.stay_id = d.stay_id"""


def pharma_rate(cfg, con, ids):
    """Infusions: HiRID records the dose given since the previous record of the same infusion.
    Records with the same timestamp are ordered by entry time, status and dose so that reruns are identical.
    Each record becomes an interval [previous record, this record) with rate = dose / minutes
    (unit per minute, e.g. µg/min or U/min). Single-record administrations (boluses) have no rate."""
    glob = hirid_pharma_glob(cfg.source("hirid"))
    return f"""
    WITH p AS (
        SELECT CAST(patientid AS BIGINT) AS stay_id, pharmaid, infusionid, givenat, CAST(givendose AS DOUBLE) AS dose,
               doseunit, route, recordstatus,
               lag(givenat) OVER (PARTITION BY patientid, infusionid
                                   ORDER BY givenat, enteredentryat, recordstatus, givendose) AS prev_at
        FROM read_parquet({glob})
        WHERE pharmaid IN ({_in_int(ids)})
    )
    SELECT p.stay_id, {_t('p.prev_at')} AS t_start, {_t('p.givenat')} AS t_end,
           p.dose / (epoch(p.givenat) - epoch(p.prev_at)) * 60.0 AS rate,
           p.doseunit || '/min' AS rate_unit, p.dose AS amount, p.doseunit AS amount_unit,
           CAST(NULL AS DOUBLE) AS weight_kg, CAST(p.pharmaid AS VARCHAR) AS source_id,
           CAST(p.recordstatus AS VARCHAR) AS status
    FROM p JOIN {_cohort(cfg)} c USING (stay_id)
    WHERE p.prev_at IS NOT NULL AND p.givenat > p.prev_at"""


def pharma_event(cfg, con, ids):
    glob = hirid_pharma_glob(cfg.source("hirid"))
    return f"""
    SELECT CAST(p.patientid AS BIGINT) AS stay_id, {_t('p.givenat')} AS t_hours,
           CAST(p.pharmaid AS VARCHAR) AS source_id, CAST(p.pharmaid AS VARCHAR) AS value_str,
           CAST(p.givendose AS DOUBLE) AS value, p.doseunit AS unit_raw, p.route
    FROM read_parquet({glob}) p JOIN {_cohort(cfg)} c ON c.stay_id = p.patientid
    WHERE p.pharmaid IN ({_in_int(ids)}) AND coalesce(p.givendose, 0) > 0"""


TABLES = {"observation": observation, "observation_urine": observation_urine,
          "pharma_rate": pharma_rate, "pharma_event": pharma_event}
