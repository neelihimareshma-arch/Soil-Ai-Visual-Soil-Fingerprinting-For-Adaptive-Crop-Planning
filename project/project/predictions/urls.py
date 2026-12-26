from django.urls import path
from . import views

app_name = "predictions"

urlpatterns = [
    path("", views.home_view, name="home"),
    path("dashboard/", views.dashboard_view, name="dashboard"),
    path("predict/", views.predict_view, name="predict"),
    path("detect/", views.detect_view, name="detect"),
    path("camera/ip/validate/", views.ip_camera_validate_view, name="ip_camera_validate"),
    path("camera/ip/connect/", views.ip_camera_connect_view, name="ip_camera_connect"),
    path("camera/ip/frame/", views.ip_camera_frame_view, name="ip_camera_frame"),
    path("camera/ip/status/", views.ip_camera_status_view, name="ip_camera_status"),
    path("camera/ip/stop/", views.ip_camera_stop_view, name="ip_camera_stop"),
    path("camera/ip/capture/", views.ip_camera_capture_view, name="ip_camera_capture"),
    path("history/", views.history_view, name="history"),
    path("predictions/<int:pk>/", views.detail_view, name="detail"),
    path("predictions/<int:pk>/ai-advisory/", views.ai_advisory_view, name="ai_advisory"),
    path("predictions/<int:pk>/ai-advice/", views.ai_advisory_view, name="ai_advice"),
    path("predictions/<int:pk>/report.pdf", views.pdf_report_view, name="pdf_report"),
]
