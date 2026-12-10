from django.urls import path
from django.views.decorators.http import require_POST
from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("register/", views.register, name="register"),
    path("login/", views.login_view, name="login"),
    path("logout/", require_POST(views.logout_view), name="logout"),
    path("dashboard/", views.dashboard, name="dashboard"),
]
