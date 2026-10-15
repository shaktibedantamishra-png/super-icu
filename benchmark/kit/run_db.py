"""Benchmark orchestrator: Super-ICU vs ricu vs BlendedICU on one database, stages run one after another.

usage: <bench-superic python> run_db.py <eicu|amsterdam|mimic>

Work and logs go to /Volumes/Database/superic_bench/<db>/ ; sources are only read (ricu reads them through a
folder of file symlinks). Finished stages are skipped on restart. The compact summary is copied to
~/Downloads/superic_bench_results/<db>/ at the end.
"""
import glob, json, os, re, shutil, subprocess, sys, time
import duckdb, yaml

DB = sys.argv[1]
KIT = os.path.dirname(os.path.abspath(__file__))
ENV = "/Users/shaktibedantamishra/.claude-science/conda/envs"
PY_S, PY_B, RS = f"{ENV}/bench-superic/bin/python", f"{ENV}/bench-blended/bin/python", f"{ENV}/bench-ricu/bin/Rscript"
P = os.environ.get("BENCH_PIPELINE", "/Volumes/Database/Supericu/super-icu-pipeline")
MAP = {"hirid": ("hirid", "hirid", "hirid"), "eicu": ("eicu", "eicu", "eicu"), "amsterdam": ("amsterdam", "aumc", "amsterdam"), "mimic": ("mimic", "miiv", "mimic4")}
SDB, RSRC, BDS = MAP[DB]
cfg0 = yaml.safe_load(open(f"{P}/config/paths.yaml"))
SRC = cfg0["sources"][SDB].rstrip("/")
# all work is written to the laptop (APFS): on the exFAT drive macOS adds hidden ._ files that break parquet globs
ROOT = os.environ.get("BENCH_ROOT", os.path.expanduser("~/superic_bench_work")) + f"/{DB}"; W = f"{ROOT}/work"; LOG = f"{ROOT}/logs"; SUM = f"{ROOT}/summary"
for d in (W, LOG, SUM): os.makedirs(d, exist_ok=True)
assert shutil.disk_usage(W).free / 1e9 > 60, "need >60 GB free on the laptop"
os.environ["POLARS_TEMP_DIR"] = f"{W}/_polars_tmp"; os.makedirs(os.environ["POLARS_TEMP_DIR"], exist_ok=True)
MEM_GB, TIMEOUT_H = 21, 12
say = lambda *a: print(time.strftime("%H:%M:%S"), *a, flush=True)


def stage(tag, cmd, cwd, extra_env=None, no_retry=False):
    done = f"{LOG}/{tag}.done"
    if os.path.exists(done):
        say(f"skip {tag} (done)"); return True
    if no_retry and os.path.exists(f"{LOG}/resources.jsonl") and any(json.loads(l)["tag"] == tag for l in open(f"{LOG}/resources.jsonl")):
        say(f"skip {tag} (failed before; not retried)"); return False
    env = os.environ.copy(); env["PYTHONUNBUFFERED"] = "1"; env.update(extra_env or {})
    say(f"start {tag}")
    if os.environ.get("BENCH_DRYRUN"):
        say("   DRYRUN", cwd, " ".join(cmd), extra_env or ""); return True
    rc = subprocess.call([PY_S, f"{KIT}/measure.py", LOG, tag, cwd, str(MEM_GB), str(TIMEOUT_H), "--"] + cmd, env=env)
    if rc == 0: open(done, "w").write(time.strftime("%Y-%m-%d %H:%M:%S"))
    say(f"end {tag} rc={rc}")
    return rc == 0


# ---------- 1. Super-ICU ----------
cfg = dict(cfg0); cfg["output_dir"] = f"{W}/superic_out"
cfg["duckdb"] = dict(cfg0["duckdb"], temp_directory=f"{W}/superic_out/_duckdb_tmp")
os.makedirs(f"{W}/superic_out", exist_ok=True)
yaml.safe_dump(cfg, open(f"{W}/superic_bench.yaml", "w"))
stage("superic_all", ["env", f"PYTHONPATH={P}", PY_S, "-m", "superic", "all", "--db", SDB, "--force", "--config", f"{W}/superic_bench.yaml"], P)

