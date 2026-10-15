# Framework benchmark: Super-ICU vs ricu 0.6.3 vs BlendedICU (5d3a68f)

Evidence for Table 5 and Supplementary Tables S7, S7b, S7c.

kit/        scripts that ran every framework on identical source files (run_db.py orchestrates one database;
            measure.py records wall time, getrusage peak and the sampled peak of summed resident memory of the
            whole process tree; ricu_import.R / ricu_concepts.R; blended_run.py wraps the unchanged BlendedICU
            scripts and contains the per-variable rebuild of the long time-series table; bench_summary.py writes
            the per-stay summaries; crosswalk.csv is the concept crosswalk).
analysis/   agreement_4db.py: coverage, median ratio, Lin's CCC (all, in-range, 1%-trimmed), SOFA kappa, AUROC.
            Unit factors are fixed from each framework's documented output unit and applied unconditionally.
logs/       per-database stage logs, resources.jsonl (one record per stage), manifests (framework versions,
            source path, disk use), native concept inventories, BlendedICU stay check.

What each timing includes
  Super-ICU   `superic all --db <db> --force`: cohort, scan of every mapped source table, extraction of all
              concepts, all derivations (SOFA, qSOFA, APACHE II, Sepsis-3, AKI, NEE, P/F, S/F, VFD28) and validation.
  ricu        ricu_import: one-time conversion of the source CSVs to ricu's fst format;
              ricu_concepts: load_concepts() at 1-h resolution for every dictionary concept available for the
              database (core + extra lists), including ricu's SOFA and other scores.
  BlendedICU  blended_extract: source tables to parquet (official step 1); blended_harmonize: official
              time-series and medication harmonisation; blended_fix_long: per-variable rebuild without polars
              streaming, run only when the as-released long table lost stays or the step failed.
Peak memory in Table 5 is getrusage peak resident memory of the largest single process (peak_rss_gb), the measure
recorded for all three frameworks. peak_tree_rss_gb (sampled sum over the process tree) is logged but not reported.
Super-ICU timings in Table 5 are from the benchmark run (same machine, drive and session as the comparators);
the v1.1.1 release runs are used for reproducibility only.
