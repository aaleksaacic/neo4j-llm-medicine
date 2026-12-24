import os
import json
import logging
from typing import Any, Optional

from dotenv import load_dotenv
from google import genai
from pydantic import BaseModel
from dataclasses import dataclass

from src.database.db import Neo4jDatabase
from src.database.queries import *

load_dotenv()

LOGGER = logging.getLogger("ASSISTANT")
CLIENT = genai.Client()
RANK = {"kontraindikovano": 0, "ozbiljno": 1, "oprez": 2, "moguć rizik": 3}


@dataclass
class PairExplanation(BaseModel):
    id: str
    text: str


@dataclass()
class Explanation(BaseModel):
    overview: str
    pairs: list[PairExplanation]


SYSTEM = """
Ti si farmaceut koji pacijentu objašnjava rizike kombinacije lijekova.
Piši na srpskom jeziku, ijekavicom, jednostavno i smireno, bez stručnog žargona
(ako koristiš stručni izraz, objasni ga u zagradi).

Dobićeš JSON s grupama nalaza; svaka grupa ima "id", lijekove i listu nalaza s poljem "detalj".

Pravila:
- Za SVAKU grupu napiši pojašnjenje od 2 do 4 rečenice i vrati ga pod istim "id".
- Objasni svaki nalaz iz grupe: šta se može desiti, zašto (na osnovu polja "detalj") i na šta pacijent treba paziti.
- Nalaz vrste "isti sastojak" znači da pacijent isti lijek unosi dvaput i može se predozirati.
- Nalaz vrste "skriveni lanac" NIJE zabrana kombinacije: objasni da rizik postoji ako se kod pacijenta javi navedena nuspojava.
- Koristi ISKLJUČIVO podatke iz JSON-a. Ne dodaj interakcije, doze ni rizike kojih nema.
- Ne navodi izvore i linkove; oni su prikazani uz svaku karticu.
- U "pregled" napiši 2 rečenice: šta je najvažnije u ovoj kombinaciji i preporuku da se prije
  zajedničke upotrebe posavjetuje s ljekarom ili farmaceutom.
- Ako grupa nema nalaza, ne izmišljaj; ako nema nijedne grupe, u "pregled" reci da u ovoj bazi
  nema pronađenih konflikata, što ne znači da je kombinacija sigurna.
"""


def _get_group(groups: dict[tuple, dict], medicines: list[str]) -> dict:
    key = tuple(sorted(medicines))

    if key not in groups:
        groups[key] = {
            "id": " + ".join(key),
            "lijekovi": list(key),
            "nalazi": [],
            "rang": 99,
        }

    return groups[key]


def _add_finding(group: dict, kind: str, severity: str, detail: str, **extra: Any) -> None:
    group["nalazi"].append({
        "vrsta": kind,
        "ozbiljnost": severity,
        "detalj": detail,
        **extra,
    })
    group["rang"] = min(group["rang"], RANK.get(severity, 99))


def _merge_chains(chains: list[dict]) -> dict[tuple, list[str]]:
    merged: dict[tuple, list[str]] = {}

    for chain in chains:
        key = (chain["uzrok"], chain["ugrozen"])
        merged.setdefault(key, [])

        if chain["stanje"] not in merged[key]:
            merged[key].append(chain["stanje"])

    return merged


def _group_by_medicines(findings: dict[str, list[dict]]) -> list[dict]:
    groups: dict[tuple, dict] = {}

    for f in findings["shared_substances"]:
        group = _get_group(groups, f["lijekovi"])
        _add_finding(
            group, "isti sastojak", "ozbiljno",
            f"svi navedeni lijekovi sadrže {f['supstanca']}; zajedno se lako unese previše",
        )

    for f in findings["interactions"]:
        group = _get_group(groups, [f["lijek1"], f["lijek2"]])
        _add_finding(
            group, "interakcija", f["ozbiljnost"], f["opis"],
            putanja=f["putanja"], izvor=f["izvor"],
        )

    for (cause, affected), conditions in _merge_chains(findings["chains"]).items():
        group = _get_group(groups, [cause, affected])
        _add_finding(
            group, "skriveni lanac", "moguć rizik",
            f"{cause} može izazvati: {', '.join(conditions)}; "
            f"kod tih stanja {affected} se ne smije uzimati",
        )

    return sorted(groups.values(), key=lambda g: g["rang"])


def _explain(groups: list[dict], shared_side_effects: list[dict]) -> Optional[Explanation]:
    model = os.getenv("GEMINI_MODEL")

    if not model:
        LOGGER.warning("GEMINI_MODEL is not set.")
        return None

    context = {
        "grupe": [{k: g[k] for k in ("id", "lijekovi", "nalazi")} for g in groups],
        "zajednicke_nuspojave": shared_side_effects,
    }

    try:
        response = CLIENT.models.generate_content(
            model=model,
            contents=json.dumps(context, ensure_ascii=False),
            config={
                "system_instruction": SYSTEM,
                "temperature": 0.3,
                "max_output_tokens": 2048,
                "response_mime_type": "application/json",
                "response_schema": Explanation,
            },
        )
        return response.parsed
    except Exception as e:
        LOGGER.error("LLM explanation failed: %s", e)
        return None


def analyze(db: Neo4jDatabase, medicines: list[str]) -> dict[str, Any]:
    findings = {
        "shared_substances": find_shared_substances(db, medicines),
        "interactions": find_medicine_interactions(db, medicines),
        "contraindications": find_condition_contraindications(db, medicines),
        "chains": find_side_effect_chains(db, medicines),
        "shared_side_effects": find_shared_side_effects(db, medicines),
    }
    groups = _group_by_medicines(findings)
    explanation = _explain(groups, findings["shared_side_effects"])

    by_id = {p.id: p.text for p in explanation.pairs} if explanation else {}
    for g in groups:
        g["pojasnjenje"] = by_id.get(g["id"])

    return {
        **findings,
        "groups": groups,
        "overview": explanation.overview if explanation else None,
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)

    with Neo4jDatabase.setup() as db:
        result = analyze(db, ["DALERON", "CAFFETIN", "BRUFEN", "ALDACTONE"])
        print(result["overview"], "\n")

        for g in result["groups"]:
            print(f"== {g['id']} ==")
            print(g["pojasnjenje"], "\n")
