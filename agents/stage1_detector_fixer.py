"""Etapa 1: Agente de Detección Estricta de Dialecto, Validación Estática/Real y Autocorrección SQL.

Cumple:
1. Limpieza léxica de comentarios (`--`, `#`, `/* */`) y literales de texto (`'...'`) antes de evaluar patrones.
2. Evaluación de patrones ponderados para MySQL y PostgreSQL con desglose de puntaje.
3. Validación estática de sintaxis mediante `sqlglot`.
4. Prueba de ejecución real contra el contenedor Docker dentro de una transacción con `ROLLBACK`.
5. Ciclo iterativo de autocorrección con Gemini hasta alcanzar validación 100% limpia.
"""
import re
from typing import Any, Callable

import sqlglot
from sqlglot.errors import SqlglotError

from infrastructure.gemini_client import GeminiClient
from infrastructure.sql_connector import SQLConnector


class Stage1DetectorFixerAgent:
    """Agente responsable de la Etapa 1 del flujo multi-agente."""

    MAX_FIX_ATTEMPTS = 5

    # Patrones ponderados evaluados únicamente sobre código SQL limpio (sin comentarios ni literales)
    MYSQL_PATTERNS: list[tuple[str, str, int]] = [
        ("Identificadores con backticks (`tabla`)", r"`[a-zA-Z_][a-zA-Z0-9_$]*`", 5),
        ("Cláusula AUTO_INCREMENT", r"\bAUTO_INCREMENT\b", 6),
        ("Motor de almacenamiento ENGINE=InnoDB/MyISAM", r"\bENGINE\s*=\s*(?:InnoDB|MyISAM|MEMORY)\b", 6),
        ("Directiva DELIMITER (procedimientos MySQL)", r"\bDELIMITER\s+\S+", 5),
        ("Cláusula ON DUPLICATE KEY UPDATE", r"\bON\s+DUPLICATE\s+KEY\s+UPDATE\b", 5),
        ("Comandos SHOW TABLES/DATABASES/COLUMNS", r"\bSHOW\s+(?:FULL\s+)?(?:TABLES|DATABASES|COLUMNS|CREATE\s+TABLE)\b", 5),
        ("Modificador UNSIGNED / ZEROFILL", r"\b(?:UNSIGNED|ZEROFILL)\b", 5),
        ("Tipos enteros/texto propios de MySQL (TINYINT/MEDIUMINT/LONGTEXT)", r"\b(?:TINYINT|MEDIUMINT|LONGTEXT|MEDIUMTEXT|TINYTEXT)\b", 4),
        ("Tipo DATETIME nativo de MySQL", r"\bDATETIME(?:\s*\(\d+\))?\b", 3),
        ("Tipo ENUM(...) o SET(...) en columna", r"\b(?:ENUM|SET)\s*\(", 4),
        ("Trigger temporal ON UPDATE CURRENT_TIMESTAMP", r"\bON\s+UPDATE\s+CURRENT_TIMESTAMP\b", 5),
        ("Configuración CHARSET / COLLATE utf8mb4", r"\b(?:DEFAULT\s+CHARSET|CHARSET\s*=|CHARACTER\s+SET\s+\w+|COLLATE\s*=?\s*utf8)", 5),
        ("Funciones MySQL (IFNULL / GROUP_CONCAT / DATE_FORMAT / LAST_INSERT_ID)", r"\b(?:IFNULL|GROUP_CONCAT|DATE_FORMAT|LAST_INSERT_ID)\s*\(", 3),
        ("Paginación MySQL LIMIT offset, count", r"\bLIMIT\s+\d+\s*,\s*\d+\b", 3),
        ("Sentencia USE <base_datos>", r"(?:^|;)\s*USE\s+[`a-zA-Z_]", 2),
    ]

    POSTGRES_PATTERNS: list[tuple[str, str, int]] = [
        ("Secuencias SERIAL / BIGSERIAL / SMALLSERIAL", r"\b(?:BIGSERIAL|SMALLSERIAL|SERIAL)\b", 6),
        ("Bloques dollar-quoted $$...$$ (procedimientos PG)", r"\$[a-zA-Z_]*\$.*?\$[a-zA-Z_]*\$", 5),
        ("Rutinas LANGUAGE plpgsql", r"\bLANGUAGE\s+plpgsql\b", 5),
        ("Cláusula ON CONFLICT", r"\bON\s+CONFLICT\b", 5),
        ("Identidad estándar GENERATED ... AS IDENTITY", r"\bGENERATED\s+(?:ALWAYS|BY\s+DEFAULT)\s+AS\s+IDENTITY\b", 4),
        ("Tipos temporales TIMESTAMPTZ / WITH TIME ZONE", r"\b(?:TIMESTAMPTZ|TIMESTAMP\s+WITH(?:OUT)?\s+TIME\s+ZONE)\b", 5),
        ("Tipos nativos PostgreSQL (JSONB / BYTEA / UUID / MONEY)", r"\b(?:JSONB|BYTEA|UUID|TSVECTOR|INET|CIDR)\b", 5),
        ("Declaración CREATE TYPE ... AS ENUM", r"\bCREATE\s+TYPE\s+\S+\s+AS\s+ENUM\b", 6),
        ("Operador de casteo PostgreSQL (::tipo)", r"::[a-zA-Z_][a-zA-Z0-9_\[\]]*", 5),
        ("Arreglos nativos (tipo[] o ARRAY)", r"(?:[a-zA-Z0-9_]\s*\[\s*\]|\bARRAY\s*\[)", 4),
        ("Operador ILIKE insensible a mayúsculas", r"\bILIKE\b", 5),
        ("Extensiones o funciones PG (CREATE EXTENSION / STRING_AGG / ARRAY_AGG / DATE_TRUNC)", r"\b(?:CREATE\s+EXTENSION|gen_random_uuid\s*\(|uuid_generate_v4\s*\(|STRING_AGG\s*\(|ARRAY_AGG\s*\(|DATE_TRUNC\s*\()", 5),
        ("Cláusula RETURNING", r"\bRETURNING\b", 4),
        ("Esquema public / search_path / meta-comando \\c", r"(?:\bSET\s+search_path\b|\bpublic\.[a-zA-Z_]|\bREFERENCES\s+public\.|\\c\s+\w+)", 4),
    ]

    @staticmethod
    def clean_comments_and_literals(sql_text: str) -> str:
        """Elimina comentarios (`--`, `#`, `/* */`) y vacía literales de cadena (`'...'`, `$$...$$`).

        Conserva backticks (`` ` ``) e identificadores entre comillas dobles (`"`) porque forman
        parte de la sintaxis estructural del motor y no son literales de texto arbitrarios.
        """
        out: list[str] = []
        i = 0
        n = len(sql_text)

        while i < n:
            ch = sql_text[i]
            nxt = sql_text[i + 1] if i + 1 < n else ""

            # Comentario de línea --
            if ch == "-" and nxt == "-":
                end = sql_text.find("\n", i + 2)
                if end == -1:
                    break
                out.append("\n")
                i = end + 1
                continue

            # Comentario de línea #
            if ch == "#":
                end = sql_text.find("\n", i + 1)
                if end == -1:
                    break
                out.append("\n")
                i = end + 1
                continue

            # Comentario de bloque /* ... */
            if ch == "/" and nxt == "*":
                end = sql_text.find("*/", i + 2)
                if end == -1:
                    break
                out.append(" ")
                i = end + 2
                continue

            # Literal dollar-quoted en PostgreSQL $$...$$ o $tag$...$tag$
            if ch == "$":
                m_tag = re.match(r"^\$[a-zA-Z_][a-zA-Z0-9_]*\$|^\$\$", sql_text[i:])
                if m_tag:
                    tag = m_tag.group(0)
                    end = sql_text.find(tag, i + len(tag))
                    out.append(f"{tag} {tag}")
                    if end == -1:
                        break
                    i = end + len(tag)
                    continue

            # Literal de texto entre comillas simples '...'
            if ch == "'":
                out.append("''")
                i += 1
                while i < n:
                    if sql_text[i] == "'" and i + 1 < n and sql_text[i + 1] == "'":
                        i += 2
                        continue
                    if sql_text[i] == "\\" and i + 1 < n:
                        i += 2
                        continue
                    if sql_text[i] == "'":
                        i += 1
                        break
                    i += 1
                continue

            out.append(ch)
            i += 1

        return "".join(out)

    @classmethod
    def detect_dialect(cls, sql_text: str) -> dict[str, Any]:
        """Evalúa patrones ponderados sobre el SQL limpio y determina si es MySQL o PostgreSQL."""
        cleaned_sql = cls.clean_comments_and_literals(sql_text)

        mysql_score = 0
        pg_score = 0
        matched_patterns: list[dict[str, Any]] = []

        for label, pattern, weight in cls.MYSQL_PATTERNS:
            matches = re.findall(pattern, cleaned_sql, flags=re.IGNORECASE | re.MULTILINE)
            if matches:
                occurrences = len(matches)
                # Puntaje base por presencia + bonificación acotada por repetición
                pts = weight + min(occurrences - 1, 3)
                mysql_score += pts
                matched_patterns.append(
                    {
                        "engine": "mysql",
                        "pattern": label,
                        "weight": weight,
                        "occurrences": occurrences,
                        "points": pts,
                        "samples": list(dict.fromkeys(m.strip() for m in matches[:3])),
                    }
                )

        for label, pattern, weight in cls.POSTGRES_PATTERNS:
            matches = re.findall(pattern, cleaned_sql, flags=re.IGNORECASE | re.MULTILINE)
            if matches:
                occurrences = len(matches)
                pts = weight + min(occurrences - 1, 3)
                pg_score += pts
                matched_patterns.append(
                    {
                        "engine": "postgresql",
                        "pattern": label,
                        "weight": weight,
                        "occurrences": occurrences,
                        "points": pts,
                        "samples": list(dict.fromkeys(m.strip() for m in matches[:3])),
                    }
                )

        # Desempate estático con sqlglot si el script usa únicamente SQL ANSI estándar
        tie_breaker_note = None
        if mysql_score == pg_score:
            pg_ok = cls._quick_sqlglot_parse_ok(cleaned_sql, "postgres")
            my_ok = cls._quick_sqlglot_parse_ok(cleaned_sql, "mysql")
            if pg_ok and not my_ok:
                pg_score += 2
                tie_breaker_note = "Desempate por gramática sqlglot favorable a PostgreSQL."
            elif my_ok and not pg_ok:
                mysql_score += 2
                tie_breaker_note = "Desempate por gramática sqlglot favorable a MySQL."
            else:
                pg_score += 1
                tie_breaker_note = "SQL ANSI neutro: asignado a PostgreSQL por defecto."

        detected = "mysql" if mysql_score > pg_score else "postgresql"
        total_pts = max(mysql_score + pg_score, 1)
        winner_pts = mysql_score if detected == "mysql" else pg_score
        confidence = round((winner_pts / total_pts) * 100, 1)

        return {
            "detected_dialect": detected,
            "display_name": "MySQL" if detected == "mysql" else "PostgreSQL",
            "mysql_score": mysql_score,
            "postgresql_score": pg_score,
            "confidence_pct": confidence,
            "matched_patterns": matched_patterns,
            "tie_breaker_note": tie_breaker_note,
            "cleaned_preview": cleaned_sql[:600],
        }

    @staticmethod
    def _quick_sqlglot_parse_ok(sql_text: str, sg_dialect: str) -> bool:
        try:
            stmts, _ = SQLConnector.split_statements(sql_text)
            for s in stmts:
                sqlglot.parse_one(s, read=sg_dialect)
            return True
        except Exception:
            return False

    @staticmethod
    def validate_static_sqlglot(dialect: str, sql_text: str) -> dict[str, Any]:
        """Valida estáticamente cada sentencia SQL con `sqlglot`."""
        sg_dialect = "mysql" if dialect == "mysql" else "postgres"
        statements, skipped = SQLConnector.split_statements(sql_text)
        if not statements:
            return {
                "valid": False,
                "statement_count": 0,
                "errors": ["No se encontraron sentencias SQL válidas en el archivo."],
            }

        errors: list[str] = []
        for idx, stmt in enumerate(statements, start=1):
            # Las extensiones, procedimientos almacenados, funciones, triggers y CALL se validan en el motor Docker
            if (
                re.match(r"^\s*CREATE\s+EXTENSION\b", stmt, flags=re.IGNORECASE)
                or SQLConnector.is_routine_ddl(stmt)
                or SQLConnector.is_call_statement(stmt)
            ):
                continue
            try:
                parsed = sqlglot.parse(stmt, read=sg_dialect, error_level=sqlglot.ErrorLevel.RAISE)
                if not parsed or all(p is None for p in parsed):
                    errors.append(f"Sentencia #{idx}: resultado vacío al analizar sintaxis.")
                else:
                    for p in parsed:
                        if isinstance(p, sqlglot.exp.Command) and re.match(
                            r"^\s*(CREATE\s+(?:TEMPORARY\s+)?TABLE|ALTER\s+TABLE|INSERT\s+INTO|SELECT\b|UPDATE\b|DELETE\s+FROM)\b",
                            stmt,
                            flags=re.IGNORECASE,
                        ):
                            errors.append(
                                f"Sentencia #{idx}: sintaxis DDL/DML inválida detectada por sqlglot "
                                f"(`{stmt[:80].strip()}...`)."
                            )
            except SqlglotError as exc:
                errors.append(f"Sentencia #{idx}: {exc}")
            except Exception as exc:
                errors.append(f"Sentencia #{idx}: {exc}")

        return {
            "valid": len(errors) == 0,
            "statement_count": len(statements),
            "errors": errors,
            "skipped_notices": skipped,
        }

    def run(
        self,
        original_sql: str,
        emit: Callable[[str, str], None],
    ) -> dict[str, Any]:
        """Ejecuta detección, validación estática (`sqlglot`), validación Docker (`ROLLBACK`) y reparación IA."""
        emit("stage1", "Limpiando comentarios y literales de texto para detección estricta de dialecto...")
        detection = self.detect_dialect(original_sql)
        dialect = detection["detected_dialect"]
        display_engine = detection["display_name"]

        emit(
            "stage1",
            f"Dialecto detectado: {display_engine} "
            f"(Puntaje MySQL={detection['mysql_score']} vs PostgreSQL={detection['postgresql_score']}, "
            f"confianza {detection['confidence_pct']}%).",
        )

        current_sql = original_sql.strip()
        iterations: list[dict[str, Any]] = []
        was_modified = False
        gemini: GeminiClient | None = None

        for attempt in range(1, self.MAX_FIX_ATTEMPTS + 1):
            emit("stage1", f"[Intento {attempt}/{self.MAX_FIX_ATTEMPTS}] Validando sintaxis estática con sqlglot ({display_engine})...")
            static_res = self.validate_static_sqlglot(dialect, current_sql)

            db_res: dict[str, Any] = {"valid": False, "error": "No ejecutado aún"}
            if static_res["valid"]:
                emit("stage1", f"[Intento {attempt}] Sintaxis sqlglot OK. Probando ejecución real en contenedor Docker ({display_engine}) con ROLLBACK...")
            else:
                emit("stage1", f"[Intento {attempt}] sqlglot detectó {len(static_res['errors'])} error(es). Verificando también contra motor Docker con ROLLBACK...")

            # Siempre probamos contra Docker con ROLLBACK para capturar errores semánticos reales
            # (tipos incompatibles en FK, orden incorrecto de tablas, columnas inexistentes, etc.)
            db_res = SQLConnector.validate_with_rollback(dialect, current_sql)

            if static_res["valid"] and db_res["valid"]:
                emit(
                    "stage1",
                    f"Validación completada con éxito en {display_engine} (sqlglot + ejecución Docker revertida con ROLLBACK).",
                )
                iterations.append(
                    {
                        "attempt": attempt,
                        "static_valid": True,
                        "static_errors": [],
                        "docker_rollback_valid": True,
                        "docker_error": None,
                        "action": "Validación limpia confirmada con ROLLBACK.",
                    }
                )
                return {
                    "detection": detection,
                    "dialect": dialect,
                    "original_sql": original_sql,
                    "corrected_sql": current_sql,
                    "was_modified": was_modified,
                    "attempts_used": attempt,
                    "iterations": iterations,
                    "skipped_notices": db_res.get("skipped_notices", []),
                }

            # Registrar fallo y solicitar autocorrección a Gemini
            err_details = []
            if not static_res["valid"]:
                err_details.append("Errores estáticos (sqlglot):\n- " + "\n- ".join(static_res["errors"]))
            if not db_res["valid"]:
                err_details.append(
                    f"Error real en motor Docker ({display_engine}) durante transacción de prueba:\n"
                    f"Mensaje: {db_res.get('error')}\n"
                    f"Sentencia fallida: {db_res.get('failed_statement')}"
                )
            combined_error = "\n\n".join(err_details)

            iterations.append(
                {
                    "attempt": attempt,
                    "static_valid": static_res["valid"],
                    "static_errors": static_res["errors"],
                    "docker_rollback_valid": db_res["valid"],
                    "docker_error": db_res.get("error"),
                    "failed_statement": db_res.get("failed_statement"),
                    "action": "Enviado al agente Gemini para reparación autónoma.",
                }
            )

            if attempt == self.MAX_FIX_ATTEMPTS:
                raise RuntimeError(
                    f"No se logró validar el script SQL tras {self.MAX_FIX_ATTEMPTS} intentos de autocorrección.\n"
                    f"Último error:\n{combined_error}"
                )

            emit("stage1", f"[Intento {attempt}] Errores detectados. Invocando agente Gemini para corregir el script {display_engine}...")
            if gemini is None:
                gemini = GeminiClient()

            current_sql = self._ask_gemini_to_fix_sql(
                gemini=gemini,
                dialect=dialect,
                display_engine=display_engine,
                broken_sql=current_sql,
                error_report=combined_error,
            )
            was_modified = True

        raise RuntimeError("Flujo inesperado en Etapa 1.")

    @staticmethod
    def _ask_gemini_to_fix_sql(
        gemini: GeminiClient,
        dialect: str,
        display_engine: str,
        broken_sql: str,
        error_report: str,
    ) -> str:
        system_instruction = (
            f"Eres un Arquitecto DBA experto en {display_engine}. "
            "Tu única misión es corregir errores de sintaxis, tipos de datos, orden de creación de tablas "
            "y restricciones semánticas (PRIMARY KEY, FOREIGN KEY, CHECK, UNIQUE) en scripts SQL."
        )
        prompt = f"""Corrige el siguiente script SQL para que sea 100% válido y ejecutable en **{display_engine}** (`{dialect}`).

REGLAS ESTRICTAS:
1. Conserva TODAS las tablas del dominio, sus columnas, relaciones (PRIMARY KEY y FOREIGN KEY), así como TODOS los procedimientos almacenados (`CREATE PROCEDURE` / `FUNCTION` / `TRIGGER`), llamadas `CALL` y consultas `SELECT` presentes en el script.
2. Si una tabla hija referencia con FOREIGN KEY a una tabla padre que aparece después en el script, reordena las sentencias `CREATE TABLE` para que las tablas padre se creen primero.
3. Si una llave foránea referencia una columna con tipo de dato incompatible (por ejemplo `INT` vs `INT UNSIGNED` o `VARCHAR` vs `INT`) o nombre ligeramente mal escrito respecto a la PK de la tabla padre, corrígelo para garantizar integridad referencial exacta.
4. Si es MySQL y hay procedimientos almacenados o triggers, envuélvelos con `DELIMITER //` antes del `CREATE` y `DELIMITER ;` al finalizar. Si es PostgreSQL, usa bloques `$$ ... $$` con `LANGUAGE plpgsql`.
5. No incluyas comandos `CREATE DATABASE`, `DROP DATABASE` ni `USE`, ya que el script se ejecutará dentro de una base de datos sandbox dedicada.
6. Devuelve ÚNICAMENTE el código SQL corregido, sin explicaciones fuera de comentarios SQL.

REPORTE DE ERRORES DETECTADOS:
{error_report}

SCRIPT SQL A CORREGIR:
```sql
{broken_sql}
```
"""
        raw_response = gemini.generate_text(prompt=prompt, system_instruction=system_instruction, temperature=0.05)
        return gemini.strip_sql_fences(raw_response)
