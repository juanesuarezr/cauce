from core.api import urls
from core.identity import PUBLIC
from django.conf import settings
from django.http import FileResponse, HttpResponse, JsonResponse
from django.urls import include, path, re_path
from drf_spectacular.views import SpectacularAPIView
from modules.compliance import api as _compliance  # noqa: F401 - importing registers resources and commands
from modules.files import api as _files  # noqa: F401
from modules.finance import api as _finance  # noqa: F401
from modules.inventory import api as _inventory  # noqa: F401
from modules.lab import api as _lab  # noqa: F401
from modules.ledger import api as _ledger  # noqa: F401
from modules.payroll import api as _payroll  # noqa: F401
from modules.projects import api as _projects  # noqa: F401
from modules.work import api as _work  # noqa: F401
from modules.work import mcp


def ready(request):
    return JsonResponse({"ready": True, "version": settings.VERSION})


def api_missing(request, rest=""):
    return JsonResponse(
        {
            "code": "not_found",
            "message": "Esa dirección no existe.",
            "field_errors": {},
            "next_action": "",
            "correlation_id": "",
            "retryable": False,
        },
        status=404,
    )


def page(request, rest=""):
    """The single page application answers every other path, so internal links can be shared and reloaded."""
    index = settings.WEB_DIST / "index.html"
    if not index.exists():
        return HttpResponse(
            "Falta compilar la interfaz: npm --prefix apps/web run build",
            status=503,
            content_type="text/plain; charset=utf-8",
        )
    out = FileResponse(index.open("rb"), content_type="text/html; charset=utf-8")
    out["Cache-Control"] = "no-cache"
    return out


urlpatterns = [
    path("api/v1/ready", ready),
    path("api/v1/schema", SpectacularAPIView.as_view()),
    path("api/v1/", include([*PUBLIC, *_work.PUBLIC, *urls()])),
    re_path(r"^api/(?P<rest>.*)$", api_missing),
    *mcp.URLS,
    re_path(r"^(?P<rest>(?!static/).*)$", page),
]
