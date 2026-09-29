"""Source-table adapters for MIMIC-IV 3.1 (and NWICU 0.1.0, which shares the schema)."""
from __future__ import annotations

from ..db import csv, pq
from .antibiotics import abx_filter_sql

ROOT_DB = "mimic"
ICU, HOSP = "icu", "hosp"


def _paths(cfg, db):
    root = cfg.source(db)
    if db == "nwicu":
        return root / "nw_icu", root / "nw_hosp"
    return root / ICU, root / HOSP


def _cohort(cfg, db):
    return pq(cfg.parquet(db, "cohort"))


def _in(ids):
    return ", ".join(f"'{i}'" for i in ids)


def _t(col):
    return f"(epoch(CAST({col} AS TIMESTAMP)) - epoch(c.icu_intime)) / 3600.0"


def make_tables(db: str):
    def chartevents(cfg, con, ids):
        icu, _ = _paths(cfg, db)
        return f"""
        SELECT CAST(e.stay_id AS BIGINT) AS stay_id, {_t('e.charttime')} AS t_hours,
               TRY_CAST(e.valuenum AS DOUBLE) AS value, e.value AS value_str, e.valueuom AS unit_raw,
               e.itemid AS source_id, CAST(e.charttime AS TIMESTAMP) AS charttime
        FROM {csv(icu / 'chartevents.csv.gz', all_varchar='true')} e
        JOIN {_cohort(cfg, db)} c ON c.stay_id = CAST(e.stay_id AS BIGINT)
        WHERE e.itemid IN ({_in(ids)})"""

    def labevents(cfg, con, ids):
        _, hosp = _paths(cfg, db)
        return f"""
        SELECT c.stay_id, {_t('e.charttime')} AS t_hours,
               TRY_CAST(e.valuenum AS DOUBLE) AS value, e.value AS value_str, e.valueuom AS unit_raw,
               e.itemid AS source_id, CAST(e.charttime AS TIMESTAMP) AS charttime
        FROM {csv(hosp / 'labevents.csv.gz', all_varchar='true')} e
        JOIN {_cohort(cfg, db)} c ON c.hadm_id = TRY_CAST(e.hadm_id AS BIGINT)
        WHERE e.itemid IN ({_in(ids)})"""

    def outputevents(cfg, con, ids):
        icu, _ = _paths(cfg, db)
        return f"""
        SELECT CAST(e.stay_id AS BIGINT) AS stay_id, {_t('e.charttime')} AS t_hours,
               TRY_CAST(e.value AS DOUBLE) AS value, CAST(NULL AS VARCHAR) AS value_str, e.valueuom AS unit_raw,
               e.itemid AS source_id, CAST(e.charttime AS TIMESTAMP) AS charttime
        FROM {csv(icu / 'outputevents.csv.gz', all_varchar='true')} e
        JOIN {_cohort(cfg, db)} c ON c.stay_id = CAST(e.stay_id AS BIGINT)
        WHERE e.itemid IN ({_in(ids)})"""

    def inputevents(cfg, con, ids):
        icu, _ = _paths(cfg, db)
        return f"""
        SELECT CAST(e.stay_id AS BIGINT) AS stay_id,
               {_t('e.starttime')} AS t_start, {_t('e.endtime')} AS t_end,
               TRY_CAST(e.rate AS DOUBLE) AS rate, e.rateuom AS rate_unit,
               TRY_CAST(e.amount AS DOUBLE) AS amount, e.amountuom AS amount_unit,
               TRY_CAST(e.patientweight AS DOUBLE) AS weight_kg,
               e.itemid AS source_id, e.statusdescription AS status,
               CAST(e.starttime AS TIMESTAMP) AS starttime, CAST(e.endtime AS TIMESTAMP) AS endtime
        FROM {csv(icu / 'inputevents.csv.gz', all_varchar='true')} e
        JOIN {_cohort(cfg, db)} c ON c.stay_id = CAST(e.stay_id AS BIGINT)
        WHERE e.itemid IN ({_in(ids)})"""

    def procedureevents(cfg, con, ids):
        icu, _ = _paths(cfg, db)
        return f"""
        SELECT CAST(e.stay_id AS BIGINT) AS stay_id,
               {_t('e.starttime')} AS t_start, {_t('e.endtime')} AS t_end,
               TRY_CAST(e.value AS DOUBLE) AS rate, e.valueuom AS rate_unit,
               CAST(NULL AS DOUBLE) AS amount, CAST(NULL AS VARCHAR) AS amount_unit,
               TRY_CAST(e.patientweight AS DOUBLE) AS weight_kg,
               e.itemid AS source_id, e.statusdescription AS status,
               CAST(e.starttime AS TIMESTAMP) AS starttime, CAST(e.endtime AS TIMESTAMP) AS endtime
        FROM {csv(icu / 'procedureevents.csv.gz', all_varchar='true')} e
        JOIN {_cohort(cfg, db)} c ON c.stay_id = CAST(e.stay_id AS BIGINT)
        WHERE e.itemid IN ({_in(ids)})"""

    def microbiologyevents(cfg, con, ids):
        _, hosp = _paths(cfg, db)
        f = hosp / "microbiologyevents.csv.gz"
        if not f.exists():
            return _empty_event()
        # one row per specimen (micro_specimen_id); charttime falls back to chartdate
        return f"""
        WITH m AS (
            SELECT subject_id, hadm_id, micro_specimen_id, spec_itemid, spec_type_desc,
                   CAST(coalesce(charttime, chartdate) AS TIMESTAMP) AS ct
            FROM {csv(f, all_varchar='true')}
            QUALIFY row_number() OVER (PARTITION BY micro_specimen_id ORDER BY charttime) = 1
        )
        SELECT c.stay_id, {_t('m.ct')} AS t_hours, m.spec_type_desc AS value_str,
               m.spec_itemid AS source_id, m.ct AS charttime
        FROM m JOIN {_cohort(cfg, db)} c
          ON c.subject_id = CAST(m.subject_id AS BIGINT)
         AND (c.hadm_id = TRY_CAST(m.hadm_id AS BIGINT)
              OR (m.hadm_id IS NULL AND m.ct BETWEEN c.icu_intime + to_hours(CAST(c.hosp_admit_h AS BIGINT))
                                              AND c.icu_intime + to_hours(CAST(ceil(c.hosp_disch_h) AS BIGINT))))"""

    def prescriptions_abx(cfg, con, ids):
        _, hosp = _paths(cfg, db)
        return f"""
        SELECT c.stay_id, {_t('p.starttime')} AS t_hours, p.drug AS value_str, 'abx' AS source_id,
               p.route, CAST(p.starttime AS TIMESTAMP) AS charttime, CAST(p.stoptime AS TIMESTAMP) AS stoptime
        FROM {csv(hosp / 'prescriptions.csv.gz', all_varchar='true')} p
        JOIN {_cohort(cfg, db)} c ON c.hadm_id = TRY_CAST(p.hadm_id AS BIGINT)
        WHERE p.starttime IS NOT NULL AND {abx_filter_sql('p.drug', 'p.route')}"""

    def diagnoses_icd(cfg, con, ids):
        _, hosp = _paths(cfg, db)
        return f"""
        SELECT c.stay_id, CAST(d.seq_num AS INT) AS seq_num, d.icd_code AS value_str,
               CAST(d.icd_version AS INT) AS icd_version, CAST(NULL AS DOUBLE) AS value,
               CAST(NULL AS VARCHAR) AS unit_raw, 'icd' AS source_id
        FROM {csv(hosp / 'diagnoses_icd.csv.gz', all_varchar='true')} d
        JOIN {_cohort(cfg, db)} c ON c.hadm_id = CAST(d.hadm_id AS BIGINT)"""

    return {
        "chartevents": chartevents, "labevents": labevents, "outputevents": outputevents,
        "inputevents": inputevents, "procedureevents": procedureevents,
        "microbiologyevents": microbiologyevents, "prescriptions_abx": prescriptions_abx,
        "diagnoses_icd": diagnoses_icd,
    }


def _empty_event():
    return ("SELECT CAST(NULL AS BIGINT) AS stay_id, CAST(NULL AS DOUBLE) AS t_hours, "
            "CAST(NULL AS VARCHAR) AS value_str, CAST(NULL AS VARCHAR) AS source_id, "
            "CAST(NULL AS TIMESTAMP) AS charttime WHERE FALSE")


TABLES = make_tables("mimic")
