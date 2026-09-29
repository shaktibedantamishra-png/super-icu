"""Generate a small synthetic dataset in MIMIC-IV 3.1 layout (no real patient data).

    python synthetic/make_synthetic.py [out_dir] [--stays 60] [--seed 7]

Writes <out_dir>/hosp/*.csv.gz and <out_dir>/icu/*.csv.gz with the columns the pipeline
reads. Values are random but physiologically shaped, so every pipeline step runs end to end.
"""
from __future__ import annotations

import argparse
import gzip
import random
from datetime import datetime, timedelta
from pathlib import Path

ABX = ["Vancomycin", "Piperacillin-Tazobactam", "CefePIME", "MetRONIDAZOLE (FLagyl)", "Ceftriaxone"]
CHART = {  # itemid: (mean, sd, unit)
    220045: (88, 15, "bpm"), 220210: (19, 5, "insp/min"), 220277: (96, 3, "%"), 223762: (37, 0.6, "°C"),
    220052: (78, 12, "mmHg"), 220181: (80, 12, "mmHg"), 220050: (120, 18, "mmHg"), 220179: (122, 18, "mmHg"),
    220051: (60, 10, "mmHg"), 220180: (62, 10, "mmHg"), 223835: (45, 15, "%"), 220339: (6, 2, "cmH2O"),
    224684: (450, 60, "mL"), 224696: (20, 4, "cmH2O"), 220739: (3.5, 0.8, None), 223900: (4, 1.2, None),
    223901: (5.5, 0.9, None), 226512: (80, 18, "kg"),
}
LABS = {50813: (2, 1.2, "mmol/L"), 50820: (7.38, 0.07, "units"), 50821: (110, 45, "mm Hg"), 50818: (40, 8, "mm Hg"),
        51265: (190, 90, "K/uL"), 50885: (0.9, 0.9, "mg/dL"), 50912: (1.2, 0.8, "mg/dL"), 51301: (11, 5, "K/uL"),
        50983: (139, 4, "mEq/L"), 50971: (4.1, 0.5, "mEq/L"), 51222: (10.5, 2, "g/dL"), 51221: (31, 6, "%")}


