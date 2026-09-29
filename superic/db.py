"""DuckDB helpers: connection, parquet I/O, logging of row counts."""
from __future__ import annotations

import logging
import time
from pathlib import Path

import duckdb

log = logging.getLogger("superic")


def connect(cfg) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    d = cfg.duckdb or {}
    con.execute(f"SET memory_limit='{d.get('memory_limit', '4GB')}'")
    con.execute(f"SET threads={int(d.get('threads', 4))}")
    con.execute("SET preserve_insertion_order=false")
    tmp = d.get("temp_directory")
    if tmp:
        Path(tmp).mkdir(parents=True, exist_ok=True)
        con.execute(f"SET temp_directory='{tmp}'")
    return con


def q(path) -> str:
    """Quote a path for use inside SQL."""
    return "'" + str(path).replace("'", "''") + "'"


def csv(path, **opts) -> str:
    """read_csv expression for a (possibly gzipped) CSV."""
    opts.setdefault("quote", "'\"'")  # the sniffer can miss quoting that first appears deep in a file
    opts.setdefault("escape", "'\"'")
    extra = "".join(f", {k}={v}" for k, v in opts.items())
    return f"read_csv({q(path)}, header=true, auto_detect=true{extra})"


def pq(path) -> str:
    return f"read_parquet({q(path)})"


def write(con, sql: str, path: Path, label: str | None = None) -> int:
    """Materialise `sql` to a ZSTD parquet file; returns row count."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.tmp")
    t0 = time.time()
    res = con.execute(f"COPY ({sql}) TO {q(tmp)} (FORMAT PARQUET, COMPRESSION ZSTD)").fetchone()
    n = int(res[0]) if res else -1
    _wait(tmp)
    tmp.replace(path)
    _wait(path, con)
    log.info("wrote %-45s %12s rows  %6.1fs", label or path.name, f"{n:,}", time.time() - t0)
    return n


def write_chunked(con, make_sql, path: Path, n_chunks: int, label: str | None = None) -> int:
    """Run make_sql(k, n) for k in 0..n-1 (each restricted to stay_id % n = k) and
    concatenate the parts into one parquet file. Keeps memory bounded on small machines."""
    path = Path(path)
    if n_chunks <= 1:
        return write(con, make_sql(0, 1), path, label)
    parts = path.parent / f"_{path.stem}_parts_{_fingerprint(make_sql(0, n_chunks))}"
    parts.mkdir(parents=True, exist_ok=True)
    for k in range(n_chunks):
        part = parts / f"part{k:02d}_of{n_chunks:02d}.parquet"
        if part.exists():  # resume an interrupted run
            continue
        write(con, make_sql(k, n_chunks), part, f"{label or path.stem} [{k + 1}/{n_chunks}]")
    n = write(con, f"SELECT * FROM read_parquet({q(str(parts / f'*_of{n_chunks:02d}.parquet'))})", path, label)
    for f in parts.glob("*.parquet"):
        remove(f)
    remove(parts)
    return n


def _fingerprint(sql: str) -> str:
    """Hash of the SQL and the modification times of the files it reads, so interrupted runs
    resume only when inputs are unchanged."""
    import hashlib
    import re
    h = hashlib.sha1(sql.encode())
    for f in sorted(set(re.findall(r"'([^']+\.parquet)'", sql))):
        p = Path(f)
        h.update(f"{f}:{p.stat().st_mtime if p.exists() else 0}".encode())
    return h.hexdigest()[:10]


def remove(path):
    """Best-effort delete (some mounted folders refuse deletion)."""
    try:
        Path(path).rmdir() if Path(path).is_dir() else Path(path).unlink(missing_ok=True)
    except OSError as e:
        log.debug("could not remove %s: %s", path, e)


def _wait(path, con=None, timeout: float = 60.0):
    """Some network/FUSE mounts expose newly written or renamed files with a delay:
    wait until the file exists (and, given a connection, until DuckDB can open it)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if Path(path).exists():
            if con is None:
                return
            try:
                con.execute(f"SELECT 1 FROM read_parquet({q(path)}) LIMIT 0")
                return
            except duckdb.IOException:
                pass
        time.sleep(0.25)


def exists(path) -> bool:
    return Path(path).exists()
