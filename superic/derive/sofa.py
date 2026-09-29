"""Hourly SOFA and qSOFA.

SOFA at hour h scores the worst value of each input over the trailing 24-hour window
[h-23, h] (Vincent 1996 thresholds):

  respiratory     PaO2/FiO2 <400:1, <300:2, <200 with invasive ventilation:3, <100 with ventilation:4
  coagulation     platelets <150:1, <100:2, <50:3, <20:4 (x10^3/uL)
  hepatic         bilirubin >=1.2:1, >=2:2, >=6:3, >=12:4 (mg/dL)
  cardiovascular  MAP <70:1; dobutamine (any dose):2; norepinephrine-equivalent <=0.1:3, >0.1:4
                  (mcg/kg/min)
  neurological    lowest GCS (component-wise minima) 13-14:1, 10-12:2, 6-9:3, <6:4; not assessable
                  (NULL) unless eye, verbal and motor are all available in the window. Hours with
                  an intubated verbal response (MIMIC-IV "No Response-ETT", AmsterdamUMCdb
                  "Geintubeerd") and no assessable verbal score are imputed GCS 15 (neuro 0);
                  `sofa_neuro_imputed` flags windows containing such hours
  renal           creatinine >=1.2:1, >=2:2, >=3.5:3, >=5:4 (mg/dL) or 24-h urine <500 mL:3, <200 mL:4
                  (urine criterion only once a full 24-h window exists, h >= 23; scored 0 when
                  neither input is available)

A component with no observation in the window is missing (NULL) and contributes 0 to
the total. Database-specific availability (e.g. NWICU: no respiratory or neurological
input, MAP-only cardiovascular) is set in COMPONENTS.

`gcs_mode='sedation15'` implements the MIMIC-IV sensitivity analysis that assigns
GCS 15 during hours with an active sedative infusion or invasive ventilation.
"""
from ..db import write, write_chunked
from .common import concept

COMPONENTS = {
    "nwicu": {"resp": False, "neuro": False, "cv_nee": False},
}
SEDATIVES = ["propofol", "midazolam", "dexmedetomidine", "fentanyl", "lorazepam", "remifentanil", "ketamine"]


def _w(fn, col):
    return f"{fn}({col}) OVER w"


def sedation_hours(cfg, db) -> str:
    parts = []
    for d in SEDATIVES:
        rel = concept(cfg, db, d)
        if rel:
            parts.append(f"""SELECT stay_id, unnest(range(CAST(greatest(floor(t_start), 0) AS BIGINT),
                                                         CAST(ceil(t_end) AS BIGINT))) AS hour_offset
                             FROM {rel} WHERE t_end > t_start AND coalesce(rate, 1) > 0""")
    if not parts:
        return "(SELECT CAST(NULL AS BIGINT) stay_id, CAST(NULL AS BIGINT) hour_offset WHERE FALSE)"
    return "(SELECT DISTINCT * FROM (" + " UNION ALL ".join(parts) + "))"


def _imp(a):
    return f"(coalesce({a}.gcs_intubated, 0) = 1 AND {a}.gcs_verbal_min IS NULL)"


