"""The protected demo datasets: six fictional biosecurity tables, in three databases of the catalog.

Everything here is generated. No value is real, and nothing is actionable: the tables hold pathogen names, counts, regions,
containment levels and codes, never genome sequences, methods or real people, sites or facilities. A fixed seed makes every
reset produce the same rows.

Used by `demo.py` (a small reset with one table) and `demo_mock.py` (the full mock data).
"""
import random
from datetime import date, timedelta

from sqlalchemy import Connection, text

SEED = 2026

DATABASES = {
    "pathogen_surveillance": "Pathogen isolates, genomic records and outbreak cases",
    "environmental_monitoring": "Environmental surveillance of pathogens at monitoring sites",
    "biosafety_oversight": "Laboratory biosafety incidents and the registry of containment facilities",
}

# table -> (database, description, record grain, example questions, rows, columns[(name, type, description, tier)])
CATALOG = {
    "isolates": ("pathogen_surveillance", "Pathogen isolates by species, risk group, source, year and region", "one isolate",
                 ["How many isolates were collected per year?", "Which pathogens are most common?"], 3000,
                 [("isolate_id", "integer", "Isolate number", 1), ("pathogen", "text", "Pathogen name", 1), ("risk_group", "integer", "Risk group, 1 to 4", 1),
                  ("host_type", "text", "Human, animal or environmental source", 1), ("collection_year", "integer", "Collection year", 1),
                  ("region", "text", "Collection region", 2), ("submitting_lab", "text", "Laboratory that submitted the isolate", 2),
                  ("patient_ref", "text", "Patient identifier, human isolates only", 3)]),
    "genomic_records": ("pathogen_surveillance", "Assembly summaries linked to isolates: lineage, assembled length and quality", "one assembly",
                        ["Which lineages are most common?", "How does assembly quality differ by pathogen?"], 4000,
                        [("record_id", "integer", "Record number", 1), ("isolate_id", "integer", "Isolate the assembly came from", 1),
                         ("pathogen", "text", "Pathogen name", 1), ("collection_year", "integer", "Collection year", 1),
                         ("lineage", "text", "Lineage or clade label", 1), ("genome_length", "integer", "Assembled length in bases", 1),
                         ("assembly_quality", "text", "High, medium or low", 1), ("sequencing_lab", "text", "Sequencing laboratory", 2)]),
    "outbreak_cases": ("pathogen_surveillance", "Reported outbreak cases with age group, outcome and onset date", "one case",
                       ["What is the outcome by age group?", "How many cases per hospital?"], 2500,
                       [("case_id", "integer", "Case number", 1), ("pathogen", "text", "Pathogen name", 1), ("age_group", "text", "Age band", 1),
                        ("sex", "text", "Sex", 1), ("onset_date", "date", "Symptom onset date", 2), ("hospital", "text", "Reporting hospital", 2),
                        ("outcome", "text", "Recovered, hospitalised or died", 2), ("patient_ref", "text", "Patient identifier", 3),
                        ("postcode", "text", "Home postcode", 3)]),
    "environmental_surveillance": ("environmental_monitoring", "Weekly pathogen signal from wastewater, air and surface sampling at monitoring sites",
                                   "one site, sample type and week",
                                   ["How does the signal change by week?", "Which sites have the highest signal?"], 3000,
                                   [("site_id", "integer", "Monitoring site", 1), ("week", "integer", "Week number", 1),
                                    ("sample_type", "text", "Wastewater, air or surface", 1), ("pathogen", "text", "Pathogen name", 1),
                                    ("signal_level", "numeric", "Relative signal strength", 1), ("site_name", "text", "Monitoring site name", 2),
                                    ("catchment_population", "integer", "People served by the site", 2)]),
    "lab_incidents": ("biosafety_oversight", "Reported laboratory biosafety incidents by type, severity and containment level", "one incident",
                      ["How many incidents were reported per year?", "Which incident types are most serious?"], 1800,
                      [("incident_id", "integer", "Incident number", 1), ("incident_type", "text", "Type of incident", 1),
                       ("severity", "text", "Minor, moderate or serious", 1), ("containment_level", "text", "BSL-2, BSL-3 or BSL-4", 1),
                       ("reported_date", "date", "Date the incident was reported", 2), ("facility_name", "text", "Reporting facility", 2),
                       ("reporting_officer", "text", "Code of the reporting officer", 3)]),
    "facility_registry": ("biosafety_oversight", "Registry of containment facilities with level and accreditation", "one facility",
                          ["How many facilities are accredited?", "How many facilities are there at each containment level?"], 150,
                          [("facility_id", "integer", "Facility number", 1), ("facility_name", "text", "Facility name", 2),
                           ("region", "text", "Region", 2), ("containment_level", "text", "BSL-2, BSL-3 or BSL-4", 1),
                           ("accreditation_status", "text", "Accredited, provisional or under review", 1), ("last_audit_year", "integer", "Year of the last audit", 1)]),
}
TOPICS = ["respiratory viruses", "genomic surveillance", "environmental monitoring", "outbreak epidemiology", "laboratory biosafety"]
LEGACY_TABLES = ("samples", "sequences", "clinical_cases", "wastewater")      # the first demo data set, dropped on reset

