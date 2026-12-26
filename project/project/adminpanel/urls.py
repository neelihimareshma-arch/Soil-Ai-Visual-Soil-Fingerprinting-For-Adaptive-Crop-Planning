from django.urls import path
from . import dataset_views, views

app_name = "adminpanel"

urlpatterns = [
    path("login/", views.admin_login_view, name="login"),
    path("", views.dashboard_view, name="dashboard"),
    path("datasets/", dataset_views.datasets_list_view, name="datasets"),
    path("datasets/upload/init/", dataset_views.dataset_upload_init_api, name="dataset_upload_init"),
    path("datasets/upload/<int:pk>/chunk/", dataset_views.dataset_upload_chunk_api, name="dataset_upload_chunk"),
    path("datasets/upload/<int:pk>/finish/", dataset_views.dataset_upload_finish_api, name="dataset_upload_finish"),
    path("datasets/<int:pk>/", dataset_views.dataset_detail_view, name="dataset_detail"),
    path("datasets/<int:pk>/delete/", dataset_views.dataset_delete_view, name="dataset_delete"),
    path("datasets/<int:pk>/class/<str:class_name>/delete/", dataset_views.dataset_delete_class_view, name="dataset_delete_class"),
    path("datasets/file/<int:file_id>/", dataset_views.dataset_file_serve_view, name="dataset_file_serve"),
    path("datasets/file/<int:file_id>/preview/", dataset_views.dataset_file_preview_view, name="dataset_file_preview"),
    path("datasets/file/<int:file_id>/delete/", dataset_views.dataset_delete_file_view, name="dataset_delete_file"),
    path("users/", views.users_list_view, name="users_list"),
    path("users/add/", views.user_create_view, name="user_create"),
    path("users/<int:pk>/edit/", views.user_edit_view, name="user_edit"),
    path("users/<int:pk>/reset-password/", views.user_reset_password_view, name="user_reset_password"),
    path("users/<int:pk>/toggle/", views.user_toggle_active_view, name="user_toggle"),
    path("users/<int:pk>/delete/", views.user_delete_view, name="user_delete"),
    path("logs/", views.prediction_logs_view, name="logs"),
]
