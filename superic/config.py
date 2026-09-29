"""Configuration loading."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

DATABASES = ("mimic", "eicu", "hirid", "nwicu", "amsterdam")
REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_GRID = {"mimic": 336, "eicu": 336, "hirid": 336, "nwicu": 336, "amsterdam": 673}


@dataclass
class Config:
    sources: dict
    output_dir: Path
    duckdb: dict = field(default_factory=dict)
    grid_max_hours: dict = field(default_factory=lambda: dict(DEFAULT_GRID))
    apply_unit_corrections: bool = True
    chunk_cfg: dict = field(default_factory=dict)
    nee_sampling: str = "interval"
    scan_batch: int = 0
    amsterdam_transcode_numericitems: bool = False

    def chunks(self, db: str) -> int:
        """Number of stay chunks for memory-heavy derivations (config: chunks.<db>)."""
        default = {"eicu": 8, "mimic": 4, "hirid": 4, "nwicu": 1, "amsterdam": 2}
        return int((self.chunk_cfg or {}).get(db, default.get(db, 1)))

    def source(self, db: str) -> Path:
        p = self.sources.get(db)
        if not p:
            raise KeyError(f"No source path configured for '{db}' (config: sources.{db})")
        return Path(os.path.expanduser(p))

    def out(self, db: str | None = None) -> Path:
        p = self.output_dir if db is None else self.output_dir / db
        p.mkdir(parents=True, exist_ok=True)
        return p

    def parquet(self, db: str, name: str) -> Path:
        return self.out(db) / f"{name}.parquet"


def load_config(path: str | os.PathLike | None = None) -> Config:
    path = Path(path or os.environ.get("SUPERIC_CONFIG", REPO_ROOT / "config" / "paths.yaml"))
    if not path.exists():
        raise FileNotFoundError(
            f"Config not found: {path}. Copy config/paths.example.yaml to config/paths.yaml and edit it."
        )
    raw = yaml.safe_load(path.read_text()) or {}
    grid = dict(DEFAULT_GRID)
    grid.update(raw.get("grid_max_hours") or {})
    base = path.parent.parent if path.parent.name == "config" else path.parent
    out = Path(os.path.expanduser(raw.get("output_dir", "./superic_output")))
    if not out.is_absolute():
        out = (base / out).resolve()
    duck = raw.get("duckdb") or {}
    if duck.get("temp_directory") and not Path(duck["temp_directory"]).is_absolute():
        duck["temp_directory"] = str((base / duck["temp_directory"]).resolve())
    return Config(
        sources=raw.get("sources") or {},
        output_dir=out,
        duckdb=duck,
        grid_max_hours=grid,
        apply_unit_corrections=bool(raw.get("apply_unit_corrections", True)),
        chunk_cfg=raw.get("chunks") or {},
        nee_sampling=raw.get("nee_sampling", "interval"),
        scan_batch=int(raw.get("scan_batch", 0) or 0),
        amsterdam_transcode_numericitems=bool(raw.get("amsterdam_transcode_numericitems", False)),
    )
