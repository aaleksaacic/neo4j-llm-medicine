import argparse
import logging
import unicodedata
import re
import pandas as pd

from typing import Any, Iterator
from pathlib import Path
from src.database.db import Neo4jDatabase


DATA_DIR = Path(__file__).resolve().parents[2] / "data"
BATCH_SIZE = 100
SEVERITIES = {"kontraindikovano", "ozbiljno", "oprez"}
LOGGER = logging.getLogger("DB_IMPORT")


def _set_constraints(db: Neo4jDatabase):
    constraints = [
        "CREATE CONSTRAINT lijek_naziv IF NOT EXISTS FOR (n:Lijek) REQUIRE n.naziv IS UNIQUE",
        "CREATE CONSTRAINT supstanca_naziv IF NOT EXISTS FOR (n:Supstanca) REQUIRE n.naziv IS UNIQUE",
        "CREATE CONSTRAINT grupa_naziv IF NOT EXISTS FOR (n:Grupa) REQUIRE n.naziv IS UNIQUE",
        "CREATE CONSTRAINT stanje_naziv IF NOT EXISTS FOR (n:Stanje) REQUIRE n.naziv IS UNIQUE",
    ]
    LOGGER.info("Setting constraints...")

    for constraint in constraints:
        db.query(constraint)

    LOGGER.info("Constraints are set.")


def _clean(value: str) -> str:
    value = unicodedata.normalize("NFC", value)
    value = value.replace("\xa0", " ")
    return re.sub(r"\s+", " ", value).strip()


def _read_csv(filename: str, required_columns: set[str]) -> pd.DataFrame:
    path = DATA_DIR / filename

    if not path.exists():
        raise FileNotFoundError(f"CSV file not found: {path}")

    df = pd.read_csv(path, dtype=str, encoding="utf-8-sig", keep_default_na=False)
    df.columns = [_clean(col) for col in df.columns]
    missing = required_columns - set(df.columns)

    if missing:
        raise ValueError(f"Missing required columns: {', '.join(missing)}")

    return df.map(_clean)


def _chunks(records: list[dict[str, Any]]) -> Iterator[list[dict[str, Any]]]:
    for start in range(0, len(records), BATCH_SIZE):
        yield records[start:start + BATCH_SIZE]


def _execute_batches(db: Neo4jDatabase, query: str, records: list[dict[str, Any]]) -> int:
    imported = 0

    for batch in _chunks(records):
        result = db.query(query, params={"rows": batch})

        if result:
            imported += result[0].get("imported", 0)

    return imported


def _skip(filename: str, line: int, reason: str):
    LOGGER.warning("%s, line %d skipped: %s", filename, line + 2, reason)


def _import_substances(db: Neo4jDatabase) -> tuple[set[str], set[str]]:
    filename = "supstance.csv"
    df = _read_csv(filename, {"supstanca", "grupa"})

    records = []
    for i, row in df.iterrows():
        if not row["supstanca"]:
            _skip(filename, i, "empty 'supstanca'")
            continue

        records.append({
            "supstanca": row["supstanca"],
            "grupa": row["grupa"]
        })

    substances = {rec["supstanca"] for rec in records}
    groups = {rec["grupa"] for rec in records if rec["grupa"]}

    query = """
        UNWIND $rows AS row
        MERGE (s:Supstanca {naziv: row.supstanca})
        FOREACH (_ IN CASE WHEN row.grupa <> '' THEN [1] ELSE [] END |
            MERGE (g:Grupa {naziv: row.grupa})
            MERGE (s)-[:PRIPADA]->(g)
        )
        RETURN count(*) AS imported
    """

    imported = _execute_batches(db, query, records)
    LOGGER.info(
        "Substances: %d rows imported (%d substances, %d groups).",
        imported,
        len(substances),
        len(groups)
    )

    return substances, groups


def _import_medicines(db: Neo4jDatabase, substances: set[str]):
    filename = "lijekovi.csv"
    df = _read_csv(filename, {"naziv", "supstance", "oblik", "smpc", "uputstvo"})

    records = []
    seen = set()

    for i, row in df.iterrows():
        structure =  [s.strip() for s in row["supstance"].split("|") if s.strip()]
        unknown = [s for s in structure if s not in substances]
        name = row["naziv"]

        if not name:
            _skip(filename, i, "empty 'naziv'")
        elif name in seen:
            _skip(filename, i, f"duplicate medicine {name}")
        elif not structure:
            _skip(filename, i, f"{name} has no substances")
        elif unknown:
            _skip(filename, i, f"{name} unknown substances {unknown}")
        else:
            seen.add(name)
            records.append({
                "naziv": name,
                "supstance": structure,
                "oblik": row["oblik"],
                "smpc": row["smpc"],
                "uputstvo": row["uputstvo"],
            })

    query = """
        UNWIND $rows AS row
        MERGE (l:Lijek {naziv: row.naziv})
        SET l.oblik = row.oblik, l.smpc = row.smpc, l.uputstvo = row.uputstvo
        WITH l, row
        UNWIND row.supstance AS naziv_supstance
        MATCH (s:Supstanca {naziv: naziv_supstance})
        MERGE (l)-[:`SADRŽI_SUPSTANCU`]->(s)
        RETURN count(DISTINCT l) AS imported
    """

    imported = _execute_batches(db, query, records)
    LOGGER.info("Medicines: %d imported, %d skipped.", imported, len(df) - len(records))


