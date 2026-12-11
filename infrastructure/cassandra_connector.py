"""Conector para Apache Cassandra en Docker.

Soporta conexión nativa mediante `cassandra-driver` (compatible con Python 3.12 vía `pyasyncore`)
y respaldo automático mediante `docker exec -i <container> cqlsh`, tal como permite la guía.
"""
import json
import subprocess
from typing import Any

from infrastructure.env_config import get_config
from infrastructure.serializers import normalize_value


class CassandraConnector:
    """Adaptador para ejecución de DDL/DML CQL y consulta de verificación en Cassandra."""

    @staticmethod
    def _open_driver_session():
        cfg = get_config()
        from cassandra.cluster import Cluster

        cluster = Cluster([cfg.cassandra_host], port=cfg.cassandra_port, connect_timeout=8)
        session = cluster.connect()
        return cluster, session

    @classmethod
    def ping(cls) -> tuple[bool, str]:
        try:
            cluster, session = cls._open_driver_session()
            try:
                session.execute("SELECT release_version FROM system.local")
                return True, "Conectado (driver CQL)"
            finally:
                cluster.shutdown()
        except Exception as driver_exc:
            # Respaldo por cqlsh dentro del contenedor Docker
            cfg = get_config()
            try:
                res = subprocess.run(
                    ["docker", "exec", cfg.cassandra_container, "cqlsh", "-e", "DESCRIBE KEYSPACES;"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if res.returncode == 0:
                    return True, "Conectado (cqlsh Docker)"
                return False, (res.stderr or str(driver_exc)).strip()
            except Exception:
                return False, str(driver_exc)

    @classmethod
    def execute_migration(
        cls,
        table_ddls: list[str],
        inserts_by_table: dict[str, list[str]],
    ) -> dict[str, Any]:
        """Recrea el KEYSPACE, crea las tablas CQL orientadas a consultas e inserta los registros."""
        cfg = get_config()
        ks = cfg.cassandra_keyspace
        drop_ks = f"DROP KEYSPACE IF EXISTS {ks};"
        create_ks = (
            f"CREATE KEYSPACE {ks} WITH replication = "
            f"{{'class': 'SimpleStrategy', 'replication_factor': 1}};"
        )

        # Intentar primero con cassandra-driver nativo (más rápido y con lectura directa de filas)
        try:
            cluster, session = cls._open_driver_session()
            try:
                session.execute(drop_ks)
                session.execute(create_ks)
                session.set_keyspace(ks)

                for ddl in table_ddls:
                    stmt = ddl.strip().rstrip(";")
                    if stmt:
                        session.execute(stmt)

                total_rows = 0
                for tname, cql_inserts in inserts_by_table.items():
                    for ins in cql_inserts:
                        stmt = ins.strip().rstrip(";")
                        if stmt:
                            session.execute(stmt)

                tables_summary: dict[str, Any] = {}
                for tname in inserts_by_table.keys():
                    cnt_row = session.execute(f"SELECT COUNT(*) FROM {tname}").one()
                    cnt = int(cnt_row[0]) if cnt_row is not None else 0
                    sample_rs = session.execute(f"SELECT * FROM {tname} LIMIT 3")
                    cols = sample_rs.column_names
                    samples = []
                    for r in sample_rs:
                        samples.append({col: normalize_value(getattr(r, col)) for col in cols})
                    tables_summary[tname] = {
                        "count": cnt,
                        "sample_rows": samples,
                    }
                    total_rows += cnt

                return {
                    "keyspace": ks,
                    "method": "cassandra-driver",
                    "table_count": len(tables_summary),
                    "total_rows": total_rows,
                    "tables": tables_summary,
                }
            finally:
                cluster.shutdown()
        except Exception as driver_exc:
            # Respaldo automático vía `docker exec -i <container> cqlsh`
            script_lines = [drop_ks, create_ks, f"USE {ks};"]
            for ddl in table_ddls:
                stmt = ddl.strip().rstrip(";") + ";"
                script_lines.append(stmt)
            for cql_inserts in inserts_by_table.values():
                for ins in cql_inserts:
                    stmt = ins.strip().rstrip(";") + ";"
                    script_lines.append(stmt)

            full_cql = "\n".join(script_lines)
            proc = subprocess.run(
                ["docker", "exec", "-i", cfg.cassandra_container, "cqlsh"],
                input=full_cql,
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Fallo en Cassandra (driver: {driver_exc} | cqlsh: {proc.stderr.strip()})"
                ) from driver_exc

            tables_summary = {}
            total_rows = 0
            for tname, rows_in in inserts_by_table.items():
                cnt_proc = subprocess.run(
                    [
                        "docker",
                        "exec",
                        cfg.cassandra_container,
                        "cqlsh",
                        "-k",
                        ks,
                        "-e",
                        f"SELECT JSON * FROM {tname} LIMIT 3;",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                samples = []
                for line in cnt_proc.stdout.splitlines():
                    s = line.strip()
                    if s.startswith("{") and s.endswith("}"):
                        try:
                            samples.append(json.loads(s))
                        except Exception:
                            pass
                tables_summary[tname] = {
                    "count": len(rows_in),
                    "sample_rows": samples,
                }
                total_rows += len(rows_in)

            return {
                "keyspace": ks,
                "method": "cqlsh-docker",
                "table_count": len(tables_summary),
                "total_rows": total_rows,
                "tables": tables_summary,
            }

    @classmethod
    def execute_equivalent_queries(cls, queries_spec: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Ejecuta sentencias SELECT CQL equivalentes sobre Cassandra y retorna filas reales."""
        cfg = get_config()
        ks = cfg.cassandra_keyspace
        results: list[dict[str, Any]] = []

        try:
            cluster, session = cls._open_driver_session()
            try:
                session.set_keyspace(ks)
                for item in queries_spec:
                    cql_q = str(item.get("cql") or "").strip().rstrip(";")
                    try:
                        rs = session.execute(cql_q)
                        cols = rs.column_names
                        rows = [{col: normalize_value(getattr(r, col)) for col in cols} for r in rs]
                        results.append(
                            {
                                "sql_original": str(item.get("sql_original") or ""),
                                "cql_query": cql_q + ";",
                                "results": rows[:15],
                                "error": None,
                            }
                        )
                    except Exception as q_exc:
                        results.append(
                            {
                                "sql_original": str(item.get("sql_original") or ""),
                                "cql_query": cql_q + ";",
                                "results": [],
                                "error": str(q_exc),
                            }
                        )
                return results
            finally:
                cluster.shutdown()
        except Exception:
            for item in queries_spec:
                cql_q = str(item.get("cql") or "").strip().rstrip(";") + ";"
                try:
                    proc = subprocess.run(
                        ["docker", "exec", cfg.cassandra_container, "cqlsh", "-k", ks, "-e", cql_q],
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    if proc.returncode == 0:
                        results.append(
                            {
                                "sql_original": str(item.get("sql_original") or ""),
                                "cql_query": cql_q,
                                "results": proc.stdout.strip(),
                                "error": None,
                            }
                        )
                    else:
                        results.append(
                            {
                                "sql_original": str(item.get("sql_original") or ""),
                                "cql_query": cql_q,
                                "results": [],
                                "error": proc.stderr.strip(),
                            }
                        )
                except Exception as exc:
                    results.append(
                        {
                            "sql_original": str(item.get("sql_original") or ""),
                            "cql_query": cql_q,
                            "results": [],
                            "error": str(exc),
                        }
                    )
            return results
