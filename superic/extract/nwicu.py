"""Source-table adapters for NWICU 0.1.0 (MIMIC-IV-like schema)."""
from __future__ import annotations

from ..db import csv
from .mimic import _cohort, _in, _paths, _t, make_tables

VASO_PATTERNS = [  # order matters: norepinephrine before epinephrine
    ("norepinephrine", ["NOREPINEPHRINE", "LEVOPHED"]),
    ("epinephrine", ["EPINEPHRINE"]),
    ("phenylephrine", ["PHENYLEPHRINE", "NEOSYNEPHRINE", "NEO-SYNEPHRINE"]),
    ("vasopressin", ["VASOPRESSIN"]),
    ("dopamine", ["DOPAMINE"]),
    ("dobutamine", ["DOBUTAMINE"]),
    ("milrinone", ["MILRINONE", "PRIMACOR"]),
]
VASO_EXCLUDE = ["DESMOPRESSIN", "DDAVP", "TOLVAPTAN", "OXYTOCIN"]
# Vasopressin orders carry total units, not a titrated rate: an active order is assigned the
# standard septic-shock dose (0.04 U/min).
VASOPRESSIN_STANDARD_U_MIN = 0.04

TABLES = make_tables("nwicu")


def chart_map(cfg, con, ids):
    """MAP is not charted in NWICU; derive (SBP + 2 x DBP) / 3 from paired readings."""
    icu, _ = _paths(cfg, "nwicu")
    pairs = {"invasive": ("320050", "320051"), "noninvasive": ("320179", "320180")}
    parts = []
    for kind, (s, d) in pairs.items():
        if kind not in ids:
            continue
        parts.append(f"""
        SELECT stay_id, charttime, '{kind}' AS source_id,
               round((max(v) FILTER (WHERE itemid = '{s}') + 2 * max(v) FILTER (WHERE itemid = '{d}')) / 3, 1) AS value
        FROM (SELECT CAST(stay_id AS BIGINT) stay_id, CAST(charttime AS TIMESTAMP) charttime, itemid,
                     TRY_CAST(valuenum AS DOUBLE) v
              FROM {csv(icu / 'chartevents.csv.gz', all_varchar='true')} WHERE itemid IN ('{s}', '{d}'))
        GROUP BY ALL""")
    u = " UNION ALL ".join(parts)
    return f"""
    SELECT m.stay_id, {_t('m.charttime')} AS t_hours, m.value, CAST(NULL AS VARCHAR) AS value_str,
           'mmHg' AS unit_raw, m.source_id, m.charttime
    FROM ({u}) m JOIN {_cohort(cfg, 'nwicu')} c USING (stay_id)
    WHERE m.value IS NOT NULL"""


def prescriptions_vaso(cfg, con, ids):
    _, hosp = _paths(cfg, "nwicu")
    case = " ".join(f"WHEN {' OR '.join(f'upper(drug) LIKE {chr(39)}%{p}%{chr(39)}' for p in pats)} THEN '{name}'"
                    for name, pats in VASO_PATTERNS)
    excl = " AND ".join(f"upper(drug) NOT LIKE '%{e}%'" for e in VASO_EXCLUDE)
    return f"""
    WITH p AS (
        SELECT CAST(hadm_id AS BIGINT) hadm_id, CAST(starttime AS TIMESTAMP) st, CAST(stoptime AS TIMESTAMP) et,
               CASE {case} END AS drug_c, TRY_CAST(dose_val_rx AS DOUBLE) dose, dose_unit_rx AS unit
        FROM {csv(hosp / 'prescriptions.csv.gz', all_varchar='true')}
        WHERE {excl}
    )
    SELECT c.stay_id, {_t('p.st')} AS t_start, {_t('p.et')} AS t_end,
           CASE WHEN p.drug_c = 'vasopressin' AND NOT regexp_matches(lower(coalesce(p.unit, '')), '/(min|h)')
                THEN {VASOPRESSIN_STANDARD_U_MIN} ELSE p.dose END AS rate,
           CASE WHEN p.drug_c = 'vasopressin' AND NOT regexp_matches(lower(coalesce(p.unit, '')), '/(min|h)')
                THEN 'units/min' ELSE p.unit END AS rate_unit,
           CAST(NULL AS DOUBLE) AS amount, CAST(NULL AS VARCHAR) AS amount_unit, CAST(NULL AS DOUBLE) AS weight_kg,
           p.drug_c AS source_id, CAST(NULL AS VARCHAR) AS status, p.st AS starttime, p.et AS endtime
    FROM p JOIN {_cohort(cfg, 'nwicu')} c USING (hadm_id)
    WHERE p.drug_c IN ({_in(ids)}) AND p.st IS NOT NULL
      AND (p.drug_c = 'vasopressin' OR regexp_matches(lower(coalesce(p.unit, '')), '/(min|h)'))"""


TABLES.update({"chart_map": chart_map, "prescriptions_vaso": prescriptions_vaso})
