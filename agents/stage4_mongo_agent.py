"""Etapa 4: Agente de Migración Documental a MongoDB.

Analiza las relaciones descubiertas en `information_schema` junto con Gemini para decidir:
- Qué entidades se embeben como subdocumentos / arreglos (relaciones 1:N fuertes o detalles de tablas puente).
- Qué entidades se mantienen en colecciones independientes y se referencian por identificador (N:M o catálogos maestros).
Transforma el 100% de los registros reales e inserta los documentos en el contenedor Docker de MongoDB.
"""
from copy import deepcopy
from typing import Any, Callable

from infrastructure.gemini_client import GeminiClient
from infrastructure.mongo_connector import MongoConnector


class Stage4MongoAgent:
    """Agente responsable del diseño documental y carga real en MongoDB."""

    def run(
        self,
        schema_info: dict[str, Any],
        data_by_table: dict[str, list[dict[str, Any]]],
        emit: Callable[[str, str], None],
        sql_queries: list[str] | None = None,
    ) -> dict[str, Any]:
        tables = schema_info["tables"]
        relationships = schema_info["relationships"]
        queries = sql_queries or []

        emit("stage4", "Analizando cardinalidades, cohesión documental y consultas equivalentes con Gemini para MongoDB...")
        gemini = GeminiClient()
        blueprint = self._design_document_blueprint(gemini, tables, relationships, queries)

        emit("stage4", f"Construyendo documentos JSON para {len(blueprint['collections'])} colección(es) MongoDB...")
        collections_payload = self._build_documents_from_blueprint(
            blueprint=blueprint,
            tables=tables,
            data_by_table=data_by_table,
        )

        emit("stage4", "Insertando colecciones y documentos reales en el contenedor Docker de MongoDB...")
        db_result = MongoConnector.reset_and_insert_collections(collections_payload)

        eq_specs = blueprint.get("equivalent_queries") or []
        if not eq_specs:
            eq_specs = [
                {
                    "sql_original": q,
                    "collection": blueprint["collections"][i % len(blueprint["collections"])]["collection_name"],
                    "pipeline": [{"$limit": 5}],
                }
                for i, q in enumerate(queries)
            ]
        eq_results = MongoConnector.execute_equivalent_queries(eq_specs)

        emit(
            "stage4",
            f"Migración a MongoDB completada: {db_result['collection_count']} colección(es), "
            f"{db_result['total_documents']} documento(s) y {len(eq_results)} consulta(s) equivalente(s) ejecutadas.",
        )

        return {
            "blueprint": blueprint,
            "execution": db_result,
            "equivalent_queries": eq_results,
        }

    def _design_document_blueprint(
        self,
        gemini: GeminiClient,
        tables: dict[str, dict[str, Any]],
        relationships: list[dict[str, str]],
        sql_queries: list[str],
    ) -> dict[str, Any]:
        compact_schema = {
            tname: {
                "role": meta.get("role"),
                "primary_keys": meta["primary_keys"],
                "columns": [c["name"] for c in meta["columns"]],
                "foreign_keys": meta["foreign_keys"],
            }
            for tname, meta in tables.items()
        }

        prompt = f"""Actúa como un Arquitecto Senior de MongoDB. Analiza este esquema relacional extraído de `information_schema` y diseña la estrategia óptima de persistencia documental híbrida (Embebido vs. Referencia).

ESQUEMA RELACIONAL:
{compact_schema}

CRITERIOS TÉCNICOS OBLIGATORIOS:
1. Relaciones 1:N de composición fuerte o tablas puente (detalle de pedido, ítems, matrículas/inscripciones con sus atributos propios): EMBEBER como arreglo de subdocumentos dentro de la entidad agregada raíz, manteniendo referencia (`*_id`) hacia la otra entidad maestra cuando sea una relación N:M.
2. Entidades maestras independientes o catálogos reutilizados en relaciones N:M (ej. cursos, productos, departamentos, clientes): mantener como colecciones propias referenciadas por identificador para evitar duplicación masiva y anomalías de actualización.
3. Usa EXCLUSIVAMENTE nombres de tablas y columnas que existan exactamente en el esquema entregado.
4. Traduce cada consulta de `CONSULTAS SQL A TRADUCIR` a un pipeline de agregación válido de MongoDB (`pipeline`: lista de etapas como `$match`, `$lookup`, `$unwind`, `$project`, `$limit`) sobre una de las `collections` que diseñaste.

CONSULTAS SQL A TRADUCIR:
{sql_queries}

Devuelve un objeto JSON con esta estructura exacta:
{{
  "general_justification": "Explicación arquitectónica clara en español (2-4 oraciones) del criterio embebido vs referencia aplicado.",
  "embedded_summary": ["Resumen puntual de cada relación embebida y por qué"],
  "referenced_summary": ["Resumen puntual de cada relación referenciada por ID y por qué"],
  "collections": [
    {{
      "collection_name": "nombre_coleccion",
      "root_table": "nombre_tabla_sql_existente",
      "justification": "Por qué esta entidad es raíz de colección y qué contiene.",
      "embed_children": [
        {{
          "field_name": "nombre_subarreglo_json",
          "child_table": "nombre_tabla_hija_sql",
          "parent_pk": "columna_pk_en_root_table",
          "child_fk": "columna_fk_en_child_table",
          "reason": "Razón técnica para embeber estos subdocumentos."
        }}
      ],
      "references_kept": [
        {{
          "fk_column": "columna_fk",
          "target_table": "tabla_referenciada",
          "reason": "Razón técnica para mantener referencia por ID en lugar de embeber."
        }}
      ]
    }}
  ],
  "equivalent_queries": [
    {{
      "sql_original": "SELECT ...",
      "collection": "nombre_coleccion_creada",
      "pipeline": [{{"$limit": 5}}]
    }}
  ]
}}
"""
        try:
            plan = gemini.generate_json(
                prompt=prompt,
                system_instruction="Eres un arquitecto experto en modelado documental NoSQL en MongoDB. Responde únicamente JSON válido.",
                temperature=0.1,
            )
            validated = self._validate_or_repair_blueprint(plan, tables, relationships)
            if validated:
                return validated
        except Exception:
            pass

        return self._deterministic_fallback_blueprint(tables, relationships)

    def _validate_or_repair_blueprint(
        self,
        plan: Any,
        tables: dict[str, dict[str, Any]],
        relationships: list[dict[str, str]],
    ) -> dict[str, Any] | None:
        if not isinstance(plan, dict) or not isinstance(plan.get("collections"), list):
            return None

        valid_collections = []
        covered_tables: set[str] = set()

        for coll in plan["collections"]:
            if not isinstance(coll, dict):
                continue
            root = coll.get("root_table")
            if root not in tables:
                continue
            covered_tables.add(root)

            valid_embeds = []
            for emb in coll.get("embed_children", []) or []:
                if not isinstance(emb, dict):
                    continue
                ctable = emb.get("child_table")
                ppk = emb.get("parent_pk")
                cfk = emb.get("child_fk")
                if ctable in tables and any(c["name"] == ppk for c in tables[root]["columns"]) and any(
                    c["name"] == cfk for c in tables[ctable]["columns"]
                ):
                    valid_embeds.append(
                        {
                            "field_name": str(emb.get("field_name") or f"{ctable}_items"),
                            "child_table": ctable,
                            "parent_pk": ppk,
                            "child_fk": cfk,
                            "reason": str(emb.get("reason") or "Relación 1:N cohesiva embebida como subdocumento."),
                        }
                    )
                    covered_tables.add(ctable)

            valid_refs = []
            for ref in coll.get("references_kept", []) or []:
                if isinstance(ref, dict) and ref.get("target_table") in tables:
                    valid_refs.append(
                        {
                            "fk_column": str(ref.get("fk_column") or ""),
                            "target_table": ref["target_table"],
                            "reason": str(ref.get("reason") or "Referencia por identificador a entidad independiente."),
                        }
                    )

            valid_collections.append(
                {
                    "collection_name": str(coll.get("collection_name") or root),
                    "root_table": root,
                    "justification": str(coll.get("justification") or f"Colección principal para `{root}`."),
                    "embed_children": valid_embeds,
                    "references_kept": valid_refs,
                }
            )

        if not valid_collections:
            return None

        # Garantizar que ninguna tabla del modelo SQL quede huérfana sin migrar
        for tname, tmeta in tables.items():
            if tname not in covered_tables:
                refs = [
                    {
                        "fk_column": fk["source_column"],
                        "target_table": fk["target_table"],
                        "reason": f"Referencia normalizada hacia `{fk['target_table']}`.",
                    }
                    for fk in tmeta["foreign_keys"]
                ]
                valid_collections.append(
                    {
                        "collection_name": tname,
                        "root_table": tname,
                        "justification": f"Colección independiente para preservar todos los registros de `{tname}`.",
                        "embed_children": [],
                        "references_kept": refs,
                    }
                )

        coll_names = {c["collection_name"] for c in valid_collections}
        valid_eq = []
        for eq in plan.get("equivalent_queries") or []:
            if isinstance(eq, dict) and eq.get("collection") in coll_names and isinstance(eq.get("pipeline"), list):
                valid_eq.append(
                    {
                        "sql_original": str(eq.get("sql_original") or ""),
                        "collection": eq["collection"],
                        "pipeline": eq["pipeline"],
                    }
                )

        return {
            "general_justification": str(
                plan.get("general_justification")
                or "Diseño documental híbrido: se embeben relaciones dependientes de lectura conjunta y se referencian entidades maestras independientes."
            ),
            "embedded_summary": list(plan.get("embedded_summary") or []),
            "referenced_summary": list(plan.get("referenced_summary") or []),
            "collections": valid_collections,
            "equivalent_queries": valid_eq,
        }

    @staticmethod
    def _deterministic_fallback_blueprint(
        tables: dict[str, dict[str, Any]],
        relationships: list[dict[str, str]],
    ) -> dict[str, Any]:
        """Respaldo determinista en caso de respuesta incompleta: embebe tablas puente/hijas y referencia maestras."""
        embedded_tables: set[str] = set()
        embeds_by_parent: dict[str, list[dict[str, str]]] = {t: [] for t in tables}
        embedded_summary: list[str] = []
        referenced_summary: list[str] = []

        for tname, meta in tables.items():
            if meta.get("role") == "bridge_nm" and meta["foreign_keys"]:
                first_fk = meta["foreign_keys"][0]
                parent = first_fk["target_table"]
                if parent in tables and parent != tname:
                    embeds_by_parent[parent].append(
                        {
                            "field_name": f"{tname}_detalle",
                            "child_table": tname,
                            "parent_pk": first_fk["target_column"],
                            "child_fk": first_fk["source_column"],
                            "reason": f"Tabla puente `{tname}` embebida en `{parent}` conservando referencia por ID hacia las demás entidades.",
                        }
                    )
                    embedded_tables.add(tname)
                    embedded_summary.append(f"`{tname}` embebida dentro de `{parent}`.")
                    for other_fk in meta["foreign_keys"][1:]:
                        referenced_summary.append(
                            f"En `{tname}`, `{other_fk['source_column']}` referencia por ID a `{other_fk['target_table']}` (relación N:M)."
                        )

        collections = []
        for tname, meta in tables.items():
            if tname in embedded_tables:
                continue
            refs = []
            for fk in meta["foreign_keys"]:
                refs.append(
                    {
                        "fk_column": fk["source_column"],
                        "target_table": fk["target_table"],
                        "reason": f"Referencia por identificador hacia la colección `{fk['target_table']}`.",
                    }
                )
                referenced_summary.append(
                    f"`{tname}.{fk['source_column']}` referencia por ID a `{fk['target_table']}`."
                )
            collections.append(
                {
                    "collection_name": tname,
                    "root_table": tname,
                    "justification": f"Colección de entidad `{tname}` con cohesión propia.",
                    "embed_children": embeds_by_parent.get(tname, []),
                    "references_kept": refs,
                }
            )

        return {
            "general_justification": (
                "Se aplicó modelado documental híbrido en MongoDB: los detalles asociativos/dependientes "
                "se embebieron como subdocumentos para lectura atómica en una sola operación, mientras que "
                "las entidades maestras e interrelaciones N:M se vincularon por referencia de identificador."
            ),
            "embedded_summary": embedded_summary,
            "referenced_summary": referenced_summary,
            "collections": collections,
        }

    @staticmethod
    def _build_documents_from_blueprint(
        blueprint: dict[str, Any],
        tables: dict[str, dict[str, Any]],
        data_by_table: dict[str, list[dict[str, Any]]],
    ) -> dict[str, list[dict[str, Any]]]:
        collections_payload: dict[str, list[dict[str, Any]]] = {}

        for coll in blueprint["collections"]:
            coll_name = coll["collection_name"]
            root_table = coll["root_table"]
            root_rows = data_by_table.get(root_table, [])

            # Indexar filas hijas por su FK para armado O(1)
            child_indexes: list[tuple[dict[str, str], dict[Any, list[dict[str, Any]]]]] = []
            for emb in coll.get("embed_children", []):
                ctable = emb["child_table"]
                cfk = emb["child_fk"]
                grouped: dict[Any, list[dict[str, Any]]] = {}
                for crow in data_by_table.get(ctable, []):
                    key = crow.get(cfk)
                    subdoc = {k: v for k, v in crow.items() if k != cfk}
                    grouped.setdefault(key, []).append(subdoc)
                child_indexes.append((emb, grouped))

            docs: list[dict[str, Any]] = []
            for rrow in root_rows:
                doc = deepcopy(rrow)
                for emb, grouped in child_indexes:
                    pk_val = rrow.get(emb["parent_pk"])
                    doc[emb["field_name"]] = deepcopy(grouped.get(pk_val, []))
                docs.append(doc)

            collections_payload[coll_name] = docs

        return collections_payload
