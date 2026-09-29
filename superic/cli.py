"""Command-line entry point.

    superic cohort   [--db mimic ...]
    superic extract  [--db mimic ...] [--concept heart_rate ...] [--force]
    superic derive   [--db mimic ...] [--step grid sofa ...]
    superic validate [--db mimic ...]
    superic all      [--db mimic ...]
"""
from __future__ import annotations

import argparse
import logging
import sys
import time

from . import cohort, db as dbmod, extract
from .config import DATABASES, load_config


def main(argv=None):
    ap = argparse.ArgumentParser(prog="superic", description="Super-ICU harmonisation pipeline")
    ap.add_argument("command", choices=["cohort", "extract", "derive", "validate", "all"])
    ap.add_argument("--config", help="path to paths.yaml (default: config/paths.yaml or $SUPERIC_CONFIG)")
    ap.add_argument("--db", nargs="+", choices=DATABASES, default=list(DATABASES))
    ap.add_argument("--concept", nargs="+", help="extract only these concepts")
    ap.add_argument("--table", nargs="+", help="extract only concepts mapped to these source tables")
    ap.add_argument("--step", nargs="+", help="derive only these steps")
    ap.add_argument("--force", action="store_true",
                    help="re-extract every concept even if its file exists and is up to date "
                         "(files built from an older mapping/config are rebuilt automatically)")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    cfg = load_config(a.config)
    con = dbmod.connect(cfg)
    t0 = time.time()

    from . import derive, validate  # noqa: late import keeps `superic cohort` light

    for db in a.db:
        if a.command in ("cohort", "all"):
            cohort.build(cfg, con, db)
        if a.command in ("extract", "all"):
            extract.run(cfg, con, db, concepts=a.concept, force=a.force, tables=a.table)
        if a.command in ("derive", "all"):
            derive.run(cfg, con, db, steps=a.step, force=a.force)
    if a.command in ("validate", "all"):
        validate.run(cfg, con, a.db)
    logging.info("done in %.1f min", (time.time() - t0) / 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
