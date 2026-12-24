import logging
from collections import Counter
from html import escape
from pathlib import Path
from typing import Any, Optional

import streamlit as st

from src.assistant.assistant import RANK, analyze
from src.database.db import Neo4jDatabase


LOGGER = logging.getLogger("APP")
STYLE = Path(__file__).with_name("style.css")

LEVELS = {
    "kontraindikovano": ("contra", "KONTRAINDIKOVANO", "KONTRAIND.", "Kontraindikovano"),
    "ozbiljno": ("serious", "OZBILJAN RIZIK", "OZBILJNO", "Ozbiljan rizik"),
    "oprez": ("caution", "OPREZ", "OPREZ", "Potreban oprez"),
    "moguć rizik": ("possible", "MOGUĆ RIZIK", "MOGUĆE", "Moguć rizik"),
}

FILTERS = {
    "all": "Sve",
    "interaction": "Interakcije",
    "shared": "Isti sastojak",
    "chain": "Lanci"
}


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


def _path_steps(
    nodes: list[str],
    group_of: dict[str, Optional[str]],
    condition: Optional[str] = None
) -> list[tuple[str, str, Optional[str]]]:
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
        via_group = kinds[2] == "Grupa" and group_of.get(nodes[1]) == nodes[2]
        rels[2 if via_group else 1] = "KONTRAINDIKOVANO_SA"

    return list(zip(nodes, kinds, rels))


def _collect_findings(result: dict[str, Any], catalog: dict) -> list[dict[str, Any]]:
    group_of = {x["supstanca"]: x["grupa"] for parts in catalog.values() for x in parts}
    findings = []

    for f in result["interactions"]:
        steps = _path_steps(f["putanja"], group_of)
        findings.append({
            "kind": "interaction",
            "severity": f["ozbiljnost"],
            "medicines": [f["lijek1"], f["lijek2"]],
            "text": f["opis"],
            "source": f["izvor"],
            "steps": steps,
            "length": f["koraci"],
            "tag": "preko grupe" if any(kind == "Grupa" for _, kind, _ in steps) else "direktno",
        })

    for f in result["shared_substances"]:
        names = " i ".join(m for m in f["lijekovi"])
        first, *others = f["lijekovi"]
        steps = [(first, "Lijek", "SADRŽI_SUPSTANCU"), (f["supstanca"], "Supstanca", "SADRŽI_SUPSTANCU")]
        steps += [(m, "Lijek", None) for m in others]
        findings.append({
            "kind": "shared",
            "severity": "ozbiljno",
            "medicines": f["lijekovi"],
            "text": f"{names} sadrže isti sastojak ({f['supstanca']}), pa zajedno možete unijeti previše.",
            "source": None, "steps": steps,
            "length": len(f["lijekovi"]),
            "tag": "isti sastojak",
        })

    for f in result["chains"]:
        cause, affected = f["uzrok"], f["ugrozen"]
        findings.append({
            "kind": "chain",
            "severity": "moguć rizik",
            "medicines": [cause, affected],
            "text": f"{cause} može izazvati: {f['stanje']}. "
                    f"Kod tog stanja {affected} se ne smije uzimati.",
            "source": f["izvor"],
            "steps": _path_steps(f["putanja"], group_of, f["stanje"]),
            "length": f["koraci"],
            "tag": "skriveni lanac",
        })

    explanations = {tuple(g["lijekovi"]): g["pojasnjenje"] for g in result["groups"]}
    for f in findings:
        f["title"] = (" → " if f["kind"] == "chain" else " + ").join(m for m in f["medicines"])
        f["explanation"] = explanations.get(tuple(sorted(f["medicines"])))
        f["text"] = f["text"][:1].upper() + f["text"][1:].rstrip(".") + "."

    return sorted(findings, key=lambda f: (RANK[f["severity"]], f["length"]))


def _badge(severity: str, short: bool = False) -> str:
    css, label, short_label, _ = LEVELS[severity]
    return f"<span class='badge {css}'>{short_label if short else label}</span>"


def _render_path(finding: dict[str, Any]) -> str:
    items = []

    for name, kind, rel in finding["steps"]:
        danger = " danger" if rel in ("MOŽE_IZAZVATI", "KONTRAINDIKOVANO_SA") else ""
        label = name if kind == "Lijek" else name.replace("|", " / ")
        rel_html = f"<span class='rel'>{rel}</span>" if rel else ""

        items.append(
            f"""
            <li class='{kind.lower()}{danger}'>
                <span class='node'>{escape(label)}</span>
                <span class='muted'>{kind}</span>
                {rel_html}
            </li>
            """
        )

    source = explanation = ""
    if finding["source"]:
        source = f"""
        <p class='muted'>
            Izvor: <a href='{escape(finding['source'])}' target='_blank'>ALMBiH SmPC (Sažetak karakteristika lijeka)</a>
        </p>
        """

    if finding["explanation"]:
        explanation = f"""
        <div class='detail'>
            <span class='eyebrow'>OBJAŠNJENJE KONFLIKTA  (GEMINI)</span>
            <p>{escape(finding['explanation'])}</p>
        </div>
        """

    return f"""
        <strong>{escape(finding['title'])}</strong>
        <ol class='path'>{''.join(items)}</ol>
        <div class='detail'>
            {_badge(finding['severity'])}
            <p>{escape(finding['text'])}</p>
            {source}
        </div>
        {explanation}
    """


