import os
import re
import json
import logging
from functools import lru_cache
from typing import Any, Optional

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel

from src.database.db import Neo4jDatabase
from src.database.queries import *


load_dotenv()

LOGGER = logging.getLogger("ASSISTANT")
KIND_NAMES = {"interaction": "interakcija", "shared": "isti sastojak", "chain": "skriveni lanac"}
RANK = {"kontraindikovano": 0, "ozbiljno": 1, "oprez": 2, "moguć rizik": 3}


class FindingExplanation(BaseModel):
    id: str
    summary: str
    mechanism: str
    symptoms: list[str]
    advice: str


class Explanation(BaseModel):
    overview: str
    findings: list[FindingExplanation]


SYSTEM = """
Ti si iskusan farmaceut koji pacijentu objašnjava rizike kombinacije lijekova.
Piši na srpskom jeziku, ijekavicom, i jednostavno. Stručni izraz objasni u zagradi.

Dobićeš JSON s listom "nalazi" iz provjerene baze. Svaki nalaz već obuhvata SVE lijekove na koje se
odnosi, pa ga objasni jednom za cijelu grupu, bez nabrajanja parova.
"strana_a" i "strana_b" su lijekovi koji međusobno djeluju. Ako je "strana_b" prazna, rizik postoji
između samih lijekova sa strane A.

Lijekove zovi njihovim imenima, a ne "ovi lijekovi". Naziv uvijek prepiši TAČNO kako je zadat: velikim
slovima, cijeli, bez padeža, nastavaka i skraćivanja. Padež prenesi riječju "lijek".
Ispravno: "uz lijek BRUFEN", "kod lijeka BRUFEN". Pogrešno: "BRUfena", "BRUFEN-a", "Brufenom", "BRU".

Za SVAKI nalaz vrati jedan element u "findings" s istim "id":
- "summary": 1-2 rečenice, šta se pacijentu konkretno može desiti.
- "mechanism": 2-4 rečenice, ZAŠTO se to dešava: šta koji lijek radi u tijelu i kako se ta djelovanja
  sabiraju, slabe ili pojačavaju. Objasni i ko je pod većim rizikom ako je to opštepoznato.
  Nemoj samo prepričati polje "opis"; pacijent njega već vidi.
- "symptoms": 2-5 kratkih znakova koje pacijent može sam primijetiti. Ako se posljedica ne osjeti
  (npr. promjena laboratorijskog nalaza), navedi kontrolu koju ljekar može provjeriti.
- "advice": 1-3 rečenice, praktičan sljedeći korak i kada odmah potražiti hitnu pomoć.

Vrste nalaza:
- "isti sastojak": pacijent istu supstancu unosi iz više lijekova i može se predozirati.
- "skriveni lanac": NIJE zabrana kombinacije. Strana A može izazvati navedeno stanje, a strana B se kod
  tog stanja ne smije uzimati. Rizik postoji tek ako se stanje pojavi.

"overview": 3-4 rečenice koje povezuju nalaze: šta je najvažnije, da li se više nalaza svodi na isti
problem (npr. krvarenje ili bubrezi) i koji lijek se najčešće pojavljuje.

Granice:
- Koje interakcije postoje i koliko su ozbiljne određuje ISKLJUČIVO JSON. Ne dodaj nove interakcije i
  ne mijenjaj ozbiljnost. Opšte farmakološko znanje koristi samo da objasniš date nalaze.
- Ne navodi doze i ne predlaži konkretan zamjenski lijek.
- Nikad ne piši "prekinite uzimanje" ili slično, ni kod ozbiljnih simptoma. Umjesto toga napiši da se
  pacijent odmah javi ljekaru ili hitnoj pomoći, koji odlučuju o terapiji.
- Crna stolica, povraćanje krvi, otežano disanje, gubitak svijesti i žutica uvijek traže hitnu pomoć;
  ako navedeš neki od njih u "symptoms", u "advice" to jasno reci.
- Ako u nešto nisi siguran, izostavi to. Ne navodi izvore ni linkove.
- Ne spominji "JSON", "id" ni nazive polja.
- Ako je lista nalaza prazna, "findings" ostavi praznu, a u "overview" reci da u ovoj bazi nema
  pronađenih konflikata, što ne znači da je kombinacija sigurna.
"""


@lru_cache(maxsize=1)
def _get_client() -> genai.Client:
    return genai.Client(
        http_options=types.HttpOptions(
            timeout=60000,
            retry_options=types.HttpRetryOptions(
                attempts=4,
                initial_delay=1,
                max_delay=8
            ),
        )
    )


def _restore_names(value: Any, medicines: list[str]) -> Any:
    if isinstance(value, list):
        return [_restore_names(v, medicines) for v in value]

    if isinstance(value, dict):
        return {k: _restore_names(v, medicines) for k, v in value.items()}

    if not isinstance(value, str) or not medicines:
        return value

    originals = {m.lower(): m for m in medicines}
    names = "|".join(re.escape(m) for m in sorted(medicines, key=len, reverse=True))

    return re.sub(
        rf"\b({names})(?:-?(?:a|u|e|i|om|em|ov|ova|ovi|ima))?\b(?!-\w)",
        lambda match: originals[match.group(1).lower()],
        value,
        flags=re.IGNORECASE,
    )


def _finding_context(finding: dict[str, Any]) -> dict[str, Any]:
    context = {
        "id": finding["id"],
        "vrsta": KIND_NAMES[finding["kind"]],
        "ozbiljnost": finding["severity"],
        "opis": finding["text"],
        "strana_a": finding["left"],
        "strana_b": finding["right"],
    }

    if finding["condition"]:
        context["stanje"] = finding["condition"]
        context["kontraindikacije"] = finding["warnings"]

    return context


