"""Systemic antibiotic identification by generic/brand name.

The list follows the MIT-LCP mimic-code `antibiotic` concept (used for the
Sepsis-3 suspected-infection criterion), restricted to systemic routes.
"""

ANTIBIOTIC_PATTERNS = [
    "adoxa", "ala-tet", "alodox", "amikacin", "amikin", "amoxicill", "ampicillin", "augmentin",
    "avelox", "avidoxy", "azactam", "azithromycin", "aztreonam", "axetil", "bactocill", "bactrim",
    "bactroban", "bethkis", "biaxin", "bicillin l-a", "cayston", "cefazolin", "cedax", "cefoxitin",
    "ceftazidime", "cefaclor", "cefadroxil", "cefdinir", "cefditoren", "cefepime", "cefotan",
    "cefotetan", "cefotaxime", "ceftaroline", "cefpodoxime", "cefpirome", "cefprozil", "ceftibuten",
    "ceftin", "ceftriaxone", "cefuroxime", "cephalexin", "cephalothin", "cephapririn",
    "chloramphenicol", "cipro", "ciloxan", "claforan", "clarithromycin", "cleocin", "clindamycin",
    "cubicin", "dicloxacillin", "dirithromycin", "doryx", "doxycy", "duricef", "dynacin", "ery-tab",
    "eryped", "eryc", "erythrocin", "erythromycin", "factive", "flagyl", "fortaz", "furadantin",
    "garamycin", "gentamicin", "kanamycin", "keflex", "kefzol", "ketek", "levaquin", "levofloxacin",
    "lincocin", "linezolid", "macrobid", "macrodantin", "maxipime", "mefoxin", "metronidazole",
    "meropenem", "methicillin", "minocin", "minocycline", "monodox", "monurol", "morgidox",
    "moxatag", "moxifloxacin", "mupirocin", "myrac", "nafcillin", "neomycin", "nicazel doxy 30",
    "nitrofurantoin", "norfloxacin", "noroxin", "ocudox", "ofloxacin", "omnicef", "oracea",
    "oraxyl", "oxacillin", "pc pen vk", "pce dispertab", "penicillin", "periostat", "pfizerpen",
    "piperacillin", "tazobactam", "primsol", "proquin", "raniclor", "rifadin", "rifampin",
    "rocephin", "smz-tmp", "septra", "solodyn", "spectracef", "streptomycin", "sulfadiazine",
    "sulfamethoxazole", "trimethoprim", "sulfatrim", "sulfisoxazole", "suprax", "synercid",
    "tazicef", "tetracycline", "timentin", "tobramycin", "unasyn", "vancocin", "vancomycin",
    "vantin", "vibativ", "vibra-tabs", "vibramycin", "zinacef", "zithromax", "zosyn", "zyvox",
    "daptomycin", "ertapenem", "imipenem", "tigecycline", "colistin", "polymyxin", "cefiderocol",
    "ceftolozane", "avibactam", "dalbavancin", "oritavancin", "telavancin", "fosfomycin",
]

EXCLUDE_NAME = ["cream", "desensitization", "ophth oint", "gel", "ointment", "drops", "otic",
                "ophth", "topical", "lotion", "irrigation", "neomycin-polymyxin"]
EXCLUDE_ROUTE = ["OU", "OS", "OD", "AU", "AS", "AD", "TP", "EAR", "EYE", "OPHTH", "TOPICAL"]


def abx_regex() -> str:
    return "(" + "|".join(p.replace("-", "\\-") for p in ANTIBIOTIC_PATTERNS) + ")"


def abx_filter_sql(drug_col: str, route_col: str | None = None) -> str:
    inc = f"regexp_matches(lower({drug_col}), '{abx_regex()}')"
    exc = " AND ".join(f"lower({drug_col}) NOT LIKE '%{e}%'" for e in EXCLUDE_NAME)
    sql = f"{inc} AND {exc}"
    if route_col:
        routes = ", ".join(f"'{r}'" for r in EXCLUDE_ROUTE)
        sql += f" AND upper(coalesce({route_col}, '')) NOT IN ({routes})"
    return sql