# name, risk group, weight, typical assembled length, lineage labels, (human, animal, environmental) source weights
PATHOGENS = [
    ("Influenza A(H3N2)", 2, 18, 13590, ["3C.2a1b.2a.2", "3C.2a1b.1a", "3C.2a1b.2a.1"], (0.85, 0.05, 0.10)),
    ("Influenza A(H1N1)", 2, 14, 13580, ["6B.1A.5a.2a", "5a.2a.1", "5a.2a"], (0.85, 0.05, 0.10)),
    ("Influenza A(H5N1)", 3, 6, 13560, ["2.3.4.4b", "2.3.2.1c"], (0.10, 0.80, 0.10)),
    ("SARS-CoV-2", 3, 20, 29900, ["JN.1", "KP.3", "XEC", "BA.2.86"], (0.85, 0.02, 0.13)),
    ("Mpox virus", 3, 7, 197200, ["clade Ia", "clade Ib", "clade IIb"], (0.90, 0.08, 0.02)),
    ("Vibrio cholerae", 2, 8, 4030000, ["7PET-1", "7PET-2"], (0.50, 0.00, 0.50)),
    ("Mycobacterium tuberculosis", 3, 10, 4411000, ["lineage 1", "lineage 2", "lineage 3", "lineage 4"], (0.95, 0.05, 0.00)),
    ("Bacillus anthracis", 3, 3, 5230000, ["lineage A", "lineage B"], (0.10, 0.80, 0.10)),
    ("Yersinia pestis", 3, 2, 4650000, ["1.ORI", "2.MED"], (0.30, 0.65, 0.05)),
    ("Nipah virus", 4, 2, 18200, ["Bangladesh", "Malaysia"], (0.40, 0.60, 0.00)),
    ("Ebola virus", 4, 3, 18960, ["Zaire"], (0.85, 0.15, 0.00)),
]
REGIONS = ["North America", "South America", "Europe", "Africa", "Asia", "Oceania"]
REGION_W = [18, 8, 22, 16, 28, 8]
YEARS = [2019, 2020, 2021, 2022, 2023, 2024, 2025]
YEAR_W = [8, 10, 12, 14, 17, 19, 20]
SITE_NAMES = ["Alder", "Birch", "Cedar", "Dune", "Elm", "Fjord", "Grove", "Harbor", "Isle", "Juniper", "Kestrel", "Lagoon", "Meadow", "Narrows",
              "Orchard", "Prairie", "Quarry", "Ridge", "Shoal", "Terrace", "Upland", "Vale", "Willow", "Yard", "Zephyr"]
FACILITY_PREFIX = ["Northgate", "Riverside", "Highfield", "Lakeside", "Summit", "Harborview", "Westbrook", "Eastvale", "Stonebridge", "Clearwater"]
INCIDENT_TYPES = [("exposure", 18), ("spill", 24), ("equipment failure", 22), ("inventory discrepancy", 12), ("access violation", 10), ("transport damage", 14)]


def _pick(rng: random.Random, items, weights=None):
    return rng.choices(items, weights=weights)[0]


