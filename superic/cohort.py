"""Cohort construction (Table 1).

One row per ICU stay. Every cohort file has the same core columns:

    stay_id, hadm_id, subject_id, age, sex,
    icu_intime        TIMESTAMP (NULL for offset-based sources: eICU-CRD, AmsterdamUMCdb)
    icu_los_h         ICU length of stay, hours
    hosp_admit_h      hospital admission relative to ICU admission, hours (<= 0; NULL if unknown)
    hosp_disch_h      hospital discharge relative to ICU admission, hours (NULL if unknown)
    hosp_mortality    1/0, NULL where the release has no hospital endpoint
    death_h           death relative to ICU admission, hours, where recorded (any source)
    icu_mortality     1/0
    primary_endpoint  'hospital' or 'icu'

Selection rules reproduce the published cohorts exactly:

    MIMIC-IV 3.1     first ICU stay of each hospital admission             85,242
    eICU-CRD 2.0     unitvisitnumber = 1, age >= 18, unitdischargeoffset > 0  157,444
    HiRID 1.1.1      every admission in general_table                      33,905
    NWICU 0.1.0      first ICU stay of each patient, anchor_age <= 90        22,446
    AmsterdamUMCdb   first admission of each patient, lengthofstay >= 1 h    20,104
"""
from __future__ import annotations

import logging

from .db import csv, pq, write

log = logging.getLogger("superic")

CORE = """stay_id, hadm_id, subject_id, age, sex, icu_intime, icu_los_h, hosp_admit_h, hosp_disch_h,
          hosp_mortality, icu_mortality, primary_endpoint"""


def _hours(a, b):
    return f"(epoch({b}) - epoch({a})) / 3600.0"


def mimic_like_sql(icu_dir, hosp_dir, per: str, max_age: int | None, hosp_death: str) -> str:
    """MIMIC-IV and NWICU share a schema. `per` = hadm_id (MIMIC) or subject_id (NWICU)."""
    age_filter = f"AND p.anchor_age <= {max_age}" if max_age else ""
    return f"""
    WITH i AS (SELECT * FROM {csv(icu_dir / 'icustays.csv.gz')}),
    first AS (
        SELECT * FROM i QUALIFY row_number() OVER (PARTITION BY {per} ORDER BY intime, stay_id) = 1
    ),
    a AS (SELECT * FROM {csv(hosp_dir / 'admissions.csv.gz')}),
    p AS (SELECT * FROM {csv(hosp_dir / 'patients.csv.gz')})
    SELECT f.stay_id, f.hadm_id, f.subject_id,
           p.anchor_age AS age, p.gender AS sex,
           f.intime AS icu_intime, f.outtime AS icu_outtime,
           {_hours('f.intime', 'f.outtime')} AS icu_los_h,
           {_hours('f.intime', 'a.admittime')} AS hosp_admit_h,
           {_hours('f.intime', 'a.dischtime')} AS hosp_disch_h,
           a.deathtime, p.dod,
           {hosp_death} AS hosp_mortality,
           {_hours('f.intime', 'coalesce(a.deathtime, CAST(p.dod AS TIMESTAMP))')} AS death_h,
           CASE WHEN a.deathtime IS NOT NULL AND a.deathtime BETWEEN f.intime AND f.outtime THEN 1 ELSE 0 END
               AS icu_mortality,
           'hospital' AS primary_endpoint,
           f.first_careunit, a.admission_type, a.admission_location, a.discharge_location, a.race
    FROM first f
    JOIN a USING (hadm_id)
    JOIN p ON p.subject_id = f.subject_id
    -- 14 MIMIC-IV stays have no outtime; they are retained (no first-day SOFA row)
    WHERE f.intime IS NOT NULL AND p.anchor_age >= 18 {age_filter}
    """


def build_mimic(cfg, con):
    root = cfg.source("mimic")
    return mimic_like_sql(root / "icu", root / "hosp", per="hadm_id", max_age=None,
                          hosp_death="a.hospital_expire_flag")


