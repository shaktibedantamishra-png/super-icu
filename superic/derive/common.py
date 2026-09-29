"""Shared helpers for derivations."""
from __future__ import annotations

from ..db import pq

# Plausibility ranges applied when building hourly aggregates (CDE valid_range).
# The concept store itself retains out-of-range values.
RANGES = {
    "heart_rate": (20, 220), "respiratory_rate": (4, 60), "spo2": (50, 100),
    "temperature_c": (32, 43), "map": (20, 200), "sbp": (40, 250),
    "gcs_eye": (1, 4), "gcs_verbal": (1, 5), "gcs_motor": (1, 6),
    "lactate": (0.2, 30), "creatinine": (0.1, 30), "bilirubin_total": (0.1, 50),
    "platelet_count": (5, 2000), "wbc": (0.1, 500), "sodium": (110, 180), "potassium": (1.5, 10),
    "hemoglobin": (3, 22), "hematocrit": (10, 70), "ph_arterial": (6.5, 7.8),
    "pf_ratio": (30, 700), "sf_ratio": (50, 500), "urine_output": (0, 5000),
    "fio2": (0.21, 1.0), "pao2": (20, 700),
}


def concept(cfg, db, name) -> str | None:
    """Relation for a concept file, or None if it was not extracted for this database."""
    p = cfg.parquet(db, name)
    return pq(p) if p.exists() else None


def concept_or_empty(cfg, db, name, kind="point") -> str:
    rel = concept(cfg, db, name)
    if rel:
        return rel
    if kind == "interval":
        return ("(SELECT CAST(NULL AS BIGINT) stay_id, CAST(NULL AS DOUBLE) t_start, CAST(NULL AS DOUBLE) t_end, "
                "CAST(NULL AS DOUBLE) rate, CAST(NULL AS VARCHAR) rate_unit, CAST(NULL AS DOUBLE) amount, "
                "CAST(NULL AS VARCHAR) amount_unit, CAST(NULL AS DOUBLE) weight_kg, CAST(NULL AS VARCHAR) source_id "
                "WHERE FALSE)")
    return ("(SELECT CAST(NULL AS BIGINT) stay_id, CAST(NULL AS DOUBLE) t_hours, CAST(NULL AS DOUBLE) value, "
            "CAST(NULL AS VARCHAR) value_str, CAST(NULL AS VARCHAR) source_id WHERE FALSE)")


def in_range(col, name) -> str:
    lo, hi = RANGES[name]
    return f"{col} BETWEEN {lo} AND {hi}"


def hourly(cfg, db, name, fn, rng=None, alias="v") -> str:
    """Per stay-hour aggregate of a point concept (hour = floor(t_hours), t >= 0)."""
    rel = concept_or_empty(cfg, db, name)
    r = f"AND {in_range('value', rng or name)}" if (rng or name) in RANGES else ""
    return (f"(SELECT stay_id, CAST(floor(t_hours) AS BIGINT) AS hour_offset, {fn}(value) AS {alias} "
            f"FROM {rel} WHERE t_hours >= 0 AND value IS NOT NULL {r} GROUP BY ALL)")
