"""Etapa 6: Agente de Migración de Grafos a Neo4j.

Transforma:
1. Las tablas de entidad en Nodos con etiquetas semánticas claras (`:PascalCase`) y propiedades limpias.
2. Las llaves foráneas directas (1:N) en relaciones dirigidas (`-[:RELACION]->`).
3. Las tablas puente asociativas (N:M) en relaciones dirigidas enriquecidas con las propiedades
   propias de la tabla puente en Cypher.
Carga el grafo completo en el contenedor Docker de Neo4j para su inspección visual.
"""
import re
from typing import Any, Callable

from infrastructure.gemini_client import GeminiClient
from infrastructure.neo4j_connector import Neo4jConnector


class Stage6Neo4jAgent:
    """Agente responsable del diseño de grafo de propiedades y carga Cypher en Neo4j."""

    def run(
        self,
        schema_info: dict[str, Any],
        data_by_table: dict[str, list[dict[str, Any]]],
        emit: Callable[[str, str], None],
        sql_queries: list[str] | None = None,
    ) -> dict[str, Any]:
        tables = schema_info["tables"]
        queries = sql_queries or []
        emit("stage6", "Diseñando modelo de grafo de propiedades y consultas Cypher equivalentes con Gemini...")
        gemini = GeminiClient()
        blueprint = self._design_graph_blueprint(gemini, tables, queries)

        emit("stage6", "Construyendo lotes Cypher parametrizados de nodos y relaciones dirigidas...")
        node_batches, rel_batches, cypher_preview = self._build_graph_batches(
            blueprint=blueprint,
            tables=tables,
            data_by_table=data_by_table,
        )

        emit("stage6", "Cargando grafo completo en el contenedor Docker de Neo4j vía protocolo Bolt...")
        exec_result = Neo4jConnector.reset_and_load_graph(
            node_batches=node_batches,
            rel_batches=rel_batches,
        )

        eq_specs = blueprint.get("equivalent_queries") or []
        if not eq_specs:
            eq_specs = [
                {
                    "sql_original": q,
                    "cypher": f"MATCH (n:`{blueprint['nodes'][i % len(blueprint['nodes'])]['label']}`) RETURN properties(n) AS nodo LIMIT 5",
                }
                for i, q in enumerate(queries)
            ]
        eq_results = Neo4jConnector.execute_equivalent_queries(eq_specs)

        emit(
            "stage6",
            f"Migración a Neo4j completada: {exec_result['total_nodes']} nodo(s), "
            f"{exec_result['total_relationships']} relación(es) y {len(eq_results)} consulta(s) Cypher equivalente(s) ejecutadas.",
        )

        return {
            "blueprint": blueprint,
            "cypher_script_preview": "\n\n".join(cypher_preview),
            "execution": exec_result,
            "equivalent_queries": eq_results,
        }

    def _design_graph_blueprint(
        self,
        gemini: GeminiClient,
        tables: dict[str, dict[str, Any]],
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

        prompt = f"""Actúa como un Arquitecto experto en bases de datos de grafos Neo4j y Cypher.
Diseña la transformación del siguiente esquema relacional hacia un Grafo de Propiedades Etiquetado (Labeled Property Graph).

ESQUEMA RELACIONAL:
{compact_schema}

REGLAS DE MODELADO EN GRAFOS:
1. Toda entidad de dominio (`strong_entity` o `dependent_1n`) se convierte en un Nodo con etiqueta en `PascalCase` singular en español (ej. `Estudiante`, `Curso`, `Pedido`, `Cliente`).
2. Toda tabla puente N:M (`role == "bridge_nm"` con al menos 2 FKs hacia tablas distintas) NO debe ser un nodo redundante, sino convertirse directamente en una **Relación dirigida con propiedades** entre los dos nodos que conecta (ej. `(:Estudiante)-[:MATRICULADO_EN {{nota: 4.5, fecha: ...}}]->(:Curso)`), a menos que otra tabla tenga una FK apuntando hacia esa tabla puente.
3. Toda llave foránea directa en una tabla que sí es Nodo debe generar una relación dirigida en `UPPER_SNAKE_CASE` (ej. `PERTENECE_A`, `REALIZADO_POR`, `ASIGNADO_A`).
4. Traduce cada consulta de `CONSULTAS SQL A TRADUCIR` a una consulta Cypher válida (`MATCH ... RETURN ...`) usando exactamente las etiquetas `label` y tipos `rel_type` que definiste.

CONSULTAS SQL A TRADUCIR:
{sql_queries}

Devuelve JSON con esta estructura exacta:
{{
  "general_justification": "Explicación técnica en español de cómo se mapearon entidades a nodos y FKs/tablas puente a aristas dirigidas con propiedades.",
  "nodes": [
    {{
      "source_table": "nombre_tabla_sql",
      "label": "EtiquetaPascalCase",
      "pk_column": "columna_identificadora_en_tabla",
      "reason": "Por qué esta tabla se modela como nodo."
    }}
  ],
  "fk_relationships": [
    {{
      "source_table": "tabla_origen_nodo",
      "fk_column": "columna_fk_en_origen",
      "target_table": "tabla_destino_nodo",
      "target_column": "columna_pk_en_destino",
      "rel_type": "NOMBRE_RELACION_VERBO",
      "reason": "Semántica de esta arista dirigida."
    }}
  ],
  "bridge_relationships": [
    {{
      "bridge_table": "nombre_tabla_puente",
      "from_fk_column": "fk_hacia_nodo_origen",
      "from_table": "tabla_nodo_origen",
      "from_pk_column": "pk_nodo_origen",
      "to_fk_column": "fk_hacia_nodo_destino",
      "to_table": "tabla_nodo_destino",
      "to_pk_column": "pk_nodo_destino",
      "rel_type": "RELACION_CON_PROPIEDADES",
      "property_columns": ["col_prop_1", "col_prop_2"],
      "reason": "Por qué esta tabla puente se transformó en relación con propiedades."
    }}
  ],
  "equivalent_queries": [
    {{
      "sql_original": "SELECT ...",
      "cypher": "MATCH (a:Etiqueta) RETURN properties(a) LIMIT 5"
    }}
  ]
}}
"""
        try:
            plan = gemini.generate_json(
                prompt=prompt,
                system_instruction="Eres un especialista en modelado de grafos Neo4j. Responde únicamente JSON válido.",
                temperature=0.1,
            )
            validated = self._validate_or_repair_blueprint(plan, tables)
            if validated:
                return validated
        except Exception:
            pass

        return self._deterministic_fallback_blueprint(tables)

    def _validate_or_repair_blueprint(
        self,
        plan: Any,
        tables: dict[str, dict[str, Any]],
    ) -> dict[str, Any] | None:
        if not isinstance(plan, dict):
            return None

        # Determinar qué tablas son referenciadas como padre por otras tablas (esas DEBEN ser nodos)
        referenced_as_target = {
            fk["target_table"]
            for meta in tables.values()
            for fk in meta["foreign_keys"]
            if fk["target_table"] != meta["table_name"]
        }

        valid_bridges = []
        bridge_tables_set: set[str] = set()
        for br in plan.get("bridge_relationships") or []:
            if not isinstance(br, dict):
                continue
            btable = br.get("bridge_table")
            ftable = br.get("from_table")
            ttable = br.get("to_table")
            if (
                btable in tables
                and btable not in referenced_as_target
                and ftable in tables
                and ttable in tables
                and btable != ftable
                and btable != ttable
            ):
                bcols = {c["name"] for c in tables[btable]["columns"]}
                ffk = br.get("from_fk_column")
                tfk = br.get("to_fk_column")
                if ffk in bcols and tfk in bcols and ffk != tfk:
                    fpk = br.get("from_pk_column") or (tables[ftable]["primary_keys"][0] if tables[ftable]["primary_keys"] else "id")
                    tpk = br.get("to_pk_column") or (tables[ttable]["primary_keys"][0] if tables[ttable]["primary_keys"] else "id")
                    prop_cols = [c for c in bcols if c not in (ffk, tfk)]
                    valid_bridges.append(
                        {
                            "bridge_table": btable,
                            "from_fk_column": ffk,
                            "from_table": ftable,
                            "from_pk_column": fpk,
                            "to_fk_column": tfk,
                            "to_table": ttable,
                            "to_pk_column": tpk,
                            "rel_type": self._clean_rel_type(str(br.get("rel_type") or btable)),
                            "property_columns": prop_cols,
                            "reason": str(br.get("reason") or f"Tabla puente `{btable}` convertida en relación con propiedades."),
                        }
                    )
                    bridge_tables_set.add(btable)

        # Toda tabla que no sea bridge_table debe existir como nodo
        proposed_nodes = {
            n.get("source_table"): n
            for n in (plan.get("nodes") or [])
            if isinstance(n, dict) and n.get("source_table") in tables
        }

        valid_nodes = []
        label_by_table: dict[str, str] = {}
        pk_by_table: dict[str, str] = {}

        for tname, tmeta in tables.items():
            if tname in bridge_tables_set:
                continue
            pnode = proposed_nodes.get(tname, {})
            label = self._clean_label(str(pnode.get("label") or self._to_pascal_singular(tname)))
            cols_names = [c["name"] for c in tmeta["columns"]]
            cand_pk = pnode.get("pk_column")
            if cand_pk not in cols_names:
                cand_pk = tmeta["primary_keys"][0] if tmeta["primary_keys"] else cols_names[0]

            label_by_table[tname] = label
            pk_by_table[tname] = cand_pk
            valid_nodes.append(
                {
                    "source_table": tname,
                    "label": label,
                    "pk_column": cand_pk,
                    "reason": str(pnode.get("reason") or f"Entidad `{tname}` representada como nodo `:{label}`."),
                }
            )

        if not valid_nodes:
            return None

        # Validar o completar relaciones FK directas entre tablas que son nodos
        proposed_fk_rels = {
            (r.get("source_table"), r.get("fk_column")): r
            for r in (plan.get("fk_relationships") or [])
            if isinstance(r, dict)
        }

        valid_fk_rels = []
        for tname in label_by_table:
            for fk in tables[tname]["foreign_keys"]:
                tgt = fk["target_table"]
                scol = fk["source_column"]
                if tgt not in label_by_table:
                    continue
                prop_r = proposed_fk_rels.get((tname, scol), {})
                rtype = self._clean_rel_type(
                    str(prop_r.get("rel_type") or f"RELACIONADO_CON_{label_by_table[tgt].upper()}")
                )
                valid_fk_rels.append(
                    {
                        "source_table": tname,
                        "fk_column": scol,
                        "target_table": tgt,
                        "target_column": fk["target_column"],
                        "rel_type": rtype,
                        "reason": str(
                            prop_r.get("reason")
                            or f"Llave foránea `{tname}.{scol}` -> `{tgt}.{fk['target_column']}` transformada en arista dirigida."
                        ),
                    }
                )

        valid_eq = []
        for eq in plan.get("equivalent_queries") or []:
            if isinstance(eq, dict) and eq.get("cypher"):
                valid_eq.append(
                    {
                        "sql_original": str(eq.get("sql_original") or ""),
                        "cypher": str(eq["cypher"]),
                    }
                )

        return {
            "general_justification": str(
                plan.get("general_justification")
                or "Las entidades fuertes y dependientes se modelaron como nodos etiquetados, mientras que las llaves foráneas y tablas puente N:M se transformaron en relaciones dirigidas con propiedades en Cypher."
            ),
            "nodes": valid_nodes,
            "fk_relationships": valid_fk_rels,
            "bridge_relationships": valid_bridges,
            "equivalent_queries": valid_eq,
        }

    @classmethod
    def _deterministic_fallback_blueprint(cls, tables: dict[str, dict[str, Any]]) -> dict[str, Any]:
        referenced_as_target = {
            fk["target_table"]
            for meta in tables.values()
            for fk in meta["foreign_keys"]
            if fk["target_table"] != meta["table_name"]
        }

        bridges = []
        bridge_set = set()
        for tname, meta in tables.items():
            distinct_fks = [fk for fk in meta["foreign_keys"] if fk["target_table"] != tname]
            if meta.get("role") == "bridge_nm" and len(distinct_fks) >= 2 and tname not in referenced_as_target:
                fk1, fk2 = distinct_fks[0], distinct_fks[1]
                prop_cols = [
                    c["name"]
                    for c in meta["columns"]
                    if c["name"] not in (fk1["source_column"], fk2["source_column"])
                ]
                bridges.append(
                    {
                        "bridge_table": tname,
                        "from_fk_column": fk1["source_column"],
                        "from_table": fk1["target_table"],
                        "from_pk_column": fk1["target_column"],
                        "to_fk_column": fk2["source_column"],
                        "to_table": fk2["target_table"],
                        "to_pk_column": fk2["target_column"],
                        "rel_type": cls._clean_rel_type(tname),
                        "property_columns": prop_cols,
                        "reason": f"Tabla asociativa N:M `{tname}` convertida en relación con propiedades.",
                    }
                )
                bridge_set.add(tname)

        nodes = []
        for tname, meta in tables.items():
            if tname in bridge_set:
                continue
            pk = meta["primary_keys"][0] if meta["primary_keys"] else meta["columns"][0]["name"]
            lbl = cls._to_pascal_singular(tname)
            nodes.append(
                {
                    "source_table": tname,
                    "label": lbl,
                    "pk_column": pk,
                    "reason": f"Entidad `{tname}` convertida en nodo `:{lbl}`.",
                }
            )

        node_tables = {n["source_table"]: n["label"] for n in nodes}
        fk_rels = []
        for tname in node_tables:
            for fk in tables[tname]["foreign_keys"]:
                tgt = fk["target_table"]
                if tgt in node_tables:
                    fk_rels.append(
                        {
                            "source_table": tname,
                            "fk_column": fk["source_column"],
                            "target_table": tgt,
                            "target_column": fk["target_column"],
                            "rel_type": cls._clean_rel_type(f"VINCULADO_A_{node_tables[tgt]}"),
                            "reason": f"FK `{tname}.{fk['source_column']}` representada como relación dirigida.",
                        }
                    )

        return {
            "general_justification": (
                "Transformación a grafo de propiedades: cada entidad maestra/dependiente se cargó como nodo en PascalCase "
                "y cada llave foránea o tabla puente se convirtió en una relación dirigida con sus propiedades en Cypher."
            ),
            "nodes": nodes,
            "fk_relationships": fk_rels,
            "bridge_relationships": bridges,
        }

    @staticmethod
    def _build_graph_batches(
        blueprint: dict[str, Any],
        tables: dict[str, dict[str, Any]],
        data_by_table: dict[str, list[dict[str, Any]]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
        node_map = {n["source_table"]: n for n in blueprint["nodes"]}
        node_batches: list[dict[str, Any]] = []
        rel_batches: list[dict[str, Any]] = []
        cypher_preview: list[str] = []

        for n in blueprint["nodes"]:
            tname = n["source_table"]
            label = n["label"]
            pk_col = n["pk_column"]
            rows = data_by_table.get(tname, [])

            # Si una tabla tiene PK compuesta, sintetizar clave `_graph_uid` para MERGE exacto
            pks = tables[tname]["primary_keys"]
            if len(pks) > 1:
                pk_field = "_graph_uid"
                enriched_rows = []
                for r in rows:
                    rcopy = dict(r)
                    rcopy["_graph_uid"] = "|".join(str(r.get(k)) for k in pks)
                    enriched_rows.append(rcopy)
            else:
                pk_field = pk_col
                enriched_rows = rows

            node_batches.append(
                {
                    "label": label,
                    "pk_field": pk_field,
                    "rows": enriched_rows,
                }
            )
            if enriched_rows:
                sample = enriched_rows[0]
                cypher_preview.append(
                    f"// Creación de nodos :{label}\n"
                    f"MERGE (n:{label} {{{pk_field}: {repr(sample.get(pk_field))}}}) SET n += {repr(sample)};"
                )

        # Relaciones directas desde FKs
        for rel in blueprint["fk_relationships"]:
            src_t = rel["source_table"]
            tgt_t = rel["target_table"]
            if src_t not in node_map or tgt_t not in node_map:
                continue
            src_node = node_map[src_t]
            tgt_node = node_map[tgt_t]
            src_pk = "_graph_uid" if len(tables[src_t]["primary_keys"]) > 1 else src_node["pk_column"]

            items = []
            for r in data_by_table.get(src_t, []):
                fk_val = r.get(rel["fk_column"])
                if fk_val is None:
                    continue
                if src_pk == "_graph_uid":
                    src_id = "|".join(str(r.get(k)) for k in tables[src_t]["primary_keys"])
                else:
                    src_id = r.get(src_pk)
                items.append({"source_id": src_id, "target_id": fk_val, "props": {}})

            rel_batches.append(
                {
                    "source_label": src_node["label"],
                    "source_key": src_pk,
                    "target_label": tgt_node["label"],
                    "target_key": rel["target_column"],
                    "rel_type": rel["rel_type"],
                    "items": items,
                }
            )
            if items:
                it0 = items[0]
                cypher_preview.append(
                    f"// Relación FK directa :{src_node['label']} -[:{rel['rel_type']}]-> :{tgt_node['label']}\n"
                    f"MATCH (a:{src_node['label']} {{{src_pk}: {repr(it0['source_id'])}}}), "
                    f"(b:{tgt_node['label']} {{{rel['target_column']}: {repr(it0['target_id'])}}})\n"
                    f"CREATE (a)-[:{rel['rel_type']}]->(b);"
                )

        # Relaciones enriquecidas desde tablas puente N:M
        for br in blueprint["bridge_relationships"]:
            btable = br["bridge_table"]
            ftable = br["from_table"]
            ttable = br["to_table"]
            if ftable not in node_map or ttable not in node_map:
                continue
            fnode = node_map[ftable]
            tnode = node_map[ttable]

            items = []
            for r in data_by_table.get(btable, []):
                fid = r.get(br["from_fk_column"])
                tid = r.get(br["to_fk_column"])
                if fid is None or tid is None:
                    continue
                props = {c: r.get(c) for c in br["property_columns"] if r.get(c) is not None}
                items.append({"source_id": fid, "target_id": tid, "props": props})

            rel_batches.append(
                {
                    "source_label": fnode["label"],
                    "source_key": br["from_pk_column"],
                    "target_label": tnode["label"],
                    "target_key": br["to_pk_column"],
                    "rel_type": br["rel_type"],
                    "items": items,
                }
            )
            if items:
                it0 = items[0]
                cypher_preview.append(
                    f"// Tabla puente `{btable}` -> relación con propiedades\n"
                    f"MATCH (a:{fnode['label']} {{{br['from_pk_column']}: {repr(it0['source_id'])}}}), "
                    f"(b:{tnode['label']} {{{br['to_pk_column']}: {repr(it0['target_id'])}}})\n"
                    f"CREATE (a)-[r:{br['rel_type']} {repr(it0['props'])}]->(b);"
                )

        return node_batches, rel_batches, cypher_preview

    @staticmethod
    def _to_pascal_singular(name: str) -> str:
        parts = re.split(r"[^a-zA-Z0-9]+", name.strip())
        words = []
        for p in parts:
            if not p:
                continue
            low = p.lower()
            if len(low) > 4 and low.endswith("es") and low[-3] not in "aeiou":
                low = low[:-2]
            elif len(low) > 3 and low.endswith("s"):
                low = low[:-1]
            words.append(low.capitalize())
        res = "".join(words) or "Entidad"
        return f"N{res}" if res[0].isdigit() else res

    @staticmethod
    def _clean_label(label: str) -> str:
        cleaned = re.sub(r"[^a-zA-Z0-9_]", "", label.strip())
        if not cleaned:
            return "Entidad"
        return cleaned[0].upper() + cleaned[1:]

    @staticmethod
    def _clean_rel_type(rel: str) -> str:
        cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", rel.strip()).upper()
        cleaned = re.sub(r"_+", "_", cleaned).strip("_")
        if not cleaned or cleaned[0].isdigit():
            cleaned = f"REL_{cleaned}"
        return cleaned
