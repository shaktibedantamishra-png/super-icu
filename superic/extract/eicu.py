"""Source-table adapters for eICU-CRD 2.0 (times are minute offsets from unit admission)."""
from __future__ import annotations

from ..db import csv, pq
from .antibiotics import abx_filter_sql


def _root(cfg):
    return cfg.source("eicu")


def _cohort(cfg):
    return pq(cfg.parquet("eicu", "cohort"))


def _in(ids):
    return ", ".join("'" + str(i).replace("'", "''") + "'" for i in ids)


def _f(cfg, name):
    return csv(_root(cfg) / f"{name}.csv.gz", all_varchar="true")


def _wide(table, offset_col):
    def fn(cfg, con, ids):
        cols = ", ".join(f'TRY_CAST("{c}" AS DOUBLE) AS "{c}"' for c in ids)
        names = ", ".join(f'"{c}"' for c in ids)
        return f"""
        SELECT u.stay_id, u.off / 60.0 AS t_hours, u.value, CAST(NULL AS VARCHAR) AS value_str,
               CAST(NULL AS VARCHAR) AS unit_raw, u.source_id
        FROM (
            UNPIVOT (SELECT CAST(patientunitstayid AS BIGINT) AS stay_id, CAST({offset_col} AS DOUBLE) AS off, {cols}
                     FROM {_f(cfg, table)}
                     WHERE CAST(patientunitstayid AS BIGINT) IN (SELECT stay_id FROM {_cohort(cfg)}))
            ON {names} INTO NAME source_id VALUE value
        ) u"""
    return fn


def lab(cfg, con, ids):
    return f"""
    SELECT CAST(l.patientunitstayid AS BIGINT) AS stay_id, CAST(l.labresultoffset AS DOUBLE) / 60 AS t_hours,
           TRY_CAST(l.labresult AS DOUBLE) AS value, l.labresulttext AS value_str,
           l.labmeasurenamesystem AS unit_raw, l.labname AS source_id
    FROM {_f(cfg, 'lab')} l
    WHERE l.labname IN ({_in(ids)})
      AND CAST(l.patientunitstayid AS BIGINT) IN (SELECT stay_id FROM {_cohort(cfg)})"""


def nursecharting(cfg, con, ids):
    """ids are 'label|name' pairs of nursingchartcelltypevallabel|nursingchartcelltypevalname."""
    return f"""
    SELECT CAST(n.patientunitstayid AS BIGINT) AS stay_id, CAST(n.nursingchartoffset AS DOUBLE) / 60 AS t_hours,
           TRY_CAST(n.nursingchartvalue AS DOUBLE) AS value, n.nursingchartvalue AS value_str,
           CAST(NULL AS VARCHAR) AS unit_raw,
           n.nursingchartcelltypevallabel || '|' || n.nursingchartcelltypevalname AS source_id
    FROM {_f(cfg, 'nurseCharting')} n
    WHERE n.nursingchartcelltypevallabel || '|' || n.nursingchartcelltypevalname IN ({_in(ids)})
      AND CAST(n.patientunitstayid AS BIGINT) IN (SELECT stay_id FROM {_cohort(cfg)})"""


def respiratorycharting(cfg, con, ids):
    return f"""
    SELECT CAST(r.patientunitstayid AS BIGINT) AS stay_id, CAST(r.respchartoffset AS DOUBLE) / 60 AS t_hours,
           TRY_CAST(replace(r.respchartvalue, '%', '') AS DOUBLE) AS value, r.respchartvalue AS value_str,
           CAST(NULL AS VARCHAR) AS unit_raw, r.respchartvaluelabel AS source_id
    FROM {_f(cfg, 'respiratoryCharting')} r
    WHERE r.respchartvaluelabel IN ({_in(ids)})
      AND CAST(r.patientunitstayid AS BIGINT) IN (SELECT stay_id FROM {_cohort(cfg)})"""


def intakeoutput_urine(cfg, con, ids):
    return f"""
    SELECT CAST(i.patientunitstayid AS BIGINT) AS stay_id, CAST(i.intakeoutputoffset AS DOUBLE) / 60 AS t_hours,
           TRY_CAST(i.cellvaluenumeric AS DOUBLE) AS value, i.celllabel AS value_str, 'mL' AS unit_raw,
           'urine' AS source_id
    FROM {_f(cfg, 'intakeOutput')} i
    WHERE i.cellpath ILIKE '%output%' AND (i.celllabel ILIKE '%urine%' OR i.celllabel ILIKE '%foley%'
          OR i.celllabel ILIKE '%void%' OR i.celllabel ILIKE '%urethral%')
      AND i.celllabel NOT ILIKE '%irrigant%' AND i.celllabel NOT ILIKE '%specific gravity%'
      AND CAST(i.patientunitstayid AS BIGINT) IN (SELECT stay_id FROM {_cohort(cfg)})"""


