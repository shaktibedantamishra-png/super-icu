"""Figures from the validation tables (requires matplotlib; optional)."""
from __future__ import annotations

import pandas as pd


def render(out_dir):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return []
    made = []
    f = out_dir / "table3_sofa_bands.csv"
    if f.exists():
        df = pd.read_csv(f)
        dbs = list(dict.fromkeys(df.database))
        fig, axes = plt.subplots(1, len(dbs), figsize=(3.2 * len(dbs), 3), sharey=True)
        axes = [axes] if len(dbs) == 1 else axes
        for ax, d in zip(axes, dbs):
            sub = df[df.database == d]
            ax.bar(sub.band, sub.icu_mortality_pct, color="#4c72b0")
            ax.set_title(d, fontsize=9)
            ax.set_xlabel("Peak first-day SOFA", fontsize=8)
            ax.tick_params(labelsize=7)
        axes[0].set_ylabel("ICU mortality (%)")
        fig.tight_layout()
        fig.savefig(out_dir / "figure2_sofa_mortality.png", dpi=200)
        made.append("figure2_sofa_mortality.png")
    f = out_dir / "physiology_quantiles.csv"
    if f.exists():
        df = pd.read_csv(f)
        vars_ = list(dict.fromkeys(df.variable))
        fig, axes = plt.subplots(3, 4, figsize=(12, 8))
        for ax, v in zip(axes.flat, vars_):
            sub = df[df.variable == v].reset_index(drop=True)
            stats = [{"label": r.database, "whislo": r.p5, "q1": r.p25, "med": r.p50, "q3": r.p75, "whishi": r.p95,
                      "fliers": []} for r in sub.itertuples()]
            ax.bxp(stats, showfliers=False)
            ax.set_title(v, fontsize=9)
            ax.tick_params(axis="x", labelrotation=45, labelsize=6)
        fig.tight_layout()
        fig.savefig(out_dir / "figure3_physiology.png", dpi=200)
        made.append("figure3_physiology.png")
    return made
