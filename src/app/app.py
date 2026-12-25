import logging
import sys
from collections import Counter
from html import escape
from pathlib import Path
from typing import Any, Optional

import streamlit as st

ROOT = str(Path(__file__).resolve().parents[2])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.assistant.assistant import analyze
from src.database.db import Neo4jDatabase


LOGGER = logging.getLogger("APP")
STYLE = Path(__file__).with_name("style.css")

LEVELS = {
    "kontraindikovano": ("contra", "KONTRAINDIKOVANO"),
    "ozbiljno": ("serious", "OZBILJAN RIZIK"),
    "oprez": ("caution", "OPREZ"),
    "moguć rizik": ("possible", "MOGUĆ RIZIK"),
}

FILTERS = {
    "all": "Sve",
    "interaction": "Interakcije",
    "shared": "Isti sastojak",
    "chain": "Lanci"
}

MAX_PATHS = 3
REL_START = {"SADRŽI_SUPSTANCU": "Lijek", "PRIPADA": "Supstanca"}
BRANCH_RELS = list(REL_START)


@st.cache_resource(show_spinner=False)
def _get_db() -> Neo4jDatabase:
    return Neo4jDatabase.setup()


@st.cache_data(ttl=600, show_spinner=False)
def _load_catalog() -> dict[str, list[dict[str, Optional[str]]]]:
    rows = _get_db().query("""
        MATCH (l:Lijek)-[:SADRŽI_SUPSTANCU]->(s:Supstanca)
        OPTIONAL MATCH (s)-[:PRIPADA]->(g:Grupa)
        RETURN l.naziv AS lijek, collect({supstanca: s.naziv, grupa: g.naziv}) AS sastav
        ORDER BY lijek
    """)
    return {r["lijek"]: r["sastav"] for r in rows}


def _badge(severity: str) -> str:
    css, label = LEVELS[severity]
    return f"<span class='badge {css}'>{label}</span>"


def _chips(names: list[str]) -> str:
    return "".join(f"<span class='node'>{escape(name.replace('|', ' / '))}</span>" for name in names)


def _branch_steps(branch: dict[str, Any]) -> list[tuple[list[str], str]]:
    steps = [(branch["lijekovi"], "Lijek"), (branch["supstance"], "Supstanca")]
    return steps + [([branch["grupa"]], "Grupa")] if branch["grupa"] else steps


def _join(
    left: list[tuple[list[str], str]],
    relation: str,
    right: list[tuple[list[str], str]],
) -> list[tuple[list[str], str, Optional[str]]]:
    rels = [*BRANCH_RELS[:len(left) - 1], relation, *reversed(BRANCH_RELS[:len(right) - 1]), None]
    return [(names, kind, rel) for (names, kind), rel in zip([*left, *reversed(right)], rels)]


def _path_steps(finding: dict[str, Any]) -> list[list[tuple[list[str], str, Optional[str]]]]:
    if finding["kind"] == "shared":
        [branch] = finding["left"]
        first, *others = branch["lijekovi"]
        contains = "SADRŽI_SUPSTANCU"
        return [[([first], "Lijek", contains), (branch["supstance"], "Supstanca", contains), (others, "Lijek", None)]]

    if not finding["right"]:
        [branch] = finding["left"]
        steps = _branch_steps(branch)
        return [_join(steps, "KONTRAINDIKOVANO_SA", steps[-1:])]

    paths = []
    for left in finding["left"]:
        for right in finding["right"]:
            if len({*left["lijekovi"], *right["lijekovi"]}) < 2:
                continue

            start, end = _branch_steps(left), _branch_steps(right)
            if finding["condition"]:
                path = _join(start, "MOŽE_IZAZVATI", end)
                path.insert(len(start), ([finding["condition"]], "Stanje", "KONTRAINDIKOVANO_SA"))
            else:
                path = _join(start, "KONTRAINDIKOVANO_SA", end)
            paths.append(path)

    return paths


def _render_path(steps: list[tuple[list[str], str, Optional[str]]]) -> str:
    items = []

    for names, kind, rel in steps:
        danger = " danger" if rel in ("MOŽE_IZAZVATI", "KONTRAINDIKOVANO_SA") else ""
        backward = kind == "Stanje" or REL_START.get(rel, kind) != kind
        arrow = f"<span class='arrow{' back' if backward else ''}'></span>"
        rel_html = f"<span class='rel'>{rel}</span>{arrow}" if rel else ""
        items.append(
            f"""
            <li class='{kind.lower()}{danger}'>
                {_chips(names)}
                <span class='muted'>{kind}</span>
                {rel_html}
            </li>
            """
        )

    return f"<ol class='path'>{''.join(items)}</ol>"


