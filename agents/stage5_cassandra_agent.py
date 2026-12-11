"""Etapa 5: Agente de Migración Columnar a Apache Cassandra.

Diseña un modelo desnormalizado orientado a consultas (Query-Driven, sin JOIN ni llaves foráneas):
1. Pre-desnormaliza en memoria las tablas hijas/puente con los atributos de sus tablas padre.
2. Consulta a Gemini para definir los patrones de acceso (consultas Q1, Q2, ...), las tablas CQL,
   sus Partition Keys y Clustering Keys junto con la justificación arquitectónica.
3. Garantiza unicidad en la llave primaria compuesta CQL para evitar sobrescrituras involuntarias (upserts).
4. Crea el KEYSPACE, las tablas CQL e inserta todos los registros en el contenedor Docker de Cassandra.
"""
import re
from typing import Any, Callable

from infrastructure.cassandra_connector import CassandraConnector
from infrastructure.env_config import get_config
from infrastructure.gemini_client import GeminiClient


class Stage5CassandraAgent:
    """Agente responsable del diseño columnar CQL y carga en Apache Cassandra."""

    def run(
        self,
        schema_info: dict[str, Any],
        data_by_table: dict[str, list[dict[str, Any]]],
        emit: Callable[[str, str], None],
        sql_queries: list[str] | None = None,
    ) -> dict[str, Any]:
        tables = schema_info["tables"]
        queries = sql_queries or []
        emit("stage5", "Pre-calculando vistas desnormalizadas (sin JOINs) para modelado columnar CQL...")
        denorm_datasets = self._build_denormalized_datasets(tables, data_by_table)

        emit("stage5", "Diseñando tablas orientadas a consultas y traducciones CQL con Gemini...")
        gemini = GeminiClient()
        blueprint = self._design_cassandra_blueprint(gemini, denorm_datasets, queries)

        cfg = get_config()
        keyspace = cfg.cassandra_keyspace
        table_ddls, inserts_by_table, cql_preview = self._compile_cql_statements(
            keyspace=keyspace,
            blueprint=blueprint,
            denorm_datasets=denorm_datasets,
        )

        emit("stage5", f"Ejecutando DDL CQL y cargando registros en Apache Cassandra (KEYSPACE `{keyspace}`)...")
        exec_result = CassandraConnector.execute_migration(
            table_ddls=table_ddls,
            inserts_by_table=inserts_by_table,
        )

        eq_specs = blueprint.get("equivalent_queries") or []
        if not eq_specs:
            eq_specs = [
                {
                    "sql_original": q,
                    "cql": f"SELECT * FROM {blueprint['tables'][i % len(blueprint['tables'])]['cql_table_name']} LIMIT 5;",
                }
                for i, q in enumerate(queries)
            ]
        eq_results = CassandraConnector.execute_equivalent_queries(eq_specs)

        emit(
            "stage5",
            f"Migración a Cassandra completada ({exec_result['method']}): "
            f"{exec_result['table_count']} tabla(s) CQL, {exec_result['total_rows']} fila(s) "
            f"y {len(eq_results)} consulta(s) CQL equivalente(s) ejecutadas.",
        )

        return {
            "blueprint": blueprint,
            "cql_ddl_script": "\n\n".join(table_ddls),
            "cql_sample_inserts": cql_preview,
            "execution": exec_result,
            "equivalent_queries": eq_results,
        }

    @classmethod
    def _build_denormalized_datasets(
        cls,
        tables: dict[str, dict[str, Any]],
        data_by_table: dict[str, list[dict[str, Any]]],
    ) -> dict[str, dict[str, Any]]:
        """Desnormaliza cada tabla incorporando atributos descriptivos de sus tablas padre directas."""
        # Índices rápidos por tabla padre y columna PK
        lookup_by_table: dict[str, dict[str, dict[Any, dict[str, Any]]]] = {}
        for tname, meta in tables.items():
            lookup_by_table[tname] = {}
            for pk in meta["primary_keys"]:
                lookup_by_table[tname][pk] = {
                    row[pk]: row for row in data_by_table.get(tname, []) if pk in row
                }

        datasets: dict[str, dict[str, Any]] = {}
        for tname, meta in tables.items():
            col_types: dict[str, str] = {}
            for c in meta["columns"]:
                cname = cls._safe_cql_ident(c["name"])
                col_types[cname] = cls._sql_to_cql_type(c["data_type"], c["raw_type"])

            parent_joins = []
            for fk in meta["foreign_keys"]:
                ptable = fk["target_table"]
                pcol = fk["target_column"]
                scol = fk["source_column"]
                if ptable not in tables or ptable == tname:
                    continue
                extra_cols = []
                for pc in tables[ptable]["columns"]:
                    if pc["name"] == pcol:
                        continue
                    aliased = cls._safe_cql_ident(f"{ptable}_{pc['name']}")
                    if aliased not in col_types:
                        col_types[aliased] = cls._sql_to_cql_type(pc["data_type"], pc["raw_type"])
                        extra_cols.append((pc["name"], aliased))
                parent_joins.append((scol, ptable, pcol, extra_cols))

            denorm_rows: list[dict[str, Any]] = []
            for row in data_by_table.get(tname, []):
                drow = {cls._safe_cql_ident(k): v for k, v in row.items()}
                for scol, ptable, pcol, extra_cols in parent_joins:
                    fk_val = row.get(scol)
                    prow = lookup_by_table.get(ptable, {}).get(pcol, {}).get(fk_val, {})
                    for orig_pc, aliased_pc in extra_cols:
                        drow[aliased_pc] = prow.get(orig_pc)
                denorm_rows.append(drow)

            datasets[tname] = {
                "base_table": tname,
                "role": meta.get("role"),
                "base_pks": [cls._safe_cql_ident(pk) for pk in meta["primary_keys"]],
                "fk_columns": [cls._safe_cql_ident(fk["source_column"]) for fk in meta["foreign_keys"]],
                "columns": col_types,
                "rows": denorm_rows,
            }

        return datasets

    def _design_cassandra_blueprint(
        self,
        gemini: GeminiClient,
        denorm_datasets: dict[str, dict[str, Any]],
        sql_queries: list[str],
    ) -> dict[str, Any]:
        datasets_spec = {
            tname: {
                "role": d["role"],
                "base_pks": d["base_pks"],
                "fk_columns": d["fk_columns"],
                "available_denormalized_columns": d["columns"],
            }
            for tname, d in denorm_datasets.items()
        }

        prompt = f"""Actúa como un Arquitecto experto en Apache Cassandra (metodología Query-Driven de Chebotko).
A partir de los siguientes datasets ya desnormalizados (sin JOINs ni llaves foráneas), diseña entre {min(max(len(denorm_datasets), 2), 5)} tablas CQL orientadas a consultas de negocio reales.

DATASETS DESNORMALIZADOS DISPONIBLES:
{datasets_spec}

REGLAS ESTRICTAS DE CASSANDRA:
1. Cada tabla CQL debe responder a un patrón de consulta específico (`SELECT ... WHERE partition_key = ? ORDER BY clustering_key`).
2. `base_dataset` debe ser una de las claves exactas de `DATASETS DESNORMALIZADOS DISPONIBLES`.
3. Todas las columnas en `partition_keys`, `clustering_keys` y `included_columns` DEBEN existir exactamente en `available_denormalized_columns` de ese `base_dataset`.
4. En tablas hijas o puente (`dependent_1n` o `bridge_nm`), elige como `partition_keys` una columna de búsqueda frecuente (como una FK hacia entidad padre, categoría o estado) y usa `clustering_keys` para ordenar y desambiguar registros únicos dentro de la partición.
5. Usa nombres de tabla CQL descriptivos del patrón de acceso en `snake_case`, por ejemplo `pedidos_por_cliente` o `cursos_por_departamento`.
6. Traduce cada consulta de `CONSULTAS SQL A TRADUCIR` a una consulta `SELECT` CQL válida sobre alguna de las tablas CQL que definiste (sin JOINs; agrega `ALLOW FILTERING` si filtras por una columna que no sea la Partition Key).

CONSULTAS SQL A TRADUCIR:
{sql_queries}

Devuelve JSON con esta estructura exacta:
{{
  "general_justification": "Explicación técnica en español del diseño columnar desnormalizado orientado a consultas aplicado.",
  "tables": [
    {{
      "cql_table_name": "nombre_tabla_por_consulta",
      "base_dataset": "nombre_tabla_sql_origen",
      "target_query": "Descripción de la consulta de negocio que resuelve en O(1) por partición",
      "partition_keys": ["col_particion"],
      "clustering_keys": ["col_agrupamiento_1"],
      "clustering_order": "ASC",
      "included_columns": ["col1", "col2"],
      "justification": "Por qué se eligió esta Partition Key (distribución) y Clustering Key (ordenamiento en disco)."
    }}
  ],
  "equivalent_queries": [
    {{
      "sql_original": "SELECT ...",
      "cql": "SELECT * FROM nombre_tabla_por_consulta LIMIT 5;"
    }}
  ]
}}
"""
        try:
            plan = gemini.generate_json(
                prompt=prompt,
                system_instruction="Eres un arquitecto especialista en Apache Cassandra y CQL. Responde únicamente JSON válido.",
                temperature=0.1,
            )
            validated = self._validate_or_repair_blueprint(plan, denorm_datasets)
            if validated:
                return validated
        except Exception:
            pass

        return self._deterministic_fallback_blueprint(denorm_datasets)

    def _validate_or_repair_blueprint(
        self,
        plan: Any,
        denorm_datasets: dict[str, dict[str, Any]],
    ) -> dict[str, Any] | None:
        if not isinstance(plan, dict) or not isinstance(plan.get("tables"), list):
            return None

        valid_tables = []
        used_names: set[str] = set()

        for tbl in plan["tables"]:
            if not isinstance(tbl, dict):
                continue
            base = tbl.get("base_dataset")
            if base not in denorm_datasets:
                continue

            ds = denorm_datasets[base]
            avail_cols = ds["columns"]

            raw_name = self._safe_cql_ident(str(tbl.get("cql_table_name") or f"{base}_by_key"))
            if raw_name in used_names:
                raw_name = f"{raw_name}_{len(used_names) + 1}"
            used_names.add(raw_name)

            pks = [c for c in (tbl.get("partition_keys") or []) if c in avail_cols]
            if not pks:
                pks = [ds["fk_columns"][0]] if ds["fk_columns"] else (ds["base_pks"][:1] or [next(iter(avail_cols))])

            cks = [c for c in (tbl.get("clustering_keys") or []) if c in avail_cols and c not in pks]
            # Garantizar que los PKs originales del dataset estén en (pks + cks) para no sobrescribir filas distintas
            for bpk in ds["base_pks"]:
                if bpk in avail_cols and bpk not in pks and bpk not in cks:
                    cks.append(bpk)

            inc = [c for c in (tbl.get("included_columns") or []) if c in avail_cols]
            all_selected = list(dict.fromkeys(pks + cks + inc + list(avail_cols.keys())))

            order = "DESC" if str(tbl.get("clustering_order", "ASC")).upper() == "DESC" else "ASC"

            valid_tables.append(
                {
                    "cql_table_name": raw_name,
                    "base_dataset": base,
                    "target_query": str(tbl.get("target_query") or f"Consulta directa sobre `{raw_name}` por `{pks[0]}`."),
                    "partition_keys": pks,
                    "clustering_keys": cks,
                    "clustering_order": order,
                    "columns": all_selected,
                    "justification": str(
                        tbl.get("justification")
                        or f"Partition key ({', '.join(pks)}) distribuye datos uniformemente; clustering key ({', '.join(cks)}) ordena y garantiza unicidad dentro de la partición."
                    ),
                }
            )

        if not valid_tables:
            return None

        valid_eq = []
        for eq in plan.get("equivalent_queries") or []:
            if isinstance(eq, dict) and eq.get("cql"):
                valid_eq.append(
                    {
                        "sql_original": str(eq.get("sql_original") or ""),
                        "cql": str(eq["cql"]),
                    }
                )

        return {
            "general_justification": str(
                plan.get("general_justification")
                or "Diseño columnar Query-Driven: tablas desnormalizadas sin JOINs optimizadas para lecturas de una sola partición."
            ),
            "tables": valid_tables,
            "equivalent_queries": valid_eq,
        }

    @classmethod
    def _deterministic_fallback_blueprint(cls, denorm_datasets: dict[str, dict[str, Any]]) -> dict[str, Any]:
        tables_out = []
        for base, ds in denorm_datasets.items():
            avail = list(ds["columns"].keys())
            if ds["fk_columns"]:
                pks = [ds["fk_columns"][0]]
                cks = [pk for pk in ds["base_pks"] if pk not in pks]
                cql_name = cls._safe_cql_ident(f"{base}_por_{pks[0]}")
            else:
                pks = ds["base_pks"][:1] or [avail[0]]
                cks = [pk for pk in ds["base_pks"][1:] if pk not in pks]
                cql_name = cls._safe_cql_ident(f"catalogo_{base}")

            tables_out.append(
                {
                    "cql_table_name": cql_name,
                    "base_dataset": base,
                    "target_query": f"Obtener registros desnormalizados de `{base}` filtrando por `{pks[0]}` sin JOINs.",
                    "partition_keys": pks,
                    "clustering_keys": cks,
                    "clustering_order": "ASC",
                    "columns": avail,
                    "justification": (
                        f"Se seleccionó `{', '.join(pks)}` como Partition Key para agrupar lecturas por clave de acceso "
                        f"y `{', '.join(cks) if cks else 'ninguna adicional'}` como Clustering Key para unicidad y orden físico."
                    ),
                }
            )

        return {
            "general_justification": (
                "Modelo desnormalizado orientado a consultas (Query-Driven) en Apache Cassandra: "
                "se eliminaron las llaves foráneas y JOINs pre-uniendo atributos descriptivos de las tablas padre "
                "en tablas CQL particionadas según la clave de filtrado."
            ),
            "tables": tables_out,
        }

    @classmethod
    def _compile_cql_statements(
        cls,
        keyspace: str,
        blueprint: dict[str, Any],
        denorm_datasets: dict[str, dict[str, Any]],
    ) -> tuple[list[str], dict[str, list[str]], list[str]]:
        ddls: list[str] = []
        inserts_by_table: dict[str, list[str]] = {}
        preview_inserts: list[str] = []

        for tbl in blueprint["tables"]:
            tname = tbl["cql_table_name"]
            ds = denorm_datasets[tbl["base_dataset"]]
            col_types = ds["columns"]
            cols = tbl["columns"]
            pks = tbl["partition_keys"]
            cks = tbl["clustering_keys"]

            col_defs = [f"    {c} {col_types[c]}" for c in cols]
            pk_part = f"({', '.join(pks)})" if len(pks) > 1 else pks[0]
            if cks:
                pk_clause = f"    PRIMARY KEY ({pk_part}, {', '.join(cks)})"
            else:
                pk_clause = f"    PRIMARY KEY ({pk_part})"

            body = ",\n".join(col_defs + [pk_clause])
            if cks:
                order_spec = ", ".join(f"{ck} {tbl['clustering_order']}" for ck in cks)
                ddl = f"CREATE TABLE {tname} (\n{body}\n) WITH CLUSTERING ORDER BY ({order_spec});"
            else:
                ddl = f"CREATE TABLE {tname} (\n{body}\n);"
            ddls.append(ddl)

            table_inserts: list[str] = []
            required_keys = set(pks + cks)
            for idx, row in enumerate(ds["rows"], start=1):
                ins_cols = []
                ins_vals = []
                for c in cols:
                    val = row.get(c)
                    ctype = col_types[c]
                    # En Cassandra ningún componente de PRIMARY KEY puede ser NULL
                    if val is None and c in required_keys:
                        val = idx if ctype in ("int", "bigint", "decimal", "double") else f"N/A_{idx}"
                    if val is None:
                        continue
                    ins_cols.append(c)
                    ins_vals.append(cls._format_cql_literal(val, ctype))

                stmt = f"INSERT INTO {tname} ({', '.join(ins_cols)}) VALUES ({', '.join(ins_vals)});"
                table_inserts.append(stmt)
                if len(preview_inserts) < 6:
                    preview_inserts.append(stmt)

            inserts_by_table[tname] = table_inserts

        return ddls, inserts_by_table, preview_inserts

    @staticmethod
    def _safe_cql_ident(name: str) -> str:
        cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", name.strip().lower())
        if not cleaned or cleaned[0].isdigit():
            cleaned = f"col_{cleaned}"
        # Evitar palabras reservadas comunes de CQL
        reserved = {"keyspace", "table", "select", "from", "where", "order", "token", "user", "password", "index"}
        if cleaned in reserved:
            cleaned = f"{cleaned}_val"
        return cleaned

    @staticmethod
    def _sql_to_cql_type(data_type: str, raw_type: str) -> str:
        dt = data_type.lower()
        if "bigint" in dt or "bigserial" in raw_type:
            return "bigint"
        if "int" in dt or "serial" in raw_type:
            return "int"
        if any(t in dt for t in ("decimal", "numeric", "money")):
            return "decimal"
        if any(t in dt for t in ("float", "double", "real")):
            return "double"
        if "bool" in dt or raw_type == "tinyint(1)":
            return "boolean"
        return "text"

    @staticmethod
    def _format_cql_literal(val: Any, cql_type: str) -> str:
        if cql_type in ("int", "bigint"):
            try:
                return str(int(val))
            except Exception:
                return "0"
        if cql_type in ("decimal", "double"):
            try:
                return str(float(val))
            except Exception:
                return "0.0"
        if cql_type == "boolean":
            if isinstance(val, bool):
                return "true" if val else "false"
            return "true" if str(val).lower() in ("1", "true", "t", "yes") else "false"
        escaped = str(val).replace("'", "''")
        return f"'{escaped}'"