def _w(path: Path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt") as f:
        f.write(",".join(header) + "\n")
        for r in rows:
            f.write(",".join("" if v is None else str(v) for v in r) + "\n")


def ts(t: datetime) -> str:
    return t.strftime("%Y-%m-%d %H:%M:%S")


def make(out: Path, n_stays: int = 60, seed: int = 7):
    rnd = random.Random(seed)
    pats, adms, icus, chart, labs, inp, outp, proc, micro, rx, dx = ([] for _ in range(11))
    for i in range(n_stays):
        sid, hadm, stay = 10_000_000 + i, 20_000_000 + i, 30_000_000 + i
        age = rnd.randint(18, 91)
        admit = datetime(2150, 1, 1) + timedelta(days=rnd.randint(0, 3000), hours=rnd.randint(0, 23))
        intime = admit + timedelta(hours=rnd.uniform(1, 30))
        los_h = rnd.uniform(0.5, 400)
        outtime = intime + timedelta(hours=los_h)
        disch = outtime + timedelta(hours=rnd.uniform(2, 200))
        died = rnd.random() < 0.15
        death = (intime + timedelta(hours=rnd.uniform(0, los_h))) if died and rnd.random() < 0.6 else (
            disch if died else None)
        pats.append((sid, rnd.choice("MF"), age, 2150, "2008 - 2010", death.date() if death else None))
        adms.append((sid, hadm, ts(admit), ts(disch if not died else max(death, outtime)), ts(death) if death else None,
                     "EW EMER.", "EMERGENCY ROOM", "DIED" if died else "HOME", "WHITE", int(died)))
        icus.append((sid, hadm, stay, "MICU", "MICU", ts(intime), ts(outtime), round(los_h / 24, 4)))
        sick = rnd.random()
        for h in range(0, int(min(los_h, 96))):
            t = intime + timedelta(hours=h, minutes=rnd.randint(0, 59))
            for item, (m, s, u) in CHART.items():
                if item in (226512,) and h > 0:
                    continue
                if item in (223835, 220339, 224684, 224696) and sick < 0.5:
                    continue
                if item in (220052, 220050, 220051) and sick < 0.3:
                    continue
                v = rnd.gauss(m - (15 * sick if item in (220052, 220181) else 0), s)
                if item in (220739, 223900, 223901):
                    v = max(1, min({220739: 4, 223900: 5, 223901: 6}[item], round(v - 2 * sick)))
                if item == 223900 and sick > 0.5 and h < 24:  # intubated: verbal not assessable
                    chart.append((sid, hadm, stay, None, ts(t), ts(t), item, "No Response-ETT", 1, u, 0))
                    continue
                chart.append((sid, hadm, stay, None, ts(t), ts(t), item, round(v, 1), round(v, 1), u, 0))
            outp.append((sid, hadm, stay, None, ts(t), ts(t), 226559, round(max(0, rnd.gauss(70 - 40 * sick, 30))), "mL"))
            if h % 6 == 0:
                for item, (m, s, u) in LABS.items():
                    v = rnd.gauss(m * (1 + (sick if item in (50912, 50885, 50813) else 0)), s)
                    labs.append((h * 1000 + item, sid, hadm, None, item, None, ts(t), ts(t), round(v, 2), round(v, 2), u))
        if sick > 0.6:  # vasopressor infusion
            st = intime + timedelta(hours=rnd.uniform(0, 10))
            for k in range(rnd.randint(1, 4)):
                et = st + timedelta(hours=rnd.uniform(1, 6))
                inp.append((sid, hadm, stay, None, ts(st), ts(et), ts(st), 221906, 5, "mg", round(rnd.uniform(0.02, 0.4), 3),
                            "mcg/kg/min", 80, "FinishedRunning"))
                st = et
        if 0.4 < sick <= 0.6:  # inotrope only
            st = intime + timedelta(hours=rnd.uniform(0, 6))
            inp.append((sid, hadm, stay, None, ts(st), ts(st + timedelta(hours=rnd.uniform(2, 12))), ts(st), 221653,
                        50, "mg", round(rnd.uniform(2, 10), 1), "mcg/kg/min", 80, "FinishedRunning"))
        if sick > 0.5:
            st = intime + timedelta(hours=rnd.uniform(0, 5))
            proc.append((sid, hadm, stay, None, ts(st), ts(st + timedelta(hours=rnd.uniform(4, 120))), ts(st), 225792,
                         60, "min", 80, "FinishedRunning"))
        if rnd.random() < 0.6:
            ct = intime + timedelta(hours=rnd.uniform(-20, 30))
            micro.append((i, sid, hadm, ct.date(), ts(ct), 70012, "BLOOD CULTURE", i))
            at = ct + timedelta(hours=rnd.uniform(-10, 20))
            rx.append((sid, hadm, ts(at), ts(at + timedelta(days=3)), rnd.choice(ABX), "IV", "MAIN"))
        dx.append((sid, hadm, 1, rnd.choice(["I5023", "N179", "J189", "A419", "E119"]), 10))

    h, u = out / "hosp", out / "icu"
    _w(h / "patients.csv.gz", ["subject_id", "gender", "anchor_age", "anchor_year", "anchor_year_group", "dod"], pats)
    _w(h / "admissions.csv.gz", ["subject_id", "hadm_id", "admittime", "dischtime", "deathtime", "admission_type",
                                 "admission_location", "discharge_location", "race", "hospital_expire_flag"], adms)
    _w(u / "icustays.csv.gz", ["subject_id", "hadm_id", "stay_id", "first_careunit", "last_careunit", "intime",
                               "outtime", "los"], icus)
    _w(u / "chartevents.csv.gz", ["subject_id", "hadm_id", "stay_id", "caregiver_id", "charttime", "storetime", "itemid",
                                  "value", "valuenum", "valueuom", "warning"], chart)
    _w(h / "labevents.csv.gz", ["labevent_id", "subject_id", "hadm_id", "specimen_id", "itemid", "order_provider_id",
                                "charttime", "storetime", "value", "valuenum", "valueuom"], labs)
    _w(u / "outputevents.csv.gz", ["subject_id", "hadm_id", "stay_id", "caregiver_id", "charttime", "storetime", "itemid",
                                   "value", "valueuom"], outp)
    _w(u / "inputevents.csv.gz", ["subject_id", "hadm_id", "stay_id", "caregiver_id", "starttime", "endtime", "storetime",
                                  "itemid", "amount", "amountuom", "rate", "rateuom", "patientweight",
                                  "statusdescription"], inp)
    _w(u / "procedureevents.csv.gz", ["subject_id", "hadm_id", "stay_id", "caregiver_id", "starttime", "endtime",
                                      "storetime", "itemid", "value", "valueuom", "patientweight",
                                      "statusdescription"], proc)
    _w(h / "microbiologyevents.csv.gz", ["microevent_id", "subject_id", "hadm_id", "chartdate", "charttime",
                                         "spec_itemid", "spec_type_desc", "micro_specimen_id"], micro)
    _w(h / "prescriptions.csv.gz", ["subject_id", "hadm_id", "starttime", "stoptime", "drug", "route", "drug_type"], rx)
    _w(h / "diagnoses_icd.csv.gz", ["subject_id", "hadm_id", "seq_num", "icd_code", "icd_version"], dx)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", default="synthetic/mimic_demo")
    ap.add_argument("--stays", type=int, default=60)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    print(make(Path(a.out), a.stays, a.seed))
