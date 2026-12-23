import logging
import re
import sys
from collections import Counter
from html import escape
from itertools import combinations
from pathlib import Path
from typing import Any, Optional

import streamlit as st

# "streamlit run src/app/app.py" puts only src/app/ on sys.path, so the "src" package is not importable.
ROOT = str(Path(__file__).resolve().parents[2])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.assistant import RANK, analyze
from src.db import Neo4jDatabase

LOGGER = logging.getLogger("APP")
STYLE = Path(__file__).with_name("style.css")

# severity -> (CSS class, badge, short badge for the matrix, title)
LEVELS = {
    "kontraindikovano": ("contra", "KONTRAINDIKOVANO", "KONTRAIND.", "Kontraindikovano"),
    "ozbiljno": ("serious", "OZBILJAN RIZIK", "OZBILJNO", "Ozbiljan rizik"),
    "oprez": ("caution", "OPREZ", "OPREZ", "Potreban oprez"),
    "moguć rizik": ("possible", "MOGUĆ RIZIK", "MOGUĆE", "Moguć rizik"),
}
SUMMARY = {
    "kontraindikovano": "{} se ne bi trebali uzimati zajedno.",
    "ozbiljno": "{} zajedno nose ozbiljan rizik.",
    "oprez": "{} zajedno zahtijevaju oprez.",
    "moguć rizik": "{}: rizik postoji ako se javi navedena nuspojava.",
}
FILTERS = {"all": "Sve", "interaction": "Interakcije", "shared": "Isti sastojak", "chain": "Lanci"}

DOSE = re.compile(r"[\s\d.,/x]*(mg|g|mcg|µg|ml|mg/ml|%)?", re.IGNORECASE)


# ---------------------------------------------------------------- data

@st.cache_resource(show_spinner=False)
def _get_db() -> Neo4jDatabase:
    return Neo4jDatabase.setup()


@st.cache_data(ttl=600, show_spinner=False)
def _load_catalog() -> dict[str, list[dict[str, Optional[str]]]]:
    """Every medicine in the graph with its substances and their groups."""
    rows = _get_db().query("""
        MATCH (l:Lijek)-[:SADRŽI_SUPSTANCU]->(s:Supstanca)
        OPTIONAL MATCH (s)-[:PRIPADA]->(g:Grupa)
        RETURN l.naziv AS lijek, collect({supstanca: s.naziv, grupa: g.naziv}) AS sastav
        ORDER BY lijek
    """)
    return {r["lijek"]: r["sastav"] for r in rows}


def _display(name: str) -> str:
    """BRUFEN -> Brufen, while short suffixes stay as they are (ENAP-H, TRAMADOL HF)."""
    return re.sub(r"\w+", lambda m: m[0] if len(m[0]) <= 2 else m[0].capitalize(), name)


def _resolve(text: str, catalog: dict) -> Optional[str]:
    """Match user input to a medicine; anything after the name may only be a dose ("Brufen 400 mg")."""
    value = " ".join(text.split()).upper()

    for name in sorted(catalog, key=len, reverse=True):
        if value.startswith(name) and DOSE.fullmatch(value[len(name):]):
            return name

    return None


def _path_steps(nodes: list[str], group_of: dict[str, Optional[str]],
                condition: Optional[str] = None) -> list[tuple[str, str, Optional[str]]]:
    """Turn node names from a query into (name, node type, relationship to the next node)."""
    last = len(nodes) - 1
    kinds = ["Grupa"] * len(nodes)
    kinds[0] = kinds[last] = "Lijek"
    kinds[1] = kinds[last - 1] = "Supstanca"
    rels: list[Optional[str]] = ["PRIPADA"] * last + [None]
    rels[0] = rels[last - 1] = "SADRŽI_SUPSTANCU"

    if condition:
        i = nodes.index(condition, 2)
        kinds[i] = "Stanje"
        rels[i - 1], rels[i] = "MOŽE_IZAZVATI", "KONTRAINDIKOVANO_SA"
    elif last > 2:
        # the interaction starts at the group if the first substance belongs to it
        via_group = kinds[2] == "Grupa" and group_of.get(nodes[1]) == nodes[2]
        rels[2 if via_group else 1] = "KONTRAINDIKOVANO_SA"

    return list(zip(nodes, kinds, rels))


