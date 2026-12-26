from django.urls import path
from . import api_views

urlpatterns = [
    path("predict/", api_views.PredictAPIView.as_view(), name="api_predict"),
    path("detect/", api_views.DetectAPIView.as_view(), name="api_detect"),
    path("history/", api_views.HistoryAPIView.as_view(), name="api_history"),
]