# ---------- 2. ricu: staging folder of file symlinks (ricu writes its .fst files next to the inputs) ----------
RD = f"{W}/ricu_src"
js = json.load(open(f"{ENV}/bench-ricu/lib/R/library/ricu/extdata/config/data-sources.json"))
need = sorted({f for s in js if s["name"] == RSRC for t in s["tables"].values() for f in (t["files"] if isinstance(t["files"], list) else [t["files"]])})
missing = []
for rel in need:
    dst = f"{RD}/{rel}"; os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.lexists(dst): continue
    cand = [f"{SRC}/{rel}"] + ([f"{SRC}/{rel[:-4]}.tab"] if rel.endswith(".csv") else [])
    hit = next((c for c in cand if os.path.exists(c)), None)
    if hit is None: missing.append(rel); continue
    if hit.endswith(".tab"):
        head = open(hit, encoding="latin-1").readline()
        if "\t" in head and "," not in head:   # tab-separated: write a comma-separated copy (small file)
            import csv as _csv
            with open(hit, encoding="latin-1", newline="") as fi, open(dst, "w", encoding="latin-1", newline="") as fo:
                _csv.writer(fo).writerows(_csv.reader(fi, delimiter="\t"))
            continue
    os.symlink(os.path.abspath(hit), dst)
open(f"{LOG}/ricu_missing_files.txt", "w").write("\n".join(missing))
say(f"ricu staging: {len(need) - len(missing)} of {len(need)} files linked; missing: {missing}")
stage("ricu_import", [RS, f"{KIT}/ricu_import.R", RSRC, RD], W)
stage("ricu_concepts", [RS, f"{KIT}/ricu_concepts.R", RSRC, RD, f"{W}/ricu_out", "core"], W)
stage("ricu_concepts_extra", [RS, f"{KIT}/ricu_concepts.R", RSRC, RD, f"{W}/ricu_out", "extra"], W)

# ---------- 3. BlendedICU (official scripts on an unmodified copy; only paths.json is written) ----------
BL = f"{W}/BlendedICU"
if not os.path.isdir(BL): shutil.copytree(f"{KIT}/BlendedICU", BL)
BSRC = SRC
if DB == "amsterdam":   # admissions is released as .tab; BlendedICU reads admissions.csv(.gz)
    BSRC = f"{W}/blended_src"; os.makedirs(BSRC, exist_ok=True)
    for f in os.listdir(SRC):
        if f.endswith(".csv") and not os.path.lexists(f"{BSRC}/{f}"): os.symlink(f"{SRC}/{f}", f"{BSRC}/{f}")
    if not os.path.lexists(f"{BSRC}/admissions.csv"):
        shutil.copy(f"{RD}/admissions.csv", f"{BSRC}/admissions.csv") if os.path.exists(f"{RD}/admissions.csv") and not os.path.islink(f"{RD}/admissions.csv") else os.symlink(f"{SRC}/admissions.tab", f"{BSRC}/admissions.csv")
pj = {"data_path": f"{W}/blended_out/", "eicu_source_path": "", "mimic4_source_path": "", "mimic3_source_path": "", "amsterdam_source_path": "", "hirid_source_path": "",
      "auxillary_files": f"{BL}/auxillary_files/", "vocabulary": f"{BL}/auxillary_files/OMOP_vocabulary/",
      "user_input": f"{BL}/auxillary_files/user_input/", "medication_mapping_files": f"{BL}/auxillary_files/medication_mapping_files/"}
