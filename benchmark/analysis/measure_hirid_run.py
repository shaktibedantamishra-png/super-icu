import subprocess, sys, time, resource, json
tag, cmd, cwd = sys.argv[1], sys.argv[2], sys.argv[3]
t = time.time()
with open(f"logs/{tag}.log", "w") as f:
    rc = subprocess.call(cmd, shell=True, cwd=cwd, stdout=f, stderr=subprocess.STDOUT)
ru = resource.getrusage(resource.RUSAGE_CHILDREN)
rec = dict(tag=tag, rc=rc, wall_s=round(time.time() - t, 1), user_s=round(ru.ru_utime, 1), sys_s=round(ru.ru_stime, 1), peak_rss_gb=round(ru.ru_maxrss / 1e9, 2))
open("logs/resources.jsonl", "a").write(json.dumps(rec) + "\n"); print(rec)