def _render_contraindications(medicines: list[str], rows: list[dict], catalog: dict):
    st.html("<h2 class='title'>Kontraindikacije</h2>")

    cards = []
    for medicine in medicines:
        parts = catalog.get(medicine, [])
        composition = ", ".join(p["supstanca"] for p in parts)

        if len(parts) == 1 and parts[0]["grupa"]:
            composition += " · " + parts[0]["grupa"].replace("|", " / ")

        conditions = {
            row["stanje"]: row["opis"] for row in rows
            if row["lijek"] == medicine
        }

        if conditions:
            items = "".join(
                f"<li title='{escape(description) or ''}'>{escape(condition)}</li>"
                for condition, description in conditions.items()
            )
            content = f"<ul>{items}</ul>"
        else:
            content = "<ul><li class='muted'>Nema podataka u bazi.</li></ul>"

        card = f"""
        <div class='card'>
            <strong>{escape(medicine)}</strong>
            <div class='muted'>{escape(composition)}</div>
            {content}
         </div>
        """
        cards.append(card)

    st.html(f"<div class='grid'>{''.join(cards)}</div")


def _render_findings(findings: list[dict]) -> None:
    left, right = st.columns([2, 1], gap="small")

    with left:
        counts = Counter(f["kind"] for f in findings)
        counts["all"] = len(findings)

        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.html("<h2 class='title'>Pronađeni konflikti</h2>", width="content")
            chosen = st.segmented_control(
                "Vrsta nalaza",
                list(FILTERS),
                default="all",
                key="filter",
                label_visibility="collapsed",
                format_func=lambda k: f"{FILTERS[k]} {counts[k]}",
                width="content",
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
                    f"""
                    <div class='finding'>
                        <div class='between'>
                            <span>{_badge(f['severity'])}<span class='name'>{escape(f['title'])}</span></span>
                        </div>
                        <p>{escape(f['text'])}</p>
                    </div>
                    """
                )
                st.button(
                    f"Prikaži putanju: {f['title']}, {f['tag']}",
                    key=f"open_{i}",
                    on_click=st.session_state.update,
                    kwargs={"selected": i}
                )

    with right, st.container(key="path"):
        st.html(_render_path(findings[selected]))


def _render_result(medicines: list[str], result: dict[str, Any], catalog: dict):
    findings = _collect_findings(result, catalog)

    if findings:
        _render_findings(findings)

    overview = result["overview"] or "GEMINI trenutno nije dostupan. Prikazani su nalazi iz baze."
    st.html(
        f"""
        <div class='explain'>
            <div>
                <div class='eyebrow'>OBJAŠNJENJE (GEMINI)</div>
                <p>{escape(overview)}</p>
                <div class='muted'>Ako nije pronadjen konfilkt, ne znači da je kombinacija sigurna.</div>
            </div>
        </div>
        """
    )

    _render_contraindications(medicines, result["contraindications"], catalog)


def _render_header(catalog: dict) -> tuple[list[str], bool]:
    with st.container(key="hero"):
        st.html(
            """
            <div class='top'>
                <div class='brand'>Provjera interakcija lijekova</div>
            </div>
            <div class='eyebrow'>LIJEKOVI KOJE UZIMATE ZAJEDNO</div>
            """
        )

        with st.container(key="search"):
            field, action = st.columns([5, 1], vertical_alignment="center")

            entered = field.multiselect(
                "Lijekovi koje uzimate zajedno",
                [m for m in catalog],
                key="medicines",
                placeholder="Dodajte lijek...",
                filter_mode=None,
                label_visibility="collapsed"
            )
            clicked = action.button("Provjeri kombinaciju", type="primary", width="stretch")

    return entered, clicked


if __name__ == "__main__":
    st.set_page_config(page_title="Provjera interakcija lijekova", layout="wide")
    st.html(STYLE)

    try:
        catalog = _load_catalog()
    except:
        LOGGER.exception("Failed to load medicines")
        st.error("Baza trenutno nije dostupna. Provjerite Neo4j podešavanja u .env fajlu i osvježite stranicu.")
        st.stop()

    entered, clicked = _render_header(catalog)

    with st.container(key="page"):
        if clicked and len(entered) < 2:
            st.warning("Dodajte najmanje dva različita lijeka.")
        elif clicked:
            try:
                with st.spinner("Provjeram kombinaciju..."):
                    result = analyze(_get_db(), entered)
            except Exception as e:
                LOGGER.exception("Analysis failed")
                st.session_state.pop("analysis", None)
                st.error("Provjera nije uspjela. Pokušajte ponovo.")
                st.stop()

            st.session_state.analysis = (entered, result)
            st.session_state.selected = 0

        if "analysis" not in st.session_state:
            st.info('Dodajte najmanje dva lijeka i kliknite "Provjeri kombinaciju".')
            st.stop()

        checked, result = st.session_state.analysis
        if set(checked) != set(entered):
            st.info(
                f"Prikazan je rezultat za: {', '.join(checked)}. "
                "Kliknite „Provjeri kombinaciju” za novu listu."
            )
        _render_result(checked, result, catalog)
