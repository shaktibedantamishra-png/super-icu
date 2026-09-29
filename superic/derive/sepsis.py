"""Sepsis-3 (tiered) and septic shock.

Suspected infection (SI)
  Tier A  a culture (blood, urine, sputum, BAL, stool, tissue, peritoneal, pleural, abscess
          or CSF) drawn between 24 h before ICU admission and day 28, and a systemic antibiotic
          from the same hospital admission given between 48 h before and 24 h after it.
          SI time = the earlier of the two; the earliest qualifying pair per stay is used.
          Implemented for MIMIC-IV only (microbiology is absent or minimal elsewhere).
  Tier B  first systemic antibiotic exposure (no culture requirement); all databases.

SOFA criterion (both tiers), with h = SI hour (hours from ICU admission, truncated):
  baseline = lowest hourly SOFA in [h-72, h-1] (0 if none),
  peak     = highest hourly SOFA in [h-48, h+24];
  sepsis   = peak - baseline >= 2.
A stay is *assessed* when it has at least one hourly SOFA in [h-48, h+24]; unassessed
stays are counted as sepsis-negative in cohort-level prevalence.

Septic shock (MIMIC-IV): the first hour at or after Tier-A sepsis onset (first hour in
[h-48, h+24] where SOFA - baseline >= 2) with a vasopressor record and lactate > 2 mmol/L
in the same hour. Outputs for other databases are database-specific and unvalidated.
"""
from ..db import write
from .common import concept

TIER_A_DBS = {"mimic"}
CULTURE_TYPES = ", ".join(f"'{t}'" for t in [
    "BLOOD CULTURE", "URINE", "SPUTUM", "BRONCHOALVEOLAR LAVAGE", "STOOL", "TISSUE",
    "PERITONEAL FLUID", "PLEURAL FLUID", "ABSCESS", "CSF;SPINAL FLUID"])


def _si_tier_a(cfg, db):
    cul, abx = concept(cfg, db, "cultures"), concept(cfg, db, "abx")
    if not cul or not abx:
        return None
    return f"""(
        SELECT stay_id, min(least(c.t_hours, a.t_hours)) AS si_t
        FROM {cul} c JOIN {abx} a USING (stay_id)
        WHERE c.t_hours BETWEEN -24 AND 672 AND upper(c.value_str) IN ({CULTURE_TYPES})
          AND a.t_hours - c.t_hours BETWEEN -48 AND 24
        GROUP BY 1)"""


def _si_tier_b(cfg, db):
    abx = concept(cfg, db, "abx")
    if not abx:
        return None
    return f"(SELECT stay_id, min(t_hours) AS si_t FROM {abx} WHERE t_hours IS NOT NULL GROUP BY 1)"


def _criterion(sofa, si):
    return f"""
    WITH si AS (SELECT stay_id, si_t, CAST(trunc(si_t) AS BIGINT) AS h FROM {si}),
    j AS (
        SELECT si.stay_id, si.si_t, si.h,
               min(s.sofa_total) FILTER (WHERE s.hour_offset BETWEEN si.h - 72 AND si.h - 1) AS base,
               max(s.sofa_total) FILTER (WHERE s.hour_offset BETWEEN si.h - 48 AND si.h + 24) AS peak,
               count(*) FILTER (WHERE s.hour_offset BETWEEN si.h - 48 AND si.h + 24) AS n_win
        FROM si LEFT JOIN {sofa} s USING (stay_id)
        GROUP BY ALL
    )
    SELECT stay_id, si_t AS si_hours, h AS si_hour_offset, coalesce(base, 0) AS baseline_sofa,
           peak AS max_sofa, peak - coalesce(base, 0) AS sofa_increase,
           n_win > 0 AS assessed,
           coalesce(n_win > 0 AND peak - coalesce(base, 0) >= 2, FALSE) AS sepsis3
    FROM j"""


def build(cfg, con, db):
    sofa = concept(cfg, db, "hourly_sofa")
    if not sofa:
        return 0
    if db in TIER_A_DBS and (si := _si_tier_a(cfg, db)):
        write(con, f"SELECT * FROM {si}", cfg.parquet(db, "suspected_infection"), f"{db}/suspected_infection")
        write(con, _criterion(sofa, concept(cfg, db, "suspected_infection")), cfg.parquet(db, "sepsis3_tier_a"),
              f"{db}/sepsis3_tier_a")
        _shock(cfg, con, db)
    if si_b := _si_tier_b(cfg, db):
        write(con, _criterion(sofa, si_b), cfg.parquet(db, "sepsis3_tier_b"), f"{db}/sepsis3_tier_b")
    return 1


def _shock(cfg, con, db):
    sep, sofa, hv = (concept(cfg, db, n) for n in ("sepsis3_tier_a", "hourly_sofa", "hourly_values"))
    sql = f"""
    WITH onset AS (
        SELECT e.stay_id, min(s.hour_offset) AS onset_h
        FROM {sep} e JOIN {sofa} s ON s.stay_id = e.stay_id
         AND s.hour_offset BETWEEN e.si_hour_offset - 48 AND e.si_hour_offset + 24
         AND s.sofa_total - e.baseline_sofa >= 2
        WHERE e.sepsis3 GROUP BY 1
    )
    SELECT o.stay_id, o.onset_h AS sepsis_onset_hour, min(h.hour_offset) AS shock_onset_hour
    FROM onset o JOIN {hv} h ON h.stay_id = o.stay_id AND h.hour_offset >= o.onset_h
    WHERE h.any_vasopressor AND h.lactate_max > 2
    GROUP BY ALL"""
    return write(con, sql, cfg.parquet(db, "septic_shock"), f"{db}/septic_shock")