def _collect_findings(result: dict[str, Any], catalog: dict) -> list[dict[str, Any]]:
    """Flatten the analyze() result into one card per finding, most severe first."""
    group_of = {x["supstanca"]: x["grupa"] for parts in catalog.values() for x in parts}
    findings = []

    for f in result["interactions"]:
        steps = _path_steps(f["putanja"], group_of)
        findings.append({
            "kind": "interaction", "severity": f["ozbiljnost"], "medicines": [f["lijek1"], f["lijek2"]],
            "text": f["opis"], "source": f["izvor"], "steps": steps, "length": f["koraci"],
            "tag": "preko grupe" if any(kind == "Grupa" for _, kind, _ in steps) else "direktno",
        })

    for f in result["shared_substances"]:
        names = " i ".join(_display(m) for m in f["lijekovi"])
        first, *others = f["lijekovi"]
        steps = [(first, "Lijek", "SADRŽI_SUPSTANCU"), (f["supstanca"], "Supstanca", "SADRŽI_SUPSTANCU")]
        steps += [(m, "Lijek", None) for m in others]
        findings.append({
            "kind": "shared", "severity": "ozbiljno", "medicines": f["lijekovi"],
            "text": f"{names} sadrže isti sastojak ({f['supstanca']}), pa zajedno možete unijeti previše.",
            "source": None, "steps": steps, "length": len(f["lijekovi"]), "tag": "isti sastojak",
        })

    for f in result["chains"]:
        cause, affected = f["uzrok"], f["ugrozen"]
        findings.append({
            "kind": "chain", "severity": "moguć rizik", "medicines": [cause, affected],
            "text": f"{_display(cause)} može izazvati: {f['stanje']}. "
                    f"Kod tog stanja {_display(affected)} se ne smije uzimati.",
            "source": f["izvor"], "steps": _path_steps(f["putanja"], group_of, f["stanje"]),
            "length": f["koraci"], "tag": "skriveni lanac",
        })

    explanations = {tuple(g["lijekovi"]): g["pojasnjenje"] for g in result["groups"]}
    for f in findings:
        f["title"] = (" → " if f["kind"] == "chain" else " + ").join(_display(m) for m in f["medicines"])
        f["explanation"] = explanations.get(tuple(sorted(f["medicines"])))
        f["text"] = f["text"][:1].upper() + f["text"][1:].rstrip(".") + "."

    return sorted(findings, key=lambda f: (RANK[f["severity"]], f["length"]))


# ---------------------------------------------------------------- rendering

def _badge(severity: str, short: bool = False) -> str:
    css, label, short_label, _ = LEVELS[severity]
    return f'<span class="badge {css}">{short_label if short else label}</span>'


def _summary_html(findings: list[dict]) -> str:
    if findings:
        top = findings[0]
        css, title = LEVELS[top["severity"]][0], LEVELS[top["severity"]][3]
        text = SUMMARY[top["severity"]].format(" i ".join(_display(m) for m in top["medicines"]))
    else:
        css, title = "none", "Nema nalaza"
        text = "U ovoj bazi nema pronađenih konflikata, što ne znači da je kombinacija sigurna."

    counts = Counter(f["severity"] for f in findings)
    rows = "".join(
        f'<div class="count">{_badge(level)}<div class="bar">'
        f'<i class="{LEVELS[level][0]}" style="width:{100 * counts[level] / max(len(findings), 1):.0f}%"></i>'
        f'</div><strong>{counts[level]}</strong></div>'
        for level in LEVELS
    )
    return (
        '<div class="card"><div class="eyebrow">NAJVIŠI RIZIK U OVOJ KOMBINACIJI</div>'
        f'<div class="risk"><span class="icon warning {css}"></span>'
        f'<div><b class="{css}">{title}</b>{escape(text)}</div></div>{rows}</div>'
    )


