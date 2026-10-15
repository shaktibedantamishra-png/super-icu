# Benchmark kit: progress check (read-only). Paste the output back when asked, or when a stage fails.
import os, json, glob, subprocess, shutil, time
ROOT = os.path.expanduser("~/superic_bench_work")
act = subprocess.run(["pgrep", "-fl", "superic_bench_kit/run_db.py"], capture_output=True, text=True).stdout.strip()
print("active:", act or "none", "| laptop free GB:", round(shutil.disk_usage(os.path.expanduser("~")).free / 1e9, 1), "|", time.strftime("%H:%M"))
for d in ["eicu", "amsterdam", "mimic"]:
    f = f"{ROOT}/{d}/logs/resources.jsonl"
    if os.path.exists(f):
        for l in open(f):
            r = json.loads(l); print(f"  {d:9s} {r['tag']:26s} {r['status']:10s} rc={r['rc']:<4} {r['wall_s'] / 60:7.1f} min  peak {r['peak_tree_rss_gb']} GB")
    out = f"{ROOT}/{d}.out"
    if os.path.exists(out):
        tail = open(out, errors="replace").read().splitlines()[-2:]
        print(f"  {d:9s} last: {' | '.join(tail)[:220]}")
    cur = sorted(glob.glob(f"{ROOT}/{d}/logs/*.log"), key=os.path.getmtime)
    if cur and act and d in act:
        t = open(cur[-1], errors="replace").read().splitlines()[-3:]
        print(f"  {d:9s} current {os.path.basename(cur[-1])}: {' | '.join(t)[:300]}")
    fails = [json.loads(l) for l in open(f)] if os.path.exists(f) else []
    for r in fails:
        if r["status"] != "ok":
            print(f"  ---- {d} {r['tag']} log tail ----"); print("\n".join(open(f"{ROOT}/{d}/logs/{r['tag']}.log", errors="replace").read().splitlines()[-25:]))
print("results:", sorted(os.listdir(os.path.expanduser("~/Downloads/superic_bench_results"))) if os.path.isdir(os.path.expanduser("~/Downloads/superic_bench_results")) else "none yet")
