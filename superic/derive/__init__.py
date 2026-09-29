"""Derived phenotypes on top of harmonised concept files.

Order matters: grid -> oxygenation -> nee -> hourly -> sofa -> sepsis/shock -> aki -> vfd -> apache -> comorbidity.
"""
from __future__ import annotations

import logging

from . import aki, apache, comorbidity, grid, hourly, nee, oxygenation, sepsis, sofa, vfd

log = logging.getLogger("superic")

STEPS = {
    "grid": grid.build,
    "oxygenation": oxygenation.build,
    "nee": nee.build,
    "hourly": hourly.build,
    "sofa": sofa.build,
    "sepsis": sepsis.build,
    "aki": aki.build,
    "vfd": vfd.build,
    "apache": apache.build,
    "comorbidity": comorbidity.build,
}


def run(cfg, con, db, steps=None, force=False):
    for name, fn in STEPS.items():
        if steps and name not in steps:
            continue
        log.info("%s: derive %s", db, name)
        fn(cfg, con, db)
