"""Controladores HTTP/JSON de la interfaz web Django (capa de presentación MVC/MVT)."""
import json
from pathlib import Path
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from agents.orchestrator import PipelineOrchestrator, STAGE_DEFINITIONS

BASE_DIR = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = BASE_DIR / "ejemplos_sql"


@require_GET
def index(request: HttpRequest) -> HttpResponse:
    examples = []
    if EXAMPLES_DIR.exists():
        examples = sorted([p.name for p in EXAMPLES_DIR.glob("*.sql")])
    return render(
        request,
        "webapp/index.html",
        {
            "stages": STAGE_DEFINITIONS,
            "examples": examples,
        },
    )


@require_GET
def api_health(request: HttpRequest) -> JsonResponse:
    health = PipelineOrchestrator.check_infrastructure_health()
    return JsonResponse({"status": "ok", "services": health})


@require_GET
def api_examples_list(request: HttpRequest) -> JsonResponse:
    files = []
    if EXAMPLES_DIR.exists():
        for p in sorted(EXAMPLES_DIR.glob("*.sql")):
            files.append({"filename": p.name, "size_bytes": p.stat().st_size})
    return JsonResponse({"examples": files})


@require_GET
def api_example_detail(request: HttpRequest, filename: str) -> JsonResponse:
    safe_name = Path(filename).name
    target = EXAMPLES_DIR / safe_name
    if not target.exists() or target.suffix.lower() != ".sql":
        return JsonResponse({"error": "Archivo de ejemplo no encontrado."}, status=404)
    content = target.read_text(encoding="utf-8")
    return JsonResponse({"filename": safe_name, "sql_content": content})


@csrf_exempt
@require_POST
def api_start_pipeline(request: HttpRequest) -> JsonResponse:
    try:
        sql_content = ""
        filename = "script_cargado.sql"
        records_raw = None

        if request.content_type and "application/json" in request.content_type:
            body = json.loads(request.body.decode("utf-8"))
            sql_content = str(body.get("sql_content") or "").strip()
            filename = str(body.get("filename") or "script_cargado.sql").strip()
            records_raw = body.get("records_per_table")
        else:
            if "sql_file" in request.FILES:
                uploaded = request.FILES["sql_file"]
                filename = uploaded.name
                sql_content = uploaded.read().decode("utf-8", errors="replace").strip()
            else:
                sql_content = str(request.POST.get("sql_content") or "").strip()
                filename = str(request.POST.get("filename") or "script_manual.sql").strip()
            records_raw = request.POST.get("records_per_table")

        if not sql_content:
            return JsonResponse(
                {"error": "Debes cargar o pegar un script SQL antes de iniciar el flujo."},
                status=400,
            )

        try:
            records_per_table = int(records_raw)
        except (TypeError, ValueError):
            return JsonResponse(
                {"error": "La cantidad de registros por tabla debe ser un número entero válido."},
                status=400,
            )

        if records_per_table < 1 or records_per_table > 50:
            return JsonResponse(
                {"error": "Por validación de rango, indica entre 1 y 50 registros sintéticos por tabla."},
                status=400,
            )

        job_id = PipelineOrchestrator.start_job(
            sql_text=sql_content,
            records_per_table=records_per_table,
            filename=filename,
        )
        return JsonResponse({"job_id": job_id, "status": "running"})
    except Exception as exc:
        return JsonResponse({"error": f"Error al iniciar la ejecución: {exc}"}, status=500)


@require_GET
def api_job_status(request: HttpRequest, job_id: str) -> JsonResponse:
    job = PipelineOrchestrator.get_job(job_id)
    if not job:
        return JsonResponse({"error": "Ejecución no encontrada."}, status=404)
    return JsonResponse(job)


@require_GET
def api_download_corrected_sql(request: HttpRequest, job_id: str) -> HttpResponse:
    job = PipelineOrchestrator.get_job(job_id)
    if not job or "stage1" not in job.get("results", {}):
        return HttpResponse("Script corregido aún no disponible.", status=404)

    stage1 = job["results"]["stage1"]
    corrected_sql = stage1.get("corrected_sql", "")
    dialect = stage1.get("dialect", "sql")
    orig_stem = Path(job.get("filename", "script")).stem
    out_name = f"{orig_stem}_corregido_{dialect}.sql"

    response = HttpResponse(corrected_sql, content_type="application/sql; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{out_name}"'
    return response