def isolate_rows(n: int, rng: random.Random) -> list[dict]:
    weights = [p[2] for p in PATHOGENS]
    rows = []
    for i in range(1, n + 1):
        name, rg, _w, _len, _lin, hosts = _pick(rng, PATHOGENS, weights)
        host = _pick(rng, ["human", "animal", "environmental"], hosts)
        rows.append(dict(isolate_id=i, pathogen=name, risk_group=rg, host_type=host, collection_year=_pick(rng, YEARS, YEAR_W),
                         region=_pick(rng, REGIONS, REGION_W), submitting_lab=f"LAB-{_pick(rng, range(1, 15), [14 - k for k in range(14)]):02d}",
                         patient_ref=f"PT-{rng.randrange(100000, 999999)}" if host == "human" else None))
    return rows


def genomic_rows(n: int, rng: random.Random, isolates: list[dict]) -> list[dict]:
    info = {p[0]: p for p in PATHOGENS}
    rows = []
    for i in range(1, n + 1):
        iso = isolates[rng.randrange(len(isolates))]
        _name, _rg, _w, length, lineages, _h = info[iso["pathogen"]]
        quality = _pick(rng, ["high", "medium", "low"], [70, 22, 8])
        size = round(length * (1 + rng.gauss(0, 0.002)))
        if quality == "low":
            size = round(size * (1 - rng.uniform(0.005, 0.03)))
        rows.append(dict(record_id=i, isolate_id=iso["isolate_id"], pathogen=iso["pathogen"], collection_year=iso["collection_year"],
                         lineage=_pick(rng, lineages), genome_length=size, assembly_quality=quality,
                         sequencing_lab=f"SEQ-{_pick(rng, range(1, 9), [8 - k for k in range(8)]):02d}"))
    return rows


def case_rows(n: int, rng: random.Random) -> list[dict]:
    weights = [p[2] for p in PATHOGENS]
    start = date(2025, 6, 1)
    rows = []
    for i in range(1, n + 1):
        name = _pick(rng, PATHOGENS, weights)[0]
        age = _pick(rng, ["0-4", "5-17", "18-49", "50-64", "65+"], [9, 16, 36, 20, 19])
        sick = {"0-4": [78, 20, 2], "5-17": [90, 9.5, 0.5], "18-49": [86, 13, 1], "50-64": [74, 23, 3], "65+": [58, 33, 9]}[age]
        rows.append(dict(case_id=i, pathogen=name, age_group=age, sex=_pick(rng, ["F", "M"], [51, 49]),
                         onset_date=start + timedelta(days=round(rng.triangular(0, 182, 120))),
                         hospital=f"Hospital {chr(65 + _pick(rng, range(12), [12 - k for k in range(12)]))}",
                         outcome=_pick(rng, ["recovered", "hospitalised", "died"], sick), patient_ref=f"PT-{rng.randrange(100000, 999999)}",
                         postcode=f"ZZ{rng.randrange(10, 90)} {rng.randrange(1, 10)}{chr(65 + rng.randrange(26))}{chr(65 + rng.randrange(26))}"))
    return rows


def environmental_rows(n: int, rng: random.Random) -> list[dict]:
    sites = {k + 1: (SITE_NAMES[k], 8000 + rng.randrange(0, 40) * 5000) for k in range(len(SITE_NAMES))}
    watched = [("SARS-CoV-2", 34), ("Influenza A(H3N2)", 22), ("Influenza A(H1N1)", 12), ("Mpox virus", 9), ("Vibrio cholerae", 9), ("Influenza A(H5N1)", 8), ("Nipah virus", 1), ("Ebola virus", 1)]
    base = {name: 20 + rng.random() * 80 for name, _ in watched}
    rows = []
    for _ in range(n):
        site = rng.randrange(1, len(sites) + 1)
        week = rng.randrange(1, 53)
        name = _pick(rng, [w[0] for w in watched], [w[1] for w in watched])
        season = 1 + 0.6 * (1 if name.startswith("Influenza") and (week < 12 or week > 44) else 0) + 0.3 * (1 if name == "SARS-CoV-2" and week % 26 < 6 else 0)
        level = round(base[name] * season * rng.lognormvariate(0, 0.55), 1)
        rows.append(dict(site_id=site, week=week, sample_type=_pick(rng, ["wastewater", "air", "surface"], [68, 22, 10]), pathogen=name,
                         signal_level=level, site_name=sites[site][0], catchment_population=sites[site][1]))
    return rows


