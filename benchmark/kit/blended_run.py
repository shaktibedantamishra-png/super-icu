"""Run an official BlendedICU step unchanged, from a copy of the repository.

usage (cwd = BlendedICU copy): python blended_run.py <extract|harmonize|fix> <dataset: mimic4|eicu|amsterdam> <source_dir>

extract    executes 1_extract_<dataset>.py. Only file names are adapted: a literal 'x.csv.gz' is replaced
           by 'x.csv' when the source folder has the uncompressed file only (AmsterdamUMCdb 1.0.2).
           If BENCH_CHUNKSIZE is set, the CSV reader chunk size of DataPreparator.write_as_parquet is
           set to that value (documented fallback after an out-of-memory failure; default is 1e8 rows).
harmonize  executes 2_harmonize_<dataset>.py unchanged.
fix        re-runs only the time-series long-format step with the per-variable, non-streaming collection
           used for HiRID (polars 0.20 streaming .unique() drops stays). Output is written as one
           parquet file per variable under blended_data/long_timeseries_fixed/<dataset>/;
           the medication long table is then written by the unchanged code.
"""
import os, re, sys, time
from pathlib import Path
sys.path.insert(0, os.getcwd())
step, ds, src = sys.argv[1], sys.argv[2], sys.argv[3]
t0 = time.time()

if step == "extract":
    code = open(f"1_extract_{ds}.py").read()
    for name in sorted(set(re.findall(r"['\"]/?([\w/]+)\.csv\.gz['\"]", code))):
        if not os.path.exists(f"{src}/{name.lstrip('/')}.csv.gz") and os.path.exists(f"{src}/{name.lstrip('/')}.csv"):
            code = code.replace(f"{name}.csv.gz", f"{name}.csv"); print(f"[bench] using {name}.csv", flush=True)
    if os.environ.get("BENCH_CHUNKSIZE"):
        import database_processing.datapreparator as dp
        cs = int(float(os.environ["BENCH_CHUNKSIZE"])); f = dp.DataPreparator.write_as_parquet
        dp.DataPreparator.write_as_parquet = staticmethod(lambda pth_src, pth_tgt, astype_dic={}, chunksize=cs, **kw: f(pth_src, pth_tgt, astype_dic=astype_dic, chunksize=cs, **kw))
        print(f"[bench] write_as_parquet chunksize = {cs}", flush=True)
    exec(compile(code, f"1_extract_{ds}.py", "exec"), {"__name__": "__main__"})

elif step == "harmonize":
    exec(compile(open(f"2_harmonize_{ds}.py").read(), f"2_harmonize_{ds}.py", "exec"), {"__name__": "__main__"})

elif step == "fix":
    import polars as pl
    from database_processing.timeseriesprocessor import TimeseriesProcessor

    def ts_long_per_variable(self, lf_long=None, lf_wide=None, sink=True):
        """Same steps as TimeseriesProcessor.timeseries_to_long (melt wide, concat long, rename,
        _harmonize_long, add_prefixed_pid, unique), done one variable at a time without streaming."""
        idx = [self.idx_col, self.time_col]
        wide_vars = [c for c in (lf_wide.collect_schema().names() if hasattr(lf_wide, "collect_schema") else lf_wide.columns) if c not in idx] if lf_wide is not None else []
        long_vars = []
        if lf_long is not None:
            # variable names: the configured list plus any others present (names only, so a streaming
            # scan is used to keep memory low; every listed variable is then processed without streaming)
            found = lf_long.select(pl.col("variable").unique()).collect(streaming=True)["variable"].to_list()
            long_vars = sorted({v for v in list(self.kept_ts) + found if v is not None})
        out = Path(self.pth_long_timeseries).parent.parent / "long_timeseries_fixed" / self.dataset
        out.mkdir(parents=True, exist_ok=True)
        jobs = [("wide", v) for v in wide_vars] + [("long", v) for v in sorted(long_vars)]
        if os.environ.get("BENCH_FIX_MAXVARS"): jobs = jobs[:int(os.environ["BENCH_FIX_MAXVARS"])]  # test only
        for i, (kind, v) in enumerate(jobs):
            if kind == "wide":
                part = (lf_wide.select(idx + [v]).melt(idx).with_columns(pl.col("value").cast(pl.Float32, strict=False))
                        .with_columns(pl.col("variable").cast(pl.String)))
            else:
                part = lf_long.filter(pl.col("variable") == v)
            d = (part.select(sorted(part.columns)).with_columns(pl.col("variable").replace(self.col_mapping))
                 .pipe(self._harmonize_long).pipe(self.add_prefixed_pid).unique().collect(streaming=False))
            d.write_parquet(out / f"part_{i:03d}.parquet"); print(f"[bench] {kind} {v} {d.height}", flush=True)

    TimeseriesProcessor.timeseries_to_long = ts_long_per_variable
    code = open(f"2_harmonize_{ds}.py").read()
    code = code[:code.index("tsp.run_harmonization()") + len("tsp.run_harmonization()")]
    exec(compile(code, f"2_harmonize_{ds}.py (time series only)", "exec"), {"__name__": "__main__"})

print(f"[bench] {step} {ds} done in {time.time() - t0:.0f} s", flush=True)
