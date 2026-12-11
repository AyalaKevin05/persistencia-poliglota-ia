"""Orquestador Multi-Agente con ejecución asíncrona en hilos (`threading.Thread`).

Ejecuta en secuencia las 6 etapas obligatorias sin bloquear el servidor web / interfaz,
reportando progreso porcentual, estado por fase, bitácora en tiempo real y resultados de auditoría.
"""
from datetime import datetime
import threading
import traceback
import uuid
from typing import Any

from agents.stage1_detector_fixer import Stage1DetectorFixerAgent
from agents.stage2_materializer_inspector import Stage2MaterializerInspectorAgent
from agents.stage3_synthetic_populator import Stage3SyntheticPopulatorAgent
from agents.stage4_mongo_agent import Stage4MongoAgent
from agents.stage5_cassandra_agent import Stage5CassandraAgent
from agents.stage6_neo4j_agent import Stage6Neo4jAgent
from infrastructure.cassandra_connector import CassandraConnector
from infrastructure.env_config import get_config
from infrastructure.mongo_connector import MongoConnector
from infrastructure.neo4j_connector import Neo4jConnector
from infrastructure.sql_connector import SQLConnector


STAGE_DEFINITIONS = [
    {"id": "stage1", "number": 1, "name": "1. Detección y Autocorrección SQL"},
    {"id": "stage2", "number": 2, "name": "2. Materialización e information_schema"},
    {"id": "stage3", "number": 3, "name": "3. Poblado Sintético Topológico"},
    {"id": "stage4", "number": 4, "name": "4. Migración Documental (MongoDB)"},
    {"id": "stage5", "number": 5, "name": "5. Migración Columnar (Cassandra)"},
    {"id": "stage6", "number": 6, "name": "6. Migración de Grafos (Neo4j)"},
]