def facility_rows(n: int, rng: random.Random) -> list[dict]:
    rows = []
    for i in range(1, n + 1):
        level = _pick(rng, ["BSL-2", "BSL-3", "BSL-4"], [60, 36, 4])
        rows.append(dict(facility_id=i, facility_name=f"{FACILITY_PREFIX[(i - 1) % len(FACILITY_PREFIX)]} Biosafety Laboratory {1 + (i - 1) // len(FACILITY_PREFIX)}",
                         region=_pick(rng, REGIONS, REGION_W), containment_level=level,
                         accreditation_status=_pick(rng, ["accredited", "provisional", "under review"], [78, 12, 10]), last_audit_year=_pick(rng, [2022, 2023, 2024, 2025], [10, 20, 30, 40])))
    return rows


def incident_rows(n: int, rng: random.Random, facilities: list[dict]) -> list[dict]:
    types, tw = [t[0] for t in INCIDENT_TYPES], [t[1] for t in INCIDENT_TYPES]
    start = date(2022, 1, 1)
    rows = []
    for i in range(1, n + 1):
        fac = facilities[rng.randrange(len(facilities))]
        rows.append(dict(incident_id=i, incident_type=_pick(rng, types, tw), severity=_pick(rng, ["minor", "moderate", "serious"], [70, 24, 6]),
                         containment_level=fac["containment_level"], reported_date=start + timedelta(days=rng.randrange(0, 1430)),
                         facility_name=fac["facility_name"], reporting_officer=f"OFC-{rng.randrange(1000, 9999)}"))
    return rows


DDL = {
    "isolates": "CREATE TABLE public.isolates (isolate_id integer PRIMARY KEY, pathogen text, risk_group integer, host_type text, collection_year integer, region text, submitting_lab text, patient_ref text)",
    "genomic_records": "CREATE TABLE public.genomic_records (record_id integer PRIMARY KEY, isolate_id integer, pathogen text, collection_year integer, lineage text, genome_length integer, assembly_quality text, sequencing_lab text)",
    "outbreak_cases": "CREATE TABLE public.outbreak_cases (case_id integer PRIMARY KEY, pathogen text, age_group text, sex text, onset_date date, hospital text, outcome text, patient_ref text, postcode text)",
    "environmental_surveillance": "CREATE TABLE public.environmental_surveillance (site_id integer, week integer, sample_type text, pathogen text, signal_level numeric, site_name text, catchment_population integer)",
    "lab_incidents": "CREATE TABLE public.lab_incidents (incident_id integer PRIMARY KEY, incident_type text, severity text, containment_level text, reported_date date, facility_name text, reporting_officer text)",
    "facility_registry": "CREATE TABLE public.facility_registry (facility_id integer PRIMARY KEY, facility_name text, region text, containment_level text, accreditation_status text, last_audit_year integer)",
}


def build_tables(c: Connection, only: tuple[str, ...] | None = None, sizes: dict[str, int] | None = None) -> dict[str, int]:
    """Drop every researcher view schema (u_*) and the old tables, then create and fill the data plane. Returns rows per table."""
    for (s,) in c.execute(text("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'u\\_%'")).all():
        c.execute(text(f'DROP SCHEMA "{s}" CASCADE'))
    for t in (*LEGACY_TABLES, *CATALOG):
        c.execute(text(f"DROP TABLE IF EXISTS public.{t} CASCADE"))
    rng = random.Random(SEED)
    want = set(only or CATALOG)
    n = {t: (sizes or {}).get(t, CATALOG[t][4]) for t in CATALOG}
    iso = isolate_rows(n["isolates"], rng)
    fac = facility_rows(n["facility_registry"], rng)
    made = {"isolates": iso, "genomic_records": genomic_rows(n["genomic_records"], rng, iso) if "genomic_records" in want else [],
            "outbreak_cases": case_rows(n["outbreak_cases"], rng) if "outbreak_cases" in want else [],
            "environmental_surveillance": environmental_rows(n["environmental_surveillance"], rng) if "environmental_surveillance" in want else [],
            "facility_registry": fac, "lab_incidents": incident_rows(n["lab_incidents"], rng, fac) if "lab_incidents" in want else []}
    out = {}
    for t in CATALOG:
        if t not in want:
            continue
        c.execute(text(DDL[t]))
        rows = made[t]
        if rows:
            cols = list(rows[0])
            c.execute(text(f"INSERT INTO public.{t} ({', '.join(cols)}) VALUES ({', '.join(':' + k for k in cols)})"), rows)
        out[t] = len(rows)
    return out
