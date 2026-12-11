"""Etapa 2: Materialización del DDL corregido e inspección real desde `information_schema`."""
from typing import Any, Callable

from infrastructure.sql_connector import SQLConnector


class Stage2MaterializerInspectorAgent:
    """Aplica el DDL validado en Docker y consulta `information_schema` para descubrir el modelo relacional."""

    def run(
        self,
        dialect: str,
        corrected_sql: str,
        emit: Callable[[str, str], None],
    ) -> dict[str, Any]:
        display_engine = "MySQL" if dialect == "mysql" else "PostgreSQL"
        emit("stage2", f"Materializando DDL corregido sobre el contenedor sandbox de {display_engine}...")
        mat_info = SQLConnector.materialize_ddl(dialect, corrected_sql)

        emit("stage2", f"Consultando catálogo del sistema (`information_schema`) en {display_engine}...")
        schema_info = SQLConnector.inspect_information_schema(dialect)

        if schema_info["table_count"] == 0:
            raise RuntimeError(
                "El script SQL se ejecutó pero no creó ninguna tabla en la base de datos sandbox."
            )

        # Clasificar tablas según su rol estructural (útil para MongoDB, Cassandra, Neo4j y auditoría)
        classifications = self._classify_tables(schema_info["tables"])
        for tname, tmeta in schema_info["tables"].items():
            tmeta["role"] = classifications[tname]

        routines_cnt = len(schema_info.get("routines", []))
        calls_cnt = len(mat_info.get("deferred_calls", []))
        queries_cnt = len(mat_info.get("deferred_queries", []))
        emit(
            "stage2",
            f"Inspección `information_schema`: {schema_info['table_count']} tabla(s), "
            f"{len(schema_info['relationships'])} FK(s), {routines_cnt} procedimiento(s)/función(es) "
            f"y {calls_cnt + queries_cnt} consulta(s)/CALL detectadas.",
        )

        return {
            "materialization": mat_info,
            "schema": schema_info,
        }

    @staticmethod
    def _classify_tables(tables: dict[str, dict[str, Any]]) -> dict[str, str]:
        """Identifica entidades fuertes, entidades dependientes (1:N) y tablas puente asociativas (N:M)."""
        roles: dict[str, str] = {}
        for tname, meta in tables.items():
            fks = meta["foreign_keys"]
            distinct_targets = {fk["target_table"] for fk in fks if fk["target_table"] != tname}
            fk_cols = {fk["source_column"] for fk in fks}
            pks = set(meta["primary_keys"])
            non_key_cols = [
                c["name"]
                for c in meta["columns"]
                if c["name"] not in fk_cols and c["name"] not in pks
            ]

            if len(distinct_targets) >= 2 and (
                (pks and pks.issubset(fk_cols)) or len(non_key_cols) <= 3
            ):
                roles[tname] = "bridge_nm"  # Tabla puente N:M
            elif len(fks) == 0:
                roles[tname] = "strong_entity"  # Entidad maestra / padre
            else:
                roles[tname] = "dependent_1n"  # Entidad hija con relación 1:N
        return roles
