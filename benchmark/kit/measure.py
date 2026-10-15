"""Run one benchmark stage and record wall time, CPU time and peak memory.

usage: python measure.py <logdir> <tag> <cwd> <mem_limit_gb> <timeout_h> -- <command ...>

Peak memory is reported two ways: getrusage (largest single descendant process, as in the HiRID run)
and the sampled peak of the summed resident memory of the whole process tree (every 5 s).
If the summed resident memory exceeds <mem_limit_gb>, free disk falls below BENCH_MIN_FREE_GB (25 GB),
or wall time exceeds <timeout_h>, the process group is killed (killed_mem / killed_disk / killed_timeout).
"""
import json, os, resource, shutil, signal, subprocess, sys, threading, time

logdir, tag, cwd, mem_limit_gb, timeout_h = sys.argv[1:6]
cmd = sys.argv[sys.argv.index("--") + 1:]
mem_limit_gb, timeout_h = float(mem_limit_gb), float(timeout_h)
os.makedirs(logdir, exist_ok=True)
MIN_FREE_GB = float(os.environ.get("BENCH_MIN_FREE_GB", "25"))
state = {"peak_tree_gb": 0.0, "killed": ""}


def tree_rss_gb(root):
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,rss="], capture_output=True, text=True).stdout
    kids, rss = {}, {}
    for line in out.splitlines():
        p = line.split()
        if len(p) == 3:
            pid, ppid, r = map(int, p)
            kids.setdefault(ppid, []).append(pid); rss[pid] = r
    tot, stack = 0, [root]
    while stack:
        p = stack.pop(); tot += rss.get(p, 0); stack += kids.get(p, [])
    return tot * 1024 / 1e9


def watchdog(proc, t0):
    while proc.poll() is None:
        try:
            g = tree_rss_gb(proc.pid)
            state["peak_tree_gb"] = max(state["peak_tree_gb"], g)
            if g > mem_limit_gb:
                state["killed"] = f"killed_mem ({g:.1f} GB > {mem_limit_gb} GB)"
            free = min(shutil.disk_usage(cwd).free, shutil.disk_usage(os.environ.get("POLARS_TEMP_DIR", cwd)).free) / 1e9
            if free < MIN_FREE_GB:
                state["killed"] = f"killed_disk (free {free:.0f} GB < {MIN_FREE_GB} GB)"
            elif time.time() - t0 > timeout_h * 3600:
                state["killed"] = f"killed_timeout (> {timeout_h} h)"
            if state["killed"]:
                os.killpg(proc.pid, signal.SIGKILL); return
        except Exception:
            pass
        time.sleep(5)


t0 = time.time()
with open(f"{logdir}/{tag}.log", "w") as f:
    f.write(f"$ {' '.join(cmd)}\n# cwd {cwd}\n"); f.flush()
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    th = threading.Thread(target=watchdog, args=(proc, t0), daemon=True); th.start()
    rc = proc.wait()
ru = resource.getrusage(resource.RUSAGE_CHILDREN)
rec = dict(tag=tag, rc=rc, status=state["killed"] or ("ok" if rc == 0 else "failed"), wall_s=round(time.time() - t0, 1),
           user_s=round(ru.ru_utime, 1), sys_s=round(ru.ru_stime, 1), peak_rss_gb=round(ru.ru_maxrss / 1e9, 2),
           peak_tree_rss_gb=round(state["peak_tree_gb"], 2), finished=time.strftime("%Y-%m-%d %H:%M:%S"))
with open(f"{logdir}/resources.jsonl", "a") as f:
    f.write(json.dumps(rec) + "\n")
print(json.dumps(rec))
sys.exit(0 if rec["status"] == "ok" else 1)
