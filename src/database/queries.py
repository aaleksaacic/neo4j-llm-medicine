from src.database.db import Neo4jDatabase
from typing import Any


def find_shared_substances(db: Neo4jDatabase, medicines: list[str]) -> list[dict[str, Any]]:
    query = """
        MATCH (l:Lijek)-[:SADRŽI_SUPSTANCU]->(s:Supstanca)
        WHERE l.naziv IN $lijekovi
        WITH s, collect(DISTINCT l.naziv) AS lijekovi
        WHERE size(lijekovi) > 1
        RETURN s.naziv AS supstanca, lijekovi
    """

    return db.query(query, params={"lijekovi": medicines})


def find_medicine_interactions(db: Neo4jDatabase, medicines: list[str]) -> list[dict[str, Any]]:
    query = """
        MATCH (l1:Lijek)-[:SADRŽI_SUPSTANCU]->(s1:Supstanca)-[:PRIPADA*0..1]->(x1)
            -[k:KONTRAINDIKOVANO_SA]->
            (x2)<-[:PRIPADA*0..1]-(s2:Supstanca)<-[:SADRŽI_SUPSTANCU]-(l2:Lijek)
        WHERE l1.naziv IN $lijekovi AND l2.naziv IN $lijekovi AND l1 <> l2
            AND (x1 <> x2 OR l1.naziv < l2.naziv)
        RETURN DISTINCT x1.naziv AS strana_a, x2.naziv AS strana_b,
            {lijek: l1.naziv, supstanca: s1.naziv, grupa: CASE WHEN x1:Grupa THEN x1.naziv END} AS a,
            {lijek: l2.naziv, supstanca: s2.naziv, grupa: CASE WHEN x2:Grupa THEN x2.naziv END} AS b,
            k.ozbiljnost AS ozbiljnost, k.opis AS opis, k.izvor AS izvor
        ORDER BY strana_a, strana_b, a.lijek, b.lijek
    """

    return db.query(query, params={"lijekovi": medicines})


def find_side_effect_chains(db: Neo4jDatabase, medicines: list[str]) -> list[dict[str, Any]]:
    query = """
        MATCH (l1:Lijek)-[:SADRŽI_SUPSTANCU]->(s1:Supstanca)-[:PRIPADA*0..1]->(x1)
            -[m:MOŽE_IZAZVATI]->(st:Stanje)
        MATCH (st)<-[k:KONTRAINDIKOVANO_SA]-(x2)
            <-[:PRIPADA*0..1]-(s2:Supstanca)<-[:SADRŽI_SUPSTANCU]-(l2:Lijek)
        WHERE l1.naziv IN $lijekovi AND l2.naziv IN $lijekovi AND l1 <> l2
        RETURN DISTINCT st.naziv AS stanje,
            {lijek: l1.naziv, supstanca: s1.naziv, grupa: CASE WHEN x1:Grupa THEN x1.naziv END} AS uzrok,
            {lijek: l2.naziv, supstanca: s2.naziv, grupa: CASE WHEN x2:Grupa THEN x2.naziv END} AS ugrozen,
            k.opis AS opis, k.izvor AS izvor, m.izvor AS izvor_nuspojave
        ORDER BY stanje, uzrok.lijek, ugrozen.lijek
    """

    return db.query(query, params={"lijekovi": medicines})


