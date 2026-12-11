from django.urls import path
from webapp import views

urlpatterns = [
    path("", views.index, name="index"),
    path("api/health/", views.api_health, name="api_health"),
    path("api/examples/", views.api_examples_list, name="api_examples_list"),
    path("api/examples/<str:filename>/", views.api_example_detail, name="api_example_detail"),
    path("api/run/", views.api_start_pipeline, name="api_start_pipeline"),
    path("api/jobs/<str:job_id>/", views.api_job_status, name="api_job_status"),
    path("api/jobs/<str:job_id>/download-sql/", views.api_download_corrected_sql, name="api_download_sql"),
]
