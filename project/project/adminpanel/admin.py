from django.contrib import admin
from .models import AdminActivityLog, DatasetCollection, DatasetFile


@admin.register(DatasetCollection)
class DatasetCollectionAdmin(admin.ModelAdmin):
    list_display = ("name", "source", "total_files", "total_size", "uploaded_by", "created_at")
    list_filter = ("source",)
    search_fields = ("name", "notes")


@admin.register(DatasetFile)
class DatasetFileAdmin(admin.ModelAdmin):
    list_display = ("original_filename", "dataset", "class_name", "file_kind", "doc_category", "file_size", "created_at")
    list_filter = ("file_kind", "doc_category")
    search_fields = ("original_filename", "class_name", "extracted_text")


@admin.register(AdminActivityLog)
class AdminActivityLogAdmin(admin.ModelAdmin):
    list_display = ("action", "user", "dataset_name", "target_name", "created_at")
    list_filter = ("action",)
