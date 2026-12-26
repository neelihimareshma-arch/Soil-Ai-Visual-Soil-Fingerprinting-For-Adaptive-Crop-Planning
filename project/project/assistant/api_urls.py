from django.urls import path
from . import api_views

urlpatterns = [
    path("", api_views.ChatAPIView.as_view(), name="api_chat"),
]
