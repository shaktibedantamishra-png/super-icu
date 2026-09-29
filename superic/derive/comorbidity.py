"""Modified Charlson comorbidity flags and score from discharge ICD-9/10 codes
(Quan et al., Med Care 2005 coding algorithms; Charlson 1987 weights).

Not a validated Charlson score: diagnoses are discharge codes of the index admission (no
present-on-admission filter), hierarchy rules are applied only for diabetes, liver disease
and cancer. Generated for MIMIC-IV, NWICU (ICD-9/10) and eICU-CRD (ICD-9 subset), not evaluated.
"""
from ..db import write
from .common import concept

# (flag, weight, ICD-10 prefixes, ICD-9 prefixes)
CHARLSON = [
    ("mi", 1, ["I21", "I22", "I252"], ["410", "412"]),
    ("chf", 1, ["I099", "I110", "I130", "I132", "I255", "I420", "I425", "I426", "I427", "I428", "I429", "I43", "I50", "P290"],
     ["39891", "40201", "40211", "40291", "40401", "40403", "40411", "40413", "40491", "40493", "4254", "4255", "4256",
      "4257", "4258", "4259", "428"]),
    ("pvd", 1, ["I70", "I71", "I731", "I738", "I739", "I771", "I790", "I792", "K551", "K558", "K559", "Z958", "Z959"],
     ["0930", "4373", "440", "441", "4431", "4432", "4433", "4434", "4435", "4436", "4437", "4438", "4439", "4471",
      "5571", "5579", "V434"]),
    ("cvd", 1, ["G45", "G46", "H340", "I6"], ["36234", "430", "431", "432", "433", "434", "435", "436", "437", "438"]),
    ("dementia", 1, ["F00", "F01", "F02", "F03", "F051", "G30", "G311"], ["290", "2941", "3312"]),
    ("copd", 1, ["I278", "I279", "J40", "J41", "J42", "J43", "J44", "J45", "J46", "J47", "J60", "J61", "J62", "J63",
                 "J64", "J65", "J66", "J67", "J684", "J701", "J703"],
     ["4168", "4169", "490", "491", "492", "493", "494", "495", "496", "500", "501", "502", "503", "504", "505",
      "5064", "5081", "5088"]),
    ("rheum", 1, ["M05", "M06", "M315", "M32", "M33", "M34", "M351", "M353", "M360"],
     ["4465", "7100", "7101", "7102", "7103", "7104", "7140", "7141", "7142", "7148", "725"]),
    ("pud", 1, ["K25", "K26", "K27", "K28"], ["531", "532", "533", "534"]),
    ("mild_liver", 1, ["B18", "K700", "K701", "K702", "K703", "K709", "K713", "K714", "K715", "K717", "K73", "K74",
                       "K760", "K762", "K763", "K764", "K768", "K769", "Z944"],
     ["07022", "07023", "07032", "07033", "07044", "07054", "0706", "0709", "570", "571", "5733", "5734", "5738",
      "5739", "V427"]),
    ("diabetes", 1, ["E100", "E101", "E106", "E108", "E109", "E110", "E111", "E116", "E118", "E119", "E120", "E121",
                     "E126", "E128", "E129", "E130", "E131", "E136", "E138", "E139", "E140", "E141", "E146", "E148", "E149"],
     ["2500", "2501", "2502", "2503", "2508", "2509"]),
    ("diabetes_cc", 2, ["E102", "E103", "E104", "E105", "E107", "E112", "E113", "E114", "E115", "E117", "E122", "E123",
                        "E124", "E125", "E127", "E132", "E133", "E134", "E135", "E137", "E142", "E143", "E144", "E145", "E147"],
     ["2504", "2505", "2506", "2507"]),
    ("paraplegia", 2, ["G041", "G114", "G801", "G802", "G81", "G82", "G830", "G831", "G832", "G833", "G834", "G839"],
     ["3341", "342", "343", "3440", "3441", "3442", "3443", "3444", "3445", "3446", "3449"]),
    ("renal", 2, ["I120", "I131", "N032", "N033", "N034", "N035", "N036", "N037", "N052", "N053", "N054", "N055",
                  "N056", "N057", "N18", "N19", "N250", "Z490", "Z491", "Z492", "Z940", "Z992"],
     ["40301", "40311", "40391", "40402", "40403", "40412", "40413", "40492", "40493", "582", "5830", "5831", "5832",
      "5834", "5836", "5837", "585", "586", "5880", "V420", "V451", "V56"]),
    ("cancer", 2, [f"C{i:02d}" for i in list(range(0, 27)) + list(range(30, 35)) + list(range(37, 42)) + [43]
                   + list(range(45, 59)) + list(range(60, 77)) + list(range(81, 86)) + [88] + list(range(90, 98))],
     [str(i) for i in list(range(140, 173)) + list(range(174, 196)) + list(range(200, 209))] + ["2386"]),
    ("severe_liver", 3, ["I850", "I859", "I864", "I982", "K704", "K711", "K721", "K729", "K765", "K766", "K767"],
     ["4560", "4561", "4562", "5722", "5723", "5724", "5728"]),
    ("metastatic", 6, ["C77", "C78", "C79", "C80"], ["196", "197", "198", "199"]),
    ("hiv", 6, ["B20", "B21", "B22", "B24"], ["042", "043", "044"]),
]


def _match(prefixes):
    return " OR ".join(f"code LIKE '{p}%'" for p in prefixes) or "FALSE"


def build(cfg, con, db):
    dx = concept(cfg, db, "icd_diagnoses")
    if not dx:
        return 0
    flags = ", ".join(
        f"max(CASE WHEN (ver = 10 AND ({_match(i10)})) OR (ver = 9 AND ({_match(i9)})) THEN 1 ELSE 0 END) AS {name}"
        for name, _, i10, i9 in CHARLSON)
    w = {n: wt for n, wt, _, _ in CHARLSON}
    score = (" + ".join(f"{wt} * {n}" for n, wt in w.items() if n not in ("mild_liver", "diabetes", "cancer"))
             + " + CASE WHEN severe_liver = 1 THEN 0 ELSE mild_liver END"
             + " + CASE WHEN diabetes_cc = 1 THEN 0 ELSE diabetes END"
             + " + CASE WHEN metastatic = 1 THEN 0 ELSE 2 * cancer END")
    sql = f"""
    WITH d AS (SELECT stay_id, upper(replace(replace(value_str, '.', ''), ' ', '')) AS code,
                      coalesce(TRY_CAST(icd_version AS INT), 9) AS ver
               FROM {dx} WHERE value_str IS NOT NULL),
    f AS (SELECT stay_id, {flags} FROM d GROUP BY 1)
    SELECT *, {score} AS charlson_score FROM f"""
    return write(con, sql, cfg.parquet(db, "comorbidities"), f"{db}/comorbidities")
