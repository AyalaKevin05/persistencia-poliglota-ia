"""Conector relacional unificado para PostgreSQL (`psycopg`) y MySQL (`pymysql`).

Soporta:
1. Ping de salud de contenedores Docker.
2. Separación segura de sentencias SQL y neutralización de comandos fuera de sandbox (CREATE DATABASE / USE).
3. Validación real dentro de una transacción con ROLLBACK (Etapa 1).
4. Materialización limpia del DDL e inspección directa de `information_schema` (Etapa 2).
5. Inserción parametrizada con integridad referencial y lectura de registros reales (Etapa 3).
"""
import re
from typing import Any

import psycopg
from psycopg.rows import dict_row
import pymysql
import pymysql.cursors

from infrastructure.env_config import get_config
from infrastructure.serializers import normalize_rows


class SQLConnector:
    """Adaptador unificado para motores PostgreSQL y MySQL en Docker."""

    SUPPORTED_DIALECTS = ("postgresql", "mysql")

    @staticmethod
    def _open_connection(dialect: str, autocommit: bool = False):
        cfg = get_config()
        if dialect == "postgresql":
            return psycopg.connect(
                host=cfg.pg_host,
                port=cfg.pg_port,
                user=cfg.pg_user,
                password=cfg.pg_password,
                dbname=cfg.pg_db,
                autocommit=autocommit,
                connect_timeout=6,
                row_factory=dict_row,
            )
        if dialect == "mysql":
            return pymysql.connect(
                host=cfg.mysql_host,
                port=cfg.mysql_port,
                user=cfg.mysql_user,
                password=cfg.mysql_password,
                database=cfg.mysql_db,
                autocommit=autocommit,
                connect_timeout=6,
                charset="utf8mb4",
                cursorclass=pymysql.cursors.DictCursor,
            )
        raise ValueError(f"Dialecto SQL no soportado: {dialect}")

    @classmethod
    def ping(cls, dialect: str) -> tuple[bool, str]:
        try:
            conn = cls._open_connection(dialect, autocommit=True)
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1 AS ok")
                    cur.fetchone()
                return True, "Conectado"
            finally:
                conn.close()
        except Exception as exc:
            return False, str(exc)

    @staticmethod
    def split_statements(sql_text: str) -> tuple[list[str], list[str]]:
        """Divide un script SQL en sentencias individuales respetando comillas y comentarios.

        Además neutraliza comandos de cambio/creación de base de datos (`CREATE DATABASE`,
        `DROP DATABASE`, `USE ...`, `\\c ...`) para que todo corra dentro del sandbox Docker.
        Devuelve `(executable_statements, skipped_sandbox_notices)`.
        """
        statements: list[str] = []
        skipped: list[str] = []
        buf: list[str] = []

        i = 0
        n = len(sql_text)
        in_single = False
        in_double = False
        in_backtick = False
        in_line_comment = False
        in_block_comment = False

        while i < n:
            ch = sql_text[i]
            nxt = sql_text[i + 1] if i + 1 < n else ""

            if in_line_comment:
                if ch == "\n":
                    in_line_comment = False
                    buf.append(ch)
                i += 1
                continue

            if in_block_comment:
                if ch == "*" and nxt == "/":
                    in_block_comment = False
                    i += 2
                else:
                    i += 1
                continue

            if not (in_single or in_double or in_backtick):
                # Meta-comando psql `\c dbname` en línea independiente
                if ch == "\\" and nxt in ("c", "C") and (i == 0 or sql_text[i - 1] == "\n"):
                    end_line = sql_text.find("\n", i)
                    cmd_line = sql_text[i:] if end_line == -1 else sql_text[i:end_line]
                    skipped.append(f"Omitido comando fuera de sandbox: {cmd_line.strip()}")
                    i = n if end_line == -1 else end_line + 1
                    continue

                if ch == "-" and nxt == "-":
                    in_line_comment = True
                    i += 2
                    continue
                if ch == "#":
                    in_line_comment = True
                    i += 1
                    continue
                if ch == "/" and nxt == "*":
                    in_block_comment = True
                    i += 2
                    continue

            if ch == "'" and not (in_double or in_backtick):
                if in_single and nxt == "'":
                    buf.append("''")
                    i += 2
                    continue
                if in_single and i > 0 and sql_text[i - 1] == "\\":
                    buf.append(ch)
                    i += 1
                    continue
                in_single = not in_single
                buf.append(ch)
                i += 1
                continue

            if ch == '"' and not (in_single or in_backtick):
                in_double = not in_double
                buf.append(ch)
                i += 1
                continue

            if ch == "`" and not (in_single or in_double):
                in_backtick = not in_backtick
                buf.append(ch)
                i += 1
                continue

            if ch == ";" and not (in_single or in_double or in_backtick):
                stmt = "".join(buf).strip()
                buf.clear()
                if stmt:
                    if re.match(
                        r"^\s*(CREATE\s+(?:OR\s+REPLACE\s+)?DATABASE|CREATE\s+SCHEMA\s+(?!PUBLIC\b)|DROP\s+DATABASE|USE\s+\S+)",
                        stmt,
                        flags=re.IGNORECASE,
                    ):
                        skipped.append(f"Redirigido al sandbox activo (omitido `{stmt[:60]}...`)")
                    else:
                        statements.append(stmt)
                i += 1
                continue

            buf.append(ch)
            i += 1

        tail = "".join(buf).strip()
        if tail:
            if re.match(
                r"^\s*(CREATE\s+(?:OR\s+REPLACE\s+)?DATABASE|DROP\s+DATABASE|USE\s+\S+)",
                tail,
                flags=re.IGNORECASE,
            ):
                skipped.append(f"Redirigido al sandbox activo (omitido `{tail[:60]}`)")
            else:
                statements.append(tail)

        return statements, skipped

    @classmethod
    def _clean_sandbox_schema(cls, dialect: str, conn) -> None:
        """Limpia todas las tablas previas del sandbox para garantizar ejecución aislada y reproducible."""
        with conn.cursor() as cur:
            if dialect == "postgresql":
                cur.execute("DROP SCHEMA IF EXISTS public CASCADE")
                cur.execute("CREATE SCHEMA public")
                cur.execute("GRANT ALL ON SCHEMA public TO PUBLIC")
            else:
                cur.execute("SET FOREIGN_KEY_CHECKS = 0")
                cur.execute("SHOW FULL TABLES WHERE Table_type = 'BASE TABLE'")
                rows = cur.fetchall()
                for row in rows:
                    tname = list(row.values())[0]
                    cur.execute(f"DROP TABLE IF EXISTS `{tname}`")
                cur.execute("SHOW FULL TABLES WHERE Table_type = 'VIEW'")
                views = cur.fetchall()
                for row in views:
                    vname = list(row.values())[0]
                    cur.execute(f"DROP VIEW IF EXISTS `{vname}`")
                cur.execute("SET FOREIGN_KEY_CHECKS = 1")
        conn.commit()

    @classmethod
    def validate_with_rollback(cls, dialect: str, sql_text: str) -> dict[str, Any]:
        """Ejecuta el script real contra el contenedor Docker dentro de una transacción con ROLLBACK.

        - En PostgreSQL: DDL y DML son 100% transaccionales; `conn.rollback()` revierte todo.
        - En MySQL: se ejecuta con `autocommit=False`, se aplica `conn.rollback()` explícito y,
          dado que InnoDB hace commit implícito en `CREATE TABLE`, se limpian las tablas temporales
          creadas durante el dry-run para dejar el sandbox intacto antes de la Etapa 2.
        """
        statements, skipped = cls.split_statements(sql_text)
        if not statements:
            return {
                "valid": False,
                "executed_count": 0,
                "error": "El script no contiene sentencias SQL ejecutables.",
                "failed_statement": "",
                "skipped_notices": skipped,
            }

        conn = cls._open_connection(dialect, autocommit=False)
        try:
            # Limpiar residuos previos en el sandbox antes de iniciar la validación transaccional
            cls._clean_sandbox_schema(dialect, conn)

            executed = 0
            try:
                with conn.cursor() as cur:
                    for idx, stmt in enumerate(statements, start=1):
                        try:
                            cur.execute(stmt)
                            executed += 1
                        except Exception as stmt_exc:
                            conn.rollback()
                            return {
                                "valid": False,
                                "executed_count": executed,
                                "failed_index": idx,
                                "failed_statement": stmt,
                                "error": str(stmt_exc),
                                "skipped_notices": skipped,
                            }
                # Validación exitosa: revertimos obligatoriamente con ROLLBACK (requisito Etapa 1)
                conn.rollback()
                return {
                    "valid": True,
                    "executed_count": executed,
                    "error": None,
                    "failed_statement": None,
                    "skipped_notices": skipped,
                }
            finally:
                # En MySQL, limpiar cualquier objeto DDL persistido por implicit commit tras el ROLLBACK
                if dialect == "mysql":
                    try:
                        cls._clean_sandbox_schema(dialect, conn)
                    except Exception:
                        pass
        finally:
            conn.close()

    @classmethod
    def materialize_ddl(cls, dialect: str, sql_text: str) -> dict[str, Any]:
        """Limpia el sandbox y aplica definitivamente (COMMIT) las sentencias DDL del script corregido."""
        statements, skipped = cls.split_statements(sql_text)
        conn = cls._open_connection(dialect, autocommit=False)
        ddl_executed = 0
        dml_ignored = 0
        try:
            cls._clean_sandbox_schema(dialect, conn)
            with conn.cursor() as cur:
                for stmt in statements:
                    # En Etapa 2 materializamos la estructura (DDL). Si el script traía INSERTs viejos,
                    # los omitimos aquí porque la Etapa 3 debe poblar la cantidad EXACTA solicitada por el usuario.
                    if re.match(r"^\s*(INSERT|UPDATE|DELETE)\b", stmt, flags=re.IGNORECASE):
                        dml_ignored += 1
                        continue
                    cur.execute(stmt)
                    ddl_executed += 1
            conn.commit()
            return {
                "ddl_executed": ddl_executed,
                "embedded_dml_omitted": dml_ignored,
                "skipped_notices": skipped,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @classmethod
    def inspect_information_schema(cls, dialect: str) -> dict[str, Any]:
        """Consulta directamente `information_schema` en el motor real para extraer tablas, columnas, PKs y FKs."""
        cfg = get_config()
        conn = cls._open_connection(dialect, autocommit=True)
        try:
            with conn.cursor() as cur:
                if dialect == "postgresql":
                    schema_filter = "public"
                    cur.execute(
                        """
                        SELECT table_name
                        FROM information_schema.tables
                        WHERE table_schema = %s AND table_type = 'BASE TABLE'
                        ORDER BY table_name
                        """,
                        (schema_filter,),
                    )
                    table_names = [r["table_name"] for r in cur.fetchall()]

                    cur.execute(
                        """
                        SELECT
                            table_name,
                            column_name,
                            data_type,
                            udt_name,
                            is_nullable,
                            column_default,
                            character_maximum_length,
                            numeric_precision,
                            numeric_scale,
                            ordinal_position,
                            is_identity
                        FROM information_schema.columns
                        WHERE table_schema = %s
                        ORDER BY table_name, ordinal_position
                        """,
                        (schema_filter,),
                    )
                    cols_raw = cur.fetchall()

                    cur.execute(
                        """
                        SELECT
                            tc.table_name,
                            tc.constraint_type,
                            tc.constraint_name,
                            kcu.column_name,
                            kcu.ordinal_position
                        FROM information_schema.table_constraints tc
                        JOIN information_schema.key_column_usage kcu
                          ON tc.constraint_name = kcu.constraint_name
                         AND tc.table_schema = kcu.table_schema
                         AND tc.table_name = kcu.table_name
                        WHERE tc.table_schema = %s
                          AND tc.constraint_type IN ('PRIMARY KEY', 'UNIQUE')
                        ORDER BY tc.table_name, kcu.ordinal_position
                        """,
                        (schema_filter,),
                    )
                    pk_unique_raw = cur.fetchall()

                    cur.execute(
                        """
                        SELECT
                            tc.constraint_name,
                            kcu.table_name AS source_table,
                            kcu.column_name AS source_column,
                            pk_kcu.table_name AS target_table,
                            pk_kcu.column_name AS target_column
                        FROM information_schema.table_constraints tc
                        JOIN information_schema.referential_constraints rc
                          ON tc.constraint_name = rc.constraint_name
                         AND tc.table_schema = rc.constraint_schema
                        JOIN information_schema.key_column_usage kcu
                          ON tc.constraint_name = kcu.constraint_name
                         AND tc.table_schema = kcu.table_schema
                        JOIN information_schema.key_column_usage pk_kcu
                          ON rc.unique_constraint_name = pk_kcu.constraint_name
                         AND rc.unique_constraint_schema = pk_kcu.table_schema
                         AND kcu.position_in_unique_constraint = pk_kcu.ordinal_position
                        WHERE tc.table_schema = %s
                          AND tc.constraint_type = 'FOREIGN KEY'
                        ORDER BY kcu.table_name, kcu.ordinal_position
                        """,
                        (schema_filter,),
                    )
                    fks_raw = cur.fetchall()

                    # Extraer valores de tipos ENUM definidos con CREATE TYPE ... AS ENUM en PostgreSQL
                    cur.execute(
                        """
                        SELECT t.typname AS enum_name, e.enumlabel AS enum_value
                        FROM pg_type t
                        JOIN pg_enum e ON t.oid = e.enumtypid
                        JOIN pg_namespace n ON n.oid = t.typnamespace
                        WHERE n.nspname = %s
                        ORDER BY t.typname, e.enumsortorder
                        """,
                        (schema_filter,),
                    )
                    pg_enums_map: dict[str, list[str]] = {}
                    for erow in cur.fetchall():
                        pg_enums_map.setdefault(erow["enum_name"], []).append(erow["enum_value"])

                    cur.execute(
                        """
                        SELECT
                            tc.table_name,
                            tc.constraint_name,
                            cc.check_clause
                        FROM information_schema.table_constraints tc
                        JOIN information_schema.check_constraints cc
                          ON tc.constraint_name = cc.constraint_name
                         AND tc.constraint_schema = cc.constraint_schema
                        WHERE tc.table_schema = %s
                          AND tc.constraint_type = 'CHECK'
                          AND tc.constraint_name NOT LIKE '%%_not_null'
                        """,
                        (schema_filter,),
                    )
                    checks_raw = cur.fetchall()

                else:
                    pg_enums_map = {}
                    db_name = cfg.mysql_db
                    cur.execute(
                        """
                        SELECT TABLE_NAME AS table_name
                        FROM information_schema.TABLES
                        WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE'
                        ORDER BY TABLE_NAME
                        """,
                        (db_name,),
                    )
                    table_names = [r["table_name"] for r in cur.fetchall()]

                    cur.execute(
                        """
                        SELECT
                            TABLE_NAME AS table_name,
                            COLUMN_NAME AS column_name,
                            DATA_TYPE AS data_type,
                            COLUMN_TYPE AS udt_name,
                            IS_NULLABLE AS is_nullable,
                            COLUMN_DEFAULT AS column_default,
                            CHARACTER_MAXIMUM_LENGTH AS character_maximum_length,
                            NUMERIC_PRECISION AS numeric_precision,
                            NUMERIC_SCALE AS numeric_scale,
                            ORDINAL_POSITION AS ordinal_position,
                            EXTRA AS extra_info
                        FROM information_schema.COLUMNS
                        WHERE TABLE_SCHEMA = %s
                        ORDER BY TABLE_NAME, ORDINAL_POSITION
                        """,
                        (db_name,),
                    )
                    cols_raw = cur.fetchall()

                    cur.execute(
                        """
                        SELECT
                            tc.TABLE_NAME AS table_name,
                            tc.CONSTRAINT_TYPE AS constraint_type,
                            tc.CONSTRAINT_NAME AS constraint_name,
                            kcu.COLUMN_NAME AS column_name,
                            kcu.ORDINAL_POSITION AS ordinal_position
                        FROM information_schema.TABLE_CONSTRAINTS tc
                        JOIN information_schema.KEY_COLUMN_USAGE kcu
                          ON tc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME
                         AND tc.TABLE_SCHEMA = kcu.TABLE_SCHEMA
                         AND tc.TABLE_NAME = kcu.TABLE_NAME
                        WHERE tc.TABLE_SCHEMA = %s
                          AND tc.CONSTRAINT_TYPE IN ('PRIMARY KEY', 'UNIQUE')
                        ORDER BY tc.TABLE_NAME, kcu.ORDINAL_POSITION
                        """,
                        (db_name,),
                    )
                    pk_unique_raw = cur.fetchall()

                    cur.execute(
                        """
                        SELECT
                            kcu.CONSTRAINT_NAME AS constraint_name,
                            kcu.TABLE_NAME AS source_table,
                            kcu.COLUMN_NAME AS source_column,
                            kcu.REFERENCED_TABLE_NAME AS target_table,
                            kcu.REFERENCED_COLUMN_NAME AS target_column
                        FROM information_schema.KEY_COLUMN_USAGE kcu
                        WHERE kcu.TABLE_SCHEMA = %s
                          AND kcu.REFERENCED_TABLE_NAME IS NOT NULL
                        ORDER BY kcu.TABLE_NAME, kcu.ORDINAL_POSITION
                        """,
                        (db_name,),
                    )
                    fks_raw = cur.fetchall()

                    try:
                        cur.execute(
                            """
                            SELECT
                                tc.TABLE_NAME AS table_name,
                                tc.CONSTRAINT_NAME AS constraint_name,
                                cc.CHECK_CLAUSE AS check_clause
                            FROM information_schema.TABLE_CONSTRAINTS tc
                            JOIN information_schema.CHECK_CONSTRAINTS cc
                              ON tc.CONSTRAINT_NAME = cc.CONSTRAINT_NAME
                             AND tc.CONSTRAINT_SCHEMA = cc.CONSTRAINT_SCHEMA
                            WHERE tc.TABLE_SCHEMA = %s
                              AND tc.CONSTRAINT_TYPE = 'CHECK'
                            """,
                            (db_name,),
                        )
                        checks_raw = cur.fetchall()
                    except Exception:
                        checks_raw = []

            tables: dict[str, dict[str, Any]] = {
                tname: {
                    "table_name": tname,
                    "columns": [],
                    "primary_keys": [],
                    "unique_columns": [],
                    "foreign_keys": [],
                    "check_constraints": [],
                }
                for tname in table_names
            }

            # Agrupar restricciones PRIMARY KEY y UNIQUE por nombre para distinguir simples vs compuestas
            constraints_grouped: dict[tuple[str, str, str], list[str]] = {}
            for row in pk_unique_raw:
                tname = row["table_name"]
                if tname not in tables:
                    continue
                key = (tname, row["constraint_type"], row["constraint_name"])
                if row["column_name"] not in constraints_grouped.setdefault(key, []):
                    constraints_grouped[key].append(row["column_name"])

            for (tname, ctype, _cname), col_list in constraints_grouped.items():
                if ctype == "PRIMARY KEY":
                    tables[tname]["primary_keys"] = col_list
                    if len(col_list) == 1 and col_list[0] not in tables[tname]["unique_columns"]:
                        tables[tname]["unique_columns"].append(col_list[0])
                elif ctype == "UNIQUE":
                    # Solo marcar unicidad individual si la restricción UNIQUE aplica a 1 sola columna
                    if len(col_list) == 1 and col_list[0] not in tables[tname]["unique_columns"]:
                        tables[tname]["unique_columns"].append(col_list[0])

            all_fks: list[dict[str, str]] = []
            for fk in fks_raw:
                tname = fk["source_table"]
                if tname not in tables:
                    continue
                fk_entry = {
                    "constraint_name": fk["constraint_name"],
                    "source_table": fk["source_table"],
                    "source_column": fk["source_column"],
                    "target_table": fk["target_table"],
                    "target_column": fk["target_column"],
                }
                if fk_entry not in tables[tname]["foreign_keys"]:
                    tables[tname]["foreign_keys"].append(fk_entry)
                    all_fks.append(fk_entry)

            for chk in checks_raw:
                tname = chk["table_name"]
                if tname in tables:
                    tables[tname]["check_constraints"].append(
                        {
                            "constraint_name": chk["constraint_name"],
                            "check_clause": chk["check_clause"],
                        }
                    )

            for col in cols_raw:
                tname = col["table_name"]
                if tname not in tables:
                    continue
                col_default = str(col.get("column_default") or "")
                extra_info = str(col.get("extra_info") or "").lower()
                is_identity = str(col.get("is_identity") or "").upper() == "YES"
                is_auto = (
                    "auto_increment" in extra_info
                    or "nextval(" in col_default.lower()
                    or is_identity
                )
                cname = col["column_name"]
                udt_raw = str(col.get("udt_name") or col["data_type"])
                if dialect == "postgresql" and udt_raw in pg_enums_map:
                    quoted_vals = ",".join(f"'{v}'" for v in pg_enums_map[udt_raw])
                    normalized_raw_type = f"enum({quoted_vals})"
                else:
                    normalized_raw_type = udt_raw.lower()

                tables[tname]["columns"].append(
                    {
                        "name": cname,
                        "data_type": str(col["data_type"]).lower(),
                        "raw_type": normalized_raw_type,
                        "is_nullable": str(col["is_nullable"]).upper() == "YES",
                        "default": col.get("column_default"),
                        "max_length": col.get("character_maximum_length"),
                        "numeric_precision": col.get("numeric_precision"),
                        "numeric_scale": col.get("numeric_scale"),
                        "is_auto_increment": is_auto,
                        "is_primary_key": cname in tables[tname]["primary_keys"],
                        "is_unique": cname in tables[tname]["unique_columns"],
                    }
                )

            return {
                "dialect": dialect,
                "table_count": len(tables),
                "tables": tables,
                "relationships": all_fks,
            }
        finally:
            conn.close()

    @staticmethod
    def quote_ident(dialect: str, ident: str) -> str:
        if dialect == "mysql":
            return f"`{ident.replace('`', '``')}`"
        return f'"{ident.replace(chr(34), chr(34) * 2)}"'

    @classmethod
    def truncate_table(cls, dialect: str, table_name: str) -> None:
        qtable = cls.quote_ident(dialect, table_name)
        conn = cls._open_connection(dialect, autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute(f"DELETE FROM {qtable}")
        finally:
            conn.close()

    @classmethod
    def insert_single_row(cls, dialect: str, table_name: str, row: dict[str, Any]) -> None:
        qtable = cls.quote_ident(dialect, table_name)
        cols = list(row.keys())
        qcols = ", ".join(cls.quote_ident(dialect, c) for c in cols)
        placeholders = ", ".join(["%s"] * len(cols))
        values = [row[c] for c in cols]
        sql = f"INSERT INTO {qtable} ({qcols}) VALUES ({placeholders})"

        conn = cls._open_connection(dialect, autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(sql, values)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @classmethod
    def fetch_table_rows(cls, dialect: str, table_name: str) -> list[dict[str, Any]]:
        qtable = cls.quote_ident(dialect, table_name)
        conn = cls._open_connection(dialect, autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute(f"SELECT * FROM {qtable}")
                rows = cur.fetchall()
                return normalize_rows(list(rows))
        finally:
            conn.close()
