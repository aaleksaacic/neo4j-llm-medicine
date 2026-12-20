import os
import logging

from dotenv import load_dotenv
from neo4j import GraphDatabase, Query
from typing import Optional, Any


LOGGER = logging.getLogger("DB_CONNECTION")
load_dotenv()


class Neo4jDatabase:
    def __init__(
        self,
        uri: str,
        username: str,
        password: str,
        database: str
    ):
        self.database = database
        self.driver = GraphDatabase.driver(uri, auth=(username, password))
        self.driver.verify_connectivity()
        LOGGER.info(f"Connected to Neo4j database: {uri}")

    @classmethod
    def setup(cls) -> "Neo4jDatabase":
        uri = os.getenv("NEO4J_URI")
        username = os.getenv("NEO4J_USERNAME")
        password = os.getenv("NEO4J_PASSWORD")
        database = os.getenv("NEO4J_DATABASE")

        if uri and username and password and database:
            return Neo4jDatabase(uri, username, password, database)

        raise ConnectionError("Missing Neo4j environment variables")

    def query(self, query: str, params: Optional[dict[str, Any]]=None) -> list[dict[str, Any]]:
        try:
            records, summary, keys = self.driver.execute_query(
                query_=Query(query),
                database_=self.database,
                **(params or {}),
            )

            return [r.data() for r in records]
        except Exception as e:
            LOGGER.exception(f"Failed to execute Neo4j query: {e}")
            raise e

    def close(self):
        self.driver.close()
        LOGGER.info("Neo4j connection closed")

    def __enter__(self) -> "Neo4jDatabase":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
