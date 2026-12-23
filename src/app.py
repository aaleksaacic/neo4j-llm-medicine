import logging
import re
import sys
from collections import Counter
from html import escape
from itertools import combinations
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

import streamlit as st

# "streamlit run src/app.py" puts only src/ on sys.path, so the "src" package is not importable.
ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.assistant import RANK, analyze
from src.db import Neo4jDatabase

LOGGER = logging.getLogger("APP")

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

# st.html strips inline <svg>, so the icons are CSS masks
ICONS = {
    "graph": '<circle cx="5" cy="6" r="2.5"/><circle cx="19" cy="6" r="2.5"/><circle cx="12" cy="18" r="2.5"/>'
             '<path d="M7.5 6h9M6.3 8.2l4.4 7.6M17.7 8.2l-4.4 7.6"/>',
    "warning": '<path d="M12 4 2.8 20h18.4z"/><path d="M12 10v4M12 16.6v.6"/>',
    "spark": '<path d="M12 4l2.2 5.8L20 12l-5.8 2.2L12 20l-2.2-5.8L4 12l5.8-2.2z"/>',
}

CSS = """
<style>
[data-testid="stHeader"] { display: none; }
[data-testid="stMainBlockContainer"] { padding: 0 0 3rem; max-width: 100%; }
.st-key-hero, .st-key-page { padding-inline: max(24px, calc((100% - 1200px) / 2)); }

/* header */
.st-key-hero { background: #14432a; padding-block: 18px 26px; gap: .6rem; }
.top { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;
       color: #fff; }
.brand { display: flex; align-items: center; gap: 12px; font-weight: 700; font-size: 16px; }
.icon { display: grid; place-items: center; flex: none; width: 36px; height: 36px; border-radius: 9px;
        background: #2f8f57; color: #fff; }
.icon::before { content: ""; width: 20px; height: 20px; background: currentColor; mask: var(--icon) center / contain no-repeat; }
.pill { border: 1px solid #47735a; border-radius: 99px; padding: 5px 12px; font-size: 13px; color: #dcebe1; }
.eyebrow { font-size: 12.5px; font-weight: 600; letter-spacing: .04em; color: #55645b; }
.st-key-hero .eyebrow { color: #bfd9c8; margin-top: 18px; }
.hint { font-size: 13px; color: #a9c9b5; }
.st-key-search { background: #fff; border-radius: 12px; padding: 8px; }
.st-key-search [data-testid="stMultiSelect"] [role="group"] { background: #fff; border-color: transparent; }
.st-key-search [data-testid="stMultiSelect"] [data-tag] { background: #e3f1e7; border: 1px solid #a5cfb4;
                                      border-radius: 99px; color: #14432a; font-weight: 600; }
.st-key-search [data-testid="stMultiSelect"] [data-tag] * { color: #14432a; }
.st-key-search button[kind="primary"] { min-height: 44px; border-radius: 9px; }

/* shared pieces */
.st-key-page { padding-top: 20px; }
.card, .st-key-path { background: #fff; border: 1px solid #dfe6e0; border-radius: 14px; padding: 20px; }
.card { height: 100%; box-sizing: border-box; }
.badge { display: inline-block; border-radius: 5px; padding: 3px 8px; font-size: 11.5px; font-weight: 700;
         letter-spacing: .03em; white-space: nowrap; }
.contra { background: #fce1df; color: #8f1d14; }
.serious { background: #fde8d3; color: #8a4208; }
.caution { background: #f6eec6; color: #5f5000; }
.possible { background: #e2e9f3; color: #2f4a73; }
.none { background: #edf0ed; color: #55645b; }
.muted { color: #66756c; font-size: 13px; }

/* summary + matrix */
.overview { display: grid; grid-template-columns: minmax(0, 5fr) minmax(0, 7fr); gap: 16px; }
.risk { display: flex; gap: 14px; align-items: center; margin: 14px 0 18px; padding-bottom: 18px;
        border-bottom: 1px solid #edf0ed; }
.risk .icon { width: 50px; height: 50px; border-radius: 12px; }
.risk .icon::before { width: 24px; height: 24px; }
.risk b { display: block; font-size: 24px; line-height: 1.2; }
.icon.contra, .risk b.contra { color: #8f1d14; } .icon.serious, .risk b.serious { color: #8a4208; }
.icon.caution, .risk b.caution { color: #5f5000; } .icon.possible, .risk b.possible { color: #2f4a73; }
.icon.none, .risk b.none { color: #3c4a41; }
.risk b { background: none !important; }
.count { display: grid; grid-template-columns: 150px 1fr 20px; gap: 10px; align-items: center; margin-top: 7px; }
.count .badge { text-align: left; }
.count strong { text-align: right; }
.bar { height: 7px; border-radius: 9px; background: #eff1ef; overflow: hidden; }
.bar i { display: block; height: 100%; border-radius: 9px; }
.bar .contra { background: #c5352a; } .bar .serious { background: #d9771f; }
.bar .caution { background: #c9a400; } .bar .possible { background: #5f82b8; }
.between { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.scroll { overflow-x: auto; }
.matrix { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 13.5px; }
.matrix th, .matrix td { border: 0; border-bottom: 1px solid #edf0ed; padding: 8px; text-align: left; }
.matrix thead th, .matrix tr:last-child > * { border-bottom: 0; }
.matrix th { font-weight: 600; }

/* findings */
.st-key-page h2.title { font-size: 21px; font-weight: 700; margin: 0; padding: 0; }
[class*="st-key-finding_"] { position: relative; background: #fff; border: 1px solid #dfe6e0;
                             border-radius: 12px; padding: 14px 18px; }
[class*="st-key-finding_"]:hover { border-color: #8dbb9d; }
[class*="st-key-finding_"]:focus-within { outline: 2px solid #2f8f57; outline-offset: 2px; }
[class*="_selected"][class*="st-key-finding_"] { background: #eff6f1; border-color: #2f8f57;
                                                  box-shadow: 0 0 0 2px #cfe6d7; }
/* the real button is stretched, invisible, over the whole card */
[class*="st-key-open_"] { position: absolute !important; inset: 0; width: 100% !important; z-index: 1; }
[class*="st-key-open_"] * { height: 100%; width: 100%; }
[class*="st-key-open_"] button { opacity: 0; cursor: pointer; }
.finding p { margin: 7px 0 0; font-size: 14.5px; }
.finding .name { font-weight: 600; margin-left: 6px; }

/* path */
.st-key-path .path { list-style: none; margin: 14px 0 0; padding: 0; }
.st-key-path .path li { position: relative; margin: 0; padding: 0 0 6px 28px; }
.path li::before { content: ""; position: absolute; left: 0; top: 9px; width: 11px; height: 11px;
                   border-radius: 50%; background: var(--dot); }
.path li:not(:last-child)::after { content: ""; position: absolute; left: 5px; top: 26px; bottom: -4px;
                                   width: 1.5px; background: #ccd5ce; }
.path li.danger:not(:last-child)::after { background: #cf6a60; }
.node { display: inline-block; border: 1px solid #ccd5ce; border-radius: 99px; padding: 3px 12px;
        font-size: 14px; font-weight: 600; margin-right: 8px; }
.rel { display: block; font: 11.5px ui-monospace, Consolas, monospace; color: #66756c; padding: 6px 0 2px; }
.danger > .rel { color: #a3271c; font-weight: 700; }
.lijek { --dot: #2f8f57; } .lijek .node { background: #e3f1e7; border-color: #a5cfb4; }
.supstanca { --dot: #7d9186; }
.grupa { --dot: #8c9a4c; } .grupa .node { background: #eef0dc; border-color: #ccd2a2; }
.stanje { --dot: #c9574b; } .stanje .node { background: #fdeae8; border-color: #ecb9b4; color: #8f1d14; }
.detail { border-top: 1px solid #edf0ed; margin-top: 14px; padding-top: 14px; font-size: 14.5px; }
.detail p { margin: 8px 0 0; }
.detail a { color: #1f6e41; }

/* explanation + contraindications */
.explain { display: flex; gap: 16px; background: #14432a; color: #fff; border-radius: 14px; padding: 20px; }
.explain .eyebrow { color: #a9d3b9; }
.explain p { margin: 4px 0 6px; line-height: 1.6; }
.explain .muted { color: #a9c9b5; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 12px; }
.grid ul { list-style: none; margin: 8px 0 10px; padding: 0; font-size: 14.5px; }
.grid li { margin: 0; padding: 2px 0; }

@media (max-width: 800px) { .overview { grid-template-columns: minmax(0, 1fr); } }
</style>
"""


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

def _icons_css() -> str:
    rules = []
    for name, shapes in ICONS.items():
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#000" '
            f'stroke-width="2" stroke-linejoin="round" stroke-linecap="round">{shapes}</svg>'
        )
        rules.append(f'.icon.{name} {{ --icon: url("data:image/svg+xml,{quote(svg)}"); }}')
    return f"<style>{' '.join(rules)}</style>"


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
    st.html(CSS + _icons_css())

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
