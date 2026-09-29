"""End-to-end and unit tests on synthetic MIMIC-IV-format data (no credentialed data needed)."""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "synthetic"))

from make_synthetic import make  # noqa: E402

from superic import cohort, db, derive, extract, validate  # noqa: E402
from superic.config import load_config  # noqa: E402
from superic.derive.nee import normalised  # noqa: E402


@pytest.fixture(scope="session")
def run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("superic")
    src = make(tmp / "mimic", n_stays=60, seed=7)
    cfgfile = tmp / "paths.yaml"
    cfgfile.write_text(yaml.safe_dump({"sources": {"mimic": str(src)}, "output_dir": str(tmp / "out"),
                                       "duckdb": {"memory_limit": "1GB", "threads": 2}}))
    cfg = load_config(cfgfile)
    con = db.connect(cfg)
    cohort.build(cfg, con, "mimic")
    extract.run(cfg, con, "mimic")
    derive.run(cfg, con, "mimic")
    validate.run(cfg, con, ["mimic"])
    return cfg, con


def q(con, sql):
    return con.execute(sql).fetchall()


def test_cohort_first_stay_per_admission(run):
    cfg, con = run
    n = q(con, f"SELECT count(*), count(DISTINCT hadm_id) FROM {cohort.load(cfg, con, 'mimic')}")[0]
    assert n[0] == n[1] == 60


def test_concepts_written_with_standard_columns(run):
    cfg, con = run
    cols = [c[0] for c in q(con, f"DESCRIBE SELECT * FROM '{cfg.parquet('mimic', 'heart_rate')}'")]
    assert {"stay_id", "t_hours", "value", "source_id"} <= set(cols)
    assert q(con, f"SELECT max(t_hours) <= 672 FROM '{cfg.parquet('mimic', 'heart_rate')}'")[0][0]


def test_temperature_fahrenheit_converted(run):
    cfg, con = run
    lo, hi = q(con, f"SELECT min(value), max(value) FROM '{cfg.parquet('mimic', 'temperature_c')}'")[0]
    assert 30 < lo and hi < 45


def test_grid_and_sofa_ranges(run):
    cfg, con = run
    r = q(con, f"SELECT min(sofa_total), max(sofa_total), count(*) FROM '{cfg.parquet('mimic', 'hourly_sofa')}'")[0]
    assert r[0] >= 0 and r[1] <= 24 and r[2] > 0
    g = q(con, f"SELECT max(hour_offset) FROM '{cfg.parquet('mimic', 'hourly_grid')}'")[0][0]
    assert g < cfg.grid_max_hours["mimic"]


def test_validation_tables(run):
    cfg, con = run
    out = cfg.out("validation")
    for name in ["table1_cohorts", "table3_sofa_bands", "table4_sepsis", "tableS3_aki", "plausibility_screen"]:
        assert (out / f"{name}.csv").exists(), name


def test_sepsis_criterion_windows():
    """Baseline = min SOFA in [h-72, h-1]; peak = max SOFA in [h-48, h+24]; sepsis if peak - base >= 2."""
    from superic.derive.sepsis import _criterion
    con = duckdb.connect()
    con.execute("CREATE TABLE s AS SELECT 1::BIGINT stay_id, range::BIGINT hour_offset, "
                "CASE WHEN range < 30 THEN 1 ELSE 4 END AS sofa_total FROM range(0, 60)")
    con.execute("CREATE TABLE si AS SELECT 1::BIGINT stay_id, 35.6::DOUBLE si_t")
    r = con.execute(_criterion("s", "si")).fetchone()
    # h = 35 (truncated); baseline min over 0..34 = 1; peak over 0..59 = 4
    assert r[2] == 35 and r[3] == 1 and r[4] == 4 and r[6] is True and r[7] is True


def test_nee_unit_normalisation():
    con = duckdb.connect()
    def dose(drug, rate, unit, wt=80.0):
        return con.execute(f"SELECT {normalised(drug)} FROM (SELECT {rate}::DOUBLE rate, '{unit}' rate_unit, {wt}::DOUBLE wt)").fetchone()[0]
    assert dose("norepinephrine", 0.1, "mcg/kg/min") == pytest.approx(0.1)
    assert dose("norepinephrine", 8, "mcg/min") == pytest.approx(0.1)
    assert dose("norepinephrine", 0.48, "mg/hr") == pytest.approx(0.1)
    assert dose("vasopressin", 2.4, "units/hour") == pytest.approx(0.04)
    assert dose("angiotensin_ii", 20, "ng/kg/min") == pytest.approx(0.02)


def test_mappings_load():
    from superic.extract.engine import load_mapping
    for d in ["mimic", "eicu", "hirid", "nwicu", "amsterdam"]:
        assert len(load_mapping(d)) > 50, d


def test_dobutamine_scores_cardiovascular_two(run):
    cfg, con = run
    r = q(con, f"""SELECT count(*) FROM '{cfg.parquet('mimic', 'hourly_sofa')}' s
                   JOIN '{cfg.parquet('mimic', 'hourly_values')}' v USING (stay_id, hour_offset)
                   WHERE v.dobutamine = 1 AND coalesce(v.nee_max, 0) = 0""")[0][0]
    assert r > 0
    bad = q(con, f"""SELECT count(*) FROM '{cfg.parquet('mimic', 'hourly_sofa')}' s
                     JOIN '{cfg.parquet('mimic', 'hourly_values')}' v USING (stay_id, hour_offset)
                     WHERE v.dobutamine = 1 AND coalesce(v.nee_max, 0) = 0 AND s.sofa_cv < 2""")[0][0]
    assert bad == 0
    # dobutamine is not a vasopressor (septic shock definition)
    assert q(con, f"""SELECT count(*) FROM '{cfg.parquet('mimic', 'hourly_values')}'
                      WHERE dobutamine = 1 AND any_vasopressor AND coalesce(nee_max, 0) = 0""")[0][0] == 0


def test_neuro_not_assessable_without_all_gcs_components():
    """A missing (e.g. intubated) verbal score must give a NULL neurological score, not 4."""
    from types import SimpleNamespace
    from superic.derive import sofa
    con = duckdb.connect()
    con.execute("""CREATE TABLE hv AS SELECT 1::BIGINT stay_id, 0::BIGINT hour_offset, 4.0 gcs_eye_min,
                   NULL::DOUBLE gcs_verbal_min, 6.0 gcs_motor_min, NULL::DOUBLE pf_min, 0 mech_vent_signal,
                   200.0 plt_min, 0.5 bili_max, 80.0 map_min, NULL::DOUBLE nee_max, 0 dobutamine,
                   0.8 creat_max, NULL::DOUBLE uo_ml""")
    import superic.derive.sofa as S
    orig = S.concept
    S.concept = lambda cfg, db, name: "hv"
    try:
        r = con.execute(sofa.sofa_sql(SimpleNamespace(), "mimic")).fetchone()
    finally:
        S.concept = orig
    cols = [d[0] for d in con.description]
    assert r[cols.index("sofa_neuro")] is None
