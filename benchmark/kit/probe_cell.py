# Benchmark kit, step 0: read-only probe (writes and removes one test symlink on the drive).
# Paste into a Jupyter cell and paste the printed output back.
import glob, os, subprocess, json, shutil
E = "/Users/shaktibedantamishra/.claude-science/conda/envs"
out = {}
vols = [v for v in glob.glob("/Volumes/*") if os.path.isdir(f"{v}/Supericu")]
out["volumes"] = vols
for v in vols:
    out[f"{v} free_GB"] = round(shutil.disk_usage(v).free / 1e9, 1)
    info = subprocess.run(["diskutil", "info", v], capture_output=True, text=True).stdout
    out[f"{v} fs"] = [l.strip() for l in info.splitlines() if "File System Personality" in l or "Type (Bundle)" in l]
    t = f"{v}/_symlink_test"
    try:
        os.symlink(f"{v}/Supericu", t); out[f"{v} symlinks"] = True; os.remove(t)
    except Exception as e:
        out[f"{v} symlinks"] = repr(e)
    for d in sorted(os.listdir(v)):
        p = f"{v}/{d}"
        if d.startswith(".") or not os.path.isdir(p): continue
        if any(k in d.lower() for k in ["mimic", "eicu", "amsterdam", "aumc", "hirid", "nwicu"]):
            fs = []
            for root, _, files in os.walk(p):
                if root.count(os.sep) - p.count(os.sep) > 2: continue
                fs += [(os.path.relpath(f"{root}/{f}", p), round(os.path.getsize(f"{root}/{f}") / 1e9, 2)) for f in files if not f.startswith(".")]
            out[p] = sorted(fs)[:80]
pp = glob.glob("/Volumes/*/Supericu/super-icu-pipeline") + glob.glob("/Volumes/*/super-icu-pipeline") + glob.glob(os.path.expanduser("~/*/super-icu-pipeline")) + glob.glob(os.path.expanduser("~/super-icu-pipeline"))
out["pipeline"] = pp
if pp:
    P = pp[0]
    out["git"] = subprocess.run(f'cd "{P}" && git log --oneline -3 && git branch --show-current && git status --short | head', shell=True, capture_output=True, text=True).stdout
    cfg = f"{P}/config/paths.yaml"
    out["paths.yaml"] = open(cfg).read() if os.path.exists(cfg) else "missing"
out["envs"] = {e: os.path.exists(f"{E}/{e}/bin/{'Rscript' if e == 'bench-ricu' else 'python'}") for e in ["bench-ricu", "bench-blended", "bench-superic"]}
out["laptop_free_GB"] = round(shutil.disk_usage(os.path.expanduser("~")).free / 1e9, 1)
print(json.dumps(out, indent=1, default=str))
