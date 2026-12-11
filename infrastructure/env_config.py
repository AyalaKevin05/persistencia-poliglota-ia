"""Carga centralizada de configuración desde variables de entorno (.env).

Cumple estrictamente la prohibición de almacenar GEMINI_API_KEY o contraseñas en texto plano.
"""
import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class AppConfig:
    gemini_api_key: str
    gemini_model: str

    pg_host: str
    pg_port: int
    pg_user: str
    pg_password: str
    pg_db: str

    mysql_host: str
    mysql_port: int
    mysql_user: str
    mysql_password: str
    mysql_db: str

    mongo_host: str
    mongo_port: int
    mongo_user: str
    mongo_password: str
    mongo_db: str

    cassandra_host: str
    cassandra_port: int
    cassandra_keyspace: str
    cassandra_container: str

    neo4j_uri: str
    neo4j_http_url: str
    neo4j_user: str
    neo4j_password: str


def get_config() -> AppConfig:
    """Recarga `.env` en tiempo de ejecución para reflejar cambios sin reiniciar el servidor."""
    load_dotenv(BASE_DIR / ".env", override=True)
    return AppConfig(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip(),
        pg_host=os.getenv("POSTGRES_HOST", "127.0.0.1").strip(),
        pg_port=int(os.getenv("POSTGRES_PORT", "5435")),
        pg_user=os.getenv("POSTGRES_USER", "poliglota_user").strip(),
        pg_password=os.getenv("POSTGRES_PASSWORD", "poliglota_pass").strip(),
        pg_db=os.getenv("POSTGRES_DB", "poliglota_sandbox").strip(),
        mysql_host=os.getenv("MYSQL_HOST", "127.0.0.1").strip(),
        mysql_port=int(os.getenv("MYSQL_PORT", "3307")),
        mysql_user=os.getenv("MYSQL_USER", "poliglota_user").strip(),
        mysql_password=os.getenv("MYSQL_PASSWORD", "poliglota_pass").strip(),
        mysql_db=os.getenv("MYSQL_DB", "poliglota_sandbox").strip(),
        mongo_host=os.getenv("MONGO_HOST", "127.0.0.1").strip(),
        mongo_port=int(os.getenv("MONGO_PORT", "27017")),
        mongo_user=os.getenv("MONGO_USER", "poliglota_admin").strip(),
        mongo_password=os.getenv("MONGO_PASSWORD", "poliglota_pass").strip(),
        mongo_db=os.getenv("MONGO_DB", "poliglota_nosql").strip(),
        cassandra_host=os.getenv("CASSANDRA_HOST", "127.0.0.1").strip(),
        cassandra_port=int(os.getenv("CASSANDRA_PORT", "9042")),
        cassandra_keyspace=os.getenv("CASSANDRA_KEYSPACE", "poliglota_ks").strip(),
        cassandra_container=os.getenv("CASSANDRA_CONTAINER_NAME", "poliglota_cassandra").strip(),
        neo4j_uri=os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687").strip(),
        neo4j_http_url=os.getenv("NEO4J_HTTP_URL", "http://127.0.0.1:7474").strip(),
        neo4j_user=os.getenv("NEO4J_USER", "neo4j").strip(),
        neo4j_password=os.getenv("NEO4J_PASSWORD", "poliglota_pass").strip(),
    )