class PipelineOrchestrator:
    """Gestor thread-safe de ejecuciones del flujo multi-agente de persistencia políglota."""

    _lock = threading.Lock()
    _jobs: dict[str, dict[str, Any]] = {}

    @classmethod
    def check_infrastructure_health(cls) -> dict[str, Any]:
        """Consulta en paralelo el estado en vivo de los 5 contenedores Docker y Gemini."""
        from concurrent.futures import ThreadPoolExecutor

        cfg = get_config()
        gemini_ok = bool(cfg.gemini_api_key and cfg.gemini_api_key != "tu_clave_gemini_aqui")

        with ThreadPoolExecutor(max_workers=5) as pool:
            f_pg = pool.submit(SQLConnector.ping, "postgresql")
            f_my = pool.submit(SQLConnector.ping, "mysql")
            f_mo = pool.submit(MongoConnector.ping)
            f_ca = pool.submit(CassandraConnector.ping)
            f_ne = pool.submit(Neo4jConnector.ping)

            pg_ok, pg_msg = f_pg.result()
            my_ok, my_msg = f_my.result()
            mo_ok, mo_msg = f_mo.result()
            ca_ok, ca_msg = f_ca.result()
            ne_ok, ne_msg = f_ne.result()

        return {
            "gemini": {"ok": gemini_ok, "detail": f"Modelo: {cfg.gemini_model}" if gemini_ok else "Falta GEMINI_API_KEY en .env"},
            "postgresql": {"ok": pg_ok, "detail": f"{cfg.pg_host}:{cfg.pg_port} ({pg_msg})"},
            "mysql": {"ok": my_ok, "detail": f"{cfg.mysql_host}:{cfg.mysql_port} ({my_msg})"},
            "mongodb": {"ok": mo_ok, "detail": f"{cfg.mongo_host}:{cfg.mongo_port} ({mo_msg})"},
            "cassandra": {"ok": ca_ok, "detail": f"{cfg.cassandra_host}:{cfg.cassandra_port} ({ca_msg})"},
            "neo4j": {"ok": ne_ok, "detail": f"{cfg.neo4j_uri} ({ne_msg})"},
        }

    @classmethod
    def start_job(cls, sql_text: str, records_per_table: int, filename: str = "script.sql") -> str:
        job_id = uuid.uuid4().hex[:12]
        stages_init = {
            s["id"]: {"number": s["number"], "name": s["name"], "status": "pending"}
            for s in STAGE_DEFINITIONS
        }
        job_state: dict[str, Any] = {
            "job_id": job_id,
            "filename": filename,
            "records_per_table": records_per_table,
            "status": "running",  # running | completed | failed
            "progress_pct": 2,
            "current_stage": "stage1",
            "stages": stages_init,
            "logs": [],
            "results": {},
            "error": None,
            "started_at": datetime.now().strftime("%H:%M:%S"),
            "finished_at": None,
        }

        with cls._lock:
            cls._jobs[job_id] = job_state

        worker = threading.Thread(
            target=cls._run_pipeline_thread,
            args=(job_id, sql_text, records_per_table),
            daemon=True,
        )
        worker.start()
        return job_id

    @classmethod
    def get_job(cls, job_id: str) -> dict[str, Any] | None:
        with cls._lock:
            job = cls._jobs.get(job_id)
            if not job:
                return None
            return {
                "job_id": job["job_id"],
                "filename": job["filename"],
                "records_per_table": job["records_per_table"],
                "status": job["status"],
                "progress_pct": job["progress_pct"],
                "current_stage": job["current_stage"],
                "stages": dict(job["stages"]),
                "logs": list(job["logs"]),
                "results": job["results"] if job["status"] in ("completed", "failed") else job["results"],
                "error": job["error"],
                "started_at": job["started_at"],
                "finished_at": job["finished_at"],
            }

    @classmethod
    def _emit_log(cls, job_id: str, stage_id: str, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        with cls._lock:
            job = cls._jobs.get(job_id)
            if job:
                job["logs"].append({"time": ts, "stage": stage_id, "message": message})

    @classmethod
    def _set_stage_state(cls, job_id: str, stage_id: str, status: str, progress: int) -> None:
        with cls._lock:
            job = cls._jobs.get(job_id)
            if job:
                job["current_stage"] = stage_id
                job["progress_pct"] = progress
                if stage_id in job["stages"]:
                    job["stages"][stage_id]["status"] = status

    @classmethod
    def _store_stage_result(cls, job_id: str, key: str, payload: Any) -> None:
        with cls._lock:
            job = cls._jobs.get(job_id)
            if job:
                job["results"][key] = payload

    @classmethod
    def _run_pipeline_thread(cls, job_id: str, sql_text: str, records_per_table: int) -> None:
        emit = lambda stg, msg: cls._emit_log(job_id, stg, msg)
        current_stage = "stage1"
        try:
            # --- ETAPA 1 ---
            current_stage = "stage1"
            cls._set_stage_state(job_id, "stage1", "running", 8)
            res1 = Stage1DetectorFixerAgent().run(original_sql=sql_text, emit=emit)
            cls._store_stage_result(job_id, "stage1", res1)
            cls._set_stage_state(job_id, "stage1", "completed", 22)

            dialect = res1["dialect"]
            corrected_sql = res1["corrected_sql"]

            # --- ETAPA 2 ---
            current_stage = "stage2"
            cls._set_stage_state(job_id, "stage2", "running", 28)
            res2 = Stage2MaterializerInspectorAgent().run(
                dialect=dialect,
                corrected_sql=corrected_sql,
                emit=emit,
            )
            cls._store_stage_result(job_id, "stage2", res2)
            cls._set_stage_state(job_id, "stage2", "completed", 38)

            schema_info = res2["schema"]
            mat_info = res2["materialization"]

            # --- ETAPA 3 ---
            current_stage = "stage3"
            cls._set_stage_state(job_id, "stage3", "running", 44)
            res3 = Stage3SyntheticPopulatorAgent().run(
                dialect=dialect,
                schema_info=schema_info,
                records_per_table=records_per_table,
                emit=emit,
                deferred_calls=mat_info.get("deferred_calls", []),
                deferred_queries=mat_info.get("deferred_queries", []),
            )
            cls._store_stage_result(job_id, "stage3", res3)
            cls._set_stage_state(job_id, "stage3", "completed", 58)

            data_by_table = res3["data_by_table"]
            effective_selects = res3.get("effective_select_queries", [])

            # --- ETAPA 4 (MongoDB) ---
            current_stage = "stage4"
            cls._set_stage_state(job_id, "stage4", "running", 64)
            res4 = Stage4MongoAgent().run(
                schema_info=schema_info,
                data_by_table=data_by_table,
                emit=emit,
                sql_queries=effective_selects,
            )
            cls._store_stage_result(job_id, "stage4", res4)
            cls._set_stage_state(job_id, "stage4", "completed", 74)

            # --- ETAPA 5 (Cassandra) ---
            current_stage = "stage5"
            cls._set_stage_state(job_id, "stage5", "running", 80)
            res5 = Stage5CassandraAgent().run(
                schema_info=schema_info,
                data_by_table=data_by_table,
                emit=emit,
                sql_queries=effective_selects,
            )
            cls._store_stage_result(job_id, "stage5", res5)
            cls._set_stage_state(job_id, "stage5", "completed", 90)

            # --- ETAPA 6 (Neo4j) ---
            current_stage = "stage6"
            cls._set_stage_state(job_id, "stage6", "running", 94)
            res6 = Stage6Neo4jAgent().run(
                schema_info=schema_info,
                data_by_table=data_by_table,
                emit=emit,
                sql_queries=effective_selects,
            )
            cls._store_stage_result(job_id, "stage6", res6)
            cls._set_stage_state(job_id, "stage6", "completed", 100)

            emit("system", "Flujo multi-agente de persistencia políglota finalizado con éxito en los 4 motores destino.")
            with cls._lock:
                job = cls._jobs[job_id]
                job["status"] = "completed"
                job["finished_at"] = datetime.now().strftime("%H:%M:%S")

        except Exception as exc:
            err_msg = str(exc)
            cls._emit_log(job_id, current_stage, f"ERROR: {err_msg}")
            with cls._lock:
                job = cls._jobs[job_id]
                job["status"] = "failed"
                job["error"] = err_msg
                job["traceback"] = traceback.format_exc()
                job["finished_at"] = datetime.now().strftime("%H:%M:%S")
                if current_stage in job["stages"]:
                    job["stages"][current_stage]["status"] = "failed"
