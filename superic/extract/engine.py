"""Generic, mapping-driven concept extraction.

Each database has a YAML mapping (cde/mappings/<db>.yaml) that assigns every
harmonised concept to a source table, a list of source identifiers (itemids,
variableids, labnames, drug patterns ...) and, where needed, a per-identifier
unit-conversion expression in terms of `value` and `unit_raw`.

Each database adapter exposes, per source table, a SQL template that returns
standardised rows for a set of identifiers. The engine scans every source
table **once**: it selects the union of identifiers needed by all concepts
mapped to that table into a temporary parquet, then splits it per concept,
applying conversions. Output files are written to <output_dir>/<db>/<concept>.parquet.

Standard output schemas
-----------------------
point      stay_id, t_hours, value, value_str, unit_raw, source_id [, charttime]
interval   stay_id, t_start, t_end, rate, rate_unit, amount, amount_unit, source_id [, weight_kg]
event      stay_id, t_hours, value_str, source_id
static     stay_id, value, unit_raw, source_id

`t_hours` is hours from ICU admission (float). Point/event rows are kept
from `window_start` (default -48 h; hospital-level labs keep the whole
hospital admission) up to the grid horizon (28 days).
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..config import REPO_ROOT
from ..db import pq, remove, write

log = logging.getLogger("superic")

MAX_T_HOURS = 28 * 24
ENGINE_VERSION = "2"  # bump when extraction semantics change, to invalidate existing concept files


@dataclass
class Concept:
    name: str
    table: str
    ids: list = field(default_factory=list)
    convert: dict = field(default_factory=dict)   # id -> SQL expr in value/unit_raw ("*" = all ids)
    kind: str = "point"                            # point | interval | event | static
    where: str | None = None                       # extra SQL filter on standardised rows
    window: str = "icu"                            # icu | hospital
    correction: str | None = None                  # SQL expr applied when apply_unit_corrections
    columns: dict = field(default_factory=dict)    # extra output columns {name: SQL on raw row}
    spec_hash: str = ""                            # fingerprint of the mapping entry (staleness check)


def load_mapping(db: str) -> dict[str, Concept]:
    path = REPO_ROOT / "cde" / "mappings" / f"{db}.yaml"
    raw = yaml.safe_load(path.read_text())
    out = {}
    for name, spec in (raw.get("concepts") or {}).items():
        if spec is None or spec.get("available") is False:
            continue
        ids = spec.get("ids", [])
        if isinstance(ids, dict):  # {id: conversion}
            conv = {str(k): v for k, v in ids.items() if v}
            ids = list(ids.keys())
        else:
            conv = {}
        if spec.get("convert"):
            conv["*"] = spec["convert"]
        out[name] = Concept(name=name, table=spec["table"], ids=ids, convert=conv,
                            kind=spec.get("kind", "point"), where=spec.get("where"),
                            window=spec.get("window", "icu"), correction=spec.get("correction"),
                            columns=spec.get("columns") or {},
                            spec_hash=hashlib.sha1(json.dumps(spec, sort_keys=True, default=str).encode())
                            .hexdigest()[:12])
    return out


def _sql_list(ids) -> str:
    return ", ".join("'" + str(i).replace("'", "''") + "'" for i in ids)


def _value_expr(c: Concept, apply_corrections: bool, base: str = "value") -> str:
    specific = {k: v for k, v in c.convert.items() if k != "*"}
    default = c.convert.get("*", base)
    if specific:
        cases = " ".join(f"WHEN source_id = '{k}' THEN ({v})" for k, v in specific.items())
        expr = f"CASE {cases} ELSE ({default}) END"
    else:
        expr = f"({default})"
    if apply_corrections and c.correction:
        expr = c.correction.replace(base, f"({expr})")
    return expr


def run(cfg, con, db: str, adapter, concepts: list[str] | None = None, force: bool = False,
        tables: list[str] | None = None) -> dict:
    """Extract concepts for one database. Returns {concept: rows}."""
    mapping = load_mapping(db)
    if concepts:
        missing = set(concepts) - set(mapping)
        if missing:
            raise KeyError(f"{db}: concepts not in mapping: {sorted(missing)}")
        mapping = {k: v for k, v in mapping.items() if k in concepts}
    if tables:
        mapping = {k: v for k, v in mapping.items() if v.table in tables}
    state_file = cfg.out(db) / "_extract_state.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}

    def fingerprint(c):
        return f"{ENGINE_VERSION}:{c.spec_hash}:{int(bool(cfg.apply_unit_corrections))}"

    if not force:
        # skip only concept files that exist AND were built from the current mapping entry
        current = {k: v for k, v in mapping.items()
                   if cfg.parquet(db, k).exists() and state.get(k) == fingerprint(v)}
        stale = [k for k in mapping if cfg.parquet(db, k).exists() and k not in current]
        if current:
            log.info("%s: %d concept files up to date, skipped (use --force to rebuild)", db, len(current))
        if stale:
            log.info("%s: %d concept files outdated by mapping/config changes, rebuilding: %s",
                     db, len(stale), ", ".join(sorted(stale)[:12]) + (" ..." if len(stale) > 12 else ""))
        mapping = {k: v for k, v in mapping.items() if k not in current}
    if not mapping:
        log.info("%s: nothing to extract", db)
        return {}

    by_table: dict[str, list[Concept]] = {}
    for c in mapping.values():
        by_table.setdefault(c.table, []).append(c)

    counts = {}
    tmpdir = cfg.out(db) / "_scan"
    tmpdir.mkdir(exist_ok=True)
    batch = int(getattr(cfg, "scan_batch", 0) or 0)
    for table, all_cs in sorted(by_table.items()):
        if table not in adapter.TABLES:
            raise KeyError(f"{db}: adapter has no source table '{table}'")
        spec = adapter.TABLES[table]
        # one scan per table; optionally split into batches of concepts to bound temporary disk use
        groups = [all_cs[i:i + batch] for i in range(0, len(all_cs), batch)] if batch else [all_cs]
        for cs in groups:
            ids = sorted({str(i) for c in cs for i in c.ids})
            log.info("%s: scanning %s for %d concepts (%d ids)", db, table, len(cs), len(ids))
            scan = tmpdir / f"{table}.parquet"
            write(con, spec(cfg, con, ids), scan, f"{db}/_scan/{table}")
            for c in cs:
                counts[c.name] = _split(cfg, con, db, c, scan, adapter)
                state[c.name] = fingerprint(c)
                state_file.write_text(json.dumps(state, indent=1, sort_keys=True))
            remove(scan)
    return counts


def _split(cfg, con, db, c: Concept, scan: Path, adapter) -> int:
    rel = pq(scan)
    idf = f"source_id IN ({_sql_list(c.ids)})" if c.ids else "TRUE"
    extra = f"AND ({c.where})" if c.where else ""
    if c.kind == "point":
        lo = "TRUE" if c.window == "hospital" else "t_hours >= -48"
        cols = "".join(f", ({expr}) AS {col}" for col, expr in c.columns.items())
        sql = f"""SELECT * REPLACE ({_value_expr(c, cfg.apply_unit_corrections)} AS value){cols}
                  FROM {rel} WHERE {idf} {extra} AND {lo} AND t_hours <= {MAX_T_HOURS}"""
        sql = f"SELECT * FROM ({sql}) WHERE value IS NOT NULL OR value_str IS NOT NULL"
    elif c.kind == "interval":
        sql = f"""SELECT * REPLACE ({_value_expr(c, cfg.apply_unit_corrections, 'rate')} AS rate)
                  FROM {rel} WHERE {idf} {extra} AND t_start <= {MAX_T_HOURS}"""
    elif c.kind == "event":
        lo = "TRUE" if c.window == "hospital" else "t_hours >= -48"
        sql = f"SELECT * FROM {rel} WHERE {idf} {extra} AND {lo} AND t_hours <= {MAX_T_HOURS}"
    elif c.kind == "static":
        sql = f"SELECT * REPLACE ({_value_expr(c, cfg.apply_unit_corrections)} AS value) FROM {rel} WHERE {idf} {extra}"
    else:
        raise ValueError(c.kind)
    return write(con, sql, cfg.parquet(db, c.name), f"{db}/{c.name}")