# Infusion records are rate samples. Each sample is carried forward until the next sample of
# the same drug for the stay, for at most INFUSION_CARRY_H hours.
INFUSION_CARRY_H = 1.0


def infusiondrug(cfg, con, ids):
    """ids are lowercase drug stems; the rate unit is parsed from the drugname '(...)' suffix."""
    likes = " OR ".join(f"lower(drugname) LIKE '{i}%'" for i in ids)
    case = " ".join(f"WHEN lower(drugname) LIKE '{i}%' THEN '{i}'" for i in ids)
    return f"""
    WITH d AS (
        SELECT CAST(patientunitstayid AS BIGINT) AS stay_id, CAST(infusionoffset AS DOUBLE) / 60 AS t,
               CAST(infusiondrugid AS BIGINT) AS rid, CASE {case} END AS source_id, drugname,
               TRY_CAST(drugrate AS DOUBLE) AS rate,
               nullif(regexp_extract(drugname, '\\(([^)]*)\\)\\s*$', 1), '') AS rate_unit,
               TRY_CAST(patientweight AS DOUBLE) AS weight_kg
        FROM {_f(cfg, 'infusionDrug')}
        WHERE ({likes}) AND CAST(patientunitstayid AS BIGINT) IN (SELECT stay_id FROM {_cohort(cfg)})
    )
    SELECT stay_id, t AS t_start,
           least(coalesce(lead(t) OVER (PARTITION BY stay_id, source_id ORDER BY t, rid), t + {INFUSION_CARRY_H}),
                 t + {INFUSION_CARRY_H}) AS t_end,
           rate, rate_unit, CAST(NULL AS DOUBLE) AS amount, CAST(NULL AS VARCHAR) AS amount_unit, weight_kg,
           source_id, drugname AS status
    FROM d WHERE rate IS NOT NULL"""


def medication_abx(cfg, con, ids):
    return f"""
    SELECT CAST(m.patientunitstayid AS BIGINT) AS stay_id, CAST(m.drugstartoffset AS DOUBLE) / 60 AS t_hours,
           m.drugname AS value_str, 'abx' AS source_id, m.routeadmin AS route
    FROM {_f(cfg, 'medication')} m
    WHERE coalesce(m.drugordercancelled, 'No') <> 'Yes' AND m.drugname IS NOT NULL
      AND {abx_filter_sql('m.drugname', 'm.routeadmin')}
      AND CAST(m.patientunitstayid AS BIGINT) IN (SELECT stay_id FROM {_cohort(cfg)})"""


def microlab(cfg, con, ids):
    return f"""
    SELECT CAST(m.patientunitstayid AS BIGINT) AS stay_id, CAST(m.culturetakenoffset AS DOUBLE) / 60 AS t_hours,
           m.culturesite AS value_str, 'culture' AS source_id
    FROM {_f(cfg, 'microLab')} m
    WHERE CAST(m.patientunitstayid AS BIGINT) IN (SELECT stay_id FROM {_cohort(cfg)})"""


def patient_static(cfg, con, ids):
    cols = ", ".join(f'TRY_CAST("{c}" AS DOUBLE) AS "{c}"' for c in ids)
    names = ", ".join(f'"{c}"' for c in ids)
    return f"""
    SELECT u.stay_id, 0.0 AS t_hours, u.value, CAST(NULL AS VARCHAR) AS value_str, CAST(NULL AS VARCHAR) AS unit_raw,
           u.source_id
    FROM (UNPIVOT (SELECT CAST(patientunitstayid AS BIGINT) AS stay_id, {cols} FROM {_f(cfg, 'patient')}
                   WHERE CAST(patientunitstayid AS BIGINT) IN (SELECT stay_id FROM {_cohort(cfg)}))
          ON {names} INTO NAME source_id VALUE value) u"""


def diagnosis(cfg, con, ids):
    return f"""
    SELECT CAST(d.patientunitstayid AS BIGINT) AS stay_id, CAST(d.diagnosispriority AS VARCHAR) AS seq_num,
           d.icd9code AS value_str, 9 AS icd_version, CAST(NULL AS DOUBLE) AS value, CAST(NULL AS VARCHAR) AS unit_raw,
           'icd' AS source_id, d.diagnosisstring
    FROM {_f(cfg, 'diagnosis')} d
    WHERE CAST(d.patientunitstayid AS BIGINT) IN (SELECT stay_id FROM {_cohort(cfg)})"""


TABLES = {
    "vitalperiodic": _wide("vitalPeriodic", "observationoffset"),
    "vitalaperiodic": _wide("vitalAperiodic", "observationoffset"),
    "lab": lab,
    "nursecharting": nursecharting,
    "respiratorycharting": respiratorycharting,
    "intakeoutput_urine": intakeoutput_urine,
    "infusiondrug": infusiondrug,
    "medication_abx": medication_abx,
    "microlab": microlab,
    "patient": patient_static,
    "diagnosis": diagnosis,
}
