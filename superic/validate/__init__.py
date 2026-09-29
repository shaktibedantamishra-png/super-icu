"""Technical validation outputs (summary statistics only; no patient-level data).

Writes CSV tables to <output_dir>/validation/:

  table1_cohorts.csv            cohorts and mortality endpoints (manuscript Table 1)
  table2_store.csv              concept/derived/cohort file counts per database (Table 2)
  table3_sofa_bands.csv         peak first-day SOFA band x mortality (Table 3, Figure 2)
  table4_sepsis.csv             Sepsis-3 prevalence by tier (Table 4)
  tableS2_tier_agreement.csv    Tier A vs Tier B concordance, Cohen's kappa (MIMIC-IV)
  tableS3_aki.csv               maximum modified-KDIGO stage (MIMIC-IV)
  figS1_gcs_sensitivity.csv     SOFA bands with GCS 15 during sedation/ventilation (MIMIC-IV)
  plausibility_screen.csv       share of values within the curated range, per concept x database
  coverage_matrix.csv           share of stays with >= 1 value, per concept x database
  physiology_quantiles.csv      distribution summaries for the Figure 3 variables
  manifest.json                 every parquet file with row count and size
"""
from __future__ import annotations

import json
import logging

from ..config import DATABASES
from . import checks

log = logging.getLogger("superic")


def run(cfg, con, dbs=DATABASES):
    out = cfg.out("validation")
    dbs = [d for d in dbs if cfg.parquet(d, "cohort").exists()]
    results = {}
    for name, fn in checks.CHECKS.items():
        try:
            df = fn(cfg, con, dbs)
        except Exception as e:  # keep going; report which check failed
            log.warning("validation %s failed: %s", name, e)
            continue
        if df is None:
            continue
        path = out / f"{name}.csv"
        df.to_csv(path, index=False)
        results[name] = len(df)
        log.info("validation: wrote %s (%d rows)", path.name, len(df))
    manifest = checks.manifest(cfg, dbs)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    from .figures import render
    for f in render(out):
        log.info("validation: wrote %s", f)
    return results
