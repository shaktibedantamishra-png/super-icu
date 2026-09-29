"""Concept extraction: mapping-driven, one scan per source table."""
from __future__ import annotations

import importlib
from types import SimpleNamespace

from . import engine

_ADAPTERS = {"mimic": "mimic", "nwicu": "nwicu", "eicu": "eicu", "hirid": "hirid", "amsterdam": "amsterdam"}


def adapter(db: str):
    mod = importlib.import_module(f".{_ADAPTERS[db]}", __name__)
    return SimpleNamespace(TABLES=mod.TABLES)


def run(cfg, con, db: str, concepts=None, force=False, tables=None):
    return engine.run(cfg, con, db, adapter(db), concepts=concepts, force=force, tables=tables)
