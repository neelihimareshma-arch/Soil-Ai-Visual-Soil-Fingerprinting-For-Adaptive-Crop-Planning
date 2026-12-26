from django.urls import path
from . import views

app_name = "thingspeak"

urlpatterns = [
    path("sensors/", views.farmer_live_sensors_view, name="farmer_live"),
    path("sensors/api/live/", views.farmer_live_api, name="farmer_live_api"),
    path("sensors/predict/", views.predict_from_sensors_view, name="predict_from_sensors"),
    path("adminpanel/sensors/", views.admin_sensors_view, name="admin_sensors"),
    path("adminpanel/sensors/<int:pk>/edit/", views.admin_channel_edit_view, name="admin_channel_edit"),
    path("adminpanel/sensors/<int:pk>/delete/", views.admin_channel_delete_view, name="admin_channel_delete"),
    path("adminpanel/sensors/<int:pk>/test/", views.admin_channel_test_view, name="admin_channel_test"),
]