def sofa_sql(cfg, db, gcs_mode: str = "observed", k: int = 0, n: int = 1) -> str:
    hv = f"(SELECT * FROM {concept(cfg, db, 'hourly_values')} WHERE stay_id % {n} = {k})"
    comp = {"resp": True, "neuro": True, "cv_nee": True, **COMPONENTS.get(db, {})}
    ge, gv, gm = "gcs_eye_min", "gcs_verbal_min", "gcs_motor_min"
    # Hours with an intubated verbal response and no assessable verbal score: GCS 15 imputed
    # (eye 4, verbal 5, motor 6), flagged as gcs_imputed.
    hv = f"""(SELECT h.* REPLACE (
                 CASE WHEN {_imp('h')} THEN 4 ELSE h.gcs_eye_min END AS gcs_eye_min,
                 CASE WHEN {_imp('h')} THEN 5 ELSE h.gcs_verbal_min END AS gcs_verbal_min,
                 CASE WHEN {_imp('h')} THEN 6 ELSE h.gcs_motor_min END AS gcs_motor_min),
                 CAST({_imp('h')} AS INT) AS gcs_imputed
              FROM {hv} h)"""
    src = hv
    if gcs_mode == "sedation15":
        src = f"""(SELECT h.* REPLACE (
                     CASE WHEN s.stay_id IS NOT NULL OR h.mech_vent_signal = 1 THEN 4 ELSE h.gcs_eye_min END AS gcs_eye_min,
                     CASE WHEN s.stay_id IS NOT NULL OR h.mech_vent_signal = 1 THEN 5 ELSE h.gcs_verbal_min END AS gcs_verbal_min,
                     CASE WHEN s.stay_id IS NOT NULL OR h.mech_vent_signal = 1 THEN 6 ELSE h.gcs_motor_min END AS gcs_motor_min)
                   FROM {hv} h LEFT JOIN {sedation_hours(cfg, db)} s USING (stay_id, hour_offset))"""
    resp = """CASE WHEN pf IS NULL THEN NULL WHEN pf < 100 AND mv = 1 THEN 4 WHEN pf < 200 AND mv = 1 THEN 3
                   WHEN pf < 300 THEN 2 WHEN pf < 400 THEN 1 ELSE 0 END""" if comp["resp"] else "NULL"
    neuro = """CASE WHEN ge IS NULL OR gv IS NULL OR gm IS NULL THEN NULL WHEN ge + gv + gm >= 15 THEN 0 WHEN ge + gv + gm >= 13 THEN 1
                    WHEN ge + gv + gm >= 10 THEN 2 WHEN ge + gv + gm >= 6 THEN 3 ELSE 4 END""" if comp["neuro"] else "NULL"
    cv_nee = "WHEN nee > 0.1 THEN 4 WHEN nee > 0 THEN 3 WHEN dobu = 1 THEN 2" if comp["cv_nee"] else ""
    return f"""
    WITH w AS (
        SELECT stay_id, hour_offset,
               {_w('min', 'pf_min')} pf, {_w('max', 'mech_vent_signal')} mv,
               {_w('min', 'plt_min')} plt, {_w('max', 'bili_max')} bili,
               {_w('min', 'map_min')} mapv, {_w('max', 'nee_max')} nee, {_w('max', 'dobutamine')} dobu,
               {_w('max', 'gcs_imputed')} gimp,
               {_w('min', ge)} ge, {_w('min', gv)} gv, {_w('min', gm)} gm,
               {_w('max', 'creat_max')} cr, {_w('sum', 'uo_ml')} uo24
        FROM {src}
        WINDOW w AS (PARTITION BY stay_id ORDER BY hour_offset RANGE BETWEEN 23 PRECEDING AND CURRENT ROW)
    ), s AS (
        SELECT stay_id, hour_offset,
          {resp} AS sofa_resp,
          CASE WHEN plt IS NULL THEN NULL WHEN plt < 20 THEN 4 WHEN plt < 50 THEN 3 WHEN plt < 100 THEN 2
               WHEN plt < 150 THEN 1 ELSE 0 END AS sofa_coag,
          CASE WHEN bili IS NULL THEN NULL WHEN bili >= 12 THEN 4 WHEN bili >= 6 THEN 3 WHEN bili >= 2 THEN 2
               WHEN bili >= 1.2 THEN 1 ELSE 0 END AS sofa_hep,
          CASE {cv_nee} WHEN mapv < 70 THEN 1 WHEN mapv IS NULL THEN NULL ELSE 0 END AS sofa_cv,
          {neuro} AS sofa_neuro,
          {"coalesce(gimp, 0) = 1" if comp["neuro"] else "FALSE"} AS sofa_neuro_imputed,
          greatest(CASE WHEN cr >= 5 THEN 4 WHEN cr >= 3.5 THEN 3 WHEN cr >= 2 THEN 2 WHEN cr >= 1.2 THEN 1
                        ELSE 0 END,
                   CASE WHEN hour_offset < 23 THEN 0 WHEN uo24 < 200 THEN 4 WHEN uo24 < 500 THEN 3 ELSE 0 END) AS sofa_renal
        FROM w
    )
    SELECT *, coalesce(sofa_resp, 0) + coalesce(sofa_coag, 0) + coalesce(sofa_hep, 0) + coalesce(sofa_cv, 0)
              + coalesce(sofa_neuro, 0) + coalesce(sofa_renal, 0) AS sofa_total,
           (sofa_resp IS NOT NULL)::INT + (sofa_coag IS NOT NULL)::INT + (sofa_hep IS NOT NULL)::INT
              + (sofa_cv IS NOT NULL)::INT + (sofa_neuro IS NOT NULL)::INT + (sofa_renal IS NOT NULL)::INT
              AS sofa_n_components
    FROM s"""


def build(cfg, con, db):
    ch = cfg.chunks(db)
    n = write_chunked(con, lambda k, m: sofa_sql(cfg, db, "observed", k, m), cfg.parquet(db, "hourly_sofa"), ch,
                      f"{db}/hourly_sofa")
    hv = concept(cfg, db, "hourly_values")
    # qSOFA: RR >= 22, SBP <= 100, GCS < 15 in the hour
    q = f"""
    SELECT stay_id, hour_offset, rr_max, sbp_min,
           gcs_eye_min + gcs_verbal_min + gcs_motor_min AS gcs_total,
           (coalesce(rr_max >= 22, FALSE))::INT + (coalesce(sbp_min <= 100, FALSE))::INT
             + (coalesce(gcs_eye_min + gcs_verbal_min + gcs_motor_min < 15, FALSE))::INT AS qsofa
    FROM {hv}"""
    write(con, q, cfg.parquet(db, "hourly_qsofa"), f"{db}/hourly_qsofa")
    if db == "mimic":
        write_chunked(con, lambda k, m: sofa_sql(cfg, db, "sedation15", k, m), cfg.parquet(db, "hourly_sofa_gcs15"),
                      ch, f"{db}/hourly_sofa_gcs15")
    return n