def _render_paths(finding: dict[str, Any]) -> str:
    paths = [_render_path(steps) for steps in _path_steps(finding)]
    visible, hidden = paths[:MAX_PATHS], paths[MAX_PATHS:]
    more = ""

    if hidden:
        more = f"""
            <details class='more'>
                <summary>Prikaži još putanja ({len(hidden)})</summary>
                <div class='paths'>{''.join(hidden)}</div>
            </details>
        """

    return f"<div><div class='paths'>{''.join(visible)}</div>{more}</div>"


def _render_explanation(explanation: Optional[dict[str, Any]]) -> str:
    if not explanation:
        return "<p class='muted'>Dodatno objašnjenje trenutno nije dostupno.</p>"

    symptoms = "".join(f"<li>{escape(s)}</li>" for s in explanation["symptoms"])

    return f"""
        <p class='lead'>{escape(explanation['summary'])}</p>
        <div class='columns'>
            <section><h4>Zašto se to dešava</h4><p>{escape(explanation['mechanism'])}</p></section>
            <section><h4>Na šta paziti</h4><ul>{symptoms}</ul></section>
            <section class='advice'><h4>Šta uraditi</h4><p>{escape(explanation['advice'])}</p></section>
        </div>
    """


def _render_finding(finding: dict[str, Any], is_open: bool) -> str:
    links = " · ".join(
        f"<a href='{escape(url)}' target='_blank'>SmPC {i}</a>"
        for i, url in enumerate(finding["sources"], start=1)
    )
    source = f"Izvor nalaza (ALMBiH): {links}. " if links else ""

    return f"""
        <details class='finding'{' open' if is_open else ''}>
            <summary>
                {_badge(finding['severity'])}
                <span class='heading'>
                    <span class='name'>{escape(finding['title'])}</span>
                    <span class='text'>{escape(finding['text'])}</span>
                </span>
            </summary>
            <div class='body'>
                {_render_paths(finding)}
                <div class='explanation'>
                    {_render_explanation(finding['explanation'])}
                    <p class='muted'>{source}</p>
                </div>
            </div>
        </details>
    """


def _render_findings(findings: list[dict]) -> None:
    counts = Counter(f["kind"] for f in findings)
    counts["all"] = len(findings)

    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.html("<h2 class='title'>Pronađeni konflikti</h2>", width="content")
        chosen = st.segmented_control(
            "Vrsta nalaza",
            list(FILTERS),
            key="filter",
            label_visibility="collapsed",
            format_func=lambda k: f"{FILTERS[k]} {counts[k]}",
            width="content",
        ) or "all"

    visible = [f for f in findings if chosen in ("all", f["kind"])]
    if not visible:
        st.info("Nema nalaza ove vrste.")
        return

    st.html("".join(_render_finding(f, is_open=i == 0) for i, f in enumerate(visible)))


def _render_result(result: dict[str, Any]) -> None:
    findings = result["findings"]
    overview = result["overview"] or (
        "Gemini trenutno nije dostupan, pa su prikazani samo nalazi iz baze. "
        "Za dodatno objašnjenje pokušajte ponovo kasnije."
    )
    st.html(
        f"""
        <div class='overview'>
            <div class='eyebrow'>UKRATKO</div>
            <p>{escape(overview)}</p>
        </div>
        """
    )

    if findings:
        _render_findings(findings)
    else:
        st.info("U bazi nije pronađen konflikt za ovu kombinaciju.")

    st.html("<p class='muted'>Ako nije pronađen konflikt, to ne znači da je kombinacija sigurna.</p> ")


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
    except Exception:
        LOGGER.exception("Failed to load medicines")
        st.error("Baza trenutno nije dostupna. Provjerite Neo4j podešavanja u .env fajlu i osvježite stranicu.")
        st.stop()

    entered, clicked = _render_header(catalog)

    with st.container(key="page"):
        if clicked and len(entered) < 2:
            st.warning("Dodajte najmanje dva različita lijeka.")
        elif clicked:
            try:
                with st.spinner("Provjeravam kombinaciju..."):
                    result = analyze(_get_db(), entered)
            except Exception:
                LOGGER.exception("Analysis failed")
                st.session_state.pop("analysis", None)
                st.error("Provjera nije uspjela. Pokušajte ponovo.")
                st.stop()

            st.session_state.analysis = (entered, result)
            st.session_state.filter = "all"

        if "analysis" not in st.session_state:
            st.info('Dodajte najmanje dva lijeka i kliknite "Provjeri kombinaciju".')
            st.stop()

        checked, result = st.session_state.analysis
        if set(checked) != set(entered):
            st.info(
                f"Prikazan je rezultat za: {', '.join(checked)}. "
                "Kliknite „Provjeri kombinaciju” za novu listu."
            )
        _render_result(result)