def build_nwicu(cfg, con):
    root = cfg.source("nwicu")
    # NWICU hospital_expire_flag is almost never set; deathtime also carries 2,048 registry-only
    # deaths after discharge, which are not counted. In-hospital death = death between hospital
    # admission and 24 h after discharge.
    return mimic_like_sql(root / "nw_icu", root / "nw_hosp", per="subject_id", max_age=90,
                          hosp_death="CASE WHEN a.deathtime BETWEEN a.admittime AND a.dischtime + INTERVAL 24 HOUR "
                                     "THEN 1 ELSE 0 END")


def build_eicu(cfg, con):
    root = cfg.source("eicu")
    return f"""
    WITH e AS (SELECT * FROM {csv(root / 'patient.csv.gz', all_varchar='true')})
    SELECT CAST(patientunitstayid AS BIGINT) AS stay_id,
           CAST(patienthealthsystemstayid AS BIGINT) AS hadm_id,
           uniquepid AS subject_id,
           CASE WHEN age = '> 89' THEN 90 ELSE CAST(age AS INT) END AS age,
           gender AS sex,
           CAST(NULL AS TIMESTAMP) AS icu_intime,
           CAST(unitdischargeoffset AS DOUBLE) / 60 AS icu_los_h,
           CAST(hospitaladmitoffset AS DOUBLE) / 60 AS hosp_admit_h,
           CAST(hospitaldischargeoffset AS DOUBLE) / 60 AS hosp_disch_h,
           CASE WHEN hospitaldischargestatus = 'Expired' THEN 1 ELSE 0 END AS hosp_mortality,
           -- ICU death: hospital death recorded at or before ICU discharge
           CASE WHEN hospitaldischargestatus = 'Expired'
                 AND CAST(hospitaldischargeoffset AS INT) BETWEEN 0 AND CAST(unitdischargeoffset AS INT)
                THEN 1 ELSE 0 END AS icu_mortality,
           CASE WHEN hospitaldischargestatus = 'Expired' THEN CAST(hospitaldischargeoffset AS DOUBLE) / 60 END AS death_h,
           'hospital' AS primary_endpoint,
           CAST(hospitalid AS INT) AS hospitalid, unittype AS first_careunit, ethnicity AS race,
           CAST(admissionweight AS DOUBLE) AS admissionweight, CAST(admissionheight AS DOUBLE) AS admissionheight,
           hospitaldischargestatus, unitdischargestatus
    FROM e
    WHERE CAST(unitvisitnumber AS INT) = 1
      AND (age = '> 89' OR TRY_CAST(age AS INT) >= 18)
      AND CAST(unitdischargeoffset AS INT) > 0
    """


def build_hirid(cfg, con):
    root = cfg.source("hirid")
    gt = _first_existing(root, ["reference_data/general_table.csv", "_refdata_extracted/general_table.csv",
                                "general_table.csv"])
    obs = hirid_observation_glob(root)
    # ICU discharge is not released; it is taken as the last observation time.
    return f"""
    WITH g AS (SELECT * FROM {csv(gt)}),
    last_obs AS (
        SELECT patientid, max(datetime) AS last_dt
        FROM read_parquet({obs}) GROUP BY 1
    )
    SELECT CAST(g.patientid AS BIGINT) AS stay_id, CAST(g.patientid AS BIGINT) AS hadm_id,
           CAST(g.patientid AS BIGINT) AS subject_id,
           g.age, g.sex,
           g.admissiontime AS icu_intime,
           {_hours('g.admissiontime', 'l.last_dt')} AS icu_los_h,
           CAST(NULL AS DOUBLE) AS hosp_admit_h, CAST(NULL AS DOUBLE) AS hosp_disch_h,
           CAST(NULL AS INT) AS hosp_mortality,
           -- 239 admissions without discharge status are classified as survivors
           CASE WHEN g.discharge_status = 'dead' THEN 1 ELSE 0 END AS icu_mortality,
           CASE WHEN g.discharge_status = 'dead' THEN {_hours('g.admissiontime', 'l.last_dt')} END AS death_h,
           'icu' AS primary_endpoint,
           g.discharge_status
    FROM g LEFT JOIN last_obs l USING (patientid)
    """


