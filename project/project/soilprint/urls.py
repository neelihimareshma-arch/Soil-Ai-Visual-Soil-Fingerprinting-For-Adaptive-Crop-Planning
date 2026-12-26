"""Root URL configuration for SoilPrint."""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import FileResponse, Http404
from django.urls import include, path, re_path
from django.views.static import serve


def block_public_datasets(request, subpath: str = ""):
    raise Http404("Direct media access to uploaded datasets is disabled.")


def serve_pwa_file(request, filename: str):
    file_path = settings.BASE_DIR / "static" / filename
    if not file_path.exists():
        raise Http404("PWA resource not found")
    content_type = "application/javascript" if filename.endswith(".js") else "application/manifest+json"
    resp = FileResponse(open(file_path, "rb"), content_type=content_type)
    if filename == "sw.js":
        resp["Service-Worker-Allowed"] = "/"
    return resp


urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("manifest.json", serve_pwa_file, {"filename": "manifest.json"}, name="pwa_manifest"),
    path("sw.js", serve_pwa_file, {"filename": "sw.js"}, name="pwa_sw"),
    path("accounts/", include("accounts.urls")),
    path("adminpanel/", include("adminpanel.urls")),
    path("assistant/", include("assistant.urls")),
    path("api/auth/", include("accounts.api_urls")),
    path("api/", include("predictions.api_urls")),
    path("api/chat/", include("assistant.api_urls")),
    path("media/datasets/<path:subpath>", block_public_datasets),
    path("", include("thingspeak.urls")),
    path("", include("predictions.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATICFILES_DIRS[0])
else:
    urlpatterns += [
        re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT}),
    ]