pj[f"{BDS}_source_path"] = BSRC + "/"
json.dump(pj, open(f"{BL}/paths.json", "w"), indent=1)
ok = stage("blended_extract", [PY_B, f"{KIT}/blended_run.py", "extract", BDS, BSRC], BL)
if not ok and not os.path.exists(f"{LOG}/blended_extract_chunk1e7.done"):
    shutil.rmtree(f"{W}/blended_out/{BDS}_data", ignore_errors=True)   # partial parquet would trigger an input() prompt
    ok = stage("blended_extract_chunk1e7", [PY_B, f"{KIT}/blended_run.py", "extract", BDS, BSRC], BL, {"BENCH_CHUNKSIZE": "1e7"})
elif not ok:
    ok = True
if ok or os.path.exists(f"{LOG}/blended_extract_chunk1e7.done"):
    hok = stage("blended_harmonize", [PY_B, f"{KIT}/blended_run.py", "harmonize", BDS, BSRC], BL, no_retry=True)
    shutil.rmtree(os.environ["POLARS_TEMP_DIR"], ignore_errors=True); os.makedirs(os.environ["POLARS_TEMP_DIR"], exist_ok=True)
    rel = f"{W}/blended_out/blended_data/long_timeseries/{BDS}.parquet"
    lab = glob.glob(f"{W}/blended_out/{BDS}_data/labels.parquet")
    if hok and os.path.isfile(rel) and lab:
        con = duckdb.connect()
        n_ts = con.execute(f"SELECT count(DISTINCT patient) FROM read_parquet('{rel}')").fetchone()[0]
        n_lab = con.execute(f"SELECT count(*) FROM read_parquet('{lab[0]}')").fetchone()[0]
        json.dump({"stays_in_long_timeseries_as_released": n_ts, "stays_in_labels": n_lab}, open(f"{LOG}/blended_stay_check.json", "w"))
        say(f"BlendedICU long time series as released: {n_ts} of {n_lab} stays")
        if n_ts < 0.99 * n_lab:
            stage("blended_fix_long", [PY_B, f"{KIT}/blended_run.py", "fix", BDS, BSRC], BL)
    elif not hok:   # as-released harmonisation failed (e.g. out of scratch disk): per-variable route
        for f_ in [rel, f"{W}/blended_out/blended_data/long_medication/{BDS}.parquet"]:
            if os.path.isfile(f_): os.rename(f_, f_ + ".partial_failed")   # incomplete output of the failed run
        stage("blended_fix_long", [PY_B, f"{KIT}/blended_run.py", "fix", BDS, BSRC], BL)

# ---------- 4. compact summary ----------
stage("summary", [PY_S, f"{KIT}/bench_summary.py", W, SUM, SDB, BDS, f"{KIT}/crosswalk.csv"], W)
for f in glob.glob(f"{LOG}/*"):
    if f.endswith((".jsonl", ".json", ".txt", ".done")): shutil.copy(f, SUM)
    elif f.endswith(".log"):
        with open(f, errors="replace") as fi: lines = fi.readlines()
        open(f"{SUM}/{os.path.basename(f)}", "w").writelines(lines[:40] + ["...\n"] + lines[-200:] if len(lines) > 240 else lines)
ver = {"superic_git": subprocess.run(["git", "-C", P, "log", "--oneline", "-1"], capture_output=True, text=True).stdout.strip(),
       "ricu": subprocess.run([RS, "-e", "cat(as.character(packageVersion('ricu')))"], capture_output=True, text=True).stdout.strip(),
       "blendedicu": "5d3a68f (kit copy)", "source": SRC, "db": DB, "finished": time.strftime("%Y-%m-%d %H:%M:%S"),
       "disk_gb": {d: round(sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(f"{W}/{d}") for f in fs if not os.path.islink(os.path.join(r, f))) / 1e9, 2)
                   for d in ["superic_out", "ricu_src", "ricu_out", "blended_out"] if os.path.isdir(f"{W}/{d}")}}
json.dump(ver, open(f"{SUM}/manifest.json", "w"), indent=1)
OUT = os.path.join(os.environ.get("BENCH_RESULTS", os.path.expanduser("~/Downloads/superic_bench_results")), DB)
shutil.rmtree(OUT, ignore_errors=True); shutil.copytree(SUM, OUT)
say(f"ALL DONE -> {OUT}")
