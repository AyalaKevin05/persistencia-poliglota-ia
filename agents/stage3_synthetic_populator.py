"""Etapa 3: Agente de Poblado Sintético con Orden Topológico e Integridad Referencial Estricta.

Garantiza:
1. Orden topológico real (tablas padre antes que tablas hijo) basado en `information_schema`.
2. Inserción de la cantidad EXACTA de registros por tabla solicitada por el usuario desde la UI.
3. Cumplimiento estricto de restricciones `NOT NULL`, `UNIQUE`, `CHECK` y `FOREIGN KEY` con
   reparación automática si ocurre cualquier violación al insertar.
"""
from collections import deque
from datetime import date, timedelta
import itertools
import random
import re
from typing import Any, Callable

from faker import Faker

from infrastructure.gemini_client import GeminiClient
from infrastructure.sql_connector import SQLConnector


class Stage3SyntheticPopulatorAgent:
    """Genera e inserta exactamente N registros sintéticos coherentes por cada tabla."""

    def __init__(self) -> None:
        self.faker = Faker("es_CO")

    @staticmethod
    def topological_sort(tables: dict[str, dict[str, Any]]) -> list[str]:
        """Ordena las tablas de modo que toda tabla referenciada por FK se pueble antes que sus hijas."""
        in_degree: dict[str, int] = {t: 0 for t in tables}
        dependents: dict[str, list[str]] = {t: [] for t in tables}

        for tname, meta in tables.items():
            parents = {
                fk["target_table"]
                for fk in meta["foreign_keys"]
                if fk["target_table"] in tables and fk["target_table"] != tname
            }
            in_degree[tname] = len(parents)
            for parent in parents:
                dependents[parent].append(tname)

        queue = deque(sorted([t for t, deg in in_degree.items() if deg == 0]))
        ordered: list[str] = []

        while queue:
            curr = queue.popleft()
            ordered.append(curr)
            for child in sorted(dependents[curr]):
                in_degree[child] -= 1
                if in_degree[child] == 0:
                    queue.append(child)

        # Si existiera un ciclo mutuo entre tablas, anexar las restantes en orden estable
        for rem in sorted(tables.keys()):
            if rem not in ordered:
                ordered.append(rem)

        return ordered

    def run(
        self,
        dialect: str,
        schema_info: dict[str, Any],
        records_per_table: int,
        emit: Callable[[str, str], None],
        deferred_calls: list[str] | None = None,
        deferred_queries: list[str] | None = None,
    ) -> dict[str, Any]:
        tables = schema_info["tables"]
        order = self.topological_sort(tables)
        emit("stage3", f"Orden topológico de carga calculado: {' -> '.join(order)}")

        gemini = GeminiClient()
        persisted_data: dict[str, list[dict[str, Any]]] = {}
        table_reports: list[dict[str, Any]] = []

        emit(
            "stage3",
            f"Solicitando a Gemini lote coherente de {records_per_table} registro(s) por tabla para las {len(order)} tablas...",
        )
        batched_candidates = self._generate_all_tables_batch_with_gemini(
            gemini=gemini,
            tables=tables,
            order=order,
            count=records_per_table,
        )

        for tname in order:
            tmeta = tables[tname]
            emit("stage3", f"Insertando y validando {records_per_table} registro(s) en `{tname}` respetando PK/FK...")

            inserted_rows, retries_used = self._populate_single_table(
                gemini=gemini,
                dialect=dialect,
                tmeta=tmeta,
                target_count=records_per_table,
                parent_rows=persisted_data,
                initial_candidates=batched_candidates.get(tname, []),
                emit=emit,
            )
            persisted_data[tname] = inserted_rows
            table_reports.append(
                {
                    "table_name": tname,
                    "requested": records_per_table,
                    "inserted": len(inserted_rows),
                    "retries_used": retries_used,
                    "sample_rows": inserted_rows[:5],
                }
            )
            emit(
                "stage3",
                f"Tabla `{tname}` poblada y verificada: {len(inserted_rows)}/{records_per_table} registros reales.",
            )

        # Ejecutar procedimientos almacenados (CALL) y consultas SELECT del script tras poblar
        calls_list = deferred_calls or []
        queries_list = deferred_queries or []
        if calls_list:
            emit("stage3", f"Ejecutando {len(calls_list)} llamada(s) a procedimientos almacenados (`CALL`)...")
        sql_query_results = SQLConnector.execute_PostPopulation_Statements(
            dialect=dialect,
            call_statements=calls_list,
            select_queries=queries_list,
            table_names=order,
        )

        # Si hubo llamadas CALL (que pueden hacer UPDATE/INSERT reales en tablas), refrescar datos persistidos
        if calls_list:
            for idx_rep, tname in enumerate(order):
                refreshed = SQLConnector.fetch_table_rows(dialect, tname)
                persisted_data[tname] = refreshed
                table_reports[idx_rep]["inserted"] = len(refreshed)
                table_reports[idx_rep]["sample_rows"] = refreshed[:5]

        effective_selects = [
            item["query"] for item in sql_query_results if item["kind"] == "select_query"
        ]
        emit(
            "stage3",
            f"Ejecutadas {len(sql_query_results)} sentencia(s) de verificación/consulta en el motor SQL.",
        )

        total_inserted = sum(len(rows) for rows in persisted_data.values())
        return {
            "topological_order": order,
            "records_per_table_requested": records_per_table,
            "total_records_inserted": total_inserted,
            "table_reports": table_reports,
            "data_by_table": persisted_data,
            "sql_query_results": sql_query_results,
            "effective_select_queries": effective_selects,
        }

    def _generate_all_tables_batch_with_gemini(
        self,
        gemini: GeminiClient,
        tables: dict[str, dict[str, Any]],
        order: list[str],
        count: int,
    ) -> dict[str, list[dict[str, Any]]]:
        """Genera en una sola llamada JSON los valores sintéticos base de todas las tablas del esquema."""
        schema_summary = {}
        for tname in order:
            tmeta = tables[tname]
            fk_cols = {fk["source_column"] for fk in tmeta["foreign_keys"]}
            cols_spec = [
                {
                    "name": c["name"],
                    "type": c["raw_type"],
                    "nullable": c["is_nullable"],
                    "unique": c["is_unique"],
                    "max_length": c["max_length"],
                }
                for c in tmeta["columns"]
                if not c["is_auto_increment"] and c["name"] not in fk_cols
            ]
            schema_summary[tname] = {
                "non_fk_columns": cols_spec,
                "checks": tmeta["check_constraints"],
            }

        prompt = f"""Genera exactamente {count} registros sintéticos realistas en español (contexto colombiano/latinoamericano) para CADA tabla del siguiente esquema SQL.
(Nota: las columnas AUTO_INCREMENT/SERIAL y las FOREIGN KEY se enlazarán automáticamente con los IDs reales de las tablas padre al insertar).

ESQUEMA DE TABLAS Y COLUMNAS A POBLAR:
{schema_summary}

REGLAS ESTRICTAS:
1. Devuelve un objeto JSON cuyas claves sean los nombres exactos de cada tabla (`{order}`) y cuyo valor sea una lista de exactamente {count} objetos con sus columnas.
2. Si `unique` es `true`, todos los valores de esa columna deben ser distintos entre sí.
3. Respeta `max_length`, tipos `enum(...)`, restricciones `CHECK` y formatos de fecha ISO (`YYYY-MM-DD` o `YYYY-MM-DD HH:MM:SS`).
"""
        try:
            data = gemini.generate_json(
                prompt=prompt,
                system_instruction="Eres un generador experto de datos sintéticos SQL. Responde únicamente JSON válido.",
                temperature=0.35,
            )
            if isinstance(data, dict):
                return {
                    k: [r for r in v if isinstance(r, dict)]
                    for k, v in data.items()
                    if isinstance(v, list)
                }
        except Exception:
            pass
        return {}

    def _populate_single_table(
        self,
        gemini: GeminiClient,
        dialect: str,
        tmeta: dict[str, Any],
        target_count: int,
        parent_rows: dict[str, list[dict[str, Any]]],
        initial_candidates: list[dict[str, Any]],
        emit: Callable[[str, str], None],
    ) -> tuple[list[dict[str, Any]], int]:
        tname = tmeta["table_name"]
        SQLConnector.truncate_table(dialect, tname)

        # Determinar columnas que debemos suministrar en el INSERT (omitimos auto_increment / serial)
        insertable_cols = [c for c in tmeta["columns"] if not c["is_auto_increment"]]

        # Mapa de columnas FK -> lista de valores reales disponibles en la tabla padre
        fk_map: dict[str, dict[str, Any]] = {}
        fk_pools: dict[str, list[Any]] = {}
        for fk in tmeta["foreign_keys"]:
            src_col = fk["source_column"]
            tgt_table = fk["target_table"]
            tgt_col = fk["target_column"]
            fk_map[src_col] = fk
            if tgt_table == tname:
                # Auto-referencia: inicialmente NULL (o IDs ya insertados en la misma tabla)
                fk_pools[src_col] = []
            else:
                pool = [
                    r[tgt_col]
                    for r in parent_rows.get(tgt_table, [])
                    if tgt_col in r and r[tgt_col] is not None
                ]
                fk_pools[src_col] = pool

        # Identificar columnas FK auto-referenciadas (ej. empleados.id_jefe -> empleados.id_empleado)
        self_ref_cols = [
            (fk["source_column"], fk["target_column"])
            for fk in tmeta["foreign_keys"]
            if fk["target_table"] == tname
        ]
        # Si la PK es compuesta sobre múltiples FKs (típico en tablas puente N:M), precalcular tuplas únicas válidas
        pk_cols = tmeta["primary_keys"]
        composite_fk_tuples: list[tuple[Any, ...]] = []
        if len(pk_cols) >= 2 and all(pk in fk_pools and len(fk_pools[pk]) > 0 for pk in pk_cols):
            pools_list = [fk_pools[pk] for pk in pk_cols]
            all_combos = list(dict.fromkeys(itertools.product(*pools_list)))
            random.shuffle(all_combos)
            composite_fk_tuples = all_combos

        # Usar lote pre-generado por Gemini (o solicitar individualmente si vino vacío)
        candidate_rows = (
            initial_candidates
            if initial_candidates
            else self._generate_candidates_with_gemini(
                gemini=gemini,
                tname=tname,
                insertable_cols=insertable_cols,
                checks=tmeta["check_constraints"],
                fk_pools=fk_pools,
                count=target_count,
            )
        )

        inserted_count = 0
        retries_used = 0
        used_unique_vals: dict[str, set[Any]] = {
            c["name"]: set() for c in insertable_cols if c["is_unique"]
        }
        used_composite_pks: set[tuple[Any, ...]] = set()
        last_error_feedback = ""

        # Ciclo garantizado hasta alcanzar exactamente `target_count` filas
        max_rounds = 6
        round_idx = 0
        while inserted_count < target_count and round_idx < max_rounds:
            round_idx += 1
            needed = target_count - inserted_count

            if round_idx > 1:
                retries_used += 1
                emit(
                    "stage3",
                    f"Autocorrigiendo {needed} fila(s) restante(s) en `{tname}` tras restricción: {last_error_feedback[:120]}",
                )
                candidate_rows = self._generate_candidates_with_gemini(
                    gemini=gemini,
                    tname=tname,
                    insertable_cols=insertable_cols,
                    checks=tmeta["check_constraints"],
                    fk_pools=fk_pools,
                    count=needed,
                    previous_error=last_error_feedback,
                    offset_index=inserted_count,
                )

            for idx_in_batch in range(needed):
                raw_row = candidate_rows[idx_in_batch] if idx_in_batch < len(candidate_rows) else {}
                seq_num = inserted_count + 1

                prepared = self._sanitize_and_enforce_constraints(
                    raw_row=raw_row,
                    insertable_cols=insertable_cols,
                    fk_map=fk_map,
                    fk_pools=fk_pools,
                    pk_cols=pk_cols,
                    composite_fk_tuples=composite_fk_tuples,
                    used_composite_pks=used_composite_pks,
                    used_unique_vals=used_unique_vals,
                    seq_num=seq_num,
                )

                try:
                    SQLConnector.insert_single_row(dialect, tname, prepared)
                    inserted_count += 1
                    if self_ref_cols and inserted_count == 1:
                        first_rows = SQLConnector.fetch_table_rows(dialect, tname)
                        for s_col, t_col in self_ref_cols:
                            fk_pools[s_col] = [r[t_col] for r in first_rows if t_col in r and r[t_col] is not None]
                    for ucol, uset in used_unique_vals.items():
                        if ucol in prepared and prepared[ucol] is not None:
                            uset.add(prepared[ucol])
                    if len(pk_cols) >= 2 and all(pk in prepared for pk in pk_cols):
                        used_composite_pks.add(tuple(prepared[pk] for pk in pk_cols))
                except Exception as exc:
                    last_error_feedback = f"Fila { prepared } rechazó INSERT con error: {exc}"
                    # Si falló con el valor propuesto por Gemini, intentamos un respaldo determinista inmediato
                    fallback_row = self._sanitize_and_enforce_constraints(
                        raw_row={},
                        insertable_cols=insertable_cols,
                        fk_map=fk_map,
                        fk_pools=fk_pools,
                        pk_cols=pk_cols,
                        composite_fk_tuples=composite_fk_tuples,
                        used_composite_pks=used_composite_pks,
                        used_unique_vals=used_unique_vals,
                        seq_num=seq_num + 100 * round_idx,
                    )
                    try:
                        SQLConnector.insert_single_row(dialect, tname, fallback_row)
                        inserted_count += 1
                        retries_used += 1
                        for ucol, uset in used_unique_vals.items():
                            if ucol in fallback_row and fallback_row[ucol] is not None:
                                uset.add(fallback_row[ucol])
                        if len(pk_cols) >= 2 and all(pk in fallback_row for pk in pk_cols):
                            used_composite_pks.add(tuple(fallback_row[pk] for pk in pk_cols))
                    except Exception as exc2:
                        last_error_feedback = f"Error persistente en `{tname}`: {exc2}"
                        break

        actual_rows = SQLConnector.fetch_table_rows(dialect, tname)
        if len(actual_rows) != target_count:
            raise RuntimeError(
                f"No fue posible insertar la cantidad exacta en `{tname}` "
                f"(insertados {len(actual_rows)} de {target_count}). Último error: {last_error_feedback}"
            )

        return actual_rows, retries_used

    def _generate_candidates_with_gemini(
        self,
        gemini: GeminiClient,
        tname: str,
        insertable_cols: list[dict[str, Any]],
        checks: list[dict[str, str]],
        fk_pools: dict[str, list[Any]],
        count: int,
        previous_error: str = "",
        offset_index: int = 0,
    ) -> list[dict[str, Any]]:
        if not insertable_cols:
            return [{} for _ in range(count)]

        cols_spec = []
        for c in insertable_cols:
            col_desc = {
                "name": c["name"],
                "type": c["raw_type"],
                "nullable": c["is_nullable"],
                "unique": c["is_unique"],
                "max_length": c["max_length"],
            }
            if c["name"] in fk_pools and fk_pools[c["name"]]:
                col_desc["allowed_fk_values"] = fk_pools[c["name"]][:30]
            cols_spec.append(col_desc)

        err_clause = (
            f"\nATENCIÓN - CORRIGE ESTE ERROR DEL INTENTO PREVIO:\n{previous_error}\n"
            if previous_error
            else ""
        )

        prompt = f"""Genera exactamente {count} registros sintéticos realistas en español (contexto latinoamericano/colombiano) para la tabla SQL `{tname}` (comenzando desde el índice consecutivo {offset_index + 1}).

ESPECIFICACIÓN DE COLUMNAS A POBLAR:
{cols_spec}

RESTRICCIONES CHECK ACTIVAS EN LA TABLA:
{checks if checks else "Ninguna"}
{err_clause}
REGLAS OBLIGATORIAS:
1. Devuelve un arreglo JSON de exactamente {count} objetos (`[{{...}}, ...]`), usando exactamente los nombres de columna indicados.
2. Si una columna tiene `allowed_fk_values`, elige ÚNICAMENTE valores de esa lista.
3. Si `unique` es `true`, todos los valores generados para esa columna deben ser estrictamente distintos entre sí.
4. Respeta `max_length` en textos, rangos positivos en precios/cantidades/edades y formatos ISO (`YYYY-MM-DD` o `YYYY-MM-DD HH:MM:SS`) en fechas.
5. Si el tipo es `enum(...)` o existe un `CHECK` con lista de estados permitidos, usa exclusivamente uno de esos literales exactos.
"""
        try:
            data = gemini.generate_json(
                prompt=prompt,
                system_instruction="Eres un generador experto de datos sintéticos SQL con integridad referencial perfecta. Responde solo JSON válido.",
                temperature=0.35,
            )
            if isinstance(data, dict) and "rows" in data and isinstance(data["rows"], list):
                return data["rows"]
            if isinstance(data, list):
                return [r for r in data if isinstance(r, dict)]
        except Exception:
            pass
        return []

    def _sanitize_and_enforce_constraints(
        self,
        raw_row: dict[str, Any],
        insertable_cols: list[dict[str, Any]],
        fk_map: dict[str, dict[str, Any]],
        fk_pools: dict[str, list[Any]],
        pk_cols: list[str],
        composite_fk_tuples: list[tuple[Any, ...]],
        used_composite_pks: set[tuple[Any, ...]],
        used_unique_vals: dict[str, set[Any]],
        seq_num: int,
    ) -> dict[str, Any]:
        """Asegura que toda fila candidata respete FKs reales, PKs compuestas, UNIQUE, NOT NULL y longitudes."""
        clean: dict[str, Any] = {}

        # Si hay PK compuesta sobre FKs, elegir una combinación garantizada aún no usada
        forced_composite: dict[str, Any] = {}
        if composite_fk_tuples and len(pk_cols) >= 2:
            proposed = tuple(raw_row.get(pk) for pk in pk_cols)
            if (
                all(pk in fk_pools and raw_row.get(pk) in fk_pools[pk] for pk in pk_cols)
                and proposed not in used_composite_pks
            ):
                for pk in pk_cols:
                    forced_composite[pk] = raw_row[pk]
            else:
                for combo in composite_fk_tuples:
                    if combo not in used_composite_pks:
                        for pk_name, val in zip(pk_cols, combo):
                            forced_composite[pk_name] = val
                        break

        for col in insertable_cols:
            cname = col["name"]
            val = raw_row.get(cname)

            if cname in forced_composite:
                clean[cname] = forced_composite[cname]
                continue

            # 1. Validar llave foránea
            if cname in fk_map:
                pool = fk_pools.get(cname, [])
                if not pool:
                    # Auto-referencia sin padres aún: NULL si es anulable
                    clean[cname] = None if col["is_nullable"] else 1
                elif val in pool and (not col["is_unique"] or val not in used_unique_vals.get(cname, set())):
                    clean[cname] = val
                else:
                    available = [
                        p for p in pool if not col["is_unique"] or p not in used_unique_vals.get(cname, set())
                    ]
                    choice_pool = available if available else pool
                    clean[cname] = choice_pool[(seq_num - 1) % len(choice_pool)]
                continue

            # 2. Si el valor vino vacío o nulo y la columna es NOT NULL, sintetizar valor seguro
            if val is None or (isinstance(val, str) and val.strip() == "" and not col["is_nullable"]):
                val = self._fallback_value_for_column(col, seq_num)

            # 2.5 Serializar objetos/listas Python si la columna destino es JSON o JSONB
            if "json" in col["data_type"].lower() and isinstance(val, (dict, list)):
                import json as _json
                val = _json.dumps(val, ensure_ascii=False)

            # 3. Validar ENUM explícito (`enum('A','B')` en MySQL o CREATE TYPE AS ENUM en PostgreSQL)
            raw_type = col["raw_type"]
            if raw_type.lower().startswith("enum("):
                opts = re.findall(r"'([^']*)'", raw_type)
                if opts and str(val) not in opts:
                    val = opts[(seq_num - 1) % len(opts)]

            # 4. Evitar colisiones UNIQUE en columnas no-FK
            if col["is_unique"] and val in used_unique_vals.get(cname, set()):
                val = self._make_unique_variant(col, val, seq_num, used_unique_vals[cname])

            # 5. Recortar cadenas si exceden character_maximum_length
            max_len = col.get("max_length")
            if isinstance(val, str) and max_len and max_len > 0 and len(val) > max_len:
                val = val[:max_len]

            clean[cname] = val

        return clean

    def _fallback_value_for_column(self, col: dict[str, Any], seq_num: int) -> Any:
        cname = col["name"].lower()
        dtype = col["data_type"].lower()
        raw_type = col["raw_type"].lower()
        max_len = col.get("max_length") or 100

        if raw_type.startswith("enum("):
            opts = re.findall(r"'([^']*)'", col["raw_type"])
            if opts:
                return opts[(seq_num - 1) % len(opts)]

        if any(t in dtype for t in ("int", "serial")):
            if col["is_primary_key"] or col["is_unique"]:
                return seq_num
            if "edad" in cname or "age" in cname:
                return 20 + (seq_num % 40)
            if "cantidad" in cname or "stock" in cname or "cupo" in cname or "credito" in cname:
                return 5 + (seq_num % 25)
            return seq_num

        if any(t in dtype for t in ("numeric", "decimal", "float", "double", "real", "money")):
            precision = col.get("numeric_precision") or 10
            scale = col.get("numeric_scale") if col.get("numeric_scale") is not None else 2
            max_int_digits = max(int(precision) - int(scale), 1)
            if "nota" in cname or "calificacion" in cname or "promedio" in cname:
                base = round(3.0 + ((seq_num % 20) * 0.1), min(int(scale), 2))
                return base
            cap = (10 ** min(max_int_digits, 5)) - 1
            val = min(15000 + seq_num * 1250, cap)
            return round(float(val), int(scale))

        if "bool" in dtype or raw_type == "tinyint(1)":
            return True if seq_num % 2 == 1 else False

        if dtype == "date":
            return (date.today() - timedelta(days=seq_num * 7)).isoformat()

        if "timestamp" in dtype or "datetime" in dtype:
            d = (date.today() - timedelta(days=seq_num * 3)).isoformat()
            return f"{d} 10:{seq_num % 60:02d}:00"

        if "time" in dtype:
            return f"{8 + (seq_num % 10):02d}:30:00"

        if "json" in dtype:
            return '{"origen": "sintetico", "lote": ' + str(seq_num) + "}"

        if "uuid" in dtype or "uuid" in raw_type:
            return str(self.faker.uuid4())

        # Tipos de texto (varchar, char, text)
        if "email" in cname or "correo" in cname:
            s = f"usuario{seq_num}@politecnico.edu.co"
        elif "telefono" in cname or "celular" in cname:
            s = f"300555{seq_num:04d}"
        elif "documento" in cname or "cedula" in cname or "nit" in cname or "codigo" in cname or "sku" in cname:
            s = f"COD-{seq_num:04d}"
        elif "estado" in cname or "status" in cname:
            s = "ACTIVO"
        elif "nombre" in cname:
            s = f"{self.faker.first_name()} {self.faker.last_name()}"
        elif "ciudad" in cname:
            s = random.choice(["Medellín", "Bogotá", "Cali", "Envigado", "Rionegro"])
        else:
            s = f"Registro {seq_num}"

        return s[:max_len]

    def _make_unique_variant(
        self,
        col: dict[str, Any],
        current_val: Any,
        seq_num: int,
        used: set[Any],
    ) -> Any:
        dtype = col["data_type"].lower()
        max_len = col.get("max_length") or 100
        if any(t in dtype for t in ("int", "numeric", "decimal")):
            cand = seq_num
            while cand in used:
                cand += 1
            return cand

        base = str(current_val or "item")
        suffix = f"_{seq_num}"
        if "@" in base:
            local, domain = base.split("@", 1)
            cand_str = f"{local}{seq_num}@{domain}"
        else:
            trim_len = max(max_len - len(suffix), 1)
            cand_str = f"{base[:trim_len]}{suffix}"

        counter = seq_num
        while cand_str in used:
            counter += 1
            suf = f"_{counter}"
            cand_str = f"{base[:max(max_len - len(suf), 1)]}{suf}"
        return cand_str[:max_len]