def _matrix_html(medicines: list[str], findings: list[dict]) -> str:
    worst: dict[frozenset, str] = {}
    for f in findings:  # already sorted, so the first finding of a pair is the most severe
        for pair in combinations(f["medicines"], 2):
            worst.setdefault(frozenset(pair), f["severity"])

    def cell(row: int, col: int) -> str:
        if row == col:
            return '<span class="muted">—</span>'
        if col < row:
            return ""
        severity = worst.get(frozenset((medicines[row], medicines[col])))
        return _badge(severity, short=True) if severity else '<span class="badge none">nema</span>'

    names = [escape(_display(m)) for m in medicines]
    head = "".join(f'<th scope="col">{n}</th>' for n in names)
    body = "".join(
        f'<tr><th scope="row">{name}</th>'
        + "".join(f"<td>{cell(i, j)}</td>" for j in range(len(names))) + "</tr>"
        for i, name in enumerate(names)
    )
    return (
        '<div class="card"><div class="between"><span class="eyebrow">MATRICA PAROVA</span>'
        '<span class="muted">najteži nalaz za svaki par</span></div><div class="scroll">'
        f'<table class="matrix"><thead><tr><th></th>{head}</tr></thead><tbody>{body}</tbody></table></div></div>'
    )


def _path_html(f: dict[str, Any]) -> str:
    items = []
    for name, kind, rel in f["steps"]:
        danger = " danger" if rel in ("MOŽE_IZAZVATI", "KONTRAINDIKOVANO_SA") else ""
        label = _display(name) if kind == "Lijek" else name.replace("|", " / ")
        rel_html = f'<span class="rel">{rel}</span>' if rel else ""
        items.append(
            f'<li class="{kind.lower()}{danger}"><span class="node">{escape(label)}</span>'
            f'<span class="muted">{kind}</span>{rel_html}</li>'
        )

    source = explanation = ""
    if f["source"]:
        source = f'<p class="muted">Izvor: <a href="{escape(f["source"])}" target="_blank">uputstvo (ALMBiH)</a></p>'
    if f["explanation"]:
        explanation = (
            '<div class="detail"><span class="eyebrow">POJAŠNJENJE PARA (GEMINI)</span>'
            f'<p>{escape(f["explanation"])}</p></div>'
        )

    return (
        f'<div class="eyebrow">PUTANJA U GRAFU</div><strong>{escape(f["title"])}</strong>'
        f'<ol class="path">{"".join(items)}</ol>'
        f'<div class="detail">{_badge(f["severity"])}<p>{escape(f["text"])}</p>{source}</div>{explanation}'
    )


def _contraindications_html(medicines: list[str], rows: list[dict], catalog: dict) -> str:
    cards = []
    for medicine in medicines:
        parts = catalog.get(medicine, [])
        composition = ", ".join(p["supstanca"] for p in parts)
        if len(parts) == 1 and parts[0]["grupa"]:
            composition += " · " + parts[0]["grupa"].replace("|", " / ")

        # the same condition can be reached through several substances
        conditions = {r["stanje"]: r["opis"] for r in rows if r["lijek"] == medicine}
        if conditions:
            items = "".join(f'<li title="{escape(d or "")}">{escape(c)}</li>' for c, d in conditions.items())
            content = f'<ul>{items}</ul>{_badge("kontraindikovano")}'
        else:
            content = '<ul><li class="muted">Nema podataka u bazi.</li></ul>'

        cards.append(
            f'<div class="card"><strong>{escape(_display(medicine))}</strong>'
            f'<div class="muted">{escape(composition)}</div>{content}</div>'
        )
    return f'<div class="grid">{"".join(cards)}</div>'


def _select(index: int) -> None:
    st.session_state.selected = index


def _render_findings(findings: list[dict]) -> None:
    left, right = st.columns([2, 1], gap="small")

    with left:
        counts = Counter(f["kind"] for f in findings)
        counts["all"] = len(findings)

        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.html('<h2 class="title">Pronađeni konflikti</h2>', width="content")
            chosen = st.segmented_control(
                "Vrsta nalaza", list(FILTERS), default="all", key="filter", label_visibility="collapsed",
                format_func=lambda k: f"{FILTERS[k]} {counts[k]}", width="content",
            ) or "all"

        visible = [i for i, f in enumerate(findings) if chosen in ("all", f["kind"])]
        if not visible:
            st.info("Nema nalaza ove vrste.")
            return

        selected = st.session_state.get("selected", 0)
        if selected not in visible:
            selected = visible[0]

        for i in visible:
            f = findings[i]
            state = "_selected" if i == selected else ""
            with st.container(key=f"finding_{i}{state}"):
                st.html(
                    f'<div class="finding"><div class="between"><span>{_badge(f["severity"])}'
                    f'<span class="name">{escape(f["title"])}</span></span>'
                    f'<span class="muted">{f["tag"]} · {f["length"]} koraka</span></div>'
                    f'<p>{escape(f["text"])}</p></div>'
                )
                st.button(f"Prikaži putanju: {f['title']}, {f['tag']}", key=f"open_{i}",
                          on_click=_select, args=(i,))

    with right, st.container(key="path"):
        st.html(_path_html(findings[selected]))