def _import_interactions(db: Neo4jDatabase, known: set[str]):
    filename = "interakcije.csv"
    df = _read_csv(
        filename,
        {"strana_a", "strana_b", "ozbiljnost", "opis", "izvor"}
    )

    records = []
    seen = set()

    for i, row in df.iterrows():
        a, b = row["strana_a"], row["strana_b"]
        source = row["izvor"]
        key = frozenset((a, b))

        if a not in known or b not in known:
            unknown = [x for x in (a, b) if x not in known]
            _skip(filename, i, f"unknown substance/group {unknown}")
        elif not source:
            _skip(filename, i, f"{a} -> {b} has no source")
        elif key in seen:
            _skip(filename, i, f"duplicate interaction {a} -> {b}")
        else:
            seen.add(key)
            records.append({
                "a": a,
                "b": b,
                "ozbiljnost": row["ozbiljnost"],
                "opis": row["opis"],
                "izvor": source,
            })

    query = """
        UNWIND $rows AS row 
        MATCH (a {naziv: row.a}) WHERE a:Supstanca OR a:Grupa
        MATCH (b {naziv: row.b}) WHERE b:Supstanca OR b:Grupa
        MERGE (a)-[k:KONTRAINDIKOVANO_SA]-(b)
        SET k.ozbiljnost = row.ozbiljnost, k.opis = row.opis, k.izvor = row.izvor
        RETURN count(k) AS imported
    """

    imported = _execute_batches(db, query, records)
    LOGGER.info("Interactions: %d imported, %d skipped.", imported, len(df) - len(records))


def _import_contraindications(db: Neo4jDatabase, known: set[str]):
    filename = "kontraindikacije.csv"
    df = _read_csv(filename, {"supstanca_ili_grupa", "stanje", "opis", "izvor"})

    records = []
    seen = set()

    for i, row in df.iterrows():
        x, condition = row["supstanca_ili_grupa"], row["stanje"]
        source = row["izvor"]

        if x not in known:
            _skip(filename, i, f"unknown substance/group {x}")
        elif not condition:
            _skip(filename, i, "empty condition")
        elif not source:
            _skip(filename, i, f"{x} - {condition} has no source")
        elif (x, condition) in seen:
            _skip(filename, i, f"duplicate contraindication {x} -> {condition}")
        else:
            seen.add((x, condition))
            records.append({
                "x": x,
                "stanje": condition,
                "opis": row["opis"],
                "izvor": source,
            })

    query = """
        UNWIND $rows AS row
        MATCH (x {naziv: row.x}) WHERE x:Supstanca OR x:Grupa
        MERGE (st:Stanje {naziv: row.stanje})
        MERGE (x)-[k:KONTRAINDIKOVANO_SA]->(st)
        SET k.opis = row.opis, k.izvor = row.izvor
        RETURN count(k) AS imported
    """

    imported = _execute_batches(db, query, records)
    LOGGER.info("Contraindications: %d imported, %d skipped.", imported, len(df) - len(records))


def _import_side_effects(db: Neo4jDatabase, known: set[str]):
    filename = "nuspojave.csv"
    df = _read_csv(filename, {"supstanca_ili_grupa", "stanje", "izvor"})

    records = []
    seen = set()

    for i, row in df.iterrows():
        x, condition = row["supstanca_ili_grupa"], row["stanje"]
        source = row["izvor"]

        if x not in known:
            _skip(filename, i, f"unknown substance/group {x}")
        elif not condition:
            _skip(filename, i, f"empty condition")
        elif not source:
            _skip(filename, i, f"{x} - {condition} has no source")
        elif (x, condition) in seen:
            _skip(filename, i, f"duplicate side_effect {x} -> {condition}")
        else:
            seen.add((x, condition))
            records.append({
                "x": x,
                "stanje": condition,
                "izvor": source,
            })

    query = """
        UNWIND $rows AS row
        MATCH (x {naziv: row.x} WHERE x:Supstanca OR x:Grupa)
        MERGE (st:Stanje {naziv: row.stanje})
        MERGE (x)-[m:`MOŽE_IZAZVATI`]->(st)
        SET m.izvor = row.izvor
        RETURN count(m) AS imported
    """

    imported = _execute_batches(db, query, records)
    LOGGER.info("Side effects: %d imported, %d skipped.", imported, len(df) - len(records))


def _summary(db: Neo4jDatabase):
    nodes = db.query("MATCH (n) RETURN labels(n)[0] AS label, count(*) AS number ORDER BY label")
    rels = db.query("MATCH ()-[r]->() RETURN type(r) AS type, count(*) AS number ORDER BY type")

    for rec in nodes:
        LOGGER.info("  (:%s) %d", rec["label"], rec["number"])

    for rec in rels:
        LOGGER.info("  [:%s] %d", rec["type"], rec["number"])


def _import_all(db: Neo4jDatabase, reset: bool=False):
    LOGGER.info("Importing data started...")

    if reset:
        LOGGER.warning("RESET: deleting all nodes and relationships.")
        db.query("MATCH (n) DETACH DELETE n")

    _set_constraints(db)

    substances, groups = _import_substances(db)
    known = substances | groups

    _import_medicines(db, substances)
    _import_interactions(db, known)
    _import_contraindications(db, known)
    _import_side_effects(db, known)

    LOGGER.info("Importing data completed. Database contains:")
    _summary(db)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Neo4j database importer")
    parser.add_argument("--reset", action="store_true", help="delete the whole graph before importing")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    with Neo4jDatabase.setup() as db:
        _import_all(db, reset=args.reset)
