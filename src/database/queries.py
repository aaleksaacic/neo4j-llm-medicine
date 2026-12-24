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
        MATCH put = (l1:Lijek)-[:SADRŽI_SUPSTANCU]->(:Supstanca)-[:PRIPADA*0..1]->()
            -[k:KONTRAINDIKOVANO_SA]-
            ()<-[:PRIPADA*0..1]-(:Supstanca)<-[:SADRŽI_SUPSTANCU]-(l2:Lijek)
        WHERE l1.naziv IN $lijekovi AND l2.naziv IN $lijekovi AND l1.naziv < l2.naziv
        WITH l1, l2, k, put ORDER BY length(put)
        WITH l1, l2, k, head(collect(put)) AS put
        RETURN l1.naziv AS lijek1, l2.naziv AS lijek2,
            [n IN nodes(put) | n.naziv] AS putanja,
            k.ozbiljnost AS ozbiljnost, k.opis AS opis, k.izvor AS izvor, length(put) AS koraci
        ORDER BY CASE k.ozbiljnost WHEN 'kontraindikovano' THEN 0 
                                   WHEN 'ozbiljno' THEN 1 ELSE 2 END, koraci
    """

    return db.query(query, params={"lijekovi": medicines})


def find_condition_contraindications(db: Neo4jDatabase, medicines: list[str]) -> list[dict[str, Any]]:
    query = """
        MATCH (l:Lijek)-[:SADRŽI_SUPSTANCU]->(:Supstanca)-[:PRIPADA*0..1]->(x)
            -[k:KONTRAINDIKOVANO_SA]->(st:Stanje)
        WHERE l.naziv IN $lijekovi
        RETURN DISTINCT l.naziv AS lijek, st.naziv AS stanje, x.naziv AS preko,
               k.opis AS opis, k.izvor AS izvor 
        ORDER BY lijek
    """

    return db.query(query, params={"lijekovi": medicines})


def find_side_effect_chains(db: Neo4jDatabase, medicines: list[str]) -> list[dict[str, Any]]:
    query = """
        MATCH put = (l1:Lijek)-[:SADRŽI_SUPSTANCU]->(:Supstanca)-[:PRIPADA*0..1]->()
            -[:MOŽE_IZAZVATI]->(st:Stanje)<-[k:KONTRAINDIKOVANO_SA]-
            ()<-[:PRIPADA*0..1]-(:Supstanca)<-[:SADRŽI_SUPSTANCU]-(l2:Lijek)
        WHERE l1.naziv IN $lijekovi AND l2.naziv IN $lijekovi AND l1 <> l2 
        WITH l1, l2, st, k, put ORDER BY length(put)
        WITH l1, l2, st, k, head(collect(put)) AS put
        RETURN l1.naziv AS uzrok, l2.naziv AS ugrozen, st.naziv AS stanje,
               [n IN nodes(put) | n.naziv] AS putanja,
               k.izvor AS izvor, length(put) AS koraci 
    """

    return db.query(query, params={"lijekovi": medicines})


def find_shared_side_effects(db: Neo4jDatabase, medicines: list[str]) -> list[dict[str, Any]]:
    query = """
        MATCH (l:Lijek)-[:SADRŽI_SUPSTANCU]->(:Supstanca)-[:PRIPADA*0..1]->()
            -[:MOŽE_IZAZVATI]->(st:Stanje)
        WHERE l.naziv IN $lijekovi
        WITH st, collect(DISTINCT l.naziv) AS lijekovi
        WHERE size(lijekovi) > 1
        RETURN st.naziv AS nuspojava, lijekovi
    """

    return db.query(query, params={"lijekovi": medicines})