def _render_result(medicines: list[str], result: dict[str, Any], catalog: dict) -> None:
    findings = _collect_findings(result, catalog)
    st.html(f'<div class="overview">{_summary_html(findings)}{_matrix_html(medicines, findings)}</div>')

    if findings:
        _render_findings(findings)

    overview = result["overview"] or "Objašnjenje trenutno nije dostupno. Nalazi iz grafa su prikazani iznad."
    st.html(
        f'<div class="explain"><span class="icon spark"></span><div>'
        f'<div class="eyebrow">OBJAŠNJENJE (GEMINI)</div><p>{escape(overview)}</p>'
        '<div class="muted">Model objašnjava samo nalaze iz grafa. '
        'Nalaz kojeg nema u bazi ne znači da je kombinacija sigurna.</div></div></div>'
    )
    st.html('<h2 class="title">Kontraindikacije po lijeku</h2>')
    st.html(_contraindications_html(medicines, result["contraindications"], catalog))


def _render_header(catalog: dict) -> tuple[list[str], bool]:
    with st.container(key="hero"):
        st.html(
            f'<div class="top"><div class="brand"><span class="icon graph"></span>'
            'Provjera interakcija lijekova</div>'
            '<span class="pill">Studentski prototip · nije medicinski savjet</span></div>'
            '<div class="eyebrow">LIJEKOVI KOJE UZIMATE ZAJEDNO</div>'
        )
        with st.container(key="search"):
            field, action = st.columns([5, 1], vertical_alignment="center")
            entered = field.multiselect(
                "Lijekovi koje uzimate zajedno", [_display(m) for m in catalog], key="medicines",
                placeholder="Dodajte lijek...", accept_new_options=True, label_visibility="collapsed",
            )
            clicked = action.button("Provjeri kombinaciju", type="primary", width="stretch")
        st.html('<div class="hint">Prepoznaje i nazive s dozom („Brufen 400”). Ne unosite lične podatke.</div>')

    return entered, clicked


def main() -> None:
    st.set_page_config(page_title="Provjera interakcija lijekova", page_icon="💊", layout="wide")
    st.html(STYLE)

    try:
        catalog = _load_catalog()
    except Exception:
        LOGGER.exception("Failed to load medicines")
        st.error("Baza trenutno nije dostupna. Provjerite Neo4j podešavanja u .env fajlu i osvježite stranicu.")
        st.stop()

    entered, clicked = _render_header(catalog)
    resolved = {text: _resolve(text, catalog) for text in entered}
    unknown = [text for text, name in resolved.items() if name is None]
    medicines = list(dict.fromkeys(name for name in resolved.values() if name))

    with st.container(key="page"):
        if unknown:
            st.warning(f"Nije pronađeno u bazi i neće biti provjereno: {', '.join(unknown)}")

        if clicked and len(medicines) < 2:
            st.warning("Dodajte najmanje dva različita lijeka iz baze.")
        elif clicked:
            try:
                with st.spinner("Provjeravam kombinaciju..."):
                    result = analyze(_get_db(), medicines)
            except Exception:
                LOGGER.exception("Analysis failed")
                st.session_state.pop("analysis", None)
                st.error("Provjera nije uspjela. Pokušajte ponovo.")
                return
            st.session_state.analysis = (medicines, result)
            st.session_state.selected = 0

        if "analysis" not in st.session_state:
            st.info("Dodajte najmanje dva lijeka i kliknite „Provjeri kombinaciju”.")
            return

        checked, result = st.session_state.analysis
        if set(checked) != set(medicines):
            st.info(f"Prikazan je rezultat za: {', '.join(_display(m) for m in checked)}. "
                    "Kliknite „Provjeri kombinaciju” za novu listu.")
        _render_result(checked, result, catalog)


main()
