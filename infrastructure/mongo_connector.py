"""Conector para MongoDB (`pymongo`) en Docker."""
import json
from typing import Any
from pymongo import MongoClient

from infrastructure.env_config import get_config
from infrastructure.serializers import normalize_value


class MongoConnector:
    """Adaptador de operaciones sobre MongoDB para la Etapa 4."""

    @staticmethod
    def _get_client() -> MongoClient:
        cfg = get_config()
        uri = (
            f"mongodb://{cfg.mongo_user}:{cfg.mongo_password}"
            f"@{cfg.mongo_host}:{cfg.mongo_port}/?authSource=admin"
        )
        return MongoClient(uri, serverSelectionTimeoutMS=5000)

    @classmethod
    def ping(cls) -> tuple[bool, str]:
        try:
            client = cls._get_client()
            try:
                client.admin.command("ping")
                return True, "Conectado"
            finally:
                client.close()
        except Exception as exc:
            return False, str(exc)

    @classmethod
    def reset_and_insert_collections(
        cls, collections_payload: dict[str, list[dict[str, Any]]]
    ) -> dict[str, Any]:
        """Limpia las colecciones previas de la base destino e inserta los nuevos documentos."""
        cfg = get_config()
        client = cls._get_client()
        try:
            db = client[cfg.mongo_db]
            for existing in db.list_collection_names():
                db.drop_collection(existing)

            summary: dict[str, Any] = {}
            total_docs = 0
            for coll_name, docs in collections_payload.items():
                clean_docs = [normalize_value(doc) for doc in docs]
                if clean_docs:
                    db[coll_name].insert_many(clean_docs)
                count = db[coll_name].count_documents({})
                sample_raw = list(db[coll_name].find({}, {"_id": 0}).limit(3))
                summary[coll_name] = {
                    "count": count,
                    "sample_documents": normalize_value(sample_raw),
                }
                total_docs += count

            return {
                "database": cfg.mongo_db,
                "collection_count": len(summary),
                "total_documents": total_docs,
                "collections": summary,
            }
        finally:
            client.close()

    @classmethod
    def execute_equivalent_queries(cls, queries_spec: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Ejecuta pipelines de agregación equivalentes en MongoDB y retorna resultados reales."""
        cfg = get_config()
        client = cls._get_client()
        results: list[dict[str, Any]] = []
        try:
            db = client[cfg.mongo_db]
            for item in queries_spec:
                col_name = str(item.get("collection") or "")
                pipeline = item.get("pipeline") if isinstance(item.get("pipeline"), list) else [{"$limit": 5}]
                cmd_str = f"db.{col_name}.aggregate({json.dumps(pipeline, ensure_ascii=False)})"
                try:
                    docs = list(db[col_name].aggregate(pipeline))
                    for d in docs:
                        if isinstance(d, dict):
                            d.pop("_id", None)
                    results.append(
                        {
                            "sql_original": str(item.get("sql_original") or ""),
                            "mongo_query": cmd_str,
                            "results": normalize_value(docs[:15]),
                            "error": None,
                        }
                    )
                except Exception as exc:
                    results.append(
                        {
                            "sql_original": str(item.get("sql_original") or ""),
                            "mongo_query": cmd_str,
                            "results": [],
                            "error": str(exc),
                        }
                    )
            return results
        finally:
            client.close()
