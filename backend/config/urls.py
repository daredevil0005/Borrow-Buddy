from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path

urlpatterns = [
    path("admin/", include("accounts.admin_urls")),
    path("", include("accounts.urls")),
    path("", include("items.urls")),
    path("", include("borrowing.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
