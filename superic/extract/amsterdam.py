"""Source-table adapters for AmsterdamUMCdb 1.0.2.

Times are milliseconds on a relative axis; t_hours = (time - admittedat) / 3.6e6.
numericitems.csv is ~80 GB; if the released numericitems.zip fails to extract with standard
tools (Deflate64), extract it with p7zip (`7z x numericitems.zip`).
"""
from __future__ import annotations

import logging
from pathlib import Path

from ..db import _wait, csv, pq

log = logging.getLogger("superic")

# Files transcoded once from Windows-1252 to UTF-8 (DuckDB's latin-1 reader rejects the few
# 0x80-0x9F bytes, e.g. a single 0x92 in listitems). numericitems (~80 GB) is read as latin-1
# directly unless `amsterdam_transcode_numericitems: true` is set in the config.
TRANSCODE = {"listitems", "drugitems", "processitems", "admissions"}


def _cohort(cfg):
    return pq(cfg.parquet("amsterdam", "cohort"))


def _in_int(ids):
    return ", ".join(str(int(i)) for i in ids)


def utf8_copy(cfg, src: Path) -> Path:
    """Stream-transcode a Windows-1252 file to UTF-8 under <output_dir>/amsterdam/_utf8 (cached)."""
    dst_dir = cfg.out("amsterdam") / "_utf8"
    dst_dir.mkdir(exist_ok=True)
    dst = dst_dir / (src.stem + ".csv")
    if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
        return dst
    log.info("amsterdam: transcoding %s to UTF-8", src.name)
    tmp = dst.with_suffix(".tmp")
    with open(src, "rb") as fi, open(tmp, "wb") as fo:
        while block := fi.read(1 << 26):
            fo.write(block.decode("cp1252", errors="replace").encode("utf-8"))
    tmp.replace(dst)
    _wait(dst)
    return dst


def source_file(cfg, name: str) -> Path:
    root = cfg.source("amsterdam")
    for cand in (root / f"{name}.csv", root / f"{name}.tab"):
        if cand.exists():
            if name in TRANSCODE or (name == "numericitems" and getattr(cfg, "amsterdam_transcode_numericitems", False)):
                return utf8_copy(cfg, cand)
            return cand
    raise FileNotFoundError(f"{name}.csv not found in {root}")


def _f(cfg, name):
    path = source_file(cfg, name)
    enc = {} if path.parent.name == "_utf8" else {"encoding": "'latin-1'"}
    return csv(path, all_varchar="true", **enc)


def _t(col):
    return f"(TRY_CAST({col} AS DOUBLE) - c.admittedat) / 3600000.0"


def numericitems(cfg, con, ids):
    return f"""
    SELECT c.stay_id, {_t('n.measuredat')} AS t_hours, TRY_CAST(n.value AS DOUBLE) AS value,
           CAST(NULL AS VARCHAR) AS value_str, n.unit AS unit_raw, n.itemid AS source_id
    FROM {_f(cfg, 'numericitems')} n JOIN {_cohort(cfg)} c ON c.stay_id = TRY_CAST(n.admissionid AS BIGINT)
    WHERE n.itemid IN ({", ".join(f"'{int(i)}'" for i in ids)})"""


def listitems(cfg, con, ids):
    return f"""
    SELECT c.stay_id, {_t('l.measuredat')} AS t_hours, TRY_CAST(l.valueid AS DOUBLE) AS value,
           l.value AS value_str, CAST(NULL AS VARCHAR) AS unit_raw, l.itemid AS source_id
    FROM {_f(cfg, 'listitems')} l JOIN {_cohort(cfg)} c ON c.stay_id = TRY_CAST(l.admissionid AS BIGINT)
    WHERE l.itemid IN ({", ".join(f"'{int(i)}'" for i in ids)})"""


def processitems(cfg, con, ids):
    return f"""
    SELECT c.stay_id, {_t('p.start')} AS t_start, {_t('p.stop')} AS t_end,
           CAST(NULL AS DOUBLE) AS rate, CAST(NULL AS VARCHAR) AS rate_unit, CAST(NULL AS DOUBLE) AS amount,
           CAST(NULL AS VARCHAR) AS amount_unit, CAST(NULL AS DOUBLE) AS weight_kg, p.itemid AS source_id,
           p.item AS status
    FROM {_f(cfg, 'processitems')} p JOIN {_cohort(cfg)} c ON c.stay_id = TRY_CAST(p.admissionid AS BIGINT)
    WHERE p.itemid IN ({", ".join(f"'{int(i)}'" for i in ids)})"""


def drugitems(cfg, con, ids):
    """Continuous infusions: `dose` per `doserateunit` (uur = hour); per-kg when doserateperkg = 1."""
    unit = """lower(d.doseunit) || CASE WHEN d.doserateperkg = '1' THEN '/kg' ELSE '' END || '/' ||
              CASE lower(d.doserateunit) WHEN 'uur' THEN 'hr' WHEN 'min' THEN 'min' ELSE lower(d.doserateunit) END"""
    return f"""
    SELECT c.stay_id, {_t('d.start')} AS t_start, {_t('d.stop')} AS t_end,
           TRY_CAST(d.dose AS DOUBLE) AS rate,
           replace(replace({unit}, 'µg', 'mcg'), 'e/', 'units/') AS rate_unit,
           TRY_CAST(d.administered AS DOUBLE) AS amount, d.administeredunit AS amount_unit,
           c.weight_kg, d.itemid AS source_id, d.item AS status
    FROM {_f(cfg, 'drugitems')} d JOIN {_cohort(cfg)} c ON c.stay_id = TRY_CAST(d.admissionid AS BIGINT)
    WHERE d.itemid IN ({", ".join(f"'{int(i)}'" for i in ids)}) AND d.iscontinuous = '1'"""


def drugitems_event(cfg, con, ids):
    return f"""
    SELECT c.stay_id, {_t('d.start')} AS t_hours, d.item AS value_str, d.itemid AS source_id
    FROM {_f(cfg, 'drugitems')} d JOIN {_cohort(cfg)} c ON c.stay_id = TRY_CAST(d.admissionid AS BIGINT)
    WHERE d.itemid IN ({", ".join(f"'{int(i)}'" for i in ids)})"""


def admission_static(cfg, con, ids):
    """Admission weight/height are released as 10-kg / 10-cm bins; the bin midpoint is used."""
    return f"""
    SELECT stay_id, 0.0 AS t_hours, v AS value, g AS value_str, 'imputed_bin_midpoint' AS unit_raw, source_id
    FROM (
        SELECT stay_id, 'weight' AS source_id, weightgroup AS g, weight_kg AS v FROM {_cohort(cfg)}
        UNION ALL
        SELECT stay_id, 'height', heightgroup, height_cm FROM {_cohort(cfg)}
    ) WHERE source_id IN ({", ".join(f"'{i}'" for i in ids)})"""


TABLES = {"numericitems": numericitems, "listitems": listitems, "processitems": processitems,
          "drugitems": drugitems, "drugitems_event": drugitems_event, "admission_static": admission_static}
