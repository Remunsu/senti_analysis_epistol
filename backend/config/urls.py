"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.http import FileResponse, Http404
from django.urls import include, path, re_path
from django.views.static import serve


def frontend_index(request):
    index_path = settings.FRONTEND_DIST / "index.html"

    if not index_path.exists():
        raise Http404("Frontend is not built. Run npm run build in frontend.")

    return FileResponse(index_path.open("rb"), content_type="text/html")


urlpatterns = [
    path("api/", include("corpora.urls")),
    re_path(
        r"^assets/(?P<path>.*)$",
        serve,
        {"document_root": settings.FRONTEND_DIST / "assets"},
    ),
    re_path(
        r"^media/(?P<path>.*)$",
        serve,
        {"document_root": settings.MEDIA_ROOT},
    ),
    path("favicon.ico", serve, {"document_root": settings.FRONTEND_DIST, "path": "favicon.ico"}),
    re_path(r"^(?!api/|assets/|media/).*$", frontend_index),
]
