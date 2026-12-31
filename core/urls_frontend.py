from django.urls import path, re_path
from django.http import FileResponse, Http404
from django.conf import settings
import os

BASE_FRONTEND = os.path.join(settings.BASE_DIR, "frontend")
BASE_STATIC   = os.path.join(settings.BASE_DIR, "core", "static")


def serve_frontend(request, path=""):
    if not path:
        filepath = os.path.join(BASE_FRONTEND, "index.html")
    else:
        filepath = os.path.join(BASE_FRONTEND, path)

    real = os.path.realpath(filepath)
    if not real.startswith(os.path.realpath(BASE_FRONTEND)):
        raise Http404

    if not os.path.isfile(filepath):
        filepath = os.path.join(BASE_FRONTEND, "index.html")

    ext = os.path.splitext(filepath)[1]
    content_types = {
        ".html": "text/html; charset=utf-8",
        ".js":   "application/javascript",
        ".css":  "text/css",
        ".ico":  "image/x-icon",
        ".png":  "image/png",
        ".svg":  "image/svg+xml",
    }
    ct = content_types.get(ext, "application/octet-stream")
    return FileResponse(open(filepath, "rb"), content_type=ct)


def download_template(request):
    """Serve o template Excel de cadastro em massa para download."""
    filepath = os.path.join(BASE_STATIC, "template_cadastro_biomassa.xlsx")
    if not os.path.isfile(filepath):
        raise Http404("Template não encontrado")
    response = FileResponse(
        open(filepath, "rb"),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        filename="template_cadastro_biomassa.xlsx",
    )
    return response


urlpatterns = [
    path("download/template-cadastro",  download_template),
    path("",                            serve_frontend, {"path": ""}),
    re_path(r"^frontend/(?P<path>.*)$", serve_frontend),
]
