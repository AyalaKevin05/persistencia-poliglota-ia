"""Conector para Neo4j (`neo4j` Bolt driver) en Docker."""
import json
from typing import Any
from neo4j import GraphDatabase

from infrastructure.env_config import get_config
from infrastructure.serializers import normalize_value


def _sanitize_neo4j_props(props: dict[str, Any]) -> dict[str, Any]:
    """Convierte mapas anidados (ej. columnas JSON/JSONB de PostgreSQL) a texto JSON válido para Neo4j.

    Neo4j solo admite valores primitivos (str, int, float, bool) o arreglos homogéneos de primitivos.
    """
    clean: dict[str, Any] = {}
    for k, raw_v in props.items():
        v = normalize_value(raw_v)
        if v is None:
            continue
        if isinstance(v, dict):
            clean[k] = json.dumps(v, ensure_ascii=False)
        elif isinstance(v, list):
            if all(isinstance(x, (str, int, float, bool)) and not isinstance(x, bool) for x in v) and len(
                {type(x) for x in v}
            ) <= 1:
                clean[k] = v
            else:
                clean[k] = json.dumps(v, ensure_ascii=False)
        else:
            clean[k] = v
    return clean


class Neo4jConnector:
    """Adaptador de operaciones Cypher sobre Neo4j para la Etapa 6."""

    @staticmethod
    def _get_driver():
        cfg = get_config()
        return GraphDatabase.driver(
            cfg.neo4j_uri,
            auth=(cfg.neo4j_user, cfg.neo4j_password),
            connection_timeout=6,
        )

    @classmethod
    def ping(cls) -> tuple[bool, str]:
        try:
            driver = cls._get_driver()
            try:
                driver.verify_connectivity()
                return True, "Conectado"
            finally:
                driver.close()
        except Exception as exc:
            return False, str(exc)

    @classmethod
    def reset_and_load_graph(
        cls,
        node_batches: list[dict[str, Any]],
        rel_batches: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Limpia el grafo previo y carga todos los nodos y relaciones dirigidas con propiedades."""
        cfg = get_config()
        driver = cls._get_driver()
        try:
            with driver.session() as session:
                session.run("MATCH (n) DETACH DELETE n").consume()

                # Crear nodos por etiqueta usando UNWIND parametrizado
                for batch in node_batches:
                    label = batch["label"]
                    pk_field = batch["pk_field"]
                    rows = [_sanitize_neo4j_props(r) for r in batch["rows"]]
                    if not rows:
                        continue
                    cypher = (
                        f"UNWIND $rows AS row "
                        f"MERGE (n:`{label}` {{ `{pk_field}`: row.`{pk_field}` }}) "
                        f"SET n += row"
                    )
                    session.run(cypher, rows=rows).consume()

                # Crear relaciones dirigidas con propiedades opcionales (FKs o tablas puente)
                for rbatch in rel_batches:
                    src_label = rbatch["source_label"]
                    src_key = rbatch["source_key"]
                    tgt_label = rbatch["target_label"]
                    tgt_key = rbatch["target_key"]
                    rel_type = rbatch["rel_type"]
                    items = [
                        {
                            "source_id": normalize_value(it["source_id"]),
                            "target_id": normalize_value(it["target_id"]),
                            "props": _sanitize_neo4j_props(it.get("props") or {}),
                        }
                        for it in rbatch["items"]
                    ]
                    if not items:
                        continue
                    cypher = (
                        f"UNWIND $items AS it "
                        f"MATCH (a:`{src_label}` {{ `{src_key}`: it.source_id }}) "
                        f"MATCH (b:`{tgt_label}` {{ `{tgt_key}`: it.target_id }}) "
                        f"CREATE (a)-[r:`{rel_type}`]->(b) "
                        f"SET r += it.props"
                    )
                    session.run(cypher, items=items).consume()

                # Consultar conteos reales en Neo4j para auditoría
                node_counts: dict[str, int] = {}
                res_nodes = session.run(
                    "MATCH (n) UNWIND labels(n) AS lbl RETURN lbl, count(n) AS cnt ORDER BY lbl"
                )
                total_nodes = 0
                for rec in res_nodes:
                    node_counts[rec["lbl"]] = int(rec["cnt"])
                    total_nodes += int(rec["cnt"])

                rel_counts: dict[str, int] = {}
                res_rels = session.run(
                    "MATCH ()-[r]->() RETURN type(r) AS rtype, count(r) AS cnt ORDER BY rtype"
                )
                total_rels = 0
                for rec in res_rels:
                    rel_counts[rec["rtype"]] = int(rec["cnt"])
                    total_rels += int(rec["cnt"])

                sample_triples = []
                res_samples = session.run(
                    "MATCH (a)-[r]->(b) "
                    "RETURN labels(a)[0] AS from_label, properties(a) AS from_props, "
                    "type(r) AS rel_type, properties(r) AS rel_props, "
                    "labels(b)[0] AS to_label, properties(b) AS to_props "
                    "LIMIT 5"
                )
                for rec in res_samples:
                    sample_triples.append(
                        {
                            "from_label": rec["from_label"],
                            "from_props": normalize_value(dict(rec["from_props"])),
                            "rel_type": rec["rel_type"],
                            "rel_props": normalize_value(dict(rec["rel_props"])),
                            "to_label": rec["to_label"],
                            "to_props": normalize_value(dict(rec["to_props"])),
                        }
                    )

            return {
                "browser_url": cfg.neo4j_http_url,
                "total_nodes": total_nodes,
                "total_relationships": total_rels,
                "nodes_by_label": node_counts,
                "relationships_by_type": rel_counts,
                "sample_paths": sample_triples,
                "cypher_visual_query": "MATCH (n)-[r]->(m) RETURN n, r, m LIMIT 100;",
            }
        finally:
            driver.close()

    @classmethod
    def execute_equivalent_queries(cls, queries_spec: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Ejecuta consultas Cypher equivalentes contra Neo4j y devuelve los registros reales."""
        driver = cls._get_driver()
        results: list[dict[str, Any]] = []
        try:
            with driver.session() as session:
                for item in queries_spec:
                    cypher_q = str(item.get("cypher") or "").strip().rstrip(";")
                    try:
                        recs = [normalize_value(r.data()) for r in session.run(cypher_q)]
                        results.append(
                            {
                                "sql_original": str(item.get("sql_original") or ""),
                                "cypher_query": cypher_q,
                                "results": recs[:15],
                                "error": None,
                            }
                        )
                    except Exception as exc:
                        results.append(
                            {
                                "sql_original": str(item.get("sql_original") or ""),
                                "cypher_query": cypher_q,
                                "results": [],
                                "error": str(exc),
                            }
                        )
            return results
        finally:
            driver.close()
