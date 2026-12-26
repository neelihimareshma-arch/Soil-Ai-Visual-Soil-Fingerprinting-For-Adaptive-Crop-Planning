from django.urls import path
from . import api_views

urlpatterns = [
    path("register/", api_views.RegisterAPIView.as_view(), name="api_register"),
    path("login/", api_views.LoginAPIView.as_view(), name="api_login"),
]