def build_amsterdam(cfg, con):
    from .extract.amsterdam import source_file
    adm = source_file(cfg, "admissions")
    return f"""
    WITH a AS (SELECT * FROM {csv(adm)})
    SELECT CAST(admissionid AS BIGINT) AS stay_id, CAST(admissionid AS BIGINT) AS hadm_id,
           CAST(patientid AS BIGINT) AS subject_id,
           -- age is released in 10-year bins; the bin midpoint is used
           CASE agegroup WHEN '18-39' THEN 28.5 WHEN '40-49' THEN 44.5 WHEN '50-59' THEN 54.5
                         WHEN '60-69' THEN 64.5 WHEN '70-79' THEN 74.5 WHEN '80+' THEN 85 END AS age,
           CASE gender WHEN 'Man' THEN 'M' WHEN 'Vrouw' THEN 'F' END AS sex,
           CAST(NULL AS TIMESTAMP) AS icu_intime,
           (dischargedat - admittedat) / 3600000.0 AS icu_los_h,
           CAST(NULL AS DOUBLE) AS hosp_admit_h, CAST(NULL AS DOUBLE) AS hosp_disch_h,
           CAST(NULL AS INT) AS hosp_mortality,
           CASE WHEN destination = 'Overleden' THEN 1 ELSE 0 END AS icu_mortality,
           CASE WHEN dateofdeath IS NOT NULL THEN (dateofdeath - admittedat) / 3600000.0 END AS death_h,
           'icu' AS primary_endpoint,
           CAST(admittedat AS DOUBLE) AS admittedat, dischargedat, dateofdeath, agegroup,
           weightgroup, weightsource, heightgroup,
           {_bin_mid('weightgroup', 55, 115)} AS weight_kg,
           {_bin_mid('heightgroup', 155, 195)} AS height_cm,
           urgency, origin, specialty, location
    FROM a
    WHERE admissioncount = 1 AND lengthofstay >= 1
    """


def _bin_mid(col, low_open, high_open):
    """Midpoint of an AmsterdamUMCdb range bin ('60-69' -> 64.5, '59-' -> low, '110+' -> high)."""
    return (f"CASE WHEN {col} LIKE '%-%' AND {col} NOT LIKE '%-' "
            f"THEN (CAST(split_part({col}, '-', 1) AS DOUBLE) + CAST(split_part({col}, '-', 2) AS DOUBLE)) / 2 "
            f"WHEN {col} LIKE '%-' THEN {low_open} WHEN {col} LIKE '%+' THEN {high_open} END")


BUILDERS = {"mimic": build_mimic, "eicu": build_eicu, "hirid": build_hirid,
            "nwicu": build_nwicu, "amsterdam": build_amsterdam}


def _hirid_parts(root, kind: str) -> str:
    """SQL list of the unpacked raw_stage parquet parts (layout varies with how the tarball was
    unpacked; macOS '._*' resource-fork files are skipped)."""
    raw = root / "raw_stage"
    cands = sorted(p for p in raw.rglob("parquet") if p.is_dir() and kind in str(p.relative_to(raw)))
    for p in cands:
        files = sorted(f for f in p.glob("*.parquet") if not f.name.startswith("._"))
        if files:
            return "[" + ", ".join("'" + str(f).replace("'", "''") + "'" for f in files) + "]"
    raise FileNotFoundError(f"HiRID raw_stage {kind} parquet parts not found under {raw}")


def hirid_observation_glob(root) -> str:
    return _hirid_parts(root, "observation")


def hirid_pharma_glob(root) -> str:
    return _hirid_parts(root, "pharma")


def _first_existing(root, rels):
    for r in rels:
        if (root / r).exists():
            return root / r
    raise FileNotFoundError(f"None of {rels} found under {root}")


def build(cfg, con, db: str) -> int:
    sql = BUILDERS[db](cfg, con)
    return write(con, sql, cfg.parquet(db, "cohort"), f"{db}/cohort")


def load(cfg, con, db: str) -> str:
    """SQL relation for a built cohort."""
    return pq(cfg.parquet(db, "cohort"))