def _explain(medicines: list[str], findings: list[dict]) -> Optional[Explanation]:
    model = os.getenv("GEMINI_MODEL")

    if not model:
        LOGGER.warning("GEMINI_MODEL is not set.")
        return None

    context = {
        "lijekovi": medicines,
        "nalazi": [_finding_context(f) for f in findings],
    }

    try:
        response = _get_client().models.generate_content(
            model=model,
            contents=json.dumps(context, ensure_ascii=False),
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM,
                temperature=0.3,
                max_output_tokens=16384,
                response_mime_type="application/json",
                response_schema=Explanation,
            ),
        )
    except Exception as e:
        LOGGER.error("LLM explanation failed: %s", e)
        return None

    if not isinstance(response.parsed, Explanation):
        reason = response.candidates[0].finish_reason if response.candidates else "no candidates"
        LOGGER.error("LLM returned no valid explanation (finish reason: %s)", reason)
        return None

    return Explanation(**_restore_names(response.parsed.model_dump(), medicines))


def _add_unique(items: list, value: Any):
    if value and value not in items:
        items.append(value)


def _add_to_side(side: list[dict], end: dict[str, Any]):
    group, substance = end["grupa"], end["supstanca"]

    for branch in side:
        if branch["grupa"] == group and (group or substance in branch["supstance"]):
            break
    else:
        branch = {"lijekovi": [], "supstance": [], "grupa": group}
        side.append(branch)

    _add_unique(branch["lijekovi"], end["lijek"])
    _add_unique(branch["supstance"], substance)


def side_medicines(side: list[dict]) -> list[str]:
    return sorted({m for branch in side for m in branch["lijekovi"]})


def _sentence(text: str) -> str:
    text = text.strip().rstrip(".")
    return f"{text[:1].upper()}{text[1:]}." if text else ""


def _new_finding(kind: str, severity: str, text: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "severity": severity,
        "text": text,
        "left": [],
        "right": [],
        "condition": None,
        "sources": [],
    }


def _group_interactions(rows: list[dict]) -> list[dict]:
    findings: dict[tuple, dict] = {}

    for row in rows:
        a, b = row["a"], row["b"]
        key = (row["strana_a"], row["ozbiljnost"], row["opis"], row["izvor"])

        if key not in findings:
            findings[key] = _new_finding("interaction", row["ozbiljnost"], _sentence(row["opis"]))

        finding = findings[key]
        _add_to_side(finding["left"], a)
        _add_to_side(finding["left" if row["strana_a"] == row["strana_b"] else "right"], b)
        _add_unique(finding["sources"], row["izvor"])

    return list(findings.values())


def _group_shared_substances(rows: list[dict]) -> list[dict]:
    findings = []

    for row in rows:
        medicines = sorted(row["lijekovi"])
        finding = _new_finding(
            "shared",
            "ozbiljno",
            f"{', '.join(medicines)} sadrže isti sastojak ({row['supstanca']}), pa zajedno možete unijeti previše."
        )
        finding["left"] = [{"lijekovi": medicines, "supstance": [row["supstanca"]], "grupa": None}]
        findings.append(finding)

    return findings


def _group_chains(rows: list[dict]) -> list[dict]:
    findings: dict[str, dict] = {}

    for row in rows:
        condition = row["stanje"]

        if condition not in findings:
            findings[condition] = _new_finding("chain", "moguć rizik", "")
            findings[condition].update(condition=condition, warnings=[])

        finding = findings[condition]
        _add_to_side(finding["left"], row["uzrok"])
        _add_to_side(finding["right"], row["ugrozen"])
        _add_unique(finding["warnings"], row["opis"])
        _add_unique(finding["sources"], row["izvor_nuspojave"])
        _add_unique(finding["sources"], row["izvor"])

    for finding in findings.values():
        finding["text"] = (
            f"Moguća nuspojava: {finding['condition']} "
            f"({', '.join(side_medicines(finding['left']))}). "
            f"Kod tog stanja ne smije se uzimati: {', '.join(side_medicines(finding['right']))}."
        )

    return list(findings.values())


def _title(finding: dict[str, Any]) -> str:
    left, right = side_medicines(finding["left"]), side_medicines(finding["right"])

    if finding["condition"]:
        return f"{', '.join(left)} → {finding['condition']}"
    if not right:
        return " + ".join(left)
    return f"{', '.join(left)} + {', '.join(right)}"


def _group_findings(
    interactions: list[dict],
    shared_substances: list[dict],
    chains: list[dict],
) -> list[dict[str, Any]]:
    findings = (
        _group_interactions(interactions)
        + _group_shared_substances(shared_substances)
        + _group_chains(chains)
    )

    for finding in findings:
        finding["title"] = _title(finding)
        finding["medicines"] = sorted(
            {*side_medicines(finding["left"]), *side_medicines(finding["right"])}
        )

    findings.sort(key=lambda f: (RANK.get(f["severity"], len(RANK)), -len(f["medicines"]), f["title"]))

    for number, finding in enumerate(findings, start=1):
        finding["id"] = f"n{number}"

    return findings


def analyze(db: Neo4jDatabase, medicines: list[str]) -> dict[str, Any]:
    findings = _group_findings(
        find_medicine_interactions(db, medicines),
        find_shared_substances(db, medicines),
        find_side_effect_chains(db, medicines),
    )
    explanation = _explain(medicines, findings)

    by_id = {f.id: f.model_dump() for f in explanation.findings} if explanation else {}
    for finding in findings:
        finding["explanation"] = by_id.get(finding["id"])

    return {
        "findings": findings,
        "overview": explanation.overview if explanation else None,
    }
