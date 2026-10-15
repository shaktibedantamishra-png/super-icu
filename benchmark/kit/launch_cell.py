# Benchmark kit, step 1: start the full run in the background (eICU-CRD -> AmsterdamUMCdb -> MIMIC-IV).
# Paste the line   exec(open(os.path.expanduser("~/Downloads/superic_bench_kit/launch_cell.py")).read())   into Jupyter.
# The run continues if the notebook or Jupyter is closed; keep the laptop on power and the drive connected.
# caffeinate stops the Mac from sleeping while the run is active. Finished stages are skipped on restart.
import os, subprocess, shutil
KIT = os.path.expanduser("~/Downloads/superic_bench_kit")
PY = "/Users/shaktibedantamishra/.claude-science/conda/envs/bench-superic/bin/python"
ROOT = os.path.expanduser("~/superic_bench_work")
assert os.path.isdir("/Volumes/Database/Supericu/super-icu-pipeline"), "drive not mounted"
assert shutil.disk_usage(os.path.expanduser("~")).free / 1e9 > 200, "need >200 GB free on the laptop"
running = subprocess.run(["pgrep", "-f", "superic_bench_kit/run_db.py"], capture_output=True, text=True).stdout.split()
assert not running, f"a benchmark run is already active (pids {running}); use status_cell.py"
os.makedirs(ROOT, exist_ok=True)
DBS = os.environ.get("BENCH_DBS", "eicu amsterdam mimic")
script = " ; ".join(f'"{PY}" "{KIT}/run_db.py" {d} >> "{ROOT}/{d}.out" 2>&1' for d in DBS.split())
subprocess.Popen(["nohup", "caffeinate", "-ims", "bash", "-c", script], stdout=open(f"{ROOT}/launcher.out", "a"), stderr=subprocess.STDOUT,
                 stdin=subprocess.DEVNULL, start_new_session=True)
print("started:", DBS, "| progress: run status_cell.py")
